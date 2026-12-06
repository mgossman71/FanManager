"""Unit tests for the live-feed collector used by the dashboard WebSocket.

Guards the regression where the dashboard showed every fan at 0: the DB
snapshot columns current_rpm/current_pwm_pct are never written, so the feed must
read live RPM/PWM from the control daemon (hardware owner) and merge them in.
"""
import types

import aiosqlite

from fanmanager.web.app import gather_live_data
from fanmanager.web.config import Settings
from fanmanager.web.db.database import init_db


class _FakeCtrl:
    async def call(self, method, params=None):
        params = params or {}
        if method == "hal.read_rpm":
            return {"attr": params["attr"], "value": 1240, "label": "CPU"}
        if method == "hal.read_pwm":
            return {"attr": params["attr"], "value_pct": 60.0, "raw_value": 153, "enable_mode": 5}
        if method == "hal.discover_controllers":
            return []
        if method == "hal.read_all_temperatures":
            return []
        raise ValueError(f"unstubbed {method}")


async def test_gather_live_data_merges_rpm_and_pwm(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "INSERT INTO fan_channels (id, controller_id, pwm_attr, rpm_attr, control_mode, "
            "sort_order, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("c1", "sid1", "pwm1", "fan1", "auto", 1, "t", "t"),
        )
        await db.commit()

    state = types.SimpleNamespace(
        settings=Settings(db_path=db_path, ctrl_socket=str(tmp_path / "c.sock")),
        ctrl_client=_FakeCtrl(),
    )

    data = await gather_live_data(state)
    assert len(data["fans"]) == 1
    fan = data["fans"][0]
    assert fan["current_rpm"] == 1240
    assert fan["current_pwm_pct"] == 60.0
    assert fan["pwm_enable"] == 5


async def test_gather_live_data_survives_read_failure(tmp_path):
    db_path = str(tmp_path / "t.db")
    await init_db(db_path)
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "INSERT INTO fan_channels (id, controller_id, pwm_attr, rpm_attr, control_mode, "
            "sort_order, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("c1", "sid1", "pwm1", "fan1", "auto", 1, "t", "t"),
        )
        await db.commit()

    class _BoomCtrl:
        async def call(self, method, params=None):
            raise RuntimeError("ipc down")

    state = types.SimpleNamespace(
        settings=Settings(db_path=db_path, ctrl_socket=str(tmp_path / "c.sock")),
        ctrl_client=_BoomCtrl(),
    )

    data = await gather_live_data(state)
    assert len(data["fans"]) == 1
    # Read failures must not raise; the row is still returned (readings left NULL).
    assert data["fans"][0]["current_rpm"] is None
