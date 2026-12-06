"""Fan curve evaluation engine — runs inside fanmanager-ctrl.
Reads temperatures, evaluates curves, writes PWM values.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Optional

import aiosqlite

from fanmanager.hal.base import HardwareBackend

logger = logging.getLogger(__name__)


@dataclass
class CurvePoint:
    temp: float
    pwm_pct: float


@dataclass
class ManagedChannel:
    """A fan channel under curve/automatic control."""
    channel_id: str
    controller_id: str
    pwm_attr: str
    control_mode: str  # 'auto' | 'manual' | 'curve'
    min_pwm_pct: float = 20.0
    max_pwm_pct: float = 100.0
    curve_points: list[CurvePoint] = field(default_factory=list)
    temp_sources: list[str] = field(default_factory=list)  # e.g. "cpu_package", "motherboard"
    temp_agg: str = "max"
    hysteresis: float = 0.5
    ramp_up_rate: float = 5.0   # % per second
    ramp_down_rate: float = 2.0  # % per second
    emergency_temp: float = 95.0
    emergency_pwm: float = 100.0
    original_enable: int = 5
    last_pwm_pct: float = 0.0
    current_pwm_pct: float = 0.0


def interpolate(points: list[CurvePoint], temp: float) -> float:
    """Linear interpolation between curve points."""
    if not points:
        return 50.0
    points_sorted = sorted(points, key=lambda p: p.temp)
    if temp <= points_sorted[0].temp:
        return points_sorted[0].pwm_pct
    if temp >= points_sorted[-1].temp:
        return points_sorted[-1].pwm_pct
    for i in range(len(points_sorted) - 1):
        p1, p2 = points_sorted[i], points_sorted[i + 1]
        if p1.temp <= temp <= p2.temp:
            ratio = (temp - p1.temp) / (p2.temp - p1.temp) if p2.temp != p1.temp else 0
            return p1.pwm_pct + ratio * (p2.pwm_pct - p1.pwm_pct)
    return points_sorted[-1].pwm_pct


class CurveEngine:
    def __init__(self, backend: HardwareBackend):
        self._backend = backend
        self._channels: dict[str, ManagedChannel] = {}
        self._running = False
        self._interval = 2.0

    def stop(self) -> None:
        self._running = False

    async def load_channels(self, db_path: str) -> None:
        """Load fan channel configs from SQLite."""
        if not os.path.exists(db_path):
            return
        try:
            async with aiosqlite.connect(db_path) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute("""
                    SELECT fc.*, fc.curve_id,
                           fc.temp_sources, fc.curve_points
                    FROM fan_channels fc
                    WHERE fc.control_mode = 'curve'
                """) as cursor:
                    async for row in cursor:
                        ch = self._row_to_channel(row)
                        if ch:
                            self._channels[ch.channel_id] = ch
            logger.info("Curve engine loaded %d curve-managed channels", len(self._channels))
        except Exception:
            logger.warning("Could not load channels from DB (may not exist yet)")


    async def run(self) -> None:
        """Main evaluation loop."""
        self._running = True
        while self._running:
            try:
                await self._evaluate_all()
            except Exception:
                logger.exception("Curve evaluation error")
            await asyncio.sleep(self._interval)

    async def _evaluate_all(self) -> None:
        for ch in self._channels.values():
            if ch.control_mode != "curve":
                continue
            try:
                await self._evaluate_channel(ch)
            except Exception:
                logger.exception("Error evaluating channel %s", ch.channel_id)

    async def _evaluate_channel(self, ch: ManagedChannel) -> None:
        # Gather temperatures
        temps = await self._gather_temps(ch)
        if not temps:
            logger.warning("No temps for channel %s, skipping", ch.channel_id)
            return

        # Check emergency
        max_temp = max(t[1] for t in temps)
        if max_temp >= ch.emergency_temp:
            target = ch.emergency_pwm
            await self._write_pwm(ch, target)
            logger.warning("EMERGENCY: channel %s at %.0f%% (temp %.1f°C)",
                           ch.channel_id, target, max_temp)
            return

        # Aggregate
        aggregated = self._aggregate(temps, ch.temp_agg)

        # Interpolate
        target = interpolate(ch.curve_points, aggregated)

        # Hysteresis: don't change if within dead band
        if abs(target - ch.last_pwm_pct) < ch.hysteresis:
            return

        # Ramp rate limiting
        target = self._apply_ramp(target, ch.current_pwm_pct, ch)

        # Clamp to min/max
        target = max(ch.min_pwm_pct, min(ch.max_pwm_pct, target))

        await self._write_pwm(ch, target)
        ch.last_pwm_pct = target

    async def _gather_temps(self, ch: ManagedChannel) -> list[tuple[str, float]]:
        """Return list of (sensor_attr, temp_celsius) for configured sources."""
        controllers = await self._backend.discover_controllers()
        readings: list[tuple[str, float]] = []
        for ctrl in controllers:
            temps = await self._backend.read_all_temperatures(ctrl.stable_id)
            for t in temps:
                if t.label.lower() in [s.lower() for s in ch.temp_sources]:
                    readings.append((t.label, t.mdeg / 1000.0))
        return readings

    def _aggregate(self, temps: list[tuple[str, float]], method: str) -> float:
        values = [t for _, t in temps]
        if not values:
            return 0.0
        if method == "max":
            return max(values)
        if method == "avg":
            return sum(values) / len(values)
        return max(values)

    def _apply_ramp(self, target: float, current: float, ch: ManagedChannel) -> float:
        diff = target - current
        if diff > 0:
            max_change = ch.ramp_up_rate * self._interval
            return current + min(diff, max_change)
        else:
            max_change = ch.ramp_down_rate * self._interval
            return current + max(diff, -max_change)

    async def _write_pwm(self, ch: ManagedChannel, value_pct: float) -> None:
        # Safety: never write 0 to what looks like a CPU fan
        if value_pct <= 0 and "cpu" in ch.pwm_attr.lower():
            value_pct = ch.min_pwm_pct
        await self._backend.write_pwm(ch.controller_id, ch.pwm_attr, value_pct)
        # Ensure PWM is in manual mode for curve control
        current_enable = await self._backend.read_pwm_enable(ch.controller_id, ch.pwm_attr)
        if current_enable != 1:
            await self._backend.write_pwm_enable(ch.controller_id, ch.pwm_attr, 1)
        ch.current_pwm_pct = value_pct