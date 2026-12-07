"""Health and system info endpoints."""
from __future__ import annotations

import platform
import socket

from fastapi import APIRouter

router = APIRouter(tags=["health"])          # public: liveness probe only
system_router = APIRouter(tags=["system"])   # authenticated


@router.get("/api/v1/health")
async def health():
    return {"status": "ok"}


@system_router.get("/api/v1/system/info")
async def system_info():
    return {
        "hostname": socket.gethostname(),
        "os": platform.system(),
        "release": platform.release(),
        "kernel": platform.version(),
        "python": platform.python_version(),
    }
