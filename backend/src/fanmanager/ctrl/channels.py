"""Channel configuration as seen by the control daemon.

The web process is the only writer of the SQLite DB; the daemon reads it
(read-only) whenever the web layer calls ``channels.apply``. Everything the
daemon needs to drive a channel -- mode, limits, the manual set-point and the
full curve definition -- is resolved here into plain dataclasses.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

# pwmN_enable values that mean "the chip / BIOS controls this fan" on nct67xx
# (2=thermal cruise, 3=speed cruise, 4=SmartFan III, 5=SmartFan IV). 0 is
# "full speed / no control" and 1 is manual -- neither is a valid restore target.
FIRMWARE_AUTO_MODES = {2, 3, 4, 5}
DEFAULT_RESTORE_ENABLE = 5


def sanitize_restore_enable(value: Optional[int]) -> int:
    """Return a safe pwmN_enable value to hand a channel back to firmware."""
    if value in FIRMWARE_AUTO_MODES:
        return int(value)  # type: ignore[arg-type]
    return DEFAULT_RESTORE_ENABLE


@dataclass
class CurvePoint:
    temp: float
    pwm_pct: float


@dataclass
class CurveConfig:
    id: str
    name: str
    points: list[CurvePoint]
    temp_sources: list[str] = field(default_factory=list)
    temp_agg: str = "max"
    hysteresis: float = 2.0       # degrees C a temp must fall before slowing down
    ramp_up_rate: float = 5.0     # % per second
    ramp_down_rate: float = 2.0   # % per second
    min_pwm_pct: float = 20.0
    emergency_temp: float = 95.0
    emergency_pwm: float = 100.0


@dataclass
class ChannelConfig:
    id: str
    controller_id: str
    pwm_attr: str
    name: str = ""
    control_mode: str = "auto"    # auto | manual | curve
    min_pwm_pct: float = 20.0
    max_pwm_pct: float = 100.0
    manual_pwm_pct: Optional[float] = None
    original_enable: int = DEFAULT_RESTORE_ENABLE
    curve: Optional[CurveConfig] = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.controller_id, self.pwm_attr)

    def clamp(self, pct: float) -> float:
        lo = max(0.0, min(100.0, self.min_pwm_pct))
        hi = max(lo, min(100.0, self.max_pwm_pct))
        return max(lo, min(hi, pct))


def parse_points(raw: str | list | None) -> list[CurvePoint]:
    """Curve points are stored as JSON; accept both {"pwm"} and {"pwm_pct"} keys
    (built-in seeds used "pwm", API-created curves historically used "pwm_pct")."""
    if raw is None:
        return []
    data = json.loads(raw) if isinstance(raw, str) else raw
    pts: list[CurvePoint] = []
    for p in data or []:
        pwm = p.get("pwm_pct", p.get("pwm"))
        if pwm is None or p.get("temp") is None:
            continue
        pts.append(CurvePoint(temp=float(p["temp"]), pwm_pct=float(pwm)))
    return sorted(pts, key=lambda x: x.temp)


def _row_get(row: sqlite3.Row, key: str, default=None):
    return row[key] if key in row.keys() and row[key] is not None else default


def _curve_from_row(row: sqlite3.Row) -> CurveConfig:
    return CurveConfig(
        id=row["id"], name=row["name"],
        points=parse_points(row["points"]),
        temp_sources=json.loads(_row_get(row, "temp_sources", "[]")),
        temp_agg=_row_get(row, "temp_agg", "max"),
        hysteresis=float(_row_get(row, "hysteresis", 2.0)),
        ramp_up_rate=float(_row_get(row, "ramp_up_rate", 5.0)),
        ramp_down_rate=float(_row_get(row, "ramp_down_rate", 2.0)),
        min_pwm_pct=float(_row_get(row, "min_pwm_pct", 20.0)),
        emergency_temp=float(_row_get(row, "emergency_temp", 95.0)),
        emergency_pwm=float(_row_get(row, "emergency_pwm", 100.0)),
    )


def load_channel_configs(db_path: str) -> list[ChannelConfig]:
    """Read every fan channel (with its curve resolved) from the DB.

    Synchronous on purpose (call via asyncio.to_thread): it is tiny and this
    keeps the ExecStopPost restore path free of asyncio.
    """
    if not os.path.exists(db_path):
        return []
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "fan_channels" not in tables:
            return []
        curves: dict[str, CurveConfig] = {}
        if "fan_curves" in tables:
            for r in conn.execute("SELECT * FROM fan_curves"):
                try:
                    curves[r["id"]] = _curve_from_row(r)
                except Exception:
                    logger.exception("Skipping malformed curve %s", r["id"])
        out: list[ChannelConfig] = []
        for r in conn.execute("SELECT * FROM fan_channels ORDER BY sort_order"):
            curve_id = _row_get(r, "curve_id")
            out.append(ChannelConfig(
                id=r["id"],
                controller_id=r["controller_id"],
                pwm_attr=r["pwm_attr"],
                name=_row_get(r, "name", ""),
                control_mode=_row_get(r, "control_mode", "auto"),
                min_pwm_pct=float(_row_get(r, "min_pwm_pct", 20.0)),
                max_pwm_pct=float(_row_get(r, "max_pwm_pct", 100.0)),
                manual_pwm_pct=_row_get(r, "manual_pwm_pct"),
                original_enable=sanitize_restore_enable(_row_get(r, "original_enable")),
                curve=curves.get(curve_id) if curve_id else None,
            ))
        return out
    finally:
        conn.close()
