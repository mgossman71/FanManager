"""Tests for the simulation HAL backend with pve4 fixtures."""
import pytest
from fanmanager.hal.base import HardwareBackend
from fanmanager.hal.simulation.backend import SimulationBackend
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "pve4"


@pytest.fixture
def backend():
    return SimulationBackend(FIXTURES)


class TestDiscovery:
    async def test_discovers_three_controllers(self, backend):
        controllers = await backend.discover_controllers()
        assert len(controllers) == 3
        names = {c.name for c in controllers}
        assert names == {"nct6798", "coretemp", "nvme"}

    async def test_stable_ids_are_unique(self, backend):
        controllers = await backend.discover_controllers()
        ids = [c.stable_id for c in controllers]
        assert len(ids) == len(set(ids))

    async def test_stable_ids_are_deterministic(self, backend):
        c1 = await backend.discover_controllers()
        c2 = await backend.discover_controllers()
        assert [c.stable_id for c in c1] == [c.stable_id for c in c2]

    async def test_nct6798_has_7_fan_inputs(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        fans = await backend.list_fan_inputs(nct.stable_id)
        assert len(fans) == 7

    async def test_nct6798_has_6_pwm_outputs(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        pwms = await backend.list_pwm_outputs(nct.stable_id)
        assert len(pwms) == 6

    async def test_nct6798_has_3_temp_sensors(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        temps = await backend.list_temp_sensors(nct.stable_id)
        assert len(temps) == 3

    async def test_coretemp_has_5_temp_sensors(self, backend):
        controllers = await backend.discover_controllers()
        ct = [c for c in controllers if c.name == "coretemp"][0]
        temps = await backend.list_temp_sensors(ct.stable_id)
        assert len(temps) == 5