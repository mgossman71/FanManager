"""Shared test fixtures."""
from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from fanmanager.hal.simulation.backend import SimulationBackend

FIXTURES = Path(__file__).parent / "fixtures" / "pve4"
# Byte-for-byte snapshot of the real pve4 /sys/class/hwmon (2026-12-06):
# nct6798 is hwmon2 with NO fan labels, PCH_* temps read 0, coretemp is hwmon5.
LIVE_FIXTURES = Path(__file__).parent / "fixtures" / "pve4_live"

TEST_PASSWORD = "correct-horse-battery"


@pytest.fixture
def sim_backend():
    return SimulationBackend(FIXTURES)


@pytest.fixture
def fixture_dir():
    return FIXTURES


class DirectCtrlClient:
    """Stands in for CtrlClient: same call() contract, but dispatches straight
    into an in-process ControlDaemon instead of over the Unix socket, and maps
    daemon errors exactly like the real client does."""

    def __init__(self, daemon):
        self.daemon = daemon

    async def connect(self): pass
    async def disconnect(self): pass

    async def call(self, method: str, params: dict | None = None):
        from fanmanager.ipc.client import CtrlError
        from fanmanager.ipc.protocol import JsonRpcRequest
        resp = await self.daemon._handle_method(JsonRpcRequest(method=method, params=params or {}))
        if resp.error:
            raise CtrlError(resp.error["code"], resp.error["message"])
        # Round-trip through JSON like the real socket would.
        import json
        return json.loads(json.dumps(resp.result))


@dataclass
class Harness:
    http: AsyncClient
    daemon: object
    backend: SimulationBackend
    db_path: str
    app: object

    async def nct(self) -> str:
        return [c for c in await self.backend.discover_controllers()
                if c.name == "nct6798"][0].stable_id

    async def hw(self, attr: str) -> tuple[int, int]:
        """(raw pwm, enable) as the simulated sysfs sees it."""
        sid = await self.nct()
        r = await self.backend.read_pwm(sid, attr)
        return r.raw_value, r.enable_mode

    async def fan(self, attr: str) -> dict:
        fans = (await self.http.get("/api/v1/fans")).json()
        return next(f for f in fans if f["pwm_attr"] == attr)


@asynccontextmanager
async def make_harness(tmp_path: Path, fixture_dir: Path = LIVE_FIXTURES, sync: bool = True):
    import fanmanager.web.app as appmod
    from fanmanager.ctrl.main import ControlDaemon
    from fanmanager.web.auth import hash_password
    from fanmanager.web.config import Settings

    db_path = str(tmp_path / "test.db")
    backend = SimulationBackend(fixture_dir)
    daemon = ControlDaemon(backend, socket_path=str(tmp_path / "unused.sock"), db_path=db_path)
    settings = Settings(db_path=db_path, ctrl_socket=str(tmp_path / "unused.sock"), port=0,
                        jwt_secret="t" * 64, admin_password_hash=hash_password(TEST_PASSWORD),
                        static_dir="/nonexistent")
    app = appmod.create_app(settings)
    orig = appmod.CtrlClient
    appmod.CtrlClient = lambda *a, **k: DirectCtrlClient(daemon)
    try:
        async with LifespanManager(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                r = await c.post("/api/v1/auth/login",
                                 json={"username": "admin", "password": TEST_PASSWORD})
                assert r.status_code == 200, r.text
                c.headers["Authorization"] = f"Bearer {r.json()['token']}"
                if sync:
                    assert (await c.post("/api/v1/fans/sync")).status_code == 200
                yield Harness(http=c, daemon=daemon, backend=backend, db_path=db_path, app=app)
    finally:
        appmod.CtrlClient = orig
        await daemon.identification.cancel_all(notify=False)
