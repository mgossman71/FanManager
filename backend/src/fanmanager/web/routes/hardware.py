"""Hardware discovery endpoints."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/v1/hardware", tags=["hardware"])


@router.get("/controllers")
async def list_controllers(request: Request):
    client = request.app.state.ctrl_client
    return await client.call("hal.discover_controllers")


@router.post("/rescan")
async def rescan(request: Request):
    import aiosqlite
    from fanmanager.web.db.database import get_db

    client = request.app.state.ctrl_client
    controllers = await client.call("hal.discover_controllers")
    now = datetime.now(timezone.utc).isoformat()

    db = await get_db(request.app.state.settings.db_path)
    try:
        for ctrl in controllers:
            await db.execute(
                "INSERT INTO controllers (stable_id,name,driver,device_path,capabilities,first_seen,last_seen) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(stable_id) DO UPDATE SET last_seen=?, capabilities=?",
                (ctrl["stable_id"], ctrl["name"], ctrl["driver"], ctrl["device_path"],
                 "{}", now, now, now, "{}"),
            )
        await db.commit()
    finally:
        await db.close()

    return {"controllers": controllers, "scanned_at": now}