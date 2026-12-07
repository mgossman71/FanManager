"""Cooling profile endpoints.

A profile's ``channel_configs`` is either a single config applied to every
controllable channel, e.g. ``{"mode": "curve", "curve_name": "Balanced"}`` /
``{"mode": "manual", "pwm_pct": 100}`` / ``{"mode": "auto"}``, or a per-channel
map ``{"channels": {"<channel id>": {...}}, "default": {...}}``.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from fanmanager.web.db.database import get_db
from fanmanager.web.routes.fans import apply_channels, require_cpu_sensor

router = APIRouter(prefix="/api/v1/profiles", tags=["profiles"])

# Channels the user marked as not real / not to be driven are never touched.
SKIP_CLASSIFICATIONS = {"disabled", "monitor_only"}


def _row_out(r) -> dict:
    d = dict(r)
    d["is_builtin"] = bool(d.get("is_builtin"))
    d["is_active"] = bool(d.get("is_active"))
    try:
        d["channel_configs"] = json.loads(d.get("channel_configs") or "{}")
    except ValueError:
        d["channel_configs"] = {}
    return d


@router.get("")
async def list_profiles(request: Request):
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM cooling_profiles ORDER BY name") as cur:
            return [_row_out(r) for r in await cur.fetchall()]
    finally:
        await db.close()


@router.get("/{profile_id}")
async def get_profile(profile_id: str, request: Request):
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM cooling_profiles WHERE id=?", (profile_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Profile not found")
        return _row_out(row)
    finally:
        await db.close()


@router.post("/{profile_id}/activate")
async def activate_profile(profile_id: str, request: Request):
    now = datetime.now(timezone.utc).isoformat()
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM cooling_profiles WHERE id=?", (profile_id,)) as cur:
            prof = await cur.fetchone()
        if not prof:
            raise HTTPException(404, "Profile not found")
        cfg = json.loads(prof["channel_configs"] or "{}")
        per_channel: dict = cfg.get("channels", {}) if "channels" in cfg else {}
        default = cfg.get("default", cfg) if "channels" in cfg else cfg

        async with db.execute("SELECT id, name FROM fan_curves") as cur:
            curves_by_name = {r["name"]: r["id"] for r in await cur.fetchall()}
        async with db.execute(
            "SELECT id, classification, connected, min_pwm_pct, max_pwm_pct FROM fan_channels"
        ) as cur:
            channels = [dict(r) for r in await cur.fetchall()]

        modes = {c.get("mode", "auto") for c in [default, *per_channel.values()]}
        if modes - {"auto"}:
            await require_cpu_sensor(request)

        changed = 0
        for ch in channels:
            if ch["classification"] in SKIP_CLASSIFICATIONS or ch["connected"] == 0:
                continue
            c = per_channel.get(ch["id"], default)
            mode = c.get("mode", "auto")
            fields: dict = {"control_mode": mode, "updated_at": now}
            if mode == "curve":
                cid = c.get("curve_id") or curves_by_name.get(c.get("curve_name", ""))
                if not cid:
                    raise HTTPException(400, f"Profile references unknown curve {c.get('curve_name')!r}")
                fields["curve_id"] = cid
            elif mode == "manual":
                pct = float(c.get("pwm_pct", 100))
                fields["manual_pwm_pct"] = max(ch["min_pwm_pct"] or 0, min(ch["max_pwm_pct"] or 100, pct))
            elif mode != "auto":
                raise HTTPException(400, f"Bad mode {mode!r} in profile")
            sets = ", ".join(f"{k}=?" for k in fields)
            await db.execute(f"UPDATE fan_channels SET {sets} WHERE id=?", [*fields.values(), ch["id"]])
            changed += 1

        await db.execute("UPDATE cooling_profiles SET is_active=0")
        await db.execute("UPDATE cooling_profiles SET is_active=1 WHERE id=?", (profile_id,))
        await db.commit()
    finally:
        await db.close()
    applied = await apply_channels(request)
    return {"ok": True, "profile": prof["name"], "channels": changed, "applied": applied}
