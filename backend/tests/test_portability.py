"""Behaviour on motherboards other than pve4.

Fixtures (simulated sysfs; the simulator rejects pwmN_enable values a driver
doesn't implement, exactly like the kernel returns EINVAL):
  it87_amd            Gigabyte-style AMD box: ITE it8688 (auto mode = 2, no
                      temp labels), k10temp CPU (Tctl/Tccd1), amdgpu card.
  it87_no_cpu_sensor  same board with the CPU temperature driver not loaded.
"""
from pathlib import Path

import aiosqlite
import pytest

from conftest import make_harness
from fanmanager.ctrl.restore import restore as restore_script
from fanmanager.hal import driver_modes as dm

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
async def amd(tmp_path):
    async with make_harness(tmp_path, FIX / "it87_amd") as h:
        yield h


@pytest.fixture
async def nocpu(tmp_path):
    async with make_harness(tmp_path, FIX / "it87_no_cpu_sensor") as h:
        yield h


async def ite(h) -> str:
    return [c for c in await h.backend.discover_controllers() if c.name == "it8688"][0].stable_id


async def hw(h, attr, sid=None):
    sid = sid or await ite(h)
    r = await h.backend.read_pwm(sid, attr)
    return r.raw_value, r.enable_mode


# --------------------------------------------------------------- driver table

class TestDriverModes:
    @pytest.mark.parametrize("driver,auto,default", [
        ("nct6798", {2, 3, 4, 5}, 5), ("nct6775", {2, 3, 4, 5}, 5), ("w83627ehf", {2, 3, 4, 5}, 5),
        ("it8688", {2}, 2), ("it8628", {2}, 2), ("f71882fg", {2, 3}, 2),
        ("thinkpad", {2}, 2), ("dell_smm", {2}, 2), ("amdgpu", {2}, 2), ("somethingnew", {2}, 2),
        # MSI's NCT6687D: must NOT fall into the generic nct6* family (5 is EINVAL there)
        ("nct6687", {2, 99}, 2), ("nct6686", {2, 99}, 2), ("nct6683", {2, 99}, 2),
    ])
    def test_auto_modes(self, driver, auto, default):
        assert dm.auto_modes(driver) == auto and dm.default_auto(driver) == default

    def test_candidates_prefer_recorded_valid_mode(self):
        assert dm.restore_candidates("nct6798", 4) == [4, 5, 2, 3]
        assert dm.restore_candidates("it8688", 5) == [2]      # 5 is invalid on ITE
        assert dm.restore_candidates("it8688", None) == [2]
        assert dm.restore_candidates("nct6687", 5) == [2, 99]  # stale Nuvoton value ignored

    async def test_all_modes_rejected_leaves_fan_at_full_not_parked(self, caplog):
        class Stubborn:
            enable, pct = 1, 30.0
            async def write_pwm_enable(self, sid, attr, mode):
                if mode != 1:
                    raise OSError(22, "EINVAL")
                self.enable = 1
            async def read_pwm_enable(self, sid, attr):
                return self.enable
            async def write_pwm(self, sid, attr, pct):
                self.pct = pct
        b = Stubborn()
        assert await dm.write_restore(b, "s", "pwm1", [2]) is None
        assert (b.enable, b.pct) == (1, 100.0)
        assert any(r.levelname == "CRITICAL" for r in caplog.records)


# ------------------------------------------------------------- ITE + AMD box

