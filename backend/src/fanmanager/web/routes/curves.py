"""Fan curve CRUD endpoints."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from fanmanager.web.schemas.models import FanCurveCreate, FanCurveOut, FanCurveUpdate

router = APIRouter(prefix="/api/v1/curves", tags=["curves"])


def _curve_row_to_out(r) -> dict:
    return {
        "id": r["id"], "name": r["name"],
        "points": json.loads(r["points"]), "temp_agg": r["temp_agg"],
        "temp_sources": json.loads(r["temp_sources"]),
        "hysteresis": r["hysteresis"], "ramp_up_rate": r["ramp_up_rate"],
        "ramp_down_rate": r["ramp_down_rate"], "min_pwm_pct": r["min_pwm_pct"],
        "emergency_temp": r["emergency_temp"], "emergency_pwm": r["emergency_pwm"],
        "is_builtin": bool(r["is_builtin"]),
    }


@router.get("", response_model=list[FanCurveOut])
async def list_curves(request: Request):
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM fan_curves ORDER BY name") as cur:
            rows = await cur.fetchall()
        return [_curve_row_to_out(r) for r in rows]
    finally:
        await db.close()


@router.post("", response_model=FanCurveOut)
async def create_curve(body: FanCurveCreate, request: Request):
    from fanmanager.web.db.database import get_db
    now = datetime.now(timezone.utc).isoformat()
    cid = str(uuid.uuid4())
    db = await get_db(request.app.state.settings.db_path)
    try:
        await db.execute(
            "INSERT INTO fan_curves (id,name,points,temp_agg,temp_sources,hysteresis,"
            "ramp_up_rate,ramp_down_rate,min_pwm_pct,emergency_temp,emergency_pwm,"
            "is_builtin,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, body.name, json.dumps([p.model_dump(by_alias=True) for p in body.points]),
             body.temp_agg, json.dumps(body.temp_sources), body.hysteresis,
             body.ramp_up_rate, body.ramp_down_rate, body.min_pwm_pct,
             body.emergency_temp, body.emergency_pwm, 0, now, now),
        )
        await db.commit()
        async with db.execute("SELECT * FROM fan_curves WHERE id=?", (cid,)) as cur:
            row = await cur.fetchone()
        return _curve_row_to_out(row)
    finally:
        await db.close()


@router.get("/{curve_id}", response_model=FanCurveOut)
async def get_curve(curve_id: str, request: Request):
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM fan_curves WHERE id=?", (curve_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Curve not found")
        return _curve_row_to_out(row)
    finally:
        await db.close()


@router.put("/{curve_id}", response_model=FanCurveOut)
async def update_curve(curve_id: str, body: FanCurveUpdate, request: Request):
    from fanmanager.web.db.database import get_db
    updates = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if "points" in updates:
        updates["points"] = json.dumps([
            {"temp": p["temp"], "pwm": p.get("pwm", p.get("pwm_pct"))} if isinstance(p, dict)
            else p.model_dump(by_alias=True) for p in updates["points"]])
    if "temp_sources" in updates:
        updates["temp_sources"] = json.dumps(updates["temp_sources"])
    if not updates:
        raise HTTPException(400, "No fields to update")
    updates["updated_at"] = datetime.now(timezone.utc).isoformat()
    sets = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [curve_id]
    db = await get_db(request.app.state.settings.db_path)
    try:
        await db.execute(f"UPDATE fan_curves SET {sets} WHERE id=?", vals)
        await db.commit()
        async with db.execute("SELECT * FROM fan_curves WHERE id=?", (curve_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Curve not found")
        async with db.execute(
            "SELECT 1 FROM fan_channels WHERE curve_id=? AND control_mode='curve' LIMIT 1",
            (curve_id,),
        ) as cur:
            in_use = await cur.fetchone() is not None
        if in_use:
            # Live channels pick up the edited curve immediately.
            await request.app.state.ctrl_client.call("channels.apply")
        return _curve_row_to_out(row)
    finally:
        await db.close()


@router.delete("/{curve_id}")
async def delete_curve(curve_id: str, request: Request):
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT is_builtin FROM fan_curves WHERE id=?", (curve_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Curve not found")
        if row["is_builtin"]:
            raise HTTPException(400, "Cannot delete built-in curve")
        async with db.execute("SELECT COUNT(*) as c FROM fan_channels WHERE curve_id=?", (curve_id,)) as cur:
            cnt = await cur.fetchone()
        if cnt and cnt["c"] > 0:
            raise HTTPException(400, "Curve is in use by fan channels")
        await db.execute("DELETE FROM fan_curves WHERE id=?", (curve_id,))
        await db.commit()
        return {"ok": True}
    finally:
        await db.close()


@router.post("/{curve_id}/duplicate", response_model=FanCurveOut)
async def duplicate_curve(curve_id: str, request: Request):
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM fan_curves WHERE id=?", (curve_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Curve not found")
        now = datetime.now(timezone.utc).isoformat()
        new_id = str(uuid.uuid4())
        await db.execute(
            "INSERT INTO fan_curves (id,name,points,temp_agg,temp_sources,hysteresis,"
            "ramp_up_rate,ramp_down_rate,min_pwm_pct,emergency_temp,emergency_pwm,"
            "is_builtin,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id, f"{row['name']} (copy)", row["points"], row["temp_agg"],
             row["temp_sources"], row["hysteresis"], row["ramp_up_rate"],
             row["ramp_down_rate"], row["min_pwm_pct"], row["emergency_temp"],
             row["emergency_pwm"], 0, now, now),
        )
        await db.commit()
        async with db.execute("SELECT * FROM fan_curves WHERE id=?", (new_id,)) as cur:
            new_row = await cur.fetchone()
        return _curve_row_to_out(new_row)
    finally:
        await db.close()