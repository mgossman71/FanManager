"""Safety and emergency endpoints."""
from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/v1/safety", tags=["safety"])


@router.get("/status")
async def safety_status(request: Request):
    client = request.app.state.ctrl_client
    return await client.call("safety.status")


@router.post("/emergency")
async def emergency_on(request: Request):
    client = request.app.state.ctrl_client
    return await client.call("safety.emergency_on")


@router.delete("/emergency")
async def emergency_off(request: Request):
    client = request.app.state.ctrl_client
    return await client.call("safety.emergency_off")