"""FastAPI web application factory."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from fanmanager.ipc.client import CtrlClient
from fanmanager.web.auth import AuthManager
from fanmanager.web.config import Settings
from fanmanager.web.db.database import init_db
from fanmanager.web.db.seed import seed_builtins
from fanmanager.web.schemas.models import LoginRequest, LoginResponse

logger = logging.getLogger("fanmanager.web")


def create_app(settings: Settings | None = None) -> FastAPI:
    if settings is None:
        settings = Settings()

    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Startup
        await init_db(settings.db_path)
        await seed_builtins(settings.db_path)

        # Connect to control daemon
        client = CtrlClient(settings.ctrl_socket)
        try:
            await client.connect()
            logger.info("Connected to control daemon")
        except Exception:
            logger.warning("Could not connect to control daemon (may not be running)")
        app.state.ctrl_client = client
        app.state.settings = settings
        app.state.auth = AuthManager(settings.jwt_secret, settings.jwt_algorithm)

        yield

        # Shutdown
        await client.disconnect()

    app = FastAPI(
        title="FanManager",
        version=settings.version,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Register API routes
    from fanmanager.web.routes.health import router as health_router
    from fanmanager.web.routes.hardware import router as hw_router
    from fanmanager.web.routes.fans import router as fans_router
    from fanmanager.web.routes.curves import router as curves_router
    from fanmanager.web.routes.profiles import router as profiles_router
    from fanmanager.web.routes.identification import router as id_router
    from fanmanager.web.routes.safety import router as safety_router
    from fanmanager.web.routes.sensors import router as sensors_router

    app.include_router(health_router)
    app.include_router(hw_router)
    app.include_router(fans_router)
    app.include_router(curves_router)
    app.include_router(profiles_router)
    app.include_router(id_router)
    app.include_router(safety_router)
    app.include_router(sensors_router)

    # Auth endpoints
    @app.post("/api/v1/auth/login", response_model=LoginResponse)
    async def login(body: LoginRequest):
        if not app.state.auth.verify_password(body.username, body.password):
            from fastapi import HTTPException
            raise HTTPException(401, "Invalid credentials")
        return LoginResponse(token=app.state.auth.create_token(body.username))

    # WebSocket for live updates.
    # NOTE: WebSocket/WebSocketDisconnect are imported at module top so the
    # `websocket: WebSocket` annotation resolves under `from __future__ import
    # annotations`; a function-local import leaves it an unresolved forward
    # reference and FastAPI wrongly treats the param as a required query arg,
    # rejecting every upgrade with HTTP 403 before accept().
    @app.websocket("/api/v1/ws")
    async def ws_endpoint(websocket: WebSocket):
        await websocket.accept()
        try:
            while True:
                # Send fan + sensor data every 2 seconds
                data = await gather_live_data(websocket.app.state)
                await websocket.send_json(data)
                await asyncio.sleep(2)
        except WebSocketDisconnect:
            pass

    # Serve frontend static files.
    # Use the configured path when installed (e.g. /opt/fanmanager/frontend);
    # otherwise fall back to the repo layout (repo/frontend/dist) for dev.
    if settings.static_dir:
        static_dir = Path(settings.static_dir)
    else:
        static_dir = Path(__file__).parent.parent.parent.parent.parent / "frontend" / "dist"
    if static_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="frontend")

    return app


async def gather_live_data(state) -> dict:
    """Gather fan + temperature data for the WebSocket push.

    Fan rows come from the DB (the *configuration*), but the DB snapshot
    columns current_rpm/current_pwm_pct are never written by anything, so the
    live RPM and PWM are read from the control daemon (which owns the hardware)
    over IPC and merged into each row. Kept at module scope so it is unit
    testable without running the HTTP/WS server.
    """
    result: dict = {"fans": [], "temps": [], "status": {}}
    try:
        from fanmanager.web.db.database import get_db
        db = await get_db(state.settings.db_path)
        try:
            async with db.execute("SELECT * FROM fan_channels ORDER BY sort_order") as cur:
                fans = await cur.fetchall()
            result["fans"] = [dict(f) for f in fans]
        finally:
            await db.close()
    except Exception:
        pass

    client = getattr(state, "ctrl_client", None)

    # Live RPM + PWM per channel, read from hardware via the ctrl daemon.
    if client is not None:
        for fan in result["fans"]:
            sid = fan.get("controller_id")
            rpm_attr = fan.get("rpm_attr")
            pwm_attr = fan.get("pwm_attr")
            if sid and rpm_attr:
                try:
                    r = await client.call("hal.read_rpm", {"stable_id": sid, "attr": rpm_attr})
                    fan["current_rpm"] = (r or {}).get("value")
                except Exception:
                    pass
            if sid and pwm_attr:
                try:
                    p = await client.call("hal.read_pwm", {"stable_id": sid, "attr": pwm_attr})
                    if p:
                        fan["current_pwm_pct"] = p.get("value_pct")
                        fan["pwm_enable"] = p.get("enable_mode")
                except Exception:
                    pass

    try:
        if client is not None:
            controllers = await client.call("hal.discover_controllers")
            for ctrl in controllers:
                temps = await client.call("hal.read_all_temperatures",
                                          {"stable_id": ctrl["stable_id"]})
                for t in temps:
                    t["controller_name"] = ctrl["name"]
                result["temps"].extend(temps)
    except Exception:
        pass
    return result