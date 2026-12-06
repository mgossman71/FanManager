"""Async Unix-socket JSON-RPC client for web→ctrl communication."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional

from fanmanager.ipc.protocol import DEFAULT_SOCKET, JsonRpcRequest, JsonRpcResponse

logger = logging.getLogger(__name__)


class CtrlClient:
    """Connects to the fanmanager-ctrl daemon over a Unix domain socket."""

    def __init__(self, socket_path: str = DEFAULT_SOCKET):
        self._path = socket_path
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._lock = asyncio.Lock()
        self._next_id = 1

    async def connect(self) -> None:
        self._reader, self._writer = await asyncio.open_unix_connection(self._path)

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

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if not self._reader or not self._writer:
            await self.connect()
        async with self._lock:
            req = JsonRpcRequest(method=method, params=params or {}, id=self._next_id)
            self._next_id += 1
            payload = req.to_json() + "\n"
            assert self._writer is not None
            self._writer.write(payload.encode())
            await self._writer.drain()
            assert self._reader is not None
            line = await self._reader.readline()
            if not line:
                raise ConnectionError("Control daemon disconnected")
            resp = JsonRpcResponse.parse(line.decode())
            if resp.error:
                raise RuntimeError(f"IPC error [{resp.error['code']}]: {resp.error['message']}")
            return resp.result