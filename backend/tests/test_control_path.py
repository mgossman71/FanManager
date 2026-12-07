"""End-to-end control path: HTTP API -> DB -> channels.apply -> ControlDaemon ->
(simulated) sysfs, on a snapshot of the real pve4 hwmon tree.

Each test pins a bug found in the 2026-12-06 review; see docs/CHECKPOINT.md.
"""
from __future__ import annotations

import pytest

from conftest import LIVE_FIXTURES, make_harness
from fanmanager.ctrl.restore import restore as restore_script
from fanmanager.web.app import gather_live_data


@pytest.fixture
async def h(tmp_path):
    async with make_harness(tmp_path, LIVE_FIXTURES) as harness:
        yield harness


# nct6775 reports manual-at-255 as enable=0 ("full speed"), as seen on pve4.
FULL = (255, 0)


def raw(pct: float) -> int:
    return int(pct / 100 * 255)


# --------------------------------------------------------------------- auth

class TestAuthEnforced:
    async def test_api_requires_token(self, h):
        h.http.headers.pop("Authorization")
        for method, url in [("get", "/api/v1/fans"), ("post", "/api/v1/safety/emergency"),
                            ("get", "/api/v1/system/info"), ("post", "/api/v1/fans/sync")]:
            r = await getattr(h.http, method)(url)
            assert r.status_code == 401, url

    async def test_health_is_public(self, h):
        h.http.headers.pop("Authorization")
        assert (await h.http.get("/api/v1/health")).status_code == 200

    async def test_garbage_token_rejected(self, h):
        h.http.headers["Authorization"] = "Bearer not-a-jwt"
        assert (await h.http.get("/api/v1/fans")).status_code == 401


# ------------------------------------------------------------ mode changes

class TestModes:
    async def test_sync_on_real_layout(self, h):
        fans = (await h.http.get("/api/v1/fans")).json()
        assert [f["pwm_attr"] for f in fans] == [f"pwm{i}" for i in range(1, 7)]
        assert all(f["original_enable"] == 5 for f in fans)
        assert all(f["control_mode"] == "auto" for f in fans)

    async def test_manual_mode_drives_hardware(self, h):
        """Regression: selecting Manual used to do nothing at all."""
        fid = (await h.fan("pwm1"))["id"]
        r = await h.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": "manual", "pwm_pct": 40})
        assert r.status_code == 200, r.text
        assert r.json()["control_mode"] == "manual"
        assert await h.hw("pwm1") == (raw(40), 1)

    async def test_manual_without_value_starts_from_current_speed(self, h):
        before, _ = await h.hw("pwm2")
        fid = (await h.fan("pwm2"))["id"]
        r = await h.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": "manual"})
        assert r.status_code == 200
        after, enable = await h.hw("pwm2")
        assert enable == 1 and abs(after - before) <= 3   # bump-free

    async def test_put_pwm_then_restore_auto(self, h):
        fid = (await h.fan("pwm1"))["id"]
        assert (await h.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 70})).status_code == 200
        assert await h.hw("pwm1") == (raw(70), 1)
        r = await h.http.post(f"/api/v1/fans/{fid}/restore")
        assert r.status_code == 200 and r.json()["control_mode"] == "auto"
        assert (await h.hw("pwm1"))[1] == 5

    async def test_below_min_rejected(self, h):
        fid = (await h.fan("pwm1"))["id"]
        r = await h.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 5})
        assert r.status_code == 400
        assert (await h.hw("pwm1"))[1] == 5   # untouched

    async def test_zero_rejected_even_with_old_cpu_guard(self, h):
        """The old guard checked `"cpu" in pwm_attr` -- always False for pwmN."""
        fid = (await h.fan("pwm2"))["id"]
        r = await h.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 0})
        assert r.status_code == 400

    async def test_raw_writes_not_exposed_over_ipc(self, h):
        from fanmanager.ipc.protocol import JsonRpcRequest
        sid = await h.nct()
        resp = await h.daemon._handle_method(JsonRpcRequest(
            method="hal.write_pwm", params={"stable_id": sid, "attr": "pwm1", "value_pct": 0}))
        assert resp.error is not None
        assert (await h.hw("pwm1"))[1] == 5

    async def test_raising_min_clamps_manual_setpoint(self, h):
        fid = (await h.fan("pwm1"))["id"]
        await h.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 30})
        r = await h.http.patch(f"/api/v1/fans/{fid}", json={"min_pwm_pct": 45})
        assert r.status_code == 200 and r.json()["manual_pwm_pct"] == 45
        assert await h.hw("pwm1") == (raw(45), 1)

    async def test_min_greater_than_max_rejected(self, h):
        fid = (await h.fan("pwm1"))["id"]
        r = await h.http.patch(f"/api/v1/fans/{fid}", json={"min_pwm_pct": 80, "max_pwm_pct": 50})
        assert r.status_code == 400

    async def test_stale_manual_output_is_healed_on_apply(self, h):
        """pve4 had pwm4 stuck at enable=1 with the DB saying auto."""
        sid = await h.nct()
        await h.backend.write_pwm_enable(sid, "pwm4", 1)
        await h.daemon.apply_channels()
        assert (await h.hw("pwm4"))[1] == 5


