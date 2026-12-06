"""Fan channel CRUD and PWM control endpoints."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from fanmanager.web.schemas.models import (
    FanChannelOut, FanChannelUpdate, ModeSet, PwmSet,
)

router = APIRouter(prefix="/api/v1/fans", tags=["fans"])


@router.get("", response_model=list[FanChannelOut])
async def list_fans(request: Request):
    import aiosqlite
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM fan_channels ORDER BY sort_order") as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        await db.close()


@router.get("/{fan_id}", response_model=FanChannelOut)
async def get_fan(fan_id: str, request: Request):
    import aiosqlite
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM fan_channels WHERE id=?", (fan_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Fan channel not found")
        return dict(row)
    finally:
        await db.close()


@router.patch("/{fan_id}", response_model=FanChannelOut)
async def update_fan(fan_id: str, body: FanChannelUpdate, request: Request):
    import aiosqlite
    from fanmanager.web.db.database import get_db
    updates = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if not updates:
        raise HTTPException(400, "No fields to update")
    sets = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [fan_id, datetime.now(timezone.utc).isoformat()]
    sets += ", updated_at=?"
    db = await get_db(request.app.state.settings.db_path)
    try:
        await db.execute(f"UPDATE fan_channels SET {sets} WHERE id=?", vals)
        await db.commit()
        async with db.execute("SELECT * FROM fan_channels WHERE id=?", (fan_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Fan channel not found")
        return dict(row)
    finally:
        await db.close()


@router.put("/{fan_id}/pwm")
async def set_pwm(fan_id: str, body: PwmSet, request: Request):
    client = request.app.state.ctrl_client
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT controller_id, pwm_attr FROM fan_channels WHERE id=?", (fan_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Fan channel not found")
        if body.value_pct <= 0 and "cpu" in row["pwm_attr"].lower():
            raise HTTPException(400, "Cannot set CPU fan to 0%")
        await client.call("hal.write_pwm", {
            "stable_id": row["controller_id"], "attr": row["pwm_attr"], "value_pct": body.value_pct,
        })
        await client.call("hal.write_pwm_enable", {
            "stable_id": row["controller_id"], "attr": row["pwm_attr"], "mode": 1,
        })
        await db.execute(
            "UPDATE fan_channels SET current_pwm_pct=?, control_mode='manual', updated_at=? WHERE id=?",
            (body.value_pct, datetime.now(timezone.utc).isoformat(), fan_id),
        )
        await db.commit()
        return {"ok": True, "pwm_pct": body.value_pct}
    finally:
        await db.close()


@router.post("/{fan_id}/mode")
async def set_mode(fan_id: str, body: ModeSet, request: Request):
    client = request.app.state.ctrl_client
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT controller_id, pwm_attr, original_enable FROM fan_channels WHERE id=?", (fan_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Fan channel not found")
        if body.mode == "auto":
            enable = row["original_enable"] or 5
            await client.call("hal.write_pwm_enable", {
                "stable_id": row["controller_id"], "attr": row["pwm_attr"], "mode": enable,
            })
        return {"ok": True, "mode": body.mode.value}
    finally:
        await db.close()


@router.post("/{fan_id}/restore")
async def restore_fan(fan_id: str, request: Request):
    client = request.app.state.ctrl_client
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT controller_id, pwm_attr, original_enable FROM fan_channels WHERE id=?", (fan_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Fan channel not found")
        enable = row["original_enable"] or 5
        await client.call("hal.write_pwm_enable", {
            "stable_id": row["controller_id"], "attr": row["pwm_attr"], "mode": enable,
        })
        await db.execute(
            "UPDATE fan_channels SET control_mode='auto', updated_at=? WHERE id=?",
            (datetime.now(timezone.utc).isoformat(), fan_id),
        )
        await db.commit()
        return {"ok": True, "restored_mode": enable}
    finally:
        await db.close()


@router.post("/sync")
async def sync_channels_from_hardware(request: Request):
    """Create/update fan_channels from discovered hardware.

    Does NOT change any PWM speed or mode — discovery is read-only per safety
    policy. Existing user-confirmed channels keep their metadata.
    """
    import uuid as _uuid
    client = request.app.state.ctrl_client
    from fanmanager.web.db.database import get_db

    controllers = await client.call("hal.discover_controllers")
    now = datetime.now(timezone.utc).isoformat()
    created, updated = 0, 0

    db = await get_db(request.app.state.settings.db_path)
    try:
        for ctrl in controllers:
            caps = await client.call("hal.controller_capabilities",
                                     {"stable_id": ctrl["stable_id"]})
            if not caps.get("supports_pwm"):
                continue
            pwms = await client.call("hal.list_pwm_outputs", {"stable_id": ctrl["stable_id"]})
            fans_in = await client.call("hal.list_fan_inputs", {"stable_id": ctrl["stable_id"]})
            rpm_by_index = {f["channel_index"]: f["attr"] for f in fans_in}

            for p in pwms:
                idx = p["channel_index"]
                rpm_attr = rpm_by_index.get(idx)
                # Check if a channel already exists for this controller+pwm
                async with db.execute(
                    "SELECT id, classification FROM fan_channels WHERE controller_id=? AND pwm_attr=?",
                    (ctrl["stable_id"], p["attr"]),
                ) as cur:
                    existing = await cur.fetchone()

                if existing:
                    updated += 1
                    continue

                # Classify: has_rpm input that is currently non-zero -> unverified-with-rpm
                has_rpm = rpm_attr is not None
                classification = "unverified"
                created += 1
                await db.execute(
                    "INSERT INTO fan_channels (id, controller_id, pwm_attr, rpm_attr, name, "
                    "classification, has_rpm, original_enable, control_mode, created_at, updated_at, sort_order) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (str(_uuid.uuid4()), ctrl["stable_id"], p["attr"], rpm_attr, p.get("label", ""),
                     classification, int(has_rpm), p.get("current_enable", 5), "auto",
                     now, now, idx),
                )
        await db.commit()
    finally:
        await db.close()

    return {"created": created, "updated": updated, "controllers": len(controllers)}