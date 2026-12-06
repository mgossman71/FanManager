"""JSON-RPC 2.0 server over Unix domain socket."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Awaitable, Callable

from fanmanager.ipc.protocol import JsonRpcRequest, JsonRpcResponse

logger = logging.getLogger(__name__)

Handler = Callable[[JsonRpcRequest], Awaitable[JsonRpcResponse]]


class IpcServer:
    def __init__(self, socket_path: str, handler: Handler):
        self._path = socket_path
        self._handler = handler
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_unix_server(
            self._handle_client, path=self._path
        )
        # Allow the unprivileged web user (shared group) to connect to the socket.
        try:
            os.chmod(self._path, 0o660)
        except OSError:
            logger.warning("Could not set IPC socket permissions on %s", self._path)
        logger.info("IPC server listening on %s", self._path)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    async def _handle_client(self, reader: asyncio.StreamReader,
                              writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername") or "unknown"
        logger.debug("IPC client connected: %s", peer)
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                try:
                    import json
                    data = json.loads(line.decode())
                    req = JsonRpcRequest(
                        method=data["method"],
                        params=data.get("params", {}),
                        id=data.get("id", 0),
                    )
                    resp = await self._handler(req)
                except (json.JSONDecodeError, KeyError) as e:
                    resp = JsonRpcResponse.err(0, -32700, f"Parse error: {e}")
                writer.write((resp.to_json() + "\n").encode())
                await writer.drain()
        except asyncio.CancelledError:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            logger.debug("IPC client disconnected: %s", peer)