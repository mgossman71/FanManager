"""Hardware Abstraction Layer — base interfaces and data models."""
from __future__ import annotations

import abc
import enum
import hashlib
from dataclasses import dataclass, field
from typing import Optional


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class FanClassification(str, enum.Enum):
    DETECTED_RPM = "detected_rpm"
    USER_CONFIRMED = "user_confirmed"
    CONTROLLABLE_NO_RPM = "controllable_no_rpm"
    UNVERIFIED = "unverified"
    DISABLED = "disabled"
    MONITOR_ONLY = "monitor_only"


class ControlMode(str, enum.Enum):
    AUTO = "auto"
    MANUAL = "manual"
    CURVE = "curve"


class SensorCategory(str, enum.Enum):
    CPU = "cpu"
    CORE = "core"
    MOTHERBOARD = "motherboard"
    CHIPSET = "chipset"
    GPU = "gpu"
    NVME = "nvme"
    HDD = "hdd"
    MEMORY = "memory"
    OTHER = "other"


class AggregationMethod(str, enum.Enum):
    MAX = "max"
    AVG = "avg"
    WEIGHTED = "weighted"


# ---------------------------------------------------------------------------
# Data models (HAL boundary)
# ---------------------------------------------------------------------------

@dataclass
class ControllerInfo:
    """A discovered hardware monitoring controller."""
    stable_id: str
    name: str           # e.g. "nct6798"
    driver: str         # e.g. "nct6775"
    sysfs_path: str     # current path, e.g. "/sys/class/hwmon/hwmon2"
    device_path: str    # resolved device symlink, stable across reboots


@dataclass
class FanInputInfo:
    """An RPM tachometer input on a controller."""
    attr: str           # e.g. "fan3"
    label: str          # e.g. "CHA_FAN2"
    channel_index: int  # the numeric suffix, e.g. 3


@dataclass
class PwmOutputInfo:
    """A PWM control output on a controller."""
    attr: str           # e.g. "pwm3"
    label: str          # e.g. "CHA_FAN2"
    channel_index: int
    current_enable: int # raw enable mode from sysfs
    # False when the driver exposes the duty cycle read-only and/or has no
    # pwmN_enable (e.g. in-kernel nct6683 on MSI boards): monitor, never drive.
    controllable: bool = True


@dataclass
class TempSensorInfo:
    """A temperature sensor reading."""
    attr: str           # e.g. "temp1"
    label: str          # e.g. "CPU"
    category: SensorCategory
    channel_index: int


@dataclass
class TempReading:
    sensor_attr: str
    label: str
    mdeg: int           # millidegrees Celsius
    category: SensorCategory


@dataclass
class PwmReading:
    attr: str
    value_pct: float    # normalized 0.0 – 100.0
    raw_value: int
    enable_mode: int


@dataclass
class RpmReading:
    attr: str
    value: int
    label: str


@dataclass
class ControllerCapabilities:
    supports_pwm: bool = False
    supports_rpm: bool = False
    supports_temp: bool = False
    supports_dc_mode: bool = False  # 4-pin fans with tach-based DC control
    pwm_min: int = 0
    pwm_max: int = 255
    enable_modes: list[int] = field(default_factory=lambda: [1])  # supported pwmN_enable values


# ---------------------------------------------------------------------------
# Abstract backend interface
# ---------------------------------------------------------------------------

class HardwareBackend(abc.ABC):
    """Abstract interface for hardware monitoring backends."""

    @abc.abstractmethod
    async def discover_controllers(self) -> list[ControllerInfo]:
        """Scan for available hwmon controllers."""
        ...

    @abc.abstractmethod
    async def controller_capabilities(self, stable_id: str) -> ControllerCapabilities:
        ...

    @abc.abstractmethod
    async def list_fan_inputs(self, stable_id: str) -> list[FanInputInfo]:
        ...

    @abc.abstractmethod
    async def list_pwm_outputs(self, stable_id: str) -> list[PwmOutputInfo]:
        ...

    @abc.abstractmethod
    async def list_temp_sensors(self, stable_id: str) -> list[TempSensorInfo]:
        ...

    @abc.abstractmethod
    async def read_rpm(self, stable_id: str, attr: str) -> Optional[RpmReading]:
        ...

    @abc.abstractmethod
    async def read_pwm(self, stable_id: str, attr: str) -> PwmReading:
        ...

    @abc.abstractmethod
    async def read_pwm_enable(self, stable_id: str, attr: str) -> int:
        ...

    @abc.abstractmethod
    async def write_pwm(self, stable_id: str, attr: str, value_pct: float) -> None:
        """Write PWM in normalized percent (0.0–100.0)."""
        ...

    @abc.abstractmethod
    async def write_pwm_enable(self, stable_id: str, attr: str, mode: int) -> None:
        ...

    @abc.abstractmethod
    async def read_temperature(self, stable_id: str, attr: str) -> Optional[TempReading]:
        ...

    @abc.abstractmethod
    async def read_all_temperatures(self, stable_id: str) -> list[TempReading]:
        ...

    async def read_pwm_details(self, stable_id: str, attr: str) -> dict:
        """BIOS/firmware configuration of a PWM output (read-only). Optional."""
        return {}

    async def read_board_info(self) -> dict:
        """Motherboard identity from DMI (read-only). Optional."""
        return {}

    # -----------------------------------------------------------------------
    # Helpers available to all backends
    # -----------------------------------------------------------------------

    @staticmethod
    def compute_stable_id(device_path: str) -> str:
        """Deterministic ID from the stable sysfs device path."""
        return hashlib.sha256(device_path.encode()).hexdigest()[:16]

    @staticmethod
    def pct_to_raw(pct: float, pwm_min: int = 0, pwm_max: int = 255) -> int:
        """Convert 0–100% to the controller's native range."""
        pct = max(0.0, min(100.0, pct))
        return int(pwm_min + (pct / 100.0) * (pwm_max - pwm_min))

    @staticmethod
    def raw_to_pct(raw: int, pwm_min: int = 0, pwm_max: int = 255) -> float:
        """Convert controller's native range to 0–100%."""
        if pwm_max == pwm_min:
            return 0.0
        return round((raw - pwm_min) / (pwm_max - pwm_min) * 100.0, 1)