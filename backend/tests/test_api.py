"""End-to-end API integration tests using the simulation backend."""
import os
from pathlib import Path

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from fanmanager.hal.simulation.backend import SimulationBackend
import fanmanager.web.app as appmod
from fanmanager.web.app import create_app
from fanmanager.web.config import Settings

FIXTURES = Path(__file__).parent / "fixtures" / "pve4"


@pytest.fixture
async def client(tmp_path):
    """Web app wired directly to a simulation HAL (no separate ctrl daemon)."""
    db_path = str(tmp_path / "test.db")
    socket_path = str(tmp_path / "ctrl.sock")
    settings = Settings(db_path=db_path, ctrl_socket=socket_path, port=0)
    app = create_app(settings)

    # Stub the ctrl client with an in-process simulation
    from fanmanager.ipc import client as client_mod

    class SimCtrlClient:
        def __init__(self):
            self.backend = SimulationBackend(FIXTURES)

        async def connect(self): pass
        async def disconnect(self): pass

        async def call(self, method: str, params: dict | None = None) -> object:
            from fanmanager.hal.base import HardwareBackend
            p = params or {}
            if method == "hal.discover_controllers":
                return [vars(c) for c in await self.backend.discover_controllers()]
            if method == "hal.controller_capabilities":
                return vars(await self.backend.controller_capabilities(p["stable_id"]))
            if method == "hal.list_pwm_outputs":
                return [vars(x) for x in await self.backend.list_pwm_outputs(p["stable_id"])]
            if method == "hal.list_fan_inputs":
                return [vars(x) for x in await self.backend.list_fan_inputs(p["stable_id"])]
            if method == "hal.read_all_temperatures":
                return [vars(t) for t in await self.backend.read_all_temperatures(p["stable_id"])]
            if method == "hal.read_pwm":
                return vars(await self.backend.read_pwm(p["stable_id"], p["attr"]))
            if method == "hal.write_pwm":
                await self.backend.write_pwm(p["stable_id"], p["attr"], p["value_pct"]); return {"ok": True}
            if method == "hal.write_pwm_enable":
                await self.backend.write_pwm_enable(p["stable_id"], p["attr"], p["mode"]); return {"ok": True}
            if method == "safety.status":
                return {"emergency_active": False, "sensor_failures": [], "conflicts_detected": []}
            if method == "health.ping":
                return {"status": "ok"}
            raise ValueError(f"Unstubbed method {method}")

    # Patch the client used at startup
    orig = appmod.CtrlClient
    appmod.CtrlClient = lambda *a, **k: SimCtrlClient()
    try:
        async with LifespanManager(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                yield c
    finally:
        appmod.CtrlClient = orig


class TestHealth:
    async def test_health(self, client):
        r = await client.get("/api/v1/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    async def test_system_info(self, client):
        r = await client.get("/api/v1/system/info")
        assert r.status_code == 200
        assert "hostname" in r.json()


class TestHardware:
    async def test_discover(self, client):
        r = await client.get("/api/v1/hardware/controllers")
        assert r.status_code == 200
        assert len(r.json()) == 3

    async def test_rescan_populates_db(self, client):
        r = await client.post("/api/v1/hardware/rescan")
        assert r.status_code == 200
        assert len(r.json()["controllers"]) == 3


class TestFanSync:
    async def test_sync_creates_channels_without_speed_change(self, client):
        """Sync creates fan_channels from hardware but must NOT alter PWM/mode."""
        r = await client.post("/api/v1/fans/sync")
        assert r.status_code == 200
        data = r.json()
        assert data["created"] == 6  # nct6798 has 6 PWM outputs
        # Verify channels were created
        r = await client.get("/api/v1/fans")
        assert r.status_code == 200
        fans = r.json()
        assert len(fans) == 6
        # All start in auto mode (discovery never changes speeds)
        assert all(f["control_mode"] == "auto" for f in fans)

    async def test_sync_is_idempotent(self, client):
        await client.post("/api/v1/fans/sync")
        r = await client.post("/api/v1/fans/sync")
        assert r.json()["created"] == 0
        assert r.json()["updated"] == 6


class TestCurves:
    async def test_builtin_curves_seeded(self, client):
        r = await client.get("/api/v1/curves")
        assert r.status_code == 200
        names = {c["name"] for c in r.json()}
        assert {"Silent", "Balanced", "Performance", "Max Cooling"} <= names

    async def test_create_update_delete_curve(self, client):
        r = await client.post("/api/v1/curves", json={
            "name": "Custom", "points": [{"temp": 40, "pwm": 30}, {"temp": 80, "pwm": 90}],
            "temp_sources": ["CPU"],
        })
        assert r.status_code == 200
        cid = r.json()["id"]

        r = await client.put(f"/api/v1/curves/{cid}", json={"name": "Renamed"})
        assert r.json()["name"] == "Renamed"

        r = await client.post(f"/api/v1/curves/{cid}/duplicate")
        assert r.json()["name"] == "Renamed (copy)"

        r = await client.delete(f"/api/v1/curves/{cid}")
        assert r.status_code == 200

    async def test_cannot_delete_builtin(self, client):
        r = await client.get("/api/v1/curves")
        builtin = [c for c in r.json() if c["is_builtin"]][0]
        r = await client.delete(f"/api/v1/curves/{builtin['id']}")
        assert r.status_code == 400


class TestProfiles:
    async def test_builtin_profiles(self, client):
        r = await client.get("/api/v1/profiles")
        assert r.status_code == 200
        assert len(r.json()) == 4


class TestAuth:
    async def test_login(self, client):
        r = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin"})
        assert r.status_code == 200
        assert "token" in r.json()

    async def test_bad_login(self, client):
        r = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"})
        assert r.status_code == 401