# ------------------------------------------------------------------ curves

class TestCurves:
    async def _balanced(self, h) -> str:
        curves = (await h.http.get("/api/v1/curves")).json()
        return next(c["id"] for c in curves if c["name"] == "Balanced")

    async def test_choosing_curve_puts_channel_under_curve_control(self, h):
        """Regression: picking a curve only set curve_id; nothing ever ran it,
        and CurveEngine._row_to_channel did not exist."""
        fid = (await h.fan("pwm1"))["id"]
        r = await h.http.patch(f"/api/v1/fans/{fid}", json={"curve_id": await self._balanced(h)})
        assert r.status_code == 200 and r.json()["control_mode"] == "curve"
        assert fid in h.daemon.curve_engine.managed_ids()
        assert (await h.hw("pwm1"))[1] == 1

    async def test_curve_converges_to_curve_value(self, h):
        # Package id 0 = 35 C in the snapshot; Balanced: 30->25%, 50->50%
        expected = 25 + (35 - 30) / 20 * 25    # 31.25%
        fid = (await h.fan("pwm1"))["id"]
        await h.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": "curve"})  # defaults to Balanced
        eng = h.daemon.curve_engine
        for i in range(1, 40):
            await eng.evaluate_all(now=1000.0 + 2 * i)
        assert eng.status()[fid]["status"] == "ok"
        assert eng.status()[fid]["pwm_pct"] == pytest.approx(expected, abs=1.0)
        r, en = await h.hw("pwm1")
        assert en == 1 and abs(r - raw(expected)) <= 3

    async def test_curve_ramps_from_actual_speed_not_zero(self, h):
        start_raw, _ = await h.hw("pwm1")
        fid = (await h.fan("pwm1"))["id"]
        await h.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": "curve"})
        # One step: ramp_down 2%/s * 2s -> at most 4% below where the fan was.
        r, _ = await h.hw("pwm1")
        assert start_raw - r <= raw(4.5)

    async def test_editing_curve_updates_live_channel(self, h):
        cid = (await h.http.post("/api/v1/curves", json={
            "name": "Flat", "points": [{"temp": 0, "pwm": 60}, {"temp": 100, "pwm": 60}],
            "temp_sources": ["Package id 0"], "ramp_up_rate": 100, "ramp_down_rate": 100,
        })).json()["id"]
        fid = (await h.fan("pwm1"))["id"]
        await h.http.patch(f"/api/v1/fans/{fid}", json={"curve_id": cid})
        assert (await h.hw("pwm1"))[0] == raw(60)
        await h.http.put(f"/api/v1/curves/{cid}", json={
            "points": [{"temp": 0, "pwm": 80}, {"temp": 100, "pwm": 80}]})
        # Ramp is %/second of real time; advance the clock one loop tick.
        import time
        await h.daemon.curve_engine.evaluate_all(now=time.monotonic() + 2)
        assert (await h.hw("pwm1"))[0] == raw(80)

    async def test_missing_sensors_fail_safe_to_full_speed(self, h):
        fid = (await h.fan("pwm1"))["id"]
        await h.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": "curve"})
        for c in await h.backend.discover_controllers():
            for t in await h.backend.list_temp_sensors(c.stable_id):
                h.backend.set_value(c.stable_id, f"{t.attr}_input", "MISSING")
        await h.daemon.curve_engine.evaluate_all(now=5000.0)
        assert h.daemon.curve_engine.status()[fid]["status"] == "failsafe_no_temps"
        assert await h.hw("pwm1") == FULL

    async def test_zero_reading_sensors_are_ignored(self, h):
        """nct6798 PCH_* read 0 on pve4; they must not count as 0 C."""
        cid = (await h.http.post("/api/v1/curves", json={
            "name": "PCH", "points": [{"temp": 0, "pwm": 20}, {"temp": 100, "pwm": 100}],
            "temp_sources": ["PCH_CHIP_TEMP"],
        })).json()["id"]
        fid = (await h.fan("pwm1"))["id"]
        await h.http.patch(f"/api/v1/fans/{fid}", json={"curve_id": cid})
        # Only source is invalid -> falls back to CPU temps, flagged.
        assert h.daemon.curve_engine.status()[fid]["status"] == "fallback_sources"

    async def test_hysteresis_holds_then_releases(self, h):
        cid = (await h.http.post("/api/v1/curves", json={
            "name": "Lin", "points": [{"temp": 30, "pwm": 30}, {"temp": 70, "pwm": 70}],
            "temp_sources": ["Package id 0"], "hysteresis": 3,
            "ramp_up_rate": 100, "ramp_down_rate": 100,
        })).json()["id"]
        fid = (await h.fan("pwm1"))["id"]
        sid = [c for c in await h.backend.discover_controllers() if c.name == "coretemp"][0].stable_id
        eng = h.daemon.curve_engine
        h.backend.set_value(sid, "temp1_input", 50000)
        await h.http.patch(f"/api/v1/fans/{fid}", json={"curve_id": cid})
        await eng.evaluate_all(now=1e6)
        assert eng.status()[fid]["pwm_pct"] == pytest.approx(50)
        h.backend.set_value(sid, "temp1_input", 48000)      # -2 C: within band, hold
        await eng.evaluate_all(now=1e6 + 2)
        assert eng.status()[fid]["pwm_pct"] == pytest.approx(50)
        h.backend.set_value(sid, "temp1_input", 46000)      # -4 C: release
        await eng.evaluate_all(now=1e6 + 4)
        assert eng.status()[fid]["pwm_pct"] == pytest.approx(46)
        h.backend.set_value(sid, "temp1_input", 47000)      # rising: follows at once
        await eng.evaluate_all(now=1e6 + 6)
        assert eng.status()[fid]["pwm_pct"] == pytest.approx(47)

    async def test_over_temp_jumps_straight_to_emergency_pwm(self, h):
        fid = (await h.fan("pwm1"))["id"]
        await h.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": "curve"})
        sid = [c for c in await h.backend.discover_controllers() if c.name == "coretemp"][0].stable_id
        h.backend.set_value(sid, "temp1_input", 97000)   # Package id 0
        await h.daemon.curve_engine.evaluate_all(now=9000.0)
        assert await h.hw("pwm1") == FULL


