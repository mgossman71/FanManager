"""fanmanager-ctrl — Privileged control daemon.

Runs as root and owns ALL sysfs hardware writes. The web process stores channel
configuration in SQLite and then calls ``channels.apply``; the daemon re-reads
the DB and reconciles hardware to match:

  auto   -> hand the output back to firmware (pwmN_enable = original, e.g. 5)
  manual -> pwmN_enable = 1, pwmN = manual set-point clamped to [min, max]
  curve  -> managed by the CurveEngine every 2 s

Safety invariants enforced here (not in the web layer):
  * every write is clamped to the channel's min PWM,
  * nothing but the safety engine writes while emergency cooling is latched,
  * nothing but the wizard writes an output that is being identified,
  * every output the daemon put into manual is restored on stop (and by the
    ExecStopPost hook if the daemon dies -- see fanmanager.ctrl.restore).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Optional

from fanmanager.ctrl.channels import ChannelConfig, load_channel_configs
from fanmanager.hal.driver_modes import driver_map, is_auto, restore_candidates, write_restore
from fanmanager.ctrl.curve_engine import CurveEngine
from fanmanager.ctrl.identification import IdentificationManager
from fanmanager.ctrl.insights import collect_insights
from fanmanager.ctrl.safety import SafetyEngine
from fanmanager.hal.base import HardwareBackend
from fanmanager.ipc.protocol import (
    DEFAULT_SOCKET, JsonRpcRequest, JsonRpcResponse,
    M_DISCOVER, M_CAPABILITIES, M_LIST_FANS, M_LIST_PWM, M_LIST_TEMPS,
    M_READ_RPM, M_READ_PWM, M_READ_PWM_ENABLE,
    M_READ_TEMP, M_READ_ALL_TEMPS, M_IDENTIFY_START, M_IDENTIFY_SWEEP,
    M_IDENTIFY_CONFIRM, M_IDENTIFY_CANCEL, M_EMERGENCY_ON, M_EMERGENCY_OFF,
    M_STATUS, M_HEALTH, M_CHANNELS_APPLY, M_LIVE, M_INSIGHTS,
)
from fanmanager.ipc.server import IpcServer

logger = logging.getLogger("fanmanager.ctrl")

Key = tuple[str, str]


class ControlDaemon:
    def __init__(self, backend: HardwareBackend, socket_path: str = DEFAULT_SOCKET,
                 db_path: str = "/var/lib/fanmanager/fanmanager.db", sim_mode: bool = False,
                 curve_interval: float = 2.0, safety_interval: float = 2.0):
        self.backend = backend
        self.socket_path = socket_path
        self.db_path = db_path
        self.sim_mode = sim_mode
        self.running = False
        self.started_at = time.time()
        self._lock = asyncio.Lock()
        self._channels: dict[str, ChannelConfig] = {}
        # Outputs this daemon has put into manual -> firmware modes to try on restore.
        self._touched: dict[Key, list[int]] = {}
        self._tasks: list[asyncio.Task] = []
        self._server: Optional[IpcServer] = None
        self._curve_interval = curve_interval

        self.safety = SafetyEngine(
            backend,
            before_emergency=self._before_emergency,
            after_clear=self.apply_channels,
            poll_interval=safety_interval,
            has_control=lambda: bool(self._touched) or bool(self.curve_engine.managed_ids()),
        )
        self.identification = IdentificationManager(
            backend,
            on_finish=self.apply_channels,
            can_start=lambda: "Emergency cooling is active" if self.safety.emergency_active else None,
        )
        self.curve_engine = CurveEngine(
            backend, writer=self.write_manual,
            paused=lambda: self.safety.emergency_active,
            blocked=self.identification.is_active,
            interval=curve_interval,
        )

    # ------------------------------------------------------------------ life

    async def start(self, serve: bool = True) -> None:
        self.running = True
        await self.apply_channels()
        if serve:
            os.makedirs(os.path.dirname(self.socket_path), exist_ok=True)
            if os.path.exists(self.socket_path):
                os.unlink(self.socket_path)
            self._server = IpcServer(self.socket_path, self._handle_method)
            await self._server.start()
            logger.info("Control daemon started on %s", self.socket_path)
        self._tasks = [
            asyncio.create_task(self._curve_loop()),
            asyncio.create_task(self.safety.run()),
        ]

    async def stop(self) -> None:
        self.running = False
        self.safety.stop()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        if self._server:
            await self._server.stop()
        await self.identification.cancel_all(notify=False)
        await self.restore_all()
        logger.info("Control daemon stopped")

    async def _curve_loop(self) -> None:
        while self.running:
            try:
                async with self._lock:
                    await self.curve_engine.evaluate_all()
            except Exception:
                logger.exception("Curve loop error")
            await asyncio.sleep(self._curve_interval)

    # ------------------------------------------------------------- writing

    async def write_manual(self, ch: ChannelConfig, pct: float) -> bool:
        """The single path for daemon-initiated PWM writes. Returns False if a
        safety lock prevented the write."""
        if self.safety.emergency_active or self.identification.is_active(ch.key):
            return False
        floor = max(0.0, min(100.0, ch.min_pwm_pct))
        pct = max(floor, min(100.0, pct))
        self._touched.setdefault(ch.key, ch.restore_candidates())
        if await self.backend.read_pwm_enable(ch.controller_id, ch.pwm_attr) != 1:
            # Switch to manual *before* writing the duty cycle: nct67xx ignores
            # pwmN while in SmartFan mode.
            await self.backend.write_pwm_enable(ch.controller_id, ch.pwm_attr, 1)
        await self.backend.write_pwm(ch.controller_id, ch.pwm_attr, pct)
        return True

    async def _release(self, ch: ChannelConfig) -> None:
        """Hand a channel back to firmware control if we (or a crash) left it
        in manual / full-speed."""
        enable = await self.backend.read_pwm_enable(ch.controller_id, ch.pwm_attr)
        touched = ch.key in self._touched
        candidates = self._touched.pop(ch.key, None) or ch.restore_candidates()
        if (touched or not is_auto(ch.driver, enable)) and enable not in candidates[:1]:
            mode = await write_restore(self.backend, ch.controller_id, ch.pwm_attr, candidates)
            if mode is not None:
                logger.info("Restored %s to firmware mode %d", ch.pwm_attr, mode)

    # ----------------------------------------------------------- reconcile

    async def apply_channels(self) -> dict:
        """Re-read channel config from the DB and make hardware match it."""
        drivers = await driver_map(self.backend)
        configs = await asyncio.to_thread(load_channel_configs, self.db_path, drivers)
        async with self._lock:
            self._channels = {c.id: c for c in configs}
            curve_chs = [c for c in configs if c.control_mode == "curve" and c.curve
                         and c.controller_id in drivers]
            self.curve_engine.set_channels(curve_chs)
            summary = {"auto": 0, "manual": 0, "curve": len(curve_chs), "deferred": False}
            if self.safety.emergency_active:
                summary["deferred"] = True   # applied when emergency clears
                return summary

            keys = set()
            for c in configs:
                keys.add(c.key)
                if c.controller_id not in drivers:
                    # Its chip is gone (driver swapped / module unloaded): nothing to drive.
                    summary.setdefault("missing", 0)
                    summary["missing"] += 1
                    continue
                if self.identification.is_active(c.key):
                    continue
                try:
                    if c.control_mode == "manual":
                        pct = c.manual_pwm_pct
                        if pct is None:
                            pct = (await self.backend.read_pwm(c.controller_id, c.pwm_attr)).value_pct
                        await self.write_manual(c, c.clamp(pct))
                        summary["manual"] += 1
                    elif c.control_mode == "curve" and c.curve:
                        pass  # evaluated below / by the loop
                    else:
                        if c.control_mode == "curve":
                            logger.warning("Channel %s is in curve mode with no curve; using firmware auto", c.id)
                        await self._release(c)
                        summary["auto"] += 1
                except Exception:
                    logger.exception("Failed to apply channel %s (%s)", c.id, c.pwm_attr)

            # Outputs we touched whose channel no longer exists.
            for key in [k for k in self._touched if k not in keys]:
                sid, attr = key
                try:
                    await write_restore(self.backend, sid, attr, self._touched.pop(key))
                except Exception:
                    logger.exception("Failed to restore orphaned %s", attr)

            # Respond immediately rather than waiting for the next tick.
            await self.curve_engine.evaluate_all()
        logger.info("Applied channels: %s", summary)
        return summary

    async def restore_all(self) -> None:
        """Return every output we control to firmware. Used on stop."""
        if self.safety.emergency_active:
            await self.safety.restore_snapshot()
        configs = list(self._channels.values())
        drivers: dict[str, str] = {}
        try:
            drivers = await driver_map(self.backend)
            if not configs:
                configs = await asyncio.to_thread(load_channel_configs, self.db_path, drivers)
        except Exception:
            logger.exception("Could not read channels for restore")
        by_key = {c.key: c for c in configs}
        keys = set(self._touched) | {c.key for c in configs if c.control_mode != "auto"}
        for key in [k for k in keys if k[0] in drivers or not drivers]:
            sid, attr = key
            candidates = self._touched.get(key) or (
                by_key[key].restore_candidates() if key in by_key
                else restore_candidates(drivers.get(sid, "")))
            try:
                mode = await write_restore(self.backend, sid, attr, candidates)
                if mode is not None:
                    logger.info("Restored %s to firmware mode %d", attr, mode)
            except Exception:
                logger.exception("Failed to restore %s", attr)
        self._touched.clear()

    async def _before_emergency(self) -> None:
        # The wizard must not restore an output underneath emergency cooling.
        await self.identification.cancel_all(notify=False)

    # ---------------------------------------------------------------- live

    async def live_status(self) -> dict:
        controllers = []
        temps = []
        for ctrl in await self.backend.discover_controllers():
            entry = {"stable_id": ctrl.stable_id, "name": ctrl.name, "fans": [], "pwms": []}
            try:
                for f in await self.backend.list_fan_inputs(ctrl.stable_id):
                    r = await self.backend.read_rpm(ctrl.stable_id, f.attr)
                    entry["fans"].append({"attr": f.attr, "label": f.label,
                                          "rpm": r.value if r else None})
                for p in await self.backend.list_pwm_outputs(ctrl.stable_id):
                    r = await self.backend.read_pwm(ctrl.stable_id, p.attr)
                    entry["pwms"].append({"attr": p.attr, "pct": r.value_pct,
                                          "raw": r.raw_value, "enable": r.enable_mode})
                for t in await self.backend.read_all_temperatures(ctrl.stable_id):
                    d = vars(t).copy()
                    d["category"] = t.category.value
                    d["controller_name"] = ctrl.name
                    temps.append(d)
            except Exception:
                logger.exception("live status read failed for %s", ctrl.name)
            if entry["fans"] or entry["pwms"]:
                controllers.append(entry)
        return {
            "controllers": controllers,
            "temps": temps,
            "safety": {**self.safety.status(),
                       "cpu_sensor_found": any(t["category"] in ("cpu", "core")
                                               and 1000 <= t["mdeg"] <= 125000 for t in temps)},
            "curves": self.curve_engine.status(),
            "identification": self.identification.active_sessions(),
        }

    # ----------------------------------------------------------------- IPC

    async def _handle_method(self, req: JsonRpcRequest) -> JsonRpcResponse:
        try:
            result = await self._dispatch(req.method, req.params)
            return JsonRpcResponse.ok(req.id, result)
        except (ValueError, KeyError) as e:
            logger.warning("IPC %s rejected: %s", req.method, e)
            return JsonRpcResponse.err(req.id, -32602, str(e))
        except Exception as e:
            logger.exception("IPC error handling %s", req.method)
            return JsonRpcResponse.err(req.id, -32603, str(e))

    async def _dispatch(self, method: str, params: dict) -> object:
        b = self.backend
        if method == M_HEALTH:
            return {"status": "ok", "uptime": time.time() - self.started_at}
        if method == M_DISCOVER:
            return [vars(c) for c in await b.discover_controllers()]
        if method == M_CAPABILITIES:
            return vars(await b.controller_capabilities(params["stable_id"]))
        if method == M_LIST_FANS:
            return [vars(f) for f in await b.list_fan_inputs(params["stable_id"])]
        if method == M_LIST_PWM:
            return [vars(p) for p in await b.list_pwm_outputs(params["stable_id"])]
        if method == M_LIST_TEMPS:
            return [vars(t) for t in await b.list_temp_sensors(params["stable_id"])]
        if method == M_READ_RPM:
            r = await b.read_rpm(params["stable_id"], params["attr"])
            return vars(r) if r else None
        if method == M_READ_PWM:
            return vars(await b.read_pwm(params["stable_id"], params["attr"]))
        if method == M_READ_PWM_ENABLE:
            return await b.read_pwm_enable(params["stable_id"], params["attr"])
        if method == M_READ_TEMP:
            r = await b.read_temperature(params["stable_id"], params["attr"])
            return vars(r) if r else None
        if method == M_READ_ALL_TEMPS:
            return [vars(t) for t in await b.read_all_temperatures(params["stable_id"])]
        if method == M_CHANNELS_APPLY:
            return await self.apply_channels()
        if method == M_LIVE:
            return await self.live_status()
        if method == M_INSIGHTS:
            return await collect_insights(b)
        if method == M_IDENTIFY_START:
            return await self.identification.start(params)
        if method == M_IDENTIFY_SWEEP:
            return await self.identification.sweep(params)
        if method == M_IDENTIFY_CONFIRM:
            return await self.identification.confirm(params)
        if method == M_IDENTIFY_CANCEL:
            return await self.identification.cancel(params)
        if method == M_EMERGENCY_ON:
            await self.safety.activate_emergency(params.get("reason", "manual (web UI)"))
            return {"ok": True}
        if method == M_EMERGENCY_OFF:
            await self.safety.deactivate_emergency()
            return {"ok": True}
        if method == M_STATUS:
            return {**self.safety.status(),
                    "cpu_sensor_found": await self.safety.cpu_sensor_found()}
        raise ValueError(f"Unknown method: {method}")
