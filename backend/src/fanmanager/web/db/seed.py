"""Seed built-in fan curves and cooling profiles."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import aiosqlite

BUILTIN_CURVES = [
    ("Silent", [{"temp": 30, "pwm": 20}, {"temp": 50, "pwm": 35}, {"temp": 70, "pwm": 50}, {"temp": 85, "pwm": 70}], 2.0, 3.0, 1.5),
    ("Balanced", [{"temp": 30, "pwm": 25}, {"temp": 50, "pwm": 50}, {"temp": 70, "pwm": 70}, {"temp": 85, "pwm": 90}], 2.0, 5.0, 2.0),
    ("Performance", [{"temp": 30, "pwm": 40}, {"temp": 50, "pwm": 60}, {"temp": 70, "pwm": 80}, {"temp": 85, "pwm": 100}], 2.0, 8.0, 3.0),
    ("Max Cooling", [{"temp": 25, "pwm": 60}, {"temp": 40, "pwm": 80}, {"temp": 55, "pwm": 100}], 1.0, 15.0, 5.0),
]

BUILTIN_PROFILES = [
    ("Silent", "Low noise, fans stay slow", {"mode": "curve", "curve_name": "Silent"}),
    ("Balanced", "Good balance of noise and cooling", {"mode": "curve", "curve_name": "Balanced"}),
    ("Performance", "Maximum cooling, more noise", {"mode": "curve", "curve_name": "Performance"}),
    ("Max Cooling", "All fans at maximum speed", {"mode": "manual", "pwm_pct": 100}),
]


async def seed_builtins(db_path: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        # Check if already seeded
        async with db.execute("SELECT COUNT(*) as c FROM fan_curves WHERE is_builtin=1") as cur:
            row = await cur.fetchone()
            if row and row["c"] > 0:
                return  # Already seeded

        # Seed curves
        curve_ids: dict[str, str] = {}
        for name, points, hyst, ramp_up, ramp_down in BUILTIN_CURVES:
            cid = str(uuid.uuid4())
            curve_ids[name] = cid
            await db.execute(
                "INSERT INTO fan_curves (id,name,points,temp_agg,temp_sources,hysteresis,"
                "ramp_up_rate,ramp_down_rate,min_pwm_pct,emergency_temp,emergency_pwm,"
                "is_builtin,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, name, json.dumps(points), "max", '["CPU","Package id 0","MB"]',
                 hyst, ramp_up, ramp_down, 20.0, 95.0, 100.0, 1, now, now),
            )

        # Seed profiles
        for name, desc, config in BUILTIN_PROFILES:
            pid = str(uuid.uuid4())
            await db.execute(
                "INSERT INTO cooling_profiles (id,name,description,is_builtin,channel_configs,"
                "is_active,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (pid, name, desc, 1, json.dumps(config), 0, now, now),
            )

        await db.commit()
        logger_info = f"Seeded {len(BUILTIN_CURVES)} built-in curves and {len(BUILTIN_PROFILES)} profiles"
        import logging
        logging.getLogger(__name__).info(logger_info)