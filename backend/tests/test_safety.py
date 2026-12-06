"""Tests for safety engine features."""
import pytest
from fanmanager.ctrl.safety import SafetyEngine
from fanmanager.hal.simulation.backend import SimulationBackend
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "pve4"


@pytest.fixture
def backend():
    return SimulationBackend(FIXTURES)


@pytest.fixture
def safety(backend):
    return SafetyEngine(backend)


class TestEmergency:
    async def test_emergency_sets_all_to_100(self, safety, backend):
        await safety.activate_emergency()
        assert safety.status()["emergency_active"] is True
        controllers = await backend.discover_controllers()
        for ctrl in controllers:
            pwms = await backend.list_pwm_outputs(ctrl.stable_id)
            for p in pwms:
                reading = await backend.read_pwm(ctrl.stable_id, p.attr)
                assert reading.value_pct == 100.0

    async def test_emergency_deactivate_restores(self, safety, backend):
        await safety.activate_emergency()
        await safety.deactivate_emergency()
        assert safety.status()["emergency_active"] is False

    async def test_emergency_idempotent(self, safety):
        await safety.activate_emergency()
        await safety.activate_emergency()
        assert safety.status()["emergency_active"] is True


class TestStatus:
    async def test_initial_status(self, safety):
        s = safety.status()
        assert s["emergency_active"] is False
        assert s["sensor_failures"] == []
        assert s["conflicts_detected"] == []