"""Post-install self-test (fanmanager.ctrl.selftest) on simulated boards."""
from pathlib import Path

from conftest import make_harness
from fanmanager.ctrl.selftest import run
from fanmanager.hal.simulation.backend import SimulationBackend

FIX = Path(__file__).parent / "fixtures"


async def test_pve4_passes_and_leaves_fan_untouched(tmp_path):
    b = SimulationBackend(FIX / "pve4_live")
    sid = [c for c in await b.discover_controllers() if c.name == "nct6798"][0].stable_id
    before = await b.read_pwm(sid, "pwm1")
    r = await run(b, str(tmp_path / "none.db"))
    assert r["status"] == "ok" and r["handback"]["ok"]
    assert r["handback"]["restored_mode"] == 5
    after = await b.read_pwm(sid, "pwm1")
    assert (after.raw_value, after.enable_mode) == (before.raw_value, before.enable_mode)
    assert any("Package id 0" in s for s in r["cpu_sensors"])


async def test_ite_board_hands_back_with_mode_2_and_flags_gpu(tmp_path):
    r = await run(SimulationBackend(FIX / "it87_amd"), str(tmp_path / "none.db"))
    assert r["status"] == "ok" and r["handback"]["restored_mode"] == 2
    gpu = [c for c in r["controllers"] if c["name"] == "amdgpu"][0]
    assert gpu["gpu"] is True


async def test_no_cpu_sensor_is_a_warning(tmp_path):
    r = await run(SimulationBackend(FIX / "it87_no_cpu_sensor"), str(tmp_path / "none.db"))
    assert r["status"] == "warnings"
    assert any("CPU temperature" in w for w in r["warnings"])


async def test_driver_that_refuses_handback_fails_loudly(tmp_path):
    b = SimulationBackend(FIX / "it87_amd")
    orig = b.write_pwm_enable

    async def refuse_auto(sid, attr, mode):
        if mode != 1:
            raise OSError(22, "EINVAL")
        await orig(sid, attr, mode)
    b.write_pwm_enable = refuse_auto
    r = await run(b, str(tmp_path / "none.db"))
    assert r["status"] == "handback_failed" and not r["handback"]["ok"]
    sid = [c for c in await b.discover_controllers() if c.name == "it8688"][0].stable_id
    assert (await b.read_pwm(sid, r["handback"]["output"])).raw_value == 255   # left at full, not parked


async def test_never_touches_an_output_fanmanager_is_driving(tmp_path):
    async with make_harness(tmp_path, FIX / "pve4_live") as h:
        fid = (await h.fan("pwm1"))["id"]
        await h.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 40})
        r = await run(h.backend, h.db_path)
        assert r["handback"]["output"] != "pwm1"
        assert await h.hw("pwm1") == (102, 1)


async def test_inspect_only_mode_writes_nothing(tmp_path):
    b = SimulationBackend(FIX / "pve4_live")
    r = await run(b, str(tmp_path / "none.db"), handback=False)
    assert r["handback"] is None and b.get_overlay() == {}
