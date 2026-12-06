"""Unit tests for the live-feed collector used by the dashboard WebSocket.

Guards the regression where the dashboard showed every fan at 0: the DB
columns current_rpm/current_pwm_pct are never written, so the feed must merge
live RPM/PWM from the control daemon (one status.live call) into each row.
"""
import types

import aiosqlite

from fanmanager.web.app import gather_live_data
from fanmanager.web.config import Settings
from fanmanager.web.db.database import init_db

LIVE = {
    "controllers": [{
        "stable_id": "sid1", "name": "nct6798",
        "fans": [{"attr": "fan1", "label": "fan1", "rpm": 1240},
                 {"attr": "fan7", "label": "fan7", "rpm": 0}],
        "pwms": [{"attr": "pwm1", "pct": 60.0, "raw": 153, "enable": 5}],
    }],
    "temps": [{"sensor_attr": "temp1", "label": "Package id 0", "mdeg": 38000,
               "category": "cpu", "controller_name": "coretemp"}],
    "safety": {"emergency_active": False},
    "curves": {"c1": {"pwm_pct": 60.0, "temp": 38.0, "status": "ok"}},
    "identification": [],
}


async def _db(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "INSERT INTO fan_channels (id, controller_id, pwm_attr, rpm_attr, control_mode, "
            "sort_order, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("c1", "sid1", "pwm1", "fan1", "curve", 1, "t", "t"),
        )
        await db.commit()
    return db_path


class _FakeCtrl:
    async def call(self, method, params=None):
        assert method == "status.live"
        return LIVE


async def test_gather_live_data_merges_rpm_pwm_and_curve(tmp_path):
    state = types.SimpleNamespace(
        settings=Settings(db_path=await _db(tmp_path), ctrl_socket="x"), ctrl_client=_FakeCtrl())
    data = await gather_live_data(state)
    fan = data["fans"][0]
    assert fan["current_rpm"] == 1240
    assert fan["current_pwm_pct"] == 60.0
    assert fan["pwm_enable"] == 5
    assert fan["curve_status"] == "ok"
    assert data["ctrl_connected"] is True
    assert [r["attr"] for r in data["rpms"]] == ["fan1", "fan7"]
    assert data["temps"][0]["label"] == "Package id 0"


async def test_gather_live_data_survives_ctrl_down(tmp_path):
    class _Boom:
        async def call(self, method, params=None):
            raise ConnectionError("ipc down")
    state = types.SimpleNamespace(
        settings=Settings(db_path=await _db(tmp_path), ctrl_socket="x"), ctrl_client=_Boom())
    data = await gather_live_data(state)
    assert len(data["fans"]) == 1
    assert data["fans"][0]["current_rpm"] is None
    assert data["ctrl_connected"] is False
