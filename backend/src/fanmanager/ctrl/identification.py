"""Fan identification wizard — temporarily adjusts PWM so user can observe fans.
Auto-restores original settings after timeout or cancellation.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass

from fanmanager.hal.base import HardwareBackend

logger = logging.getLogger(__name__)

AUTO_RESTORE_SECONDS = 120  # Force restore after 2 minutes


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


class IdentificationManager:
    def __init__(self, backend: HardwareBackend):
        self._backend = backend
        self._sessions: dict[str, IdentificationSession] = {}

    async def start(self, params: dict) -> dict:
        controller_id = params["controller_id"]
        pwm_attr = params["pwm_attr"]
        test_pwm = params.get("test_pwm_pct", 50.0)

        original_pwm = await self._backend.read_pwm(controller_id, pwm_attr)
        original_enable = await self._backend.read_pwm_enable(controller_id, pwm_attr)

        session = IdentificationSession(
            session_id=str(uuid.uuid4()),
            controller_id=controller_id,
            pwm_attr=pwm_attr,
            original_pwm=original_pwm.raw_value,
            original_enable=original_enable,
            test_pwm_pct=test_pwm,
            started_at=time.time(),
            expires_at=time.time() + AUTO_RESTORE_SECONDS,
        )

        # Switch to manual mode and set test PWM
        await self._backend.write_pwm_enable(controller_id, pwm_attr, 1)
        await self._backend.write_pwm(controller_id, pwm_attr, test_pwm)

        self._sessions[session.session_id] = session
        logger.info("Identification started: session=%s pwm=%s at %.0f%%",
                    session.session_id, pwm_attr, test_pwm)

        # Schedule auto-restore
        asyncio.create_task(self._auto_restore(session.session_id))

        return {
            "session_id": session.session_id,
            "original_pwm": original_pwm.raw_value,
            "original_enable": original_enable,
            "test_pwm_pct": test_pwm,
            "expires_in": AUTO_RESTORE_SECONDS,
        }

    async def sweep(self, params: dict) -> dict:
        sid = params["session_id"]
        new_pct = params["test_pwm_pct"]
        session = self._sessions.get(sid)
        if not session or session.status != "testing":
            raise ValueError(f"Session {sid} not active")
        await self._backend.write_pwm(session.controller_id, session.pwm_attr, new_pct)
        session.test_pwm_pct = new_pct
        return {"ok": True, "current_pwm_pct": new_pct}

    async def confirm(self, params: dict) -> dict:
        sid = params["session_id"]
        session = self._sessions.get(sid)
        if not session:
            raise ValueError(f"Session {sid} not found")
        session.status = "confirmed"
        # Leave the PWM in place (user confirmed this channel works)
        # The web layer will save the config
        logger.info("Identification confirmed: session=%s", sid)
        return {"ok": True, "session_id": sid}

    async def cancel(self, params: dict) -> dict:
        sid = params["session_id"]
        session = self._sessions.get(sid)
        if not session:
            raise ValueError(f"Session {sid} not found")
        await self._restore_session(session)
        session.status = "cancelled"
        return {"ok": True, "restored": True}

    async def _auto_restore(self, sid: str) -> None:
        await asyncio.sleep(AUTO_RESTORE_SECONDS + 1)
        session = self._sessions.get(sid)
        if session and session.status == "testing":
            logger.warning("Auto-restoring identification session %s (expired)", sid)
            await self._restore_session(session)
            session.status = "expired"

    async def _restore_session(self, session: IdentificationSession) -> None:
        try:
            await self._backend.write_pwm(
                session.controller_id, session.pwm_attr,
                self._backend.raw_to_pct(session.original_pwm)
            )
            await self._backend.write_pwm_enable(
                session.controller_id, session.pwm_attr, session.original_enable
            )
        except Exception:
            logger.exception("Failed to restore session %s", session.session_id)