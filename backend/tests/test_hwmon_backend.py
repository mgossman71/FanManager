"""Tests for the real sysfs HwmonBackend (not the simulation backend).

Regression guard: controller_capabilities() once fell off the end of its body
and returned None (missing `return caps`), so the control daemon's `vars(caps)`
raised `TypeError: vars() argument must have __dict__ attribute` and
POST /api/v1/fans/sync failed on real hardware. The simulation backend returned
correctly, so the API tests never exercised HwmonBackend itself.
"""
from fanmanager.hal.base import ControllerCapabilities
from fanmanager.hal.hwmon.backend import HwmonBackend


def _make_hwmon(root) -> None:
    hw = root / "hwmon2"
    hw.mkdir()
    (hw / "name").write_text("nct6798\n")
    (hw / "pwm1").write_text("128\n")
    (hw / "pwm1_enable").write_text("1\n")
    (hw / "pwm2").write_text("255\n")
    (hw / "pwm2_enable").write_text("4\n")
    (hw / "fan1_input").write_text("1200\n")
    (hw / "temp1_input").write_text("45000\n")
    (hw / "temp1_label").write_text("CPU\n")


async def test_controller_capabilities_is_serializable(tmp_path):
    _make_hwmon(tmp_path)
    backend = HwmonBackend(hwmon_base=tmp_path)

    controllers = await backend.discover_controllers()
    assert controllers, "fixture controller was not discovered"

    caps = await backend.controller_capabilities(controllers[0].stable_id)
    assert isinstance(caps, ControllerCapabilities)

    # This is exactly what the ctrl daemon does before sending the IPC reply.
    data = vars(caps)
    assert data["supports_pwm"] is True
    assert data["supports_rpm"] is True
    assert data["supports_temp"] is True
    assert data["enable_modes"] == [1, 4]


async def test_controller_capabilities_unknown_id_is_default(tmp_path):
    _make_hwmon(tmp_path)
    backend = HwmonBackend(hwmon_base=tmp_path)
    caps = await backend.controller_capabilities("does-not-exist")
    assert isinstance(caps, ControllerCapabilities)
    assert vars(caps)["supports_pwm"] is False
