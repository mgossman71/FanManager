"""Fan identification wizard — temporarily drives one PWM output so the user can
see which fan / RPM input responds. Always auto-restores: on cancel, on confirm,
on timeout and on daemon shutdown. While a session is active the curve engine
and manual reconciliation leave that output alone.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

from fanmanager.hal.base import HardwareBackend

logger = logging.getLogger(__name__)

AUTO_RESTORE_SECONDS = 120
MIN_TEST_PWM_PCT = 15.0   # enough to see an RPM change without stalling a CPU fan for long


async def _noop() -> None:
    return None


@dataclass
class IdentificationSession:
    session_id: str
    controller_id: str
    pwm_attr: str
    original_pwm: int
    original_enable: int
    test_pwm_pct: float
    started_at: float
    expires_at: float
    status: str = "testing"  # testing | confirmed | cancelled | expired

    @property
    def key(self) -> tuple[str, str]:
        return (self.controller_id, self.pwm_attr)


class IdentificationManager:
    def __init__(self, backend: HardwareBackend,
                 on_finish: Callable[[], Awaitable[None]] = _noop,
                 can_start: Callable[[], Optional[str]] = lambda: None,
                 timeout: float = AUTO_RESTORE_SECONDS):
        self._backend = backend
        self._on_finish = on_finish
        self._can_start = can_start
        self._timeout = timeout
        self._sessions: dict[str, IdentificationSession] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    @staticmethod
    def _clamp(pct: float) -> float:
        return max(MIN_TEST_PWM_PCT, min(100.0, float(pct)))

    def active_keys(self) -> set[tuple[str, str]]:
        return {s.key for s in self._sessions.values() if s.status == "testing"}

    def is_active(self, key: tuple[str, str]) -> bool:
        return key in self.active_keys()

    def active_sessions(self) -> list[dict]:
        now = time.time()
        return [
            {"session_id": s.session_id, "controller_id": s.controller_id,
             "pwm_attr": s.pwm_attr, "test_pwm_pct": s.test_pwm_pct,
             "expires_in": max(0, round(s.expires_at - now))}
            for s in self._sessions.values() if s.status == "testing"
        ]

    async def start(self, params: dict) -> dict:
        reason = self._can_start()
        if reason:
            raise ValueError(reason)
        controller_id = params["controller_id"]
        pwm_attr = params["pwm_attr"]
        if self.is_active((controller_id, pwm_attr)):
            raise ValueError(f"{pwm_attr} is already being identified")
        test_pwm = self._clamp(params.get("test_pwm_pct", 100.0))

        original = await self._backend.read_pwm(controller_id, pwm_attr)
        now = time.time()
        session = IdentificationSession(
            session_id=str(uuid.uuid4()), controller_id=controller_id, pwm_attr=pwm_attr,
            original_pwm=original.raw_value, original_enable=original.enable_mode,
            test_pwm_pct=test_pwm, started_at=now, expires_at=now + self._timeout,
        )
        self._sessions[session.session_id] = session
        # enable=1 first: nct67xx ignores pwmN writes while in SmartFan mode.
        await self._backend.write_pwm_enable(controller_id, pwm_attr, 1)
        await self._backend.write_pwm(controller_id, pwm_attr, test_pwm)
        logger.info("Identification started: %s at %.0f%% (session %s)",
                    pwm_attr, test_pwm, session.session_id)
        self._tasks[session.session_id] = asyncio.create_task(
            self._auto_restore(session.session_id))
        return {
            "session_id": session.session_id,
            "original_pwm": original.raw_value,
            "original_enable": original.enable_mode,
            "test_pwm_pct": test_pwm,
            "expires_in": self._timeout,
        }

    def _get_active(self, sid: str) -> IdentificationSession:
        session = self._sessions.get(sid)
        if not session or session.status != "testing":
            raise ValueError(f"Session {sid} not active")
        return session

    async def sweep(self, params: dict) -> dict:
        session = self._get_active(params["session_id"])
        pct = self._clamp(params["test_pwm_pct"])
        await self._backend.write_pwm(session.controller_id, session.pwm_attr, pct)
        session.test_pwm_pct = pct
        return {"ok": True, "current_pwm_pct": pct}

    async def confirm(self, params: dict) -> dict:
        # Confirming saves metadata (done by the web layer); the fan itself goes
        # back to whatever mode its channel is configured for.
        await self._finish(params["session_id"], "confirmed")
        return {"ok": True, "session_id": params["session_id"], "restored": True}

    async def cancel(self, params: dict) -> dict:
        await self._finish(params["session_id"], "cancelled")
        return {"ok": True, "restored": True}

    async def cancel_all(self, notify: bool = True) -> None:
        for sid in [s.session_id for s in self._sessions.values() if s.status == "testing"]:
            await self._finish(sid, "cancelled", notify=False)
        if notify:
            await self._on_finish()

    async def _finish(self, sid: str, status: str, notify: bool = True) -> None:
        session = self._get_active(sid)
        session.status = status
        task = self._tasks.pop(sid, None)
        if task and task is not asyncio.current_task():
            task.cancel()
        await self._restore_session(session)
        logger.info("Identification %s: %s (session %s)", status, session.pwm_attr, sid)
        if notify:
            await self._on_finish()

    async def _auto_restore(self, sid: str) -> None:
        await asyncio.sleep(self._timeout)
        session = self._sessions.get(sid)
        if session and session.status == "testing":
            logger.warning("Identification session %s expired; restoring", sid)
            self._tasks.pop(sid, None)
            await self._finish(sid, "expired")

    async def _restore_session(self, session: IdentificationSession) -> None:
        try:
            # Put the duty cycle back first (we are still in manual), then the
            # mode, so handing back to SmartFan doesn't start from the test speed.
            await self._backend.write_pwm(
                session.controller_id, session.pwm_attr,
                self._backend.raw_to_pct(session.original_pwm))
            await self._backend.write_pwm_enable(
                session.controller_id, session.pwm_attr, session.original_enable)
        except Exception:
            logger.exception("Failed to restore session %s; falling back to firmware auto",
                             session.session_id)
            from fanmanager.hal.driver_modes import driver_map, restore_candidates, write_restore
            drivers = await driver_map(self._backend)
            await write_restore(self._backend, session.controller_id, session.pwm_attr,
                                restore_candidates(drivers.get(session.controller_id, ""),
                                                   session.original_enable))
