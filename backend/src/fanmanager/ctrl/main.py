"""fanmanager-ctrl — Privileged control daemon.
Runs as root. Handles ALL sysfs hardware I/O. Serves JSON-RPC over Unix socket.
Runs the fan curve evaluation loop and safety engine.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
import time
from pathlib import Path

from fanmanager.hal.base import HardwareBackend
from fanmanager.hal.hwmon.backend import HwmonBackend
from fanmanager.hal.simulation.backend import SimulationBackend
from fanmanager.ipc.protocol import (
    DEFAULT_SOCKET, JsonRpcRequest, JsonRpcResponse,
    M_DISCOVER, M_CAPABILITIES, M_LIST_FANS, M_LIST_PWM, M_LIST_TEMPS,
    M_READ_RPM, M_READ_PWM, M_READ_PWM_ENABLE, M_WRITE_PWM, M_WRITE_PWM_ENABLE,
    M_READ_TEMP, M_READ_ALL_TEMPS, M_IDENTIFY_START, M_IDENTIFY_SWEEP,
    M_IDENTIFY_CONFIRM, M_IDENTIFY_CANCEL, M_EMERGENCY_ON, M_EMERGENCY_OFF,
    M_STATUS, M_HEALTH,
)
from fanmanager.ctrl.curve_engine import CurveEngine
from fanmanager.ctrl.safety import SafetyEngine
from fanmanager.ctrl.identification import IdentificationManager
from fanmanager.ipc.server import IpcServer

logger = logging.getLogger("fanmanager.ctrl")


class ControlDaemon:
    def __init__(self, backend: HardwareBackend, socket_path: str = DEFAULT_SOCKET,
                 db_path: str = "/var/lib/fanmanager/fanmanager.db", sim_mode: bool = False):
        self.backend = backend
        self.socket_path = socket_path
        self.db_path = db_path
        self.sim_mode = sim_mode
        self.running = False
        self.curve_engine = CurveEngine(backend)
        self.safety = SafetyEngine(backend)
        self.identification = IdentificationManager(backend)
        self._server: IpcServer | None = None

    async def start(self) -> None:
        self.running = True
        os.makedirs(os.path.dirname(self.socket_path), exist_ok=True)
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)

        # Load persisted fan config into curve engine
        await self.curve_engine.load_channels(self.db_path)
        await self.safety.load_channels(self.db_path)

        self._server = IpcServer(self.socket_path, self._handle_method)
        await self._server.start()
        logger.info("Control daemon started on %s", self.socket_path)

        # Start background tasks
        asyncio.create_task(self.curve_engine.run())
        asyncio.create_task(self.safety.run())

    async def stop(self) -> None:
        self.running = False
        self.curve_engine.stop()
        self.safety.stop()
        # Restore original PWM modes for channels we were controlling
        await self.safety.restore_all()
        if self._server:
            await self._server.stop()
        logger.info("Control daemon stopped")

    async def _handle_method(self, req: JsonRpcRequest) -> JsonRpcResponse:
        try:
            result = await self._dispatch(req.method, req.params)
            return JsonRpcResponse.ok(req.id, result)
        except Exception as e:
            logger.exception("IPC error handling %s", req.method)
            return JsonRpcResponse.err(req.id, -32603, str(e))

    async def _dispatch(self, method: str, params: dict) -> object:
        if method == M_HEALTH:
            return {"status": "ok", "uptime": time.time()}
        if method == M_DISCOVER:
            controllers = await self.backend.discover_controllers()
            return [vars(c) for c in controllers]
        if method == M_CAPABILITIES:
            caps = await self.backend.controller_capabilities(params["stable_id"])
            return vars(caps)
        if method == M_LIST_FANS:
            fans = await self.backend.list_fan_inputs(params["stable_id"])
            return [vars(f) for f in fans]
        if method == M_LIST_PWM:
            pwms = await self.backend.list_pwm_outputs(params["stable_id"])
            return [vars(p) for p in pwms]
        if method == M_LIST_TEMPS:
            temps = await self.backend.list_temp_sensors(params["stable_id"])
            return [vars(t) for t in temps]
        if method == M_READ_RPM:
            r = await self.backend.read_rpm(params["stable_id"], params["attr"])
            return vars(r) if r else None
        if method == M_READ_PWM:
            r = await self.backend.read_pwm(params["stable_id"], params["attr"])
            return vars(r)
        if method == M_READ_PWM_ENABLE:
            return await self.backend.read_pwm_enable(params["stable_id"], params["attr"])
        if method == M_WRITE_PWM:
            await self.backend.write_pwm(params["stable_id"], params["attr"], params["value_pct"])
            return {"ok": True}
        if method == M_WRITE_PWM_ENABLE:
            await self.backend.write_pwm_enable(params["stable_id"], params["attr"], params["mode"])
            return {"ok": True}
        if method == M_READ_TEMP:
            r = await self.backend.read_temperature(params["stable_id"], params["attr"])
            return vars(r) if r else None
        if method == M_READ_ALL_TEMPS:
            temps = await self.backend.read_all_temperatures(params["stable_id"])
            return [vars(t) for t in temps]
        if method == M_IDENTIFY_START:
            return await self.identification.start(params)
        if method == M_IDENTIFY_SWEEP:
            return await self.identification.sweep(params)
        if method == M_IDENTIFY_CONFIRM:
            return await self.identification.confirm(params)
        if method == M_IDENTIFY_CANCEL:
            return await self.identification.cancel(params)
        if method == M_EMERGENCY_ON:
            await self.safety.activate_emergency()
            return {"ok": True}
        if method == M_EMERGENCY_OFF:
            await self.safety.deactivate_emergency()
            return {"ok": True}
        if method == M_STATUS:
            return self.safety.status()
        raise ValueError(f"Unknown method: {method}")