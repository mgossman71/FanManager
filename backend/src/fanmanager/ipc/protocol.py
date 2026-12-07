"""JSON-RPC 2.0 IPC protocol between web and control daemon."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

DEFAULT_SOCKET = "/run/fanmanager/ctrl.sock"


@dataclass
class JsonRpcRequest:
    method: str
    params: dict[str, Any] = field(default_factory=dict)
    id: int | str = 1

    def to_json(self) -> str:
        return json.dumps({
            "jsonrpc": "2.0", "method": self.method,
            "params": self.params, "id": self.id,
        })


@dataclass
class JsonRpcResponse:
    id: int | str
    result: Any = None
    error: Optional[dict[str, Any]] = None

    @classmethod
    def parse(cls, raw: str) -> JsonRpcResponse:
        data = json.loads(raw)
        return cls(
            id=data.get("id", 0),
            result=data.get("result"),
            error=data.get("error"),
        )

    @classmethod
    def ok(cls, id_: int | str, result: Any) -> JsonRpcResponse:
        return cls(id=id_, result=result)

    @classmethod
    def err(cls, id_: int | str, code: int, message: str) -> JsonRpcResponse:
        return cls(id=id_, error={"code": code, "message": message})

    def to_json(self) -> str:
        d: dict[str, Any] = {"jsonrpc": "2.0", "id": self.id}
        if self.error:
            d["error"] = self.error
        else:
            d["result"] = self.result
        return json.dumps(d)


# Method name constants
M_DISCOVER = "hal.discover_controllers"
M_CAPABILITIES = "hal.controller_capabilities"
M_LIST_FANS = "hal.list_fan_inputs"
M_LIST_PWM = "hal.list_pwm_outputs"
M_LIST_TEMPS = "hal.list_temp_sensors"
M_READ_RPM = "hal.read_rpm"
M_READ_PWM = "hal.read_pwm"
M_READ_PWM_ENABLE = "hal.read_pwm_enable"
# NOTE: raw hal.write_pwm / hal.write_pwm_enable are intentionally NOT served
# over IPC. The web layer changes fans only through channels.apply, so the
# daemon enforces min/max, emergency and identification locks in one place.
M_READ_TEMP = "hal.read_temperature"
M_READ_ALL_TEMPS = "hal.read_all_temperatures"
M_IDENTIFY_START = "fan.identify_start"
M_IDENTIFY_SWEEP = "fan.identify_sweep"
M_IDENTIFY_CONFIRM = "fan.identify_confirm"
M_IDENTIFY_CANCEL = "fan.identify_cancel"
M_EMERGENCY_ON = "safety.emergency_on"
M_EMERGENCY_OFF = "safety.emergency_off"
M_STATUS = "safety.status"
M_HEALTH = "health.ping"
M_CHANNELS_APPLY = "channels.apply"
M_LIVE = "status.live"
M_INSIGHTS = "hardware.insights"