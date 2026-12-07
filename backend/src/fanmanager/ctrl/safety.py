"""Safety engine — runs inside fanmanager-ctrl.

Monitors CPU temperature health, detects conflicting fan controllers and owns
the emergency-cooling latch. While emergency is active the daemon pauses the
curve engine and refuses manual / identification writes, so nothing can pull
fans back down underneath it.
"""
from __future__ import annotations

import asyncio
import logging
import subprocess
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from fanmanager.ctrl.curve_engine import valid_temp
from fanmanager.hal.base import HardwareBackend, SensorCategory
from fanmanager.hal.driver_modes import driver_map, is_gpu, restore_candidates, write_restore

logger = logging.getLogger(__name__)

Hook = Callable[[], Awaitable[None]]


async def _noop() -> None:
    return None


@dataclass
class SafetyState:
    emergency_active: bool = False
    emergency_reason: str = ""
    emergency_auto: bool = False          # tripped by the monitor (auto-clears)
    sensor_failures: list[str] = field(default_factory=list)
    conflicts_detected: list[str] = field(default_factory=list)
    last_temp_read: float = 0.0
    temp_read_failures: int = 0
    cpu_temp_c: Optional[float] = None


class SafetyEngine:
    def __init__(self, backend: HardwareBackend,
                 before_emergency: Hook = _noop, after_clear: Hook = _noop,
                 trip_temp_c: float = 95.0, clear_temp_c: float = 85.0,
                 sensor_loss_polls: int = 3, poll_interval: float = 2.0,
                 has_control: Callable[[], bool] = lambda: True):
        self._backend = backend
        self._before_emergency = before_emergency
        self._after_clear = after_clear
        self.trip_temp_c = trip_temp_c
        self.clear_temp_c = clear_temp_c
        self.sensor_loss_polls = sensor_loss_polls
        self._poll_interval = poll_interval
        # Sensor loss only matters while we (not the BIOS) are driving fans.
        self._has_control = has_control
        self._running = False
        self._state = SafetyState()
        # (controller_id, pwm_attr) -> (enable, raw_pwm) captured at activation
        self._snapshot: dict[tuple[str, str], tuple[int, int]] = {}
        self._lock = asyncio.Lock()

    @property
    def emergency_active(self) -> bool:
        return self._state.emergency_active

    def stop(self) -> None:
        self._running = False

    async def run(self) -> None:
        self._running = True
        while self._running:
            try:
                await self.check_once()
            except Exception:
                logger.exception("Safety engine error")
            await asyncio.sleep(self._poll_interval)

    async def check_once(self) -> None:
        await self._check_sensors()
        await self._check_conflicts()

    async def read_cpu_temps(self) -> tuple[list[float], list[str]]:
        """Valid CPU/core temperatures right now, plus per-controller read errors."""
        cpu: list[float] = []
        failures: list[str] = []
        for ctrl in await self._backend.discover_controllers():
            try:
                temps = await self._backend.read_all_temperatures(ctrl.stable_id)
            except Exception:
                failures.append(f"{ctrl.name}: read error")
                continue
            for t in temps:
                if t.category in (SensorCategory.CPU, SensorCategory.CORE) and valid_temp(t):
                    cpu.append(t.mdeg / 1000.0)
        return cpu, failures

    async def cpu_sensor_found(self) -> bool:
        """Is there a usable CPU temperature at all? Checked live (cheap), so it
        is correct even before the first monitoring poll."""
        cpu, _ = await self.read_cpu_temps()
        return bool(cpu)

    async def _check_sensors(self) -> None:
        cpu, failures = await self.read_cpu_temps()

        if cpu:
            self._state.temp_read_failures = 0
            self._state.last_temp_read = time.time()
            self._state.cpu_temp_c = max(cpu)
        else:
            self._state.temp_read_failures += 1
            self._state.cpu_temp_c = None
            failures.append("no valid CPU temperature")
        self._state.sensor_failures = failures

        hottest = self._state.cpu_temp_c
        if hottest is not None and hottest >= self.trip_temp_c:
            await self.activate_emergency(f"CPU {hottest:.0f}°C >= {self.trip_temp_c:.0f}°C",
                                          auto=True)
        elif (self._state.temp_read_failures >= self.sensor_loss_polls
              and self._has_control()):
            await self.activate_emergency("CPU temperature unavailable", auto=True)
        elif (self._state.emergency_active and self._state.emergency_auto
              and hottest is not None and hottest <= self.clear_temp_c):
            logger.warning("CPU back to %.0f°C, clearing automatic emergency", hottest)
            await self.deactivate_emergency()

    async def _check_conflicts(self) -> None:
        """Detect another fan controller (lm-sensors fancontrol) writing PWM."""
        def _pgrep() -> bool:
            try:
                r = subprocess.run(["pgrep", "-x", "fancontrol"],
                                   capture_output=True, text=True, timeout=5)
                return r.returncode == 0 and bool(r.stdout.strip())
            except Exception:
                return False
        found = await asyncio.to_thread(_pgrep)
        self._state.conflicts_detected = ["fancontrol"] if found else []

    async def activate_emergency(self, reason: str = "manual", auto: bool = False) -> None:
        """Latch emergency: every motherboard PWM output to 100%. GPU fans are
        left to the GPU's own firmware (driving them from CPU temp is wrong)."""
        async with self._lock:
            if self._state.emergency_active:
                # A manual request upgrades an auto latch so it won't auto-clear.
                if not auto:
                    self._state.emergency_auto = False
                    self._state.emergency_reason = reason
                return
            await self._before_emergency()
            self._state.emergency_active = True
            self._state.emergency_auto = auto
            self._state.emergency_reason = reason
            logger.critical("EMERGENCY COOLING ACTIVATED: %s", reason)
            for ctrl in await self._backend.discover_controllers():
                if is_gpu(ctrl.name):
                    continue
                for p in await self._backend.list_pwm_outputs(ctrl.stable_id):
                    if not p.controllable:
                        continue   # read-only driver: nothing we can do
                    key = (ctrl.stable_id, p.attr)
                    try:
                        reading = await self._backend.read_pwm(ctrl.stable_id, p.attr)
                        self._snapshot.setdefault(key, (reading.enable_mode, reading.raw_value))
                        await self._backend.write_pwm_enable(ctrl.stable_id, p.attr, 1)
                        await self._backend.write_pwm(ctrl.stable_id, p.attr, 100.0)
                    except Exception:
                        logger.exception("Failed to set emergency PWM for %s/%s",
                                         ctrl.name, p.attr)

    async def deactivate_emergency(self) -> None:
        async with self._lock:
            if not self._state.emergency_active:
                return
            logger.warning("Emergency cooling deactivated; restoring previous modes")
            await self.restore_snapshot()
            self._state.emergency_active = False
            self._state.emergency_auto = False
            self._state.emergency_reason = ""
        # Let the daemon re-apply manual/curve channels on top of the snapshot.
        await self._after_clear()

    async def restore_snapshot(self) -> None:
        drivers = await driver_map(self._backend)
        for (sid, attr), (enable, raw) in self._snapshot.items():
            try:
                await self._backend.write_pwm(sid, attr, self._backend.raw_to_pct(raw))
                await self._backend.write_pwm_enable(sid, attr, enable)
            except Exception:
                logger.exception("Failed to restore %s/%s after emergency; "
                                 "falling back to firmware auto", sid, attr)
                await write_restore(self._backend, sid, attr,
                                    restore_candidates(drivers.get(sid, ""), enable))
        self._snapshot.clear()

    def snapshot_keys(self) -> set[tuple[str, str]]:
        return set(self._snapshot)

    def status(self) -> dict:
        return {
            "emergency_active": self._state.emergency_active,
            "emergency_reason": self._state.emergency_reason,
            "emergency_auto": self._state.emergency_auto,
            "sensor_failures": list(self._state.sensor_failures),
            "conflicts_detected": list(self._state.conflicts_detected),
            "last_temp_read": self._state.last_temp_read,
            "temp_read_failures": self._state.temp_read_failures,
            "cpu_temp_c": self._state.cpu_temp_c,
            "trip_temp_c": self.trip_temp_c,
        }
