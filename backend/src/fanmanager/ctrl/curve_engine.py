"""Fan curve evaluation engine — runs inside fanmanager-ctrl.

Reads temperatures, evaluates curves and asks the daemon to write PWM. The
engine never touches sysfs writes directly: every write goes through the
``writer`` callback (ControlDaemon.write_manual) so enable-mode ordering,
min/max clamping and restore bookkeeping live in exactly one place.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

from fanmanager.ctrl.channels import ChannelConfig, CurveConfig, CurvePoint
from fanmanager.hal.base import HardwareBackend, SensorCategory, TempReading

logger = logging.getLogger(__name__)

# Readings outside this window are treated as invalid (e.g. nct6798 PCH_* = 0,
# or a disconnected thermistor reading -55 / 127).
VALID_TEMP_MIN_C = 1.0
VALID_TEMP_MAX_C = 125.0

Writer = Callable[[ChannelConfig, float], Awaitable[None]]


def interpolate(points: list[CurvePoint], temp: float) -> float:
    """Linear interpolation between curve points (clamped at both ends)."""
    if not points:
        return 100.0  # no curve defined -> fail safe
    pts = sorted(points, key=lambda p: p.temp)
    if temp <= pts[0].temp:
        return pts[0].pwm_pct
    if temp >= pts[-1].temp:
        return pts[-1].pwm_pct
    for p1, p2 in zip(pts, pts[1:]):
        if p1.temp <= temp <= p2.temp:
            if p2.temp == p1.temp:
                return p2.pwm_pct
            ratio = (temp - p1.temp) / (p2.temp - p1.temp)
            return p1.pwm_pct + ratio * (p2.pwm_pct - p1.pwm_pct)
    return pts[-1].pwm_pct


def valid_temp(t: TempReading) -> bool:
    c = t.mdeg / 1000.0
    return VALID_TEMP_MIN_C <= c <= VALID_TEMP_MAX_C


def select_temps(curve: CurveConfig, temps: list[TempReading]) -> tuple[list[float], bool]:
    """Pick the readings a curve is driven by.

    Returns (celsius_values, used_fallback). Sources match sensor labels
    case-insensitively. If none of the configured labels exist on this host
    the CPU-category sensors are used instead (and flagged), so a curve copied
    from another machine still tracks *something* rather than pinning 100%.
    """
    wanted = {s.lower() for s in curve.temp_sources}
    good = [t for t in temps if valid_temp(t)]
    picked = [t.mdeg / 1000.0 for t in good if t.label.lower() in wanted]
    if picked:
        return picked, False
    cpu = [t.mdeg / 1000.0 for t in good
           if t.category in (SensorCategory.CPU, SensorCategory.CORE)]
    return cpu, True


@dataclass
class CurveState:
    config: ChannelConfig
    current_pct: Optional[float] = None   # None until seeded from hardware
    target_pct: Optional[float] = None    # where the ramp is heading
    ref_temp: Optional[float] = None      # temp when target was last raised/lowered
    last_eval: float = 0.0
    last_temp: Optional[float] = None
    status: str = "pending"               # ok | fallback_sources | failsafe_no_temps | over_temp


class CurveEngine:
    def __init__(self, backend: HardwareBackend, writer: Writer,
                 paused: Callable[[], bool] = lambda: False,
                 blocked: Callable[[tuple[str, str]], bool] = lambda key: False,
                 interval: float = 2.0):
        self._backend = backend
        self._writer = writer
        self._paused = paused
        self._blocked = blocked
        self._interval = interval
        self._states: dict[str, CurveState] = {}
        self._running = False

    # -- configuration -----------------------------------------------------

    def set_channels(self, channels: list[ChannelConfig]) -> None:
        """Replace the managed set, keeping runtime state for unchanged ids."""
        new: dict[str, CurveState] = {}
        for ch in channels:
            prev = self._states.get(ch.id)
            if prev is not None:
                prev.config = ch
                new[ch.id] = prev
            else:
                new[ch.id] = CurveState(config=ch)
        self._states = new
        logger.info("Curve engine managing %d channel(s)", len(new))

    def managed_ids(self) -> set[str]:
        return set(self._states)

    def status(self) -> dict[str, dict]:
        return {
            cid: {"pwm_pct": s.current_pct, "temp": s.last_temp, "status": s.status}
            for cid, s in self._states.items()
        }

    # -- loop --------------------------------------------------------------

    def stop(self) -> None:
        self._running = False

    async def run(self) -> None:
        self._running = True
        while self._running:
            try:
                await self.evaluate_all()
            except Exception:
                logger.exception("Curve evaluation error")
            await asyncio.sleep(self._interval)

    async def read_all_temps(self) -> list[TempReading]:
        temps: list[TempReading] = []
        for ctrl in await self._backend.discover_controllers():
            try:
                temps.extend(await self._backend.read_all_temperatures(ctrl.stable_id))
            except Exception:
                logger.exception("Failed reading temps from %s", ctrl.name)
        return temps

    async def evaluate_all(self, now: Optional[float] = None) -> None:
        if not self._states or self._paused():
            return
        temps = await self.read_all_temps()
        now = time.monotonic() if now is None else now
        for state in list(self._states.values()):
            if self._blocked(state.config.key):
                continue
            try:
                await self._evaluate(state, temps, now)
            except Exception:
                logger.exception("Error evaluating channel %s", state.config.id)

    async def _evaluate(self, st: CurveState, temps: list[TempReading], now: float) -> None:
        ch = st.config
        curve = ch.curve
        if curve is None:
            return

        if st.current_pct is None:
            reading = await self._backend.read_pwm(ch.controller_id, ch.pwm_attr)
            st.current_pct = reading.value_pct
            st.last_eval = now

        dt = max(0.0, now - st.last_eval) or self._interval
        st.last_eval = now

        values, fallback = select_temps(curve, temps)
        if not values:
            # Fail safe: never leave a fan parked at a low speed with no sensor.
            if st.status != "failsafe_no_temps":
                logger.error("Channel %s (%s): no valid temperature sources -> %.0f%%",
                             ch.id, ch.pwm_attr, curve.emergency_pwm)
            st.status = "failsafe_no_temps"
            st.last_temp = None
            st.target_pct, st.ref_temp = curve.emergency_pwm, None
            await self._set(st, max(curve.emergency_pwm, ch.min_pwm_pct), ramp=False)
            return

        agg = sum(values) / len(values) if curve.temp_agg == "avg" else max(values)
        st.last_temp = agg

        if max(values) >= curve.emergency_temp:
            if st.status != "over_temp":
                logger.warning("Channel %s (%s): %.1f°C >= %.1f°C -> %.0f%%",
                               ch.id, ch.pwm_attr, max(values), curve.emergency_temp,
                               curve.emergency_pwm)
            st.status = "over_temp"
            st.target_pct, st.ref_temp = curve.emergency_pwm, agg
            await self._set(st, curve.emergency_pwm, ramp=False)
            return

        if fallback and st.status != "fallback_sources":
            logger.warning("Channel %s: none of %s found; using CPU temps",
                           ch.id, curve.temp_sources)
        st.status = "fallback_sources" if fallback else "ok"

        target = ch.clamp(max(interpolate(curve.points, agg), curve.min_pwm_pct))

        # Temperature hysteresis gates the *target*: it may rise at once, but
        # only falls after the temp drops `hysteresis` degrees below the temp
        # that set it. (The ramp then proceeds toward the target regardless.)
        if st.target_pct is None or target >= st.target_pct or st.ref_temp is None \
                or agg <= st.ref_temp - curve.hysteresis:
            if st.target_pct is None or abs(target - st.target_pct) > 1e-9:
                st.ref_temp = agg
            st.target_pct = target
        target = ch.clamp(st.target_pct)

        # Ramp limiting.
        diff = target - st.current_pct
        if diff > 0:
            step = min(diff, curve.ramp_up_rate * dt)
        else:
            step = max(diff, -curve.ramp_down_rate * dt)
        new = ch.clamp(st.current_pct + step)
        await self._set(st, new, ramp=True)

    async def _set(self, st: CurveState, pct: float, ramp: bool) -> None:
        # Callers clamp: normal operation honours min/max, while over-temp and
        # fail-safe deliberately ignore a user max (the writer still enforces min).
        pct = max(0.0, min(100.0, pct))
        changed = st.current_pct is None or abs(pct - st.current_pct) >= 0.5
        if changed or st.status in ("failsafe_no_temps", "over_temp"):
            await self._writer(st.config, pct)
            st.current_pct = pct
