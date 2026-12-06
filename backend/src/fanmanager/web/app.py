"""FastAPI web application factory."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from fanmanager.ipc.client import CtrlClient, CtrlError, CtrlUnavailable
from fanmanager.web.auth import AuthManager, require_user
from fanmanager.web.config import Settings
from fanmanager.web.db.database import init_db
from fanmanager.web.db.seed import seed_builtins
from fanmanager.web.schemas.models import LoginRequest, LoginResponse

logger = logging.getLogger("fanmanager.web")

WS_INTERVAL_S = 2.0


def create_app(settings: Settings | None = None) -> FastAPI:
    if settings is None:
        settings = Settings()

    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await init_db(settings.db_path)
        await seed_builtins(settings.db_path)

        client = CtrlClient(settings.ctrl_socket)
        try:
            await client.connect()
            logger.info("Connected to control daemon")
        except Exception:
            logger.warning("Control daemon not reachable yet; will retry on demand")
        app.state.ctrl_client = client
        # Pick up the (possibly migrated) DB on startup.
        try:
            await client.call("channels.apply")
        except Exception:
            pass
        yield
        await client.disconnect()

    app = FastAPI(
        title="FanManager",
        version=settings.version,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    # Set before startup so tests and dependencies can rely on them.
    app.state.settings = settings
    app.state.auth = AuthManager(
        settings.jwt_secret, settings.jwt_algorithm,
        username=settings.admin_username, password_hash=settings.admin_password_hash,
    )
    # No CORS middleware: the SPA is served from this same origin (and the Vite
    # dev server proxies /api), so cross-origin access is deliberately denied.

    @app.exception_handler(CtrlUnavailable)
    async def _ctrl_unavailable(request: Request, exc: CtrlUnavailable):
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(CtrlError)
    async def _ctrl_error(request: Request, exc: CtrlError):
        # -32602 = rejected params (e.g. emergency active, already identifying).
        code = 409 if exc.code == -32602 else 502
        return JSONResponse(status_code=code, content={"detail": exc.message})

    from fanmanager.web.routes.health import router as health_router, system_router
    from fanmanager.web.routes.hardware import router as hw_router
    from fanmanager.web.routes.fans import router as fans_router
    from fanmanager.web.routes.curves import router as curves_router
    from fanmanager.web.routes.profiles import router as profiles_router
    from fanmanager.web.routes.identification import router as id_router
    from fanmanager.web.routes.safety import router as safety_router
    from fanmanager.web.routes.sensors import router as sensors_router

    app.include_router(health_router)  # unauthenticated liveness probe
    protected = [Depends(require_user)]
    for r in (system_router, hw_router, fans_router, curves_router, profiles_router,
              id_router, safety_router, sensors_router):
        app.include_router(r, dependencies=protected)

    @app.post("/api/v1/auth/login", response_model=LoginResponse)
    async def login(body: LoginRequest):
        auth: AuthManager = app.state.auth
        if not auth.configured:
            raise HTTPException(503, "No admin password set. On the host run: fanmanager-passwd")
        if not auth.verify_password(body.username, body.password):
            await asyncio.sleep(0.5)  # blunt brute-forcing
            raise HTTPException(401, "Invalid credentials")
        return LoginResponse(token=auth.create_token(body.username))

    @app.get("/api/v1/auth/me")
    async def me(user: str = Depends(require_user)):
        return {"username": user}

    # NOTE: WebSocket is imported at module top so the annotation resolves under
    # `from __future__ import annotations` (otherwise FastAPI 403s every upgrade).
    @app.websocket("/api/v1/ws")
    async def ws_endpoint(websocket: WebSocket):
        token = websocket.query_params.get("token", "")
        try:
            websocket.app.state.auth.verify_token(token)
        except HTTPException:
            await websocket.close(code=4401)  # app-defined: unauthorized
            return
        await websocket.accept()
        try:
            while True:
                data = await gather_live_data(websocket.app.state)
                await websocket.send_json(data)
                await asyncio.sleep(WS_INTERVAL_S)
        except WebSocketDisconnect:
            pass

    if settings.static_dir:
        static_dir = Path(settings.static_dir)
    else:
        static_dir = Path(__file__).parent.parent.parent.parent.parent / "frontend" / "dist"
    if static_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="frontend")

    return app


async def gather_live_data(state) -> dict:
    """Build one WebSocket frame: DB channel config merged with live hardware.

    One ``status.live`` IPC round-trip returns every RPM, PWM, temperature,
    the safety state, curve-engine status and active identification sessions.
    Kept at module scope so it is unit testable without a server.
    """
    result: dict = {"fans": [], "temps": [], "status": {}, "rpms": [],
                    "identification": [], "ctrl_connected": False}
    try:
        from fanmanager.web.db.database import get_db
        db = await get_db(state.settings.db_path)
        try:
            async with db.execute("SELECT * FROM fan_channels ORDER BY sort_order") as cur:
                result["fans"] = [dict(f) for f in await cur.fetchall()]
        finally:
            await db.close()
    except Exception:
        logger.exception("live feed: DB read failed")

    client = getattr(state, "ctrl_client", None)
    if client is None:
        return result
    try:
        live = await client.call("status.live")
    except Exception:
        return result

    result["ctrl_connected"] = True
    result["temps"] = live.get("temps", [])
    result["status"] = live.get("safety", {})
    result["identification"] = live.get("identification", [])
    curves = live.get("curves", {})
    rpm: dict[tuple, int | None] = {}
    pwm: dict[tuple, dict] = {}
    for ctrl in live.get("controllers", []):
        sid = ctrl["stable_id"]
        for f in ctrl.get("fans", []):
            rpm[(sid, f["attr"])] = f.get("rpm")
            result["rpms"].append({"controller_id": sid, "controller_name": ctrl["name"], **f})
        for p in ctrl.get("pwms", []):
            pwm[(sid, p["attr"])] = p

    for fan in result["fans"]:
        sid = fan.get("controller_id")
        if fan.get("rpm_attr"):
            fan["current_rpm"] = rpm.get((sid, fan["rpm_attr"]))
        p = pwm.get((sid, fan.get("pwm_attr")))
        if p:
            fan["current_pwm_pct"] = p.get("pct")
            fan["pwm_enable"] = p.get("enable")
        c = curves.get(fan.get("id"))
        if c:
            fan["curve_status"] = c.get("status")
            fan["curve_temp"] = c.get("temp")
    return result
