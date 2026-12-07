"""Fan channel configuration and control endpoints.

The web layer never writes PWM itself. Every change is: validate -> persist
the channel's desired state in SQLite -> ``channels.apply`` so the root
control daemon re-reads the DB and makes the hardware match.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from fanmanager.web.db.database import get_db
from fanmanager.web.schemas.models import (
    FanChannelOut, FanChannelUpdate, ModeSet, PwmSet,
)

router = APIRouter(prefix="/api/v1/fans", tags=["fans"])

from fanmanager.hal.driver_modes import is_gpu, sanitize_restore

NO_CPU_SENSOR = ("No CPU temperature sensor was found, so FanManager can't protect the CPU "
                 "if it controls fans. Load the CPU sensor driver (Intel: modprobe coretemp, "
                 "AMD: modprobe k10temp) and reload. Fans stay under BIOS control meanwhile.")
DEFAULT_CURVE_NAME = "Balanced"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _fetch(db, fan_id: str) -> dict:
    async with db.execute("SELECT * FROM fan_channels WHERE id=?", (fan_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Fan channel not found")
    return dict(row)


async def _curve_exists(db, curve_id: str) -> bool:
    async with db.execute("SELECT 1 FROM fan_curves WHERE id=?", (curve_id,)) as cur:
        return await cur.fetchone() is not None


async def _default_curve_id(db) -> str | None:
    async with db.execute(
        "SELECT id FROM fan_curves WHERE name=? ORDER BY is_builtin DESC LIMIT 1",
        (DEFAULT_CURVE_NAME,),
    ) as cur:
        row = await cur.fetchone()
    return row["id"] if row else None


async def _save(db, fan_id: str, fields: dict) -> None:
    fields = dict(fields, updated_at=_now())
    sets = ", ".join(f"{k}=?" for k in fields)
    await db.execute(f"UPDATE fan_channels SET {sets} WHERE id=?", [*fields.values(), fan_id])
    await db.commit()


READ_ONLY = ("This fan is read-only with the current kernel driver: FanManager can show its "
             "speed but not set it. See README \"Supported hardware\" (e.g. MSI NCT6687D boards "
             "need the nct6687d driver for control).")


def require_controllable(row: dict) -> None:
    if row.get("classification") == "monitor_only":
        raise HTTPException(409, READ_ONLY)


async def require_cpu_sensor(request: Request) -> None:
    """Refuse to take fans away from the BIOS when we couldn't watch the CPU.
    (Without this the sensor-loss safety would trip emergency 100% seconds
    later, which looks like a bug rather than a safeguard.)"""
    status = await request.app.state.ctrl_client.call("safety.status")
    if not status.get("cpu_sensor_found", True):
        raise HTTPException(409, NO_CPU_SENSOR)


async def apply_channels(request: Request) -> dict:
    return await request.app.state.ctrl_client.call("channels.apply")


async def _save_apply_return(request: Request, db, fan_id: str, fields: dict) -> dict:
    await _save(db, fan_id, fields)
    await apply_channels(request)
    return await _fetch(db, fan_id)


def _check_limits(row: dict, pct: float) -> None:
    lo, hi = row["min_pwm_pct"] or 0.0, row["max_pwm_pct"] or 100.0
    if pct < lo or pct > hi:
        raise HTTPException(400, f"PWM {pct:.0f}% is outside this fan's limits "
                                 f"({lo:.0f}-{hi:.0f}%). Change Min/Max PWM first.")


@router.get("", response_model=list[FanChannelOut])
async def list_fans(request: Request):
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM fan_channels ORDER BY sort_order") as cur:
            return [dict(r) for r in await cur.fetchall()]
    finally:
        await db.close()


@router.get("/{fan_id}", response_model=FanChannelOut)
async def get_fan(fan_id: str, request: Request):
    db = await get_db(request.app.state.settings.db_path)
    try:
        return await _fetch(db, fan_id)
    finally:
        await db.close()


@router.patch("/{fan_id}", response_model=FanChannelOut)
async def update_fan(fan_id: str, body: FanChannelUpdate, request: Request):
    data = body.model_dump(exclude_unset=True, mode="json")
    if not data:
        raise HTTPException(400, "No fields to update")
    db = await get_db(request.app.state.settings.db_path)
    try:
        row = await _fetch(db, fan_id)
        # Only curve_id and rpm_attr may be explicitly cleared with null.
        data = {k: v for k, v in data.items() if v is not None or k in ("curve_id", "rpm_attr")}

        if "rpm_attr" in data:
            # null = no speed signal (e.g. a hub that doesn't pass the tach through)
            if data["rpm_attr"] is not None and not re.fullmatch(r"fan\d+", data["rpm_attr"]):
                raise HTTPException(400, "Speed input must be a fanN tach (or null for none)")
            data["has_rpm"] = int(data["rpm_attr"] is not None)
            if data["rpm_attr"] is None and "classification" not in data \
                    and row["classification"] in ("unverified", "detected_rpm"):
                data["classification"] = "controllable_no_rpm"
        if data.get("uses_hub") is False:
            data["hub_fan_count"] = 0

        lo = data.get("min_pwm_pct", row["min_pwm_pct"])
        hi = data.get("max_pwm_pct", row["max_pwm_pct"])
        if lo is not None and hi is not None and lo > hi:
            raise HTTPException(400, "Min PWM cannot be greater than Max PWM")

        if "curve_id" in data:
            if data["curve_id"]:
                if not await _curve_exists(db, data["curve_id"]):
                    raise HTTPException(400, "Unknown curve")
                # Picking a curve means "run this fan on that curve".
                data.setdefault("control_mode", "curve")
            elif row["control_mode"] == "curve" and "control_mode" not in data:
                data["control_mode"] = "auto"
        if data.get("control_mode") == "curve" and not (data.get("curve_id") or row["curve_id"]):
            raise HTTPException(400, "Choose a curve before switching to curve mode")

        # Keep a manual set-point inside the (possibly new) limits.
        manual = row.get("manual_pwm_pct")
        if manual is not None and lo is not None and hi is not None:
            clamped = max(lo, min(hi, manual))
            if clamped != manual:
                data["manual_pwm_pct"] = clamped

        for k in ("connected", "uses_hub"):
            if k in data:
                data[k] = int(data[k])
        if data.get("control_mode") in ("manual", "curve"):
            require_controllable({**row, **data})
            await require_cpu_sensor(request)
        return await _save_apply_return(request, db, fan_id, data)
    finally:
        await db.close()


@router.put("/{fan_id}/pwm", response_model=FanChannelOut)
async def set_pwm(fan_id: str, body: PwmSet, request: Request):
    """Pin a fan at a fixed duty cycle (switches the channel to manual)."""
    db = await get_db(request.app.state.settings.db_path)
    try:
        row = await _fetch(db, fan_id)
        _check_limits(row, body.value_pct)
        require_controllable(row)
        await require_cpu_sensor(request)
        return await _save_apply_return(request, db, fan_id, {
            "manual_pwm_pct": body.value_pct, "control_mode": "manual",
        })
    finally:
        await db.close()


@router.post("/{fan_id}/mode", response_model=FanChannelOut)
async def set_mode(fan_id: str, body: ModeSet, request: Request):
    db = await get_db(request.app.state.settings.db_path)
    try:
        row = await _fetch(db, fan_id)
        fields: dict = {"control_mode": body.mode.value}
        if body.mode.value != "auto":
            require_controllable(row)
            await require_cpu_sensor(request)

        if body.mode.value == "manual":
            pct = body.pwm_pct if body.pwm_pct is not None else row.get("manual_pwm_pct")
            if pct is None:
                # Start from wherever the fan is now so switching is bump-free.
                reading = await request.app.state.ctrl_client.call(
                    "hal.read_pwm", {"stable_id": row["controller_id"], "attr": row["pwm_attr"]})
                pct = float((reading or {}).get("value_pct") or 100.0)
            lo, hi = row["min_pwm_pct"] or 0.0, row["max_pwm_pct"] or 100.0
            if body.pwm_pct is not None:
                _check_limits(row, pct)
            fields["manual_pwm_pct"] = max(lo, min(hi, pct))

        elif body.mode.value == "curve":
            curve_id = body.curve_id or row["curve_id"] or await _default_curve_id(db)
            if not curve_id or not await _curve_exists(db, curve_id):
                raise HTTPException(400, "Choose a curve before switching to curve mode")
            fields["curve_id"] = curve_id

        return await _save_apply_return(request, db, fan_id, fields)
    finally:
        await db.close()


@router.post("/{fan_id}/restore", response_model=FanChannelOut)
async def restore_fan(fan_id: str, request: Request):
    """Hand the fan back to BIOS / SmartFan control."""
    db = await get_db(request.app.state.settings.db_path)
    try:
        await _fetch(db, fan_id)
        return await _save_apply_return(request, db, fan_id, {"control_mode": "auto"})
    finally:
        await db.close()


@router.post("/sync")
async def sync_channels_from_hardware(request: Request, include_gpu: bool = False):
    """Create fan_channels for every PWM output found. Read-only for hardware:
    it never changes a speed or mode. Existing channels are left untouched.
    GPU fan controllers (amdgpu, ...) are skipped unless include_gpu=true:
    their firmware already follows GPU temperature."""
    client = request.app.state.ctrl_client
    controllers = await client.call("hal.discover_controllers")
    now = _now()
    created, updated = 0, 0

    db = await get_db(request.app.state.settings.db_path)
    try:
        skipped = []
        for ctrl in controllers:
            if is_gpu(ctrl["name"]) and not include_gpu:
                skipped.append(ctrl["name"])
                continue
            caps = await client.call("hal.controller_capabilities", {"stable_id": ctrl["stable_id"]})
            if not caps.get("supports_pwm"):
                continue
            pwms = await client.call("hal.list_pwm_outputs", {"stable_id": ctrl["stable_id"]})
            fans_in = await client.call("hal.list_fan_inputs", {"stable_id": ctrl["stable_id"]})
            rpm_by_index = {f["channel_index"]: f["attr"] for f in fans_in}

            for p in pwms:
                idx = p["channel_index"]
                controllable = p.get("controllable", True)
                async with db.execute(
                    "SELECT id, classification FROM fan_channels WHERE controller_id=? AND pwm_attr=?",
                    (ctrl["stable_id"], p["attr"]),
                ) as cur:
                    existing = await cur.fetchone()
                if existing:
                    updated += 1
                    # The driver can change under us (e.g. nct6683 <-> nct6687d).
                    if not controllable and existing["classification"] != "monitor_only":
                        await db.execute("UPDATE fan_channels SET classification='monitor_only', "
                                         "control_mode='auto', updated_at=? WHERE id=?", (now, existing["id"]))
                    elif controllable and existing["classification"] == "monitor_only":
                        await db.execute("UPDATE fan_channels SET classification='unverified', "
                                         "updated_at=? WHERE id=?", (now, existing["id"]))
                    continue
                rpm_attr = rpm_by_index.get(idx)
                # Record the firmware's automatic mode as the restore target. If
                # the output is currently manual/full-speed, use this driver's
                # default automatic mode (5 on Nuvoton, 2 on ITE/most others).
                original_enable = sanitize_restore(ctrl["name"], p.get("current_enable"))
                await db.execute(
                    "INSERT INTO fan_channels (id, controller_id, pwm_attr, rpm_attr, name, "
                    "classification, has_rpm, original_enable, control_mode, created_at, "
                    "updated_at, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (str(uuid.uuid4()), ctrl["stable_id"], p["attr"], rpm_attr,
                     p.get("label", ""), "unverified" if controllable else "monitor_only",
                     int(rpm_attr is not None),
                     original_enable, "auto", now, now, idx),
                )
                created += 1
        await db.commit()
    finally:
        await db.close()

    return {"created": created, "updated": updated, "controllers": len(controllers),
            "skipped_gpu": skipped}
