"""Fan identification wizard endpoints."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from fanmanager.web.schemas.models import IdentifyStart, IdentifySweep, IdentifyConfirm

router = APIRouter(prefix="/api/v1/fans", tags=["identification"])


@router.post("/{fan_id}/identify/start")
async def identify_start(fan_id: str, request: Request):
    client = request.app.state.ctrl_client
    body = await request.json()
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT controller_id, pwm_attr FROM fan_channels WHERE id=?", (fan_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Fan channel not found")
        params = {
            "controller_id": row["controller_id"],
            "pwm_attr": row["pwm_attr"],
            "test_pwm_pct": body.get("test_pwm_pct", 50.0),
        }
        return await client.call("fan.identify_start", params)
    finally:
        await db.close()


@router.post("/{fan_id}/identify/sweep")
async def identify_sweep(fan_id: str, request: Request):
    client = request.app.state.ctrl_client
    body = await request.json()
    return await client.call("fan.identify_sweep", {
        "session_id": body["session_id"], "test_pwm_pct": body["test_pwm_pct"],
    })


@router.post("/{fan_id}/identify/confirm")
async def identify_confirm(fan_id: str, body: IdentifyConfirm, request: Request):
    client = request.app.state.ctrl_client
    result = await client.call("fan.identify_confirm", {"session_id": body.session_id})

    # Persist the confirmed metadata to the fan channel
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        await db.execute(
            "UPDATE fan_channels SET name=?, classification=?, connected=?, "
            "fan_count=?, uses_hub=?, hub_fan_count=?, updated_at=? WHERE id=?",
            (body.name, body.classification.value, int(body.connected),
             body.fan_count, int(body.uses_hub), body.hub_fan_count,
             datetime.now(timezone.utc).isoformat(), fan_id),
        )
        await db.commit()
    finally:
        await db.close()
    return result


@router.post("/{fan_id}/identify/cancel")
async def identify_cancel(fan_id: str, request: Request):
    client = request.app.state.ctrl_client
    body = await request.json()
    return await client.call("fan.identify_cancel", {"session_id": body["session_id"]})