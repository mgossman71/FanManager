"""Header insights: which fan is which, from board profile + BIOS config + tach."""
import pytest

from conftest import LIVE_FIXTURES, make_harness
from fanmanager.ctrl.insights import analyze_header, find_profile


@pytest.fixture
async def h(tmp_path):
    async with make_harness(tmp_path, LIVE_FIXTURES) as harness:
        yield harness


def by_attr(data):
    return {x["pwm_attr"]: x for x in data["controllers"][0]["headers"]}


class TestProfiles:
    def test_exact_profile_beats_family(self):
        p = find_profile({"board_vendor": "ASUSTeK COMPUTER INC.", "board_name": "ROG MAXIMUS XI HERO"}, "nct6798")
        assert p.exact and p.headers[2] == "CPU_FAN"

    def test_pve4_board_uses_family_profile(self):
        p = find_profile({"board_vendor": "ASUSTeK COMPUTER INC.",
                          "board_name": "TUF Z390-PLUS GAMING (WI-FI)"}, "nct6798")
        assert p is not None and not p.exact and p.headers[2] == "CPU_FAN"
        assert 5 not in p.headers   # channels 5-7 vary by model: no guess

    def test_unknown_board_or_chip_gets_no_profile(self):
        assert find_profile({"board_vendor": "Gigabyte", "board_name": "Z390 UD"}, "it8688") is None
        assert find_profile({"board_vendor": "ASUSTeK", "board_name": "TUF Z390-PLUS"}, "nct6796") is None


class TestRules:
    def test_bios_evidence_alone_is_low_confidence(self):
        r = analyze_header(3, "pwm3", {"temp_source": "PECI Agent 0"}, 50, 5, 900, None)
        assert r["likely_role"] == "cpu" and r["confidence"] == "low"

    def test_fixed_full_speed_bios_curve_hints_pump(self):
        curve = [{"temp": t, "pwm_pct": 100.0} for t in (0, 100)]
        r = analyze_header(5, "pwm5", {"bios_curve": curve}, 100, 5, 2400, None)
        assert r["likely_role"] == "pump"

    def test_zero_rpm_at_high_duty_means_probably_empty(self):
        r = analyze_header(4, "pwm4", {}, 56, 5, 0, None)
        assert r["presence"] == "probably_empty"

    def test_zero_rpm_at_low_duty_is_not_called_empty(self):
        r = analyze_header(4, "pwm4", {}, 10, 1, 0, None)
        assert r["presence"] == "unknown"

    def test_conflicting_evidence_is_flagged(self):
        p = find_profile({"board_vendor": "ASUSTeK", "board_name": "TUF Z390-PLUS"}, "nct6798")
        # board says CHA_FAN1, but the header has the CPU-only weight registers
        r = analyze_header(1, "pwm1", {"has_weight_control": True}, 60, 5, 1200, p)
        assert r["confidence"] == "low"
        assert any(e["kind"] == "note" for e in r["evidence"])


class TestOnPve4Snapshot:
    async def test_insights_identify_cpu_and_empty_headers(self, h):
        r = await h.http.get("/api/v1/hardware/insights")
        assert r.status_code == 200
        data = r.json()
        assert data["board"]["board_name"] == "TUF Z390-PLUS GAMING (WI-FI)"
        hs = by_attr(data)
        assert (hs["pwm2"]["likely_role"], hs["pwm2"]["confidence"]) == ("cpu", "high")
        assert hs["pwm2"]["board_header"] == "CPU_FAN"
        assert hs["pwm1"]["likely_role"] == "chassis" and hs["pwm1"]["presence"] == "detected"
        for n in (3, 4, 5, 6):
            assert hs[f"pwm{n}"]["presence"] == "probably_empty"
        assert hs["pwm2"]["firmware"]["temp_source"] == "PECI Agent 0 Calibration"
        assert data["controllers"][0]["tach_only"][0]["attr"] == "fan7"

    async def test_requires_auth(self, h):
        h.http.headers.pop("Authorization")
        assert (await h.http.get("/api/v1/hardware/insights")).status_code == 401

    async def test_apply_names_skips_custom_and_low_confidence(self, h):
        f1 = (await h.fan("pwm1"))["id"]
        await h.http.patch(f"/api/v1/fans/{f1}", json={"name": "Rear exhaust"})
        r = await h.http.post("/api/v1/hardware/insights/apply-names")
        renamed = {x["pwm_attr"]: x["name"] for x in r.json()["renamed"]}
        assert "pwm1" not in renamed                       # user's name kept
        assert renamed["pwm2"] == "CPU fan (CPU_FAN)"
        assert "pwm5" not in renamed and "pwm6" not in renamed   # low / no confidence
        assert (await h.fan("pwm1"))["name"] == "Rear exhaust"
        # Applied names are then treated as the user's: a second run changes nothing.
        r2 = await h.http.post("/api/v1/hardware/insights/apply-names")
        assert r2.json()["renamed"] == []

    async def test_identify_confirmation_outranks_inference(self, h):
        fid = (await h.fan("pwm3"))["id"]
        sess = (await h.http.post(f"/api/v1/fans/{fid}/identify/start", json={})).json()["session_id"]
        await h.http.post(f"/api/v1/fans/{fid}/identify/confirm",
                          json={"session_id": sess, "name": "Front intake", "rpm_attr": "fan3"})
        hs = by_attr((await h.http.get("/api/v1/hardware/insights")).json())
        assert hs["pwm3"]["confidence"] == "confirmed"
        assert hs["pwm3"]["evidence"][0]["kind"] == "user"

    async def test_insights_never_write_hardware(self, h):
        before = [await h.hw(f"pwm{n}") for n in range(1, 7)]
        await h.http.get("/api/v1/hardware/insights")
        assert [await h.hw(f"pwm{n}") for n in range(1, 7)] == before


class TestHubWithoutTach:
    """pve4's CHA_FAN2: a SATA-powered hub with 2 fans that passes no tach."""

    async def test_recording_hub_clears_empty_guess(self, h):
        fid = (await h.fan("pwm3"))["id"]
        assert by_attr((await h.http.get("/api/v1/hardware/insights")).json())["pwm3"]["presence"] == "probably_empty"
        r = await h.http.patch(f"/api/v1/fans/{fid}", json={
            "uses_hub": True, "hub_fan_count": 2, "rpm_attr": None, "connected": True})
        assert r.status_code == 200, r.text
        f = await h.fan("pwm3")
        assert (f["rpm_attr"], f["has_rpm"], f["uses_hub"], f["hub_fan_count"], f["classification"]) == \
            (None, False, True, 2, "controllable_no_rpm")
        hs = by_attr((await h.http.get("/api/v1/hardware/insights")).json())
        assert hs["pwm3"]["presence"] == "no_tach"
        assert "hub with 2 fans" in hs["pwm3"]["evidence"][0]["text"]

    async def test_hub_channel_is_still_controllable(self, h):
        fid = (await h.fan("pwm3"))["id"]
        await h.http.patch(f"/api/v1/fans/{fid}", json={"uses_hub": True, "hub_fan_count": 2, "rpm_attr": None})
        await h.http.put(f"/api/v1/fans/{fid}/pwm", json={"value_pct": 50})
        assert await h.hw("pwm3") == (127, 1)

    async def test_bad_speed_input_rejected(self, h):
        fid = (await h.fan("pwm3"))["id"]
        r = await h.http.patch(f"/api/v1/fans/{fid}", json={"rpm_attr": "../../etc"})
        assert r.status_code == 400
