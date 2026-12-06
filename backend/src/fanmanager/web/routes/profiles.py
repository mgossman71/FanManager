"""Cooling profile endpoints."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/v1/profiles", tags=["profiles"])


@router.get("")
async def list_profiles(request: Request):
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM cooling_profiles ORDER BY name") as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        await db.close()


@router.get("/{profile_id}")
async def get_profile(profile_id: str, request: Request):
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM cooling_profiles WHERE id=?", (profile_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Profile not found")
        return dict(row)
    finally:
        await db.close()


@router.post("/{profile_id}/activate")
async def activate_profile(profile_id: str, request: Request):
    from fanmanager.web.db.database import get_db
    db = await get_db(request.app.state.settings.db_path)
    try:
        async with db.execute("SELECT * FROM cooling_profiles WHERE id=?", (profile_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "Profile not found")
        # Deactivate all, activate this one
        await db.execute("UPDATE cooling_profiles SET is_active=0")
        await db.execute("UPDATE cooling_profiles SET is_active=1 WHERE id=?", (profile_id,))
        await db.commit()
        return {"ok": True, "profile": row["name"]}
    finally:
        await db.close()