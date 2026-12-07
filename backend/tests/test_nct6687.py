"""MSI boards with a Nuvoton NCT6687D (Super I/O ID 0xd592), e.g. pve1.

Two driver situations, both registering hwmon name "nct6687":
  msi_nct6687_readonly  in-kernel nct6683: fan speeds read-only, no pwmN_enable
  msi_nct6687_oot       out-of-tree nct6687d: pwmN_enable 1 = manual, 2 = auto
                        (releases before 2025 used 99 and rejected 2)
"""
from pathlib import Path

import pytest

from conftest import make_harness
from fanmanager.ctrl.restore import restore as restore_script
from fanmanager.ctrl.selftest import run as selftest
from fanmanager.hal.simulation.backend import SimulationBackend

FIX = Path(__file__).parent / "fixtures"


async def nct(h) -> str:
    return [c for c in await h.backend.discover_controllers() if c.name == "nct6687"][0].stable_id


async def hw(h, attr):
    r = await h.backend.read_pwm(await nct(h), attr)
    return r.raw_value, r.enable_mode


@pytest.fixture
async def ro(tmp_path):
    async with make_harness(tmp_path, FIX / "msi_nct6687_readonly") as h:
        yield h


@pytest.fixture
async def oot(tmp_path):
    async with make_harness(tmp_path, FIX / "msi_nct6687_oot") as h:
        yield h


class TestInKernelReadOnlyDriver:
    async def test_channels_are_monitor_only(self, ro):
        fans = (await ro.http.get("/api/v1/fans")).json()
        assert len(fans) == 8 and {f["classification"] for f in fans} == {"monitor_only"}

    @pytest.mark.parametrize("how", ["pwm", "manual", "curve", "identify"])
    async def test_control_is_refused_with_explanation(self, ro, how):
        fid = (await ro.fan("pwm1"))["id"]
        if how == "pwm":
            r = await ro.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 60})
        elif how == "identify":
            r = await ro.http.post(f"/api/v1/fans/{fid}/identify/start", json={})
        else:
            r = await ro.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": how})
        assert r.status_code == 409 and "read-only" in r.json()["detail"]
        assert "nct6687d" in r.json()["detail"]

    async def test_live_feed_still_shows_speeds(self, ro):
        from fanmanager.web.app import gather_live_data
        data = await gather_live_data(ro.app.state)
        f1 = next(f for f in data["fans"] if f["pwm_attr"] == "pwm1")
        assert f1["current_rpm"] == 1050

    async def test_emergency_does_not_error_on_read_only_outputs(self, ro):
        r = await ro.http.post("/api/v1/safety/emergency")
        assert r.status_code == 200
        assert (await hw(ro, "pwm1"))[0] == 102          # untouched (could not be written)
        await ro.http.delete("/api/v1/safety/emergency")

    async def test_selftest_explains_instead_of_failing(self, tmp_path):
        r = await selftest(SimulationBackend(FIX / "msi_nct6687_readonly"), str(tmp_path / "x.db"))
        assert r["status"] == "warnings" and r["handback"] is None
        assert any("read-only" in w and "nct6687d" in w for w in r["warnings"])

    async def test_insights_flag_read_only(self, ro):
        data = (await ro.http.get("/api/v1/hardware/insights")).json()
        h = next(c for c in data["controllers"] if c["chip"] == "nct6687")["headers"][0]
        assert h["controllable"] is False and "read-only" in h["evidence"][0]["text"]


class TestOutOfTreeDriver:
    async def test_full_control_and_handback_uses_2_not_5(self, oot):
        fans = (await oot.http.get("/api/v1/fans")).json()
        assert {f["classification"] for f in fans} == {"unverified"}
        assert {f["original_enable"] for f in fans} == {2}
        fid = (await oot.fan("pwm1"))["id"]
        assert (await oot.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 40})).status_code == 200
        assert await hw(oot, "pwm1") == (102, 1)
        await oot.daemon.stop()
        assert (await hw(oot, "pwm1"))[1] == 2

    async def test_legacy_driver_release_that_only_knows_99(self, oot):
        sid = await nct(oot)
        orig = oot.backend.write_pwm_enable

        async def legacy(s, attr, mode):          # old nct6687d: accepts 1 or 99 only
            if mode not in (1, 99):
                raise OSError(22, "EINVAL")
            await orig(s, attr, mode)
        oot.backend.write_pwm_enable = legacy
        fid = (await oot.fan("pwm2"))["id"]
        await oot.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 50})
        assert await restore_script(oot.backend, oot.db_path) == 1
        assert (await oot.backend.read_pwm(sid, "pwm2")).enable_mode == 99   # firmware auto, not parked

    async def test_selftest_passes(self, tmp_path):
        r = await selftest(SimulationBackend(FIX / "msi_nct6687_oot"), str(tmp_path / "x.db"))
        assert r["status"] == "ok" and r["handback"]["restored_mode"] == 2


class TestSwitchingDrivers:
    async def test_swap_to_oot_driver_without_errors(self, ro, caplog):
        """Installing nct6687d changes the platform device, so the controller's
        stable id changes. Old channels must be ignored quietly, new ones synced."""
        ro.backend._base = FIX / "msi_nct6687_oot"
        summary = await ro.daemon.apply_channels()
        assert summary.get("missing") == 8
        assert not [r for r in caplog.records if r.levelname in ("ERROR", "CRITICAL")]
        r = (await ro.http.post("/api/v1/fans/sync")).json()
        assert r["created"] == 8
        assert await restore_script(ro.backend, ro.db_path) == 0
