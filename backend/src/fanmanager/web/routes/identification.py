"""Fan identification wizard endpoints.

Flow: start (daemon drives the output, 2-minute auto-restore) -> sweep while
watching which RPM input responds (the live feed carries every tach) ->
confirm (save name / tach / min PWM; the daemon restores the fan) or cancel.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from fanmanager.web.db.database import get_db
from fanmanager.web.routes.fans import _fetch, require_controllable
from fanmanager.web.schemas.models import (
    IdentifyCancel, IdentifyConfirm, IdentifyStart, IdentifySweep,
)

router = APIRouter(prefix="/api/v1/fans", tags=["identification"])


@router.post("/{fan_id}/identify/start")
async def identify_start(fan_id: str, body: IdentifyStart, request: Request):
    db = await get_db(request.app.state.settings.db_path)
    try:
        row = await _fetch(db, fan_id)
    finally:
        await db.close()
    require_controllable(row)
    return await request.app.state.ctrl_client.call("fan.identify_start", {
        "controller_id": row["controller_id"],
        "pwm_attr": row["pwm_attr"],
        "test_pwm_pct": body.test_pwm_pct,
    })


@router.post("/{fan_id}/identify/sweep")
async def identify_sweep(fan_id: str, body: IdentifySweep, request: Request):
    return await request.app.state.ctrl_client.call("fan.identify_sweep", {
        "session_id": body.session_id, "test_pwm_pct": body.test_pwm_pct,
    })


@router.post("/{fan_id}/identify/confirm")
async def identify_confirm(fan_id: str, body: IdentifyConfirm, request: Request):
    db = await get_db(request.app.state.settings.db_path)
    try:
        await _fetch(db, fan_id)
        if body.rpm_attr is not None and not body.rpm_attr.startswith("fan"):
            raise HTTPException(400, "rpm_attr must be a fanN tach input")
        fields = {
            "name": body.name,
            "classification": body.classification.value,
            "connected": int(body.connected),
            "rpm_attr": body.rpm_attr,
            "has_rpm": int(body.rpm_attr is not None),
            "fan_count": body.fan_count,
            "uses_hub": int(body.uses_hub),
            "hub_fan_count": body.hub_fan_count,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if body.min_pwm_pct is not None:
            fields["min_pwm_pct"] = body.min_pwm_pct
        sets = ", ".join(f"{k}=?" for k in fields)
        await db.execute(f"UPDATE fan_channels SET {sets} WHERE id=?", [*fields.values(), fan_id])
        await db.commit()
    finally:
        await db.close()
    # Ends the session; the daemon restores the output and re-applies config.
    result = await request.app.state.ctrl_client.call(
        "fan.identify_confirm", {"session_id": body.session_id})
    return result


@router.post("/{fan_id}/identify/cancel")
async def identify_cancel(fan_id: str, body: IdentifyCancel, request: Request):
    result = await request.app.state.ctrl_client.call(
        "fan.identify_cancel", {"session_id": body.session_id})
    return result
