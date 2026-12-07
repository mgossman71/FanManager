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
    hysteresis      REAL DEFAULT 2.0,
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
    manual_pwm_pct  REAL,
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


async def _migrate(db: aiosqlite.Connection) -> None:
    """Idempotent in-place migrations for DBs created by earlier versions."""
    async with db.execute("PRAGMA table_info(fan_channels)") as cur:
        cols = {r[1] for r in await cur.fetchall()}
    if "manual_pwm_pct" not in cols:
        # Manual set-point the ctrl daemon applies in manual mode.
        await db.execute("ALTER TABLE fan_channels ADD COLUMN manual_pwm_pct REAL")
    # original_enable must be a firmware-auto mode. Earlier versions recorded
    # whatever the chip was in at sync time, including 0 (full speed) or 1
    # (manual), which made "Restore Auto" a no-op. NULL means "use the
    # driver's default automatic mode" (resolved per driver by the daemon --
    # see hal/driver_modes.py), so no Nuvoton-specific value is baked in here.
    await db.execute(
        "UPDATE fan_channels SET original_enable=NULL WHERE original_enable IN (0, 1)")
    # Hysteresis is now degrees C; the old 0.3-0.5 seeds made fans hunt.
    await db.execute(
        "UPDATE fan_curves SET hysteresis=2.0 WHERE is_builtin=1 AND hysteresis < 1.0")


async def init_db(db_path: str) -> None:
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.executescript(SCHEMA)
        await _migrate(db)
        await db.commit()
    logger.info("Database initialized at %s", db_path)


async def get_db(db_path: str):
    db = await aiosqlite.connect(db_path)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL")
    return db