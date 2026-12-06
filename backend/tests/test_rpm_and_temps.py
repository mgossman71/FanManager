"""Tests for RPM readings — critical for pve4 where many channels have 0 RPM."""
import pytest
from fanmanager.hal.simulation.backend import SimulationBackend
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "pve4"


@pytest.fixture
def backend():
    return SimulationBackend(FIXTURES)


class TestRpmReadings:
    async def test_cpu_fan_reports_rpm(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        r = await backend.read_rpm(nct.stable_id, "fan1")
        assert r is not None
        assert r.value == 1185
        assert r.label == "CPU Fan"

    async def test_chassis_fan_reports_rpm(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        r = await backend.read_rpm(nct.stable_id, "fan2")
        assert r is not None
        assert r.value == 847

    async def test_hub_fan_no_rpm(self, backend):
        """CHA_FAN2 is on a hub with no RPM feedback. Must return 0, not None."""
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        r = await backend.read_rpm(nct.stable_id, "fan3")
        assert r is not None  # Sensor EXISTS even though no fan connected for RPM
        assert r.value == 0   # This does NOT mean the fan has stopped!

    async def test_zero_rpm_not_treated_as_failure(self, backend):
        """Zero RPM is valid for hub/splitter configurations."""
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        r = await backend.read_rpm(nct.stable_id, "fan3")
        assert r.value == 0
        assert r.label == "CHA_FAN2"
        # The fan IS controllable despite no RPM feedback


class TestTemperatures:
    async def test_nct_cpu_temp(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        r = await backend.read_temperature(nct.stable_id, "temp1")
        assert r is not None
        assert r.mdeg == 45000
        assert r.category.value == "cpu"

    async def test_nct_mb_temp(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        r = await backend.read_temperature(nct.stable_id, "temp2")
        assert r is not None
        assert r.mdeg == 38000
        assert r.category.value == "motherboard"

    async def test_coretemp_package(self, backend):
        controllers = await backend.discover_controllers()
        ct = [c for c in controllers if c.name == "coretemp"][0]
        r = await backend.read_temperature(ct.stable_id, "temp1")
        assert r is not None
        assert r.mdeg == 42000
        assert r.category.value == "cpu"

    async def test_nvme_temp(self, backend):
        controllers = await backend.discover_controllers()
        nvme = [c for c in controllers if c.name == "nvme"][0]
        r = await backend.read_temperature(nvme.stable_id, "temp1")
        assert r is not None
        assert r.mdeg == 36000

    async def test_all_temps_from_nct(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        temps = await backend.read_all_temperatures(nct.stable_id)
        assert len(temps) == 3