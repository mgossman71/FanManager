"""SQLite database management."""
from __future__ import annotations

import aiosqlite
import logging
import os

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS controllers (
    stable_id     TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    driver        TEXT NOT NULL,
    device_path   TEXT,
    capabilities  TEXT NOT NULL DEFAULT '{}',
    first_seen    TEXT NOT NULL,
    last_seen     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fan_curves (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    points          TEXT NOT NULL DEFAULT '[]',
    temp_agg        TEXT DEFAULT 'max',
    temp_sources    TEXT NOT NULL DEFAULT '[]',
    hysteresis      REAL DEFAULT 0.5,
    ramp_up_rate    REAL DEFAULT 5.0,
    ramp_down_rate  REAL DEFAULT 2.0,
    min_pwm_pct     REAL DEFAULT 20.0,
    emergency_temp  REAL DEFAULT 95.0,
    emergency_pwm   REAL DEFAULT 100.0,
    is_builtin      INTEGER DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fan_channels (
    id              TEXT PRIMARY KEY,
    controller_id   TEXT REFERENCES controllers(stable_id),
    pwm_attr        TEXT NOT NULL,
    rpm_attr        TEXT,
    name            TEXT DEFAULT '',
    classification  TEXT NOT NULL DEFAULT 'unverified',
    has_rpm         INTEGER NOT NULL DEFAULT 0,
    connected       INTEGER,
    fan_count       INTEGER DEFAULT 1,
    uses_hub        INTEGER DEFAULT 0,
    hub_fan_count   INTEGER DEFAULT 0,
    min_pwm_pct     REAL DEFAULT 20.0,
    max_pwm_pct     REAL DEFAULT 100.0,
    control_mode    TEXT DEFAULT 'auto',
    curve_id        TEXT REFERENCES fan_curves(id),
    original_enable INTEGER,
    current_pwm_pct REAL,
    current_rpm     INTEGER,
    -- Curve config denormalized for ctrl daemon fast loading
    curve_points    TEXT DEFAULT '[]',
    temp_sources    TEXT DEFAULT '[]',
    curve_temp_agg  TEXT DEFAULT 'max',
    curve_hysteresis REAL DEFAULT 0.5,
    curve_ramp_up   REAL DEFAULT 5.0,
    curve_ramp_down REAL DEFAULT 2.0,
    curve_emergency_temp REAL DEFAULT 95.0,
    curve_emergency_pwm  REAL DEFAULT 100.0,
    sort_order      INTEGER DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cooling_profiles (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT,
    is_builtin      INTEGER DEFAULT 0,
    channel_configs TEXT NOT NULL DEFAULT '{}',
    is_active       INTEGER DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS temperature_sensors (
    id              TEXT PRIMARY KEY,
    controller_id   TEXT REFERENCES controllers(stable_id),
    attr_name       TEXT NOT NULL,
    label           TEXT,
    category        TEXT NOT NULL,
    current_mdeg    INTEGER,
    last_read       TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
"""


async def init_db(db_path: str) -> None:
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.executescript(SCHEMA)
        await db.commit()
    logger.info("Database initialized at %s", db_path)


async def get_db(db_path: str):
    db = await aiosqlite.connect(db_path)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL")
    return db