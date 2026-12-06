"""Tests for PWM conversion, reading, and writing."""
import pytest
from fanmanager.hal.base import HardwareBackend
from fanmanager.hal.simulation.backend import SimulationBackend
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "pve4"


@pytest.fixture
def backend():
    return SimulationBackend(FIXTURES)


class TestPwmConversion:
    def test_pct_to_raw_50_percent(self):
        assert HardwareBackend.pct_to_raw(50.0) == 127

    def test_pct_to_raw_0(self):
        assert HardwareBackend.pct_to_raw(0.0) == 0

    def test_pct_to_raw_100(self):
        assert HardwareBackend.pct_to_raw(100.0) == 255

    def test_raw_to_pct_128(self):
        assert HardwareBackend.raw_to_pct(128) == 50.2

    def test_pct_to_raw_custom_range(self):
        assert HardwareBackend.pct_to_raw(50.0, 0, 100) == 50

    def test_raw_to_pct_custom_range(self):
        assert HardwareBackend.raw_to_pct(50, 0, 100) == 50.0

    def test_clamps_above_100(self):
        assert HardwareBackend.pct_to_raw(150.0) == 255

    def test_clamps_below_0(self):
        assert HardwareBackend.pct_to_raw(-10.0) == 0


class TestPwmRead:
    async def test_read_pwm1(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        reading = await backend.read_pwm(nct.stable_id, "pwm1")
        assert reading.raw_value == 128
        assert reading.value_pct == 50.2
        assert reading.enable_mode == 5

    async def test_read_pwm3_hub_channel(self, backend):
        """pwm3 is the hub channel — mode 5, value 128."""
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        reading = await backend.read_pwm(nct.stable_id, "pwm3")
        assert reading.raw_value == 128
        assert reading.enable_mode == 5


class TestPwmWrite:
    async def test_write_pwm_overlays(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        # Write 50% -> should produce raw ~127/128
        await backend.write_pwm(nct.stable_id, "pwm3", 50.0)
        reading = await backend.read_pwm(nct.stable_id, "pwm3")
        assert 127 <= reading.raw_value <= 128
        # Verify overlay was written
        overlay = backend.get_overlay()
        assert nct.stable_id in overlay
        assert "pwm3" in overlay[nct.stable_id]

    async def test_write_pwm_enable_mode(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        # Set to manual (mode 1)
        await backend.write_pwm_enable(nct.stable_id, "pwm3", 1)
        mode = await backend.read_pwm_enable(nct.stable_id, "pwm3")
        assert mode == 1

    async def test_write_then_restore(self, backend):
        controllers = await backend.discover_controllers()
        nct = [c for c in controllers if c.name == "nct6798"][0]
        # Change from auto to manual
        await backend.write_pwm_enable(nct.stable_id, "pwm1", 1)
        assert await backend.read_pwm_enable(nct.stable_id, "pwm1") == 1
        # Restore to auto
        await backend.write_pwm_enable(nct.stable_id, "pwm1", 5)
        assert await backend.read_pwm_enable(nct.stable_id, "pwm1") == 5