class TestIteAmdBoard:
    async def test_sync_skips_gpu_and_records_ite_auto_mode(self, amd):
        fans = (await amd.http.get("/api/v1/fans")).json()
        assert [f["pwm_attr"] for f in fans] == ["pwm1", "pwm2", "pwm3"]   # no amdgpu pwm1
        assert {f["original_enable"] for f in fans} == {2}

    async def test_gpu_can_be_included_explicitly(self, amd):
        r = await amd.http.post("/api/v1/fans/sync?include_gpu=true")
        assert r.json()["created"] == 1

    async def test_manual_then_restore_uses_mode_2(self, amd):
        fid = (await amd.fan("pwm1"))["id"]
        assert (await amd.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 40})).status_code == 200
        assert await hw(amd, "pwm1") == (102, 1)
        await amd.http.post(f"/api/v1/fans/{fid}/restore")
        assert (await hw(amd, "pwm1"))[1] == 2

    async def test_stale_nuvoton_value_in_db_still_restores(self, amd):
        """A DB written by an older version recorded 5; writing 5 to it87 is
        EINVAL. Restore must fall back to 2, never leave the fan in manual."""
        sid = await ite(amd)
        with pytest.raises(OSError):                 # the old hardcoded value really fails
            await amd.backend.write_pwm_enable(sid, "pwm1", 5)
        fid = (await amd.fan("pwm1"))["id"]
        await amd.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 40})
        async with aiosqlite.connect(amd.db_path) as db:
            await db.execute("UPDATE fan_channels SET original_enable=5")
            await db.commit()
        # Fresh read of the stale DB, as after a daemon restart / crash.
        assert await restore_script(amd.backend, amd.db_path) == 1
        assert (await hw(amd, "pwm1"))[1] == 2
        # And a daemon that (re)loads it also hands back with 2.
        await amd.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 40})
        async with aiosqlite.connect(amd.db_path) as db:
            await db.execute("UPDATE fan_channels SET original_enable=5")
            await db.commit()
        amd.daemon._touched.clear()
        await amd.daemon.apply_channels()
        await amd.daemon.stop()
        assert (await hw(amd, "pwm1"))[1] == 2

    async def test_execstoppost_restore_on_ite(self, amd):
        fid = (await amd.fan("pwm2"))["id"]
        await amd.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 60})
        assert await restore_script(amd.backend, amd.db_path) == 1
        assert (await hw(amd, "pwm2"))[1] == 2

    async def test_curve_follows_amd_tctl(self, amd):
        fid = (await amd.fan("pwm1"))["id"]
        r = await amd.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": "curve"})
        assert r.status_code == 200, r.text
        st = amd.daemon.curve_engine.status()[fid]
        # Balanced curve's sources aren't on this board -> falls back to CPU (Tctl 41.25)
        assert st["status"] == "fallback_sources" and st["temp"] == pytest.approx(41.25)

    async def test_emergency_and_clear_leave_gpu_alone(self, amd):
        gpu = [c for c in await amd.backend.discover_controllers() if c.name == "amdgpu"][0].stable_id
        await amd.http.post("/api/v1/safety/emergency")
        for n in (1, 2, 3):
            assert (await hw(amd, f"pwm{n}"))[0] == 255
        assert await hw(amd, "pwm1", gpu) == (90, 2)
        await amd.http.delete("/api/v1/safety/emergency")
        for n in (1, 2, 3):
            assert (await hw(amd, f"pwm{n}"))[1] == 2

    async def test_cpu_over_temp_trips_on_tctl(self, amd):
        k10 = [c for c in await amd.backend.discover_controllers() if c.name == "k10temp"][0].stable_id
        amd.backend.set_value(k10, "temp1_input", 96000)
        await amd.daemon.safety.check_once()
        assert amd.daemon.safety.status()["emergency_active"]

    async def test_insights_without_board_profile_use_tach_only(self, amd):
        data = (await amd.http.get("/api/v1/hardware/insights")).json()
        ite_ctrl = next(c for c in data["controllers"] if c["chip"] == "it8688")
        assert ite_ctrl["profile"] is None
        hs = {h["pwm_attr"]: h for h in ite_ctrl["headers"]}
        assert hs["pwm1"]["presence"] == "detected" and hs["pwm3"]["presence"] == "probably_empty"
        assert hs["pwm1"]["firmware"] == {}          # no nct-only BIOS registers


# -------------------------------------------------------- no CPU temperature

class TestNoCpuSensor:
    async def test_status_reports_missing_sensor(self, nocpu):
        st = (await nocpu.http.get("/api/v1/safety/status")).json()
        assert st["cpu_sensor_found"] is False

    @pytest.mark.parametrize("call", ["pwm", "manual", "curve"])
    async def test_taking_control_is_refused_with_explanation(self, nocpu, call):
        fid = (await nocpu.fan("pwm1"))["id"]
        if call == "pwm":
            r = await nocpu.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 50})
        else:
            r = await nocpu.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": call})
        assert r.status_code == 409 and "k10temp" in r.json()["detail"]
        assert (await hw(nocpu, "pwm1"))[1] == 2      # still firmware

    async def test_auto_and_emergency_still_work(self, nocpu):
        fid = (await nocpu.fan("pwm1"))["id"]
        assert (await nocpu.http.post(f"/api/v1/fans/{fid}/restore")).status_code == 200
        assert (await nocpu.http.post("/api/v1/safety/emergency")).status_code == 200
        assert (await hw(nocpu, "pwm1"))[0] == 255

    async def test_no_spurious_emergency_while_bios_controls(self, nocpu):
        for _ in range(5):
            await nocpu.daemon.safety.check_once()
        assert not nocpu.daemon.safety.status()["emergency_active"]
