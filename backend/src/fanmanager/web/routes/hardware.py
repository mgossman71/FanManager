"""Hardware discovery and "which fan is which" insight endpoints."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request

from fanmanager.web.db.database import get_db

router = APIRouter(prefix="/api/v1/hardware", tags=["hardware"])


@router.get("/controllers")
async def list_controllers(request: Request):
    return await request.app.state.ctrl_client.call("hal.discover_controllers")


@router.post("/rescan")
async def rescan(request: Request):
    controllers = await request.app.state.ctrl_client.call("hal.discover_controllers")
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


def is_default_name(ch: dict) -> bool:
    name = (ch.get("name") or "").strip()
    return name in ("", ch["pwm_attr"]) or name.lower().startswith("header ")


async def insights_with_channels(request: Request) -> dict:
    """Daemon's evidence + what the user has confirmed (which always wins)."""
    data = await request.app.state.ctrl_client.call("hardware.insights")
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM fan_channels") as cur:
            channels = {(r["controller_id"], r["pwm_attr"]): dict(r) for r in await cur.fetchall()}
    finally:
        await db.close()
    for ctrl in data.get("controllers", []):
        for h in ctrl["headers"]:
            ch = channels.get((ctrl["stable_id"], h["pwm_attr"]))
            if not ch:
                continue
            h["channel_id"] = ch["id"]
            h["has_custom_name"] = not is_default_name(ch)
            if ch["classification"] == "user_confirmed":
                h["confidence"] = "confirmed"
                h["evidence"].insert(0, {
                    "kind": "user", "supports": h["likely_role"],
                    "text": f"You confirmed this header with Identify as “{ch['name']}”"
                            + (f" (tach {ch['rpm_attr']})." if ch.get("rpm_attr") else " (no tach)."),
                })
            elif ch["classification"] == "disabled":
                h["presence"] = "marked_empty"
                h["evidence"].insert(0, {"kind": "user", "supports": None,
                                         "text": "You marked this header as having nothing connected."})
    return data


@router.get("/insights")
async def insights(request: Request):
    return await insights_with_channels(request)


@router.post("/insights/apply-names")
async def apply_suggested_names(request: Request):
    """Name every channel that still has a default name after its suggestion.
    Never overwrites a name the user chose."""
    data = await insights_with_channels(request)
    now = datetime.now(timezone.utc).isoformat()
    renamed = []
    db = await get_db(request.app.state.settings.db_path)
    try:
        for ctrl in data.get("controllers", []):
            for h in ctrl["headers"]:
                if h.get("channel_id") and not h.get("has_custom_name") and h["confidence"] in ("medium", "high"):
                    await db.execute("UPDATE fan_channels SET name=?, updated_at=? WHERE id=?",
                                     (h["suggested_name"], now, h["channel_id"]))
                    renamed.append({"pwm_attr": h["pwm_attr"], "name": h["suggested_name"]})
        await db.commit()
    finally:
        await db.close()
    return {"renamed": renamed}
