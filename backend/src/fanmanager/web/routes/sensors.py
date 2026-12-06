"""Temperature sensor endpoints."""
from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/v1/sensors", tags=["sensors"])


@router.get("/temperature")
async def list_temperatures(request: Request):
    client = request.app.state.ctrl_client
    controllers = await client.call("hal.discover_controllers")
    all_temps = []
    for ctrl in controllers:
        temps = await client.call("hal.read_all_temperatures", {"stable_id": ctrl["stable_id"]})
        for t in temps:
            t["controller_name"] = ctrl["name"]
        all_temps.extend(temps)
    return all_temps