# ---------------------------------------------------------------- safety

class TestEmergency:
    async def test_emergency_is_not_overwritten_by_curve(self, h):
        """Regression: curve engine rewrote PWM 2 s after emergency set 100%."""
        fid = (await h.fan("pwm1"))["id"]
        await h.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": "curve"})
        assert (await h.http.post("/api/v1/safety/emergency")).status_code == 200
        for i in range(5):
            await h.daemon.curve_engine.evaluate_all(now=2000.0 + 2 * i)
        for n in range(1, 7):
            assert await h.hw(f"pwm{n}") == FULL

    async def test_manual_change_during_emergency_is_deferred(self, h):
        fid = (await h.fan("pwm2"))["id"]
        await h.http.post("/api/v1/safety/emergency")
        r = await h.http.post(f"/api/v1/fans/{fid}/mode", json={"mode": "manual", "pwm_pct": 30})
        assert r.status_code == 200
        assert await h.hw("pwm2") == FULL            # still full speed
        await h.http.delete("/api/v1/safety/emergency")
        assert await h.hw("pwm2") == (raw(30), 1)        # applied on clear

    async def test_clear_returns_auto_channels_to_firmware(self, h):
        await h.http.post("/api/v1/safety/emergency")
        await h.http.delete("/api/v1/safety/emergency")
        for n in range(1, 7):
            assert (await h.hw(f"pwm{n}"))[1] == 5

    async def test_auto_trip_and_clear_on_cpu_temp(self, h):
        sid = [c for c in await h.backend.discover_controllers() if c.name == "coretemp"][0].stable_id
        h.backend.set_value(sid, "temp1_input", 99000)
        await h.daemon.safety.check_once()
        st = h.daemon.safety.status()
        assert st["emergency_active"] and st["emergency_auto"]
        h.backend.set_value(sid, "temp1_input", 50000)
        await h.daemon.safety.check_once()
        assert not h.daemon.safety.status()["emergency_active"]

    async def test_manual_emergency_does_not_auto_clear(self, h):
        await h.http.post("/api/v1/safety/emergency")
        await h.daemon.safety.check_once()   # temps are normal
        assert h.daemon.safety.status()["emergency_active"]

    async def _lose_all_temps(self, h):
        for c in await h.backend.discover_controllers():
            for t in await h.backend.list_temp_sensors(c.stable_id):
                h.backend.set_value(c.stable_id, f"{t.attr}_input", "MISSING")

    async def test_cpu_sensor_loss_ignored_while_bios_in_charge(self, h):
        await self._lose_all_temps(h)
        for _ in range(4):
            await h.daemon.safety.check_once()
        assert not h.daemon.safety.status()["emergency_active"]

    async def test_cpu_sensor_loss_while_we_control_fans_trips_emergency(self, h):
        fid = (await h.fan("pwm1"))["id"]
        await h.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 40})
        await self._lose_all_temps(h)
        for _ in range(3):
            await h.daemon.safety.check_once()
        assert h.daemon.safety.status()["emergency_active"]

    async def test_taking_control_without_cpu_sensor_is_refused(self, h):
        await self._lose_all_temps(h)
        fid = (await h.fan("pwm1"))["id"]
        r = await h.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 40})
        assert r.status_code == 409 and "CPU temperature" in r.json()["detail"]
        assert (await h.hw("pwm1"))[1] == 5


# --------------------------------------------------------- identification

class TestIdentificationWizard:
    async def test_session_owns_output_then_restores_configured_mode(self, h):
        fid = (await h.fan("pwm2"))["id"]
        await h.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 50})
        r = await h.http.post(f"/api/v1/fans/{fid}/identify/start", json={"test_pwm_pct": 100})
        assert r.status_code == 200, r.text
        sess = r.json()["session_id"]
        assert await h.hw("pwm2") == FULL
        await h.daemon.apply_channels()                 # must not stomp on the test
        assert await h.hw("pwm2") == FULL
        live = await gather_live_data(h.app.state)
        assert live["identification"][0]["pwm_attr"] == "pwm2"
        r = await h.http.post(f"/api/v1/fans/{fid}/identify/cancel", json={"session_id": sess})
        assert r.status_code == 200
        assert await h.hw("pwm2") == (raw(50), 1)       # back to its manual set-point

    async def test_confirm_saves_mapping_and_restores(self, h):
        fid = (await h.fan("pwm3"))["id"]
        sess = (await h.http.post(f"/api/v1/fans/{fid}/identify/start",
                                  json={"test_pwm_pct": 100})).json()["session_id"]
        r = await h.http.post(f"/api/v1/fans/{fid}/identify/confirm", json={
            "session_id": sess, "name": "Rear exhaust", "rpm_attr": "fan1", "min_pwm_pct": 30})
        assert r.status_code == 200, r.text
        f = await h.fan("pwm3")
        assert (f["name"], f["rpm_attr"], f["min_pwm_pct"], f["classification"]) == \
            ("Rear exhaust", "fan1", 30, "user_confirmed")
        assert (await h.hw("pwm3"))[1] == 5

    async def test_test_speed_has_a_floor(self, h):
        fid = (await h.fan("pwm1"))["id"]
        r = await h.http.post(f"/api/v1/fans/{fid}/identify/start", json={"test_pwm_pct": 0})
        assert r.json()["test_pwm_pct"] == 15.0

    async def test_refused_during_emergency(self, h):
        await h.http.post("/api/v1/safety/emergency")
        fid = (await h.fan("pwm1"))["id"]
        r = await h.http.post(f"/api/v1/fans/{fid}/identify/start", json={})
        assert r.status_code == 409

    async def test_emergency_cancels_running_session(self, h):
        fid = (await h.fan("pwm1"))["id"]
        await h.http.post(f"/api/v1/fans/{fid}/identify/start", json={"test_pwm_pct": 20})
        await h.http.post("/api/v1/safety/emergency")
        assert not h.daemon.identification.active_keys()
        assert await h.hw("pwm1") == FULL


# ---------------------------------------------------------------- profiles

class TestProfiles:
    async def test_activate_profile_applies_to_channels(self, h):
        """Regression: activating a profile only flipped is_active."""
        profiles = (await h.http.get("/api/v1/profiles")).json()
        pid = next(p["id"] for p in profiles if p["name"] == "Max Cooling")
        r = await h.http.post(f"/api/v1/profiles/{pid}/activate")
        assert r.status_code == 200 and r.json()["channels"] == 6
        for n in range(1, 7):
            assert await h.hw(f"pwm{n}") == FULL

    async def test_disabled_channels_are_skipped(self, h):
        fid = (await h.fan("pwm6"))["id"]
        await h.http.patch(f"/api/v1/fans/{fid}", json={"classification": "disabled"})
        profiles = (await h.http.get("/api/v1/profiles")).json()
        pid = next(p["id"] for p in profiles if p["name"] == "Balanced")
        await h.http.post(f"/api/v1/profiles/{pid}/activate")
        assert (await h.fan("pwm6"))["control_mode"] == "auto"
        assert (await h.fan("pwm1"))["control_mode"] == "curve"


# ------------------------------------------------------- restore on exit

class TestRestore:
    async def test_daemon_stop_hands_everything_back(self, h):
        f1, f2 = (await h.fan("pwm1"))["id"], (await h.fan("pwm2"))["id"]
        await h.http.put(f"/api/v1/fans/{f1}/pwm", json={"value_pct": 40})
        await h.http.post(f"/api/v1/fans/{f2}/mode", json={"mode": "curve"})
        await h.daemon.stop()
        assert (await h.hw("pwm1"))[1] == 5
        assert (await h.hw("pwm2"))[1] == 5

    async def test_stop_during_emergency_restores_firmware(self, h):
        await h.http.post("/api/v1/safety/emergency")
        await h.daemon.stop()
        for n in range(1, 7):
            assert (await h.hw(f"pwm{n}"))[1] == 5

    async def test_execstoppost_script_restores_after_crash(self, h):
        """Simulates kill -9: daemon never ran stop(); the systemd hook must fix it."""
        fid = (await h.fan("pwm1"))["id"]
        await h.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 40})
        assert (await h.hw("pwm1"))[1] == 1
        n = await restore_script(h.backend, h.db_path)
        assert n == 1 and (await h.hw("pwm1"))[1] == 5
        assert await restore_script(h.backend, h.db_path) == 0   # idempotent


# ---------------------------------------------------------------- live feed

class TestLiveFeed:
    async def test_single_ipc_frame_has_everything(self, h):
        data = await gather_live_data(h.app.state)
        assert data["ctrl_connected"]
        f1 = next(f for f in data["fans"] if f["pwm_attr"] == "pwm1")
        assert f1["current_rpm"] and f1["current_rpm"] > 0
        assert f1["pwm_enable"] == 5
        # Every tach (incl. fan7, which has no PWM) is exposed for the wizard.
        assert {r["attr"] for r in data["rpms"]} == {f"fan{i}" for i in range(1, 8)}
        labels = {t["label"] for t in data["temps"]}
        assert "Package id 0" in labels and "Composite" in labels
