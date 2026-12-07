"""Linux hwmon/sysfs hardware backend."""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Optional

from fanmanager.hal.details import read_board, read_pwm_firmware
from fanmanager.hal.base import (
    ControllerCapabilities, ControllerInfo, FanInputInfo, HardwareBackend,
    PwmOutputInfo, PwmReading, RpmReading, SensorCategory,
    TempReading, TempSensorInfo,
)

logger = logging.getLogger(__name__)
HWMON_BASE = Path("/sys/class/hwmon")
DMI_BASE = Path("/sys/class/dmi/id")

_TEMP_CATEGORY_MAP: list[tuple[re.Pattern, SensorCategory]] = [
    # Intel coretemp "Package id N", AMD k10temp "Tctl"/"Tdie"/"Tccd1", Nuvoton
    # "CPUTIN" / "PECI Agent 0", plus anything labelled CPU.
    (re.compile(r"package|tctl|tdie|tccd|peci|cpu", re.I), SensorCategory.CPU),
    (re.compile(r"core\s*\d+", re.I), SensorCategory.CORE),
    (re.compile(r"mb|mboard|motherboard", re.I), SensorCategory.MOTHERBOARD),
    (re.compile(r"sb|southbridge|pch", re.I), SensorCategory.CHIPSET),
    (re.compile(r"gpu|nvidia|amdgpu", re.I), SensorCategory.GPU),
    (re.compile(r"nvme|composite", re.I), SensorCategory.NVME),
    (re.compile(r"hdd|sata|drive", re.I), SensorCategory.HDD),
]


def _classify_temp(label: str, sensor_name: str) -> SensorCategory:
    combined = f"{sensor_name} {label}"
    for pattern, cat in _TEMP_CATEGORY_MAP:
        if pattern.search(combined):
            return cat
    return SensorCategory.OTHER


def _to_int(val: Optional[str]) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return int(val)
    except ValueError:
        return None


def _read_attr(path: Path) -> Optional[str]:
    try:
        return path.read_text().strip()
    except (OSError, PermissionError):
        return None


def _controllable(path: Path, idx: int) -> bool:
    """A PWM output we may drive: it has pwmN_enable and pwmN is writable.
    Checked from the mode bits, not access(): as root access() says yes to
    everything, but sysfs still refuses writes to attributes without a store."""
    try:
        return (path / f"pwm{idx}_enable").exists() and bool((path / f"pwm{idx}").stat().st_mode & 0o200)
    except OSError:
        return False


class HwmonBackend(HardwareBackend):
    """Reads and writes hardware monitoring data via Linux sysfs hwmon."""

    def __init__(self, hwmon_base: Path | None = None, dmi_base: Path | None = None):
        # FANMANAGER_HWMON_ROOT points at a fake sysfs tree; for installer tests only.
        self._base = hwmon_base or Path(os.environ.get("FANMANAGER_HWMON_ROOT") or HWMON_BASE)
        self._dmi = dmi_base or DMI_BASE
        # stable_id -> hwmon dir. hwmonN numbering can change across reboots /
        # module reloads, so entries are re-validated and rescanned on a miss.
        self._path_cache: dict[str, Path] = {}
        self._caps_cache: dict[str, ControllerCapabilities] = {}

    async def discover_controllers(self) -> list[ControllerInfo]:
        controllers: list[ControllerInfo] = []
        if not self._base.exists():
            logger.warning("hwmon base path does not exist: %s", self._base)
            return controllers
        for entry in sorted(self._base.iterdir()):
            if not entry.is_dir() or not entry.name.startswith("hwmon"):
                continue
            name = _read_attr(entry / "name")
            if not name:
                continue
            device = self._resolve_device_path(entry)
            controllers.append(ControllerInfo(
                stable_id=self.compute_stable_id(device),
                name=name, driver=name,
                sysfs_path=str(entry), device_path=device,
            ))
        return controllers

    def _resolve_device_path(self, hwmon_dir: Path) -> str:
        device_link = hwmon_dir / "device"
        try:
            return os.path.realpath(str(device_link))
        except OSError:
            return str(hwmon_dir)

    def _get_path(self, stable_id: str) -> Optional[Path]:
        cached = self._path_cache.get(stable_id)
        if cached is not None and cached.exists() and \
                self.compute_stable_id(self._resolve_device_path(cached)) == stable_id:
            return cached
        self._path_cache.pop(stable_id, None)
        self._caps_cache.pop(stable_id, None)
        if not self._base.exists():
            return None
        for entry in self._base.iterdir():
            if not entry.is_dir():
                continue
            device = self._resolve_device_path(entry)
            sid = self.compute_stable_id(device)
            self._path_cache[sid] = entry
            if sid == stable_id:
                return entry
        return None

    async def _pwm_range(self, stable_id: str) -> tuple[int, int]:
        caps = self._caps_cache.get(stable_id)
        if caps is None:
            caps = await self.controller_capabilities(stable_id)
        return caps.pwm_min, caps.pwm_max

    async def controller_capabilities(self, stable_id: str) -> ControllerCapabilities:
        path = self._get_path(stable_id)
        if path is None:
            return ControllerCapabilities()
        caps = ControllerCapabilities()
        for f in path.iterdir():
            name = f.name
            if re.match(r"^pwm\d+$", name): caps.supports_pwm = True
            elif re.match(r"^fan\d+_input$", name): caps.supports_rpm = True
            elif re.match(r"^temp\d+_input$", name): caps.supports_temp = True
        pwm_max = _read_attr(path / "pwm_max")
        if pwm_max is not None: caps.pwm_max = int(pwm_max)
        pwm_min = _read_attr(path / "pwm_min")
        if pwm_min is not None: caps.pwm_min = int(pwm_min)
        enable_modes = set()
        for f in path.iterdir():
            m = re.match(r"^pwm(\d+)_enable$", f.name)
            if m:
                val = _read_attr(f)
                if val is not None: enable_modes.add(int(val))
        caps.enable_modes = sorted(enable_modes) if enable_modes else [1]
        self._caps_cache[stable_id] = caps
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
                raw_en = _read_attr(path / f"pwm{idx}_enable")
                enable = int(raw_en) if raw_en else 0
                fan_label = _read_attr(path / f"fan{idx}_label") or f"pwm{idx}"
                outputs.append(PwmOutputInfo(
                    attr=f"pwm{idx}", label=fan_label,
                    channel_index=idx, current_enable=enable,
                    controllable=_controllable(path, idx),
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
        val = _to_int(_read_attr(path / f"{attr}_input"))
        if val is None: return None
        label = _read_attr(path / f"{attr}_label") or attr
        return RpmReading(attr=attr, value=val, label=label)

    async def read_pwm(self, stable_id: str, attr: str) -> PwmReading:
        path = self._get_path(stable_id)
        if path is None:
            return PwmReading(attr=attr, value_pct=0.0, raw_value=0, enable_mode=0)
        lo, hi = await self._pwm_range(stable_id)
        raw = _to_int(_read_attr(path / attr)) or 0
        enable = _to_int(_read_attr(path / f"{attr}_enable")) or 0
        pct = self.raw_to_pct(raw, lo, hi)
        return PwmReading(attr=attr, value_pct=pct, raw_value=raw, enable_mode=enable)

    async def read_pwm_enable(self, stable_id: str, attr: str) -> int:
        path = self._get_path(stable_id)
        if path is None: return 0
        return _to_int(_read_attr(path / f"{attr}_enable")) or 0

    async def read_temperature(self, stable_id: str, attr: str) -> Optional[TempReading]:
        path = self._get_path(stable_id)
        if path is None: return None
        val = _to_int(_read_attr(path / f"{attr}_input"))
        if val is None: return None
        label = _read_attr(path / f"{attr}_label") or attr
        ctrl_name = _read_attr(path / "name") or ""
        return TempReading(
            sensor_attr=attr, label=label,
            mdeg=val, category=_classify_temp(label, ctrl_name),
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
        if path is None: raise FileNotFoundError(f"Controller {stable_id} not found")
        lo, hi = await self._pwm_range(stable_id)
        raw = self.pct_to_raw(value_pct, lo, hi)
        (path / attr).write_text(str(raw))

    async def write_pwm_enable(self, stable_id: str, attr: str, mode: int) -> None:
        path = self._get_path(stable_id)
        if path is None: raise FileNotFoundError(f"Controller {stable_id} not found")
        (path / f"{attr}_enable").write_text(str(mode))
    async def read_pwm_details(self, stable_id: str, attr: str) -> dict:
        path = self._get_path(stable_id)
        m = re.match(r"^pwm(\d+)$", attr)
        if path is None or not m:
            return {}
        return read_pwm_firmware(lambda name: _read_attr(path / name), int(m.group(1)))

    async def read_board_info(self) -> dict:
        return read_board(lambda name: _read_attr(self._dmi / name))
