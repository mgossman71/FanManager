"""Tests for the identification wizard state machine."""
import pytest
from fanmanager.ctrl.identification import IdentificationManager
from fanmanager.hal.simulation.backend import SimulationBackend
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "pve4"


@pytest.fixture
def backend():
    return SimulationBackend(FIXTURES)


@pytest.fixture
def ident(backend):
    return IdentificationManager(backend)


class TestIdentification:
    async def test_start_session(self, ident, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        result = await ident.start({
            "controller_id": nct.stable_id,
            "pwm_attr": "pwm3",
            "test_pwm_pct": 75.0,
        })
        assert "session_id" in result
        assert result["test_pwm_pct"] == 75.0
        assert result["original_pwm"] == 128
        assert result["original_enable"] == 5

        # Verify PWM was actually changed
        reading = await backend.read_pwm(nct.stable_id, "pwm3")
        assert reading.value_pct == pytest.approx(75.0, abs=0.5)

        # Verify enable mode switched to manual
        mode = await backend.read_pwm_enable(nct.stable_id, "pwm3")
        assert mode == 1

    async def test_sweep(self, ident, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        session = await ident.start({
            "controller_id": nct.stable_id,
            "pwm_attr": "pwm3",
            "test_pwm_pct": 50.0,
        })
        # Sweep to 80%
        await ident.sweep({
            "session_id": session["session_id"],
            "test_pwm_pct": 80.0,
        })
        reading = await backend.read_pwm(nct.stable_id, "pwm3")
        assert reading.value_pct == 80.0

    async def test_confirm_restores_fan(self, ident, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        session = await ident.start({
            "controller_id": nct.stable_id,
            "pwm_attr": "pwm3",
            "test_pwm_pct": 60.0,
        })
        await ident.confirm({"session_id": session["session_id"]})
        # Confirm ends the test: the output goes back to its prior mode. (It used
        # to stay pinned at the test value in manual mode while the DB still said
        # "auto", silently parking the fan.)
        mode = await backend.read_pwm_enable(nct.stable_id, "pwm3")
        assert mode == 5
        assert not ident.active_keys()

    async def test_cancel_restores(self, ident, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        session = await ident.start({
            "controller_id": nct.stable_id,
            "pwm_attr": "pwm3",
            "test_pwm_pct": 90.0,
        })
        await ident.cancel({"session_id": session["session_id"]})
        # PWM should be restored to original (128 raw = 50.2%)
        reading = await backend.read_pwm(nct.stable_id, "pwm3")
        assert reading.value_pct == pytest.approx(50.2, abs=0.5)
        # Enable mode restored to 5 (auto)
        mode = await backend.read_pwm_enable(nct.stable_id, "pwm3")
        assert mode == 5