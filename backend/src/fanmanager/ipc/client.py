"""Async Unix-socket JSON-RPC client for web→ctrl communication."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from fanmanager.ipc.protocol import DEFAULT_SOCKET, JsonRpcRequest, JsonRpcResponse

logger = logging.getLogger(__name__)


class CtrlUnavailable(ConnectionError):
    """The control daemon could not be reached."""


class CtrlError(RuntimeError):
    """The control daemon answered with a JSON-RPC error."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class CtrlClient:
    """Connects to the fanmanager-ctrl daemon over a Unix domain socket.

    One connection, one in-flight request at a time (the lock). If the daemon
    restarts, the next call transparently reconnects and retries once, so the
    web service never needs restarting alongside ctrl.
    """

    def __init__(self, socket_path: str = DEFAULT_SOCKET, timeout: float = 10.0):
        self._path = socket_path
        self._timeout = timeout
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._lock = asyncio.Lock()
        self._next_id = 1

    async def connect(self) -> None:
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_unix_connection(self._path), self._timeout)

    async def disconnect(self) -> None:
        if self._writer:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except Exception:
                pass
        self._reader = None
        self._writer = None

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def _roundtrip(self, payload: bytes) -> bytes:
        if not self.connected:
            await self.connect()
        assert self._writer is not None and self._reader is not None
        self._writer.write(payload)
        await self._writer.drain()
        line = await asyncio.wait_for(self._reader.readline(), self._timeout)
        if not line:
            raise ConnectionError("Control daemon closed the connection")
        return line

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        async with self._lock:
            req = JsonRpcRequest(method=method, params=params or {}, id=self._next_id)
            self._next_id += 1
            payload = (req.to_json() + "\n").encode()
            line: Optional[bytes] = None
            last_exc: Optional[BaseException] = None
            for attempt in (1, 2):
                try:
                    line = await self._roundtrip(payload)
                    break
                except (OSError, ConnectionError, asyncio.TimeoutError,
                        asyncio.IncompleteReadError) as e:
                    # A timed-out stream may deliver a stale reply later, so it
                    # is never reused: always drop and reconnect.
                    last_exc = e
                    await self.disconnect()
                    if isinstance(e, asyncio.TimeoutError):
                        break  # request may have been executed; don't resend
                    if attempt == 1:
                        logger.info("ctrl IPC %s failed (%s); reconnecting", method, e)
            if line is None:
                raise CtrlUnavailable(f"Control daemon unavailable: {last_exc}")
        resp = JsonRpcResponse.parse(line.decode())
        if resp.error:
            raise CtrlError(resp.error.get("code", -32603), resp.error.get("message", ""))
        return resp.result
