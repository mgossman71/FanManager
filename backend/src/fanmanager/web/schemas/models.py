"""Pydantic request/response schemas."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class FanClassification(str, Enum):
    detected_rpm = "detected_rpm"
    user_confirmed = "user_confirmed"
    controllable_no_rpm = "controllable_no_rpm"
    unverified = "unverified"
    disabled = "disabled"
    monitor_only = "monitor_only"


class ControlMode(str, Enum):
    auto = "auto"
    manual = "manual"
    curve = "curve"


class CurvePoint(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    temp: float
    pwm_pct: float = Field(alias="pwm")


class FanCurveCreate(BaseModel):
    name: str
    points: list[CurvePoint] = []
    temp_agg: str = "max"
    temp_sources: list[str] = []
    hysteresis: float = 0.5
    ramp_up_rate: float = 5.0
    ramp_down_rate: float = 2.0
    min_pwm_pct: float = 20.0
    emergency_temp: float = 95.0
    emergency_pwm: float = 100.0


class FanCurveUpdate(BaseModel):
    name: Optional[str] = None
    points: Optional[list[CurvePoint]] = None
    temp_agg: Optional[str] = None
    temp_sources: Optional[list[str]] = None
    hysteresis: Optional[float] = None
    ramp_up_rate: Optional[float] = None
    ramp_down_rate: Optional[float] = None
    min_pwm_pct: Optional[float] = None
    emergency_temp: Optional[float] = None
    emergency_pwm: Optional[float] = None


class FanCurveOut(BaseModel):
    id: str
    name: str
    points: list[CurvePoint]
    temp_agg: str
    temp_sources: list[str]
    hysteresis: float
    ramp_up_rate: float
    ramp_down_rate: float
    min_pwm_pct: float
    emergency_temp: float
    emergency_pwm: float
    is_builtin: bool


class FanChannelUpdate(BaseModel):
    name: Optional[str] = None
    classification: Optional[FanClassification] = None
    connected: Optional[bool] = None
    fan_count: Optional[int] = None
    uses_hub: Optional[bool] = None
    hub_fan_count: Optional[int] = None
    min_pwm_pct: Optional[float] = None
    max_pwm_pct: Optional[float] = None
    control_mode: Optional[ControlMode] = None
    curve_id: Optional[str] = None
    rpm_attr: Optional[str] = None
    original_enable: Optional[int] = None


class FanChannelOut(BaseModel):
    id: str
    controller_id: str
    pwm_attr: str
    rpm_attr: Optional[str]
    name: str
    classification: str
    has_rpm: bool
    connected: Optional[bool]
    fan_count: int
    uses_hub: bool
    hub_fan_count: int
    min_pwm_pct: float
    max_pwm_pct: float
    control_mode: str
    curve_id: Optional[str]
    current_pwm_pct: Optional[float]
    current_rpm: Optional[int]


class PwmSet(BaseModel):
    value_pct: float


class ModeSet(BaseModel):
    mode: ControlMode


class IdentifyStart(BaseModel):
    controller_id: str
    pwm_attr: str
    test_pwm_pct: float = 50.0


class IdentifySweep(BaseModel):
    session_id: str
    test_pwm_pct: float


class IdentifyConfirm(BaseModel):
    session_id: str
    name: str
    classification: FanClassification
    connected: bool
    fan_count: int = 1
    uses_hub: bool = False
    hub_fan_count: int = 0


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    token: str