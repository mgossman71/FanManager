"""Simulation backend — reads from fixture directories mirroring sysfs structure."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from fanmanager.hal.base import (
    ControllerCapabilities, ControllerInfo, FanInputInfo, HardwareBackend,
    PwmOutputInfo, PwmReading, RpmReading, TempReading, TempSensorInfo,
)
import errno

from fanmanager.hal.driver_modes import valid_enables
from fanmanager.hal.details import read_board, read_pwm_firmware
from fanmanager.hal.hwmon.backend import _classify_temp, _read_attr, _to_int


def _read_name(path: Path) -> str:
    return _read_attr(path / "name") or ""


class SimulationBackend(HardwareBackend):
    """Reads from fixture dirs mirroring /sys/class/hwmon. Writes go to overlay."""

    def __init__(self, fixture_dir: Path):
        self._base = fixture_dir
        self._overlay: dict[str, dict[str, int]] = {}

    async def discover_controllers(self) -> list[ControllerInfo]:
        controllers: list[ControllerInfo] = []
        if not self._base.exists(): return controllers
        for entry in sorted(self._base.iterdir()):
            if not entry.is_dir() or not entry.name.startswith("hwmon"): continue
            name = _read_attr(entry / "name")
            if not name: continue
            device = _read_attr(entry / "device") or str(entry)
            controllers.append(ControllerInfo(
                stable_id=self.compute_stable_id(device),
                name=name, driver=name,
                sysfs_path=str(entry), device_path=device,
            ))
        return controllers

    def _get_path(self, stable_id: str) -> Optional[Path]:
        for entry in self._base.iterdir():
            if not entry.is_dir(): continue
            device = _read_attr(entry / "device") or str(entry)
            if self.compute_stable_id(device) == stable_id:
                return entry
        return None

    def _read_overlay_or_file(self, sid: str, path: Path, attr: str) -> Optional[str]:
        overlay = self._overlay.get(sid, {})
        if attr in overlay: return str(overlay[attr])
        return _read_attr(path / attr)

    async def controller_capabilities(self, stable_id: str) -> ControllerCapabilities:
        path = self._get_path(stable_id)
        if path is None: return ControllerCapabilities()
        caps = ControllerCapabilities()
        for f in path.iterdir():
            n = f.name
            if re.match(r"^pwm\d+$", n): caps.supports_pwm = True
            elif re.match(r"^fan\d+_input$", n): caps.supports_rpm = True
            elif re.match(r"^temp\d+_input$", n): caps.supports_temp = True
        return caps

    async def list_fan_inputs(self, stable_id: str) -> list[FanInputInfo]:
        path = self._get_path(stable_id)
        if path is None: return []
        inputs: list[FanInputInfo] = []
        for f in sorted(path.iterdir()):
            m = re.match(r"^fan(\d+)_input$", f.name)
            if m:
                idx = int(m.group(1))
                label = _read_attr(path / f"fan{idx}_label") or f"fan{idx}"
                inputs.append(FanInputInfo(attr=f"fan{idx}", label=label, channel_index=idx))
        return inputs

    async def list_pwm_outputs(self, stable_id: str) -> list[PwmOutputInfo]:
        path = self._get_path(stable_id)
        if path is None: return []
        outputs: list[PwmOutputInfo] = []
        for f in sorted(path.iterdir()):
            m = re.match(r"^pwm(\d+)$", f.name)
            if m:
                idx = int(m.group(1))
                raw_en = self._read_overlay_or_file(stable_id, path, f"pwm{idx}_enable")
                enable = int(raw_en) if raw_en else 0
                fan_label = _read_attr(path / f"fan{idx}_label") or f"pwm{idx}"
                outputs.append(PwmOutputInfo(
                    attr=f"pwm{idx}", label=fan_label,
                    channel_index=idx, current_enable=enable,
                    # git doesn't keep read-only bits, so fixtures signal a
                    # read-only driver by having no pwmN_enable file.
                    controllable=(path / f"pwm{idx}_enable").exists(),
                ))
        return outputs

    async def list_temp_sensors(self, stable_id: str) -> list[TempSensorInfo]:
        path = self._get_path(stable_id)
        if path is None: return []
        sensors: list[TempSensorInfo] = []
        ctrl_name = _read_attr(path / "name") or ""
        for f in sorted(path.iterdir()):
            m = re.match(r"^temp(\d+)_input$", f.name)
            if m:
                idx = int(m.group(1))
                label = _read_attr(path / f"temp{idx}_label") or f"temp{idx}"
                category = _classify_temp(label, ctrl_name)
                sensors.append(TempSensorInfo(
                    attr=f"temp{idx}", label=label,
                    category=category, channel_index=idx,
                ))
        return sensors

    async def read_rpm(self, stable_id: str, attr: str) -> Optional[RpmReading]:
        path = self._get_path(stable_id)
        if path is None: return None
        val = self._read_overlay_or_file(stable_id, path, f"{attr}_input")
        if val is None: return None
        label = _read_attr(path / f"{attr}_label") or attr
        value = _to_int(val)
        return RpmReading(attr=attr, value=value, label=label) if value is not None else None

    async def read_pwm(self, stable_id: str, attr: str) -> PwmReading:
        path = self._get_path(stable_id)
        caps = await self.controller_capabilities(stable_id)
        if path is None:
            return PwmReading(attr=attr, value_pct=0.0, raw_value=0, enable_mode=0)
        raw_str = self._read_overlay_or_file(stable_id, path, attr)
        raw = int(raw_str) if raw_str else 0
        enable = self._driver_enable(stable_id, path, attr)
        pct = self.raw_to_pct(raw, caps.pwm_min, caps.pwm_max)
        return PwmReading(attr=attr, value_pct=pct, raw_value=raw, enable_mode=enable)

    def _driver_enable(self, stable_id: str, path: Path, attr: str) -> int:
        """Mimic nct6775: manual mode at duty 255 reads back as enable=0
        ("full speed"), observed on pve4's nct6798."""
        val = self._read_overlay_or_file(stable_id, path, f"{attr}_enable")
        enable = int(val) if val else 0
        if enable == 1 and _read_name(path).startswith("nct"):
            raw = self._read_overlay_or_file(stable_id, path, attr)
            if raw is not None and int(raw) >= 255:
                return 0
        return enable

    async def read_pwm_enable(self, stable_id: str, attr: str) -> int:
        path = self._get_path(stable_id)
        if path is None: return 0
        return self._driver_enable(stable_id, path, attr)

    async def read_temperature(self, stable_id: str, attr: str) -> Optional[TempReading]:
        path = self._get_path(stable_id)
        if path is None: return None
        val = self._read_overlay_or_file(stable_id, path, f"{attr}_input")
        if val is None or val == "MISSING": return None
        label = _read_attr(path / f"{attr}_label") or attr
        ctrl_name = _read_attr(path / "name") or ""
        return TempReading(
            sensor_attr=attr, label=label,
            mdeg=int(val), category=_classify_temp(label, ctrl_name),
        )

    async def read_all_temperatures(self, stable_id: str) -> list[TempReading]:
        sensors = await self.list_temp_sensors(stable_id)
        readings: list[TempReading] = []
        for s in sensors:
            r = await self.read_temperature(stable_id, s.attr)
            if r: readings.append(r)
        return readings

    async def write_pwm(self, stable_id: str, attr: str, value_pct: float) -> None:
        path = self._get_path(stable_id)
        if path is not None and not (path / f"{attr}_enable").exists():
            raise PermissionError(errno.EACCES, f"{attr}: read-only driver")
        caps = await self.controller_capabilities(stable_id)
        raw = self.pct_to_raw(value_pct, caps.pwm_min, caps.pwm_max)
        self._overlay.setdefault(stable_id, {})[attr] = raw

    async def write_pwm_enable(self, stable_id: str, attr: str, mode: int) -> None:
        # Like the kernel: no pwmN_enable -> EACCES; unknown mode -> EINVAL.
        path = self._get_path(stable_id)
        driver = _read_name(path) if path else ""
        if path is not None and not (path / f"{attr}_enable").exists():
            raise PermissionError(errno.EACCES, f"{driver} {attr}_enable: read-only driver")
        if mode not in valid_enables(driver):
            raise OSError(errno.EINVAL, f"{driver} {attr}_enable: invalid mode {mode}")
        self._overlay.setdefault(stable_id, {})[f"{attr}_enable"] = mode

    async def read_pwm_details(self, stable_id: str, attr: str) -> dict:
        path = self._get_path(stable_id)
        m = re.match(r"^pwm(\d+)$", attr)
        if path is None or not m:
            return {}
        return read_pwm_firmware(
            lambda name: self._read_overlay_or_file(stable_id, path, name), int(m.group(1)))

    async def read_board_info(self) -> dict:
        """Fixtures may carry a dmi/ dir mirroring /sys/class/dmi/id."""
        return read_board(lambda name: _read_attr(self._base / "dmi" / name))

    def set_value(self, stable_id: str, attr: str, value) -> None:
        """For tests: override any attribute (e.g. "temp1_input", "fan1_input").
        Use the string "MISSING" to simulate a sensor that fails to read."""
        self._overlay.setdefault(stable_id, {})[attr] = value

    def get_overlay(self) -> dict[str, dict[str, int]]:
        """For tests: inspect what was written."""
        return self._overlay