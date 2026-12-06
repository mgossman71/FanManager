"""Health and system info endpoints."""
from __future__ import annotations

import platform
import socket

from fastapi import APIRouter, Request

router = APIRouter(tags=["health"])


@router.get("/api/v1/health")
async def health():
    return {"status": "ok"}


@router.get("/api/v1/system/info")
async def system_info():
    return {
        "hostname": socket.gethostname(),
        "os": platform.system(),
        "release": platform.release(),
        "kernel": platform.version(),
        "python": platform.python_version(),
    }