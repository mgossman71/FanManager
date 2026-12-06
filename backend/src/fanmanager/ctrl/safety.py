"""Safety engine — runs inside fanmanager-ctrl.
Monitors sensor health, detects conflicts, manages emergency cooling.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field

from fanmanager.hal.base import HardwareBackend

logger = logging.getLogger(__name__)


@dataclass
class SafetyState:
    emergency_active: bool = False
    sensor_failures: list[str] = field(default_factory=list)
    conflicts_detected: list[str] = field(default_factory=list)
    last_temp_read: float = 0.0
    temp_read_failures: int = 0


class SafetyEngine:
    def __init__(self, backend: HardwareBackend):
        self._backend = backend
        self._running = False
        self._state = SafetyState()
        self._controlled_channels: dict[str, dict] = {}  # channel_id -> {pwm_attr, controller_id, original_enable}
        self._poll_interval = 5.0

    def stop(self) -> None:
        self._running = False

    async def load_channels(self, db_path: str) -> None:
        """Track channels we're controlling for safe restore on shutdown."""
        import aiosqlite
        if not os.path.exists(db_path):
            return
        try:
            async with aiosqlite.connect(db_path) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    "SELECT id, controller_id, pwm_attr, original_enable "
                    "FROM fan_channels WHERE control_mode != 'auto'"
                ) as cur:
                    async for row in cur:
                        self._controlled_channels[row["id"]] = {
                            "controller_id": row["controller_id"],
                            "pwm_attr": row["pwm_attr"],
                            "original_enable": row["original_enable"] or 5,
                        }
        except Exception:
            logger.warning("Could not load channels for safety restore")

    async def run(self) -> None:
        self._running = True
        while self._running:
            try:
                await self._check_sensors()
                await self._check_conflicts()
            except Exception:
                logger.exception("Safety engine error")
            await asyncio.sleep(self._poll_interval)

    async def _check_sensors(self) -> None:
        controllers = await self._backend.discover_controllers()
        if not controllers:
            self._state.temp_read_failures += 1
            if self._state.temp_read_failures >= 3:
                self._state.sensor_failures.append("no_controllers_available")
                logger.critical("No hwmon controllers available!")
            return

        all_temps = []
        for ctrl in controllers:
            temps = await self._backend.read_all_temperatures(ctrl.stable_id)
            all_temps.extend(temps)

        if all_temps:
            self._state.temp_read_failures = 0
            self._state.last_temp_read = time.time()
            cpu_temps = [t for t in all_temps if t.category.value in ("cpu", "core")]
            for t in cpu_temps:
                if t.mdeg / 1000.0 >= 100:
                    if not self._state.emergency_active:
                        await self.activate_emergency()
        else:
            self._state.temp_read_failures += 1

    async def _check_conflicts(self) -> None:
        """Detect if fancontrol or another app is also writing PWM."""
        # Check for fancontrol process
        import subprocess
        try:
            result = subprocess.run(
                ["pgrep", "-f", "fancontrol"],
                capture_output=True, text=True, timeout=5,
            )
            if result.returncode == 0 and result.stdout.strip():
                self._state.conflicts_detected = ["fancontrol"]
            else:
                self._state.conflicts_detected = []
        except Exception:
            pass

    async def activate_emergency(self) -> None:
        """Set all controllable fans to 100%."""
        if self._state.emergency_active:
            return
        self._state.emergency_active = True
        logger.critical("EMERGENCY COOLING ACTIVATED")
        controllers = await self._backend.discover_controllers()
        for ctrl in controllers:
            pwms = await self._backend.list_pwm_outputs(ctrl.stable_id)
            for p in pwms:
                try:
                    await self._backend.write_pwm_enable(ctrl.stable_id, p.attr, 1)
                    await self._backend.write_pwm(ctrl.stable_id, p.attr, 100.0)
                except Exception:
                    logger.exception("Failed to set emergency PWM for %s/%s",
                                    ctrl.stable_id, p.attr)

    async def deactivate_emergency(self) -> None:
        self._state.emergency_active = False
        logger.info("Emergency cooling deactivated, restoring channel modes")
        await self.restore_all()

    async def restore_all(self) -> None:
        """Restore original enable modes for all channels we were controlling."""
        for ch_id, info in self._controlled_channels.items():
            try:
                await self._backend.write_pwm_enable(
                    info["controller_id"], info["pwm_attr"], info["original_enable"]
                )
                logger.info("Restored %s to auto mode %d", info["pwm_attr"], info["original_enable"])
            except Exception:
                logger.exception("Failed to restore %s", info["pwm_attr"])

    def status(self) -> dict:
        return {
            "emergency_active": self._state.emergency_active,
            "sensor_failures": self._state.sensor_failures,
            "conflicts_detected": self._state.conflicts_detected,
            "last_temp_read": self._state.last_temp_read,
            "temp_read_failures": self._state.temp_read_failures,
        }