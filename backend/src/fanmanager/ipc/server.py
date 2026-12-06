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
        self._writers: set[asyncio.StreamWriter] = set()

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
        """Stop accepting and drop live clients. Since Python 3.12,
        Server.wait_closed() waits for every connection to finish -- and the
        web process keeps one open forever -- so close them ourselves and bound
        the wait. Otherwise daemon shutdown (and the fan restore that follows
        it) would hang until systemd SIGKILLs us."""
        if self._server:
            self._server.close()
            for w in list(self._writers):
                w.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), 3)
            except asyncio.TimeoutError:
                logger.warning("IPC server did not close cleanly")

    async def _handle_client(self, reader: asyncio.StreamReader,
                              writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername") or "unknown"
        logger.debug("IPC client connected: %s", peer)
        self._writers.add(writer)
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
        except (ConnectionError, OSError):
            pass
        finally:
            self._writers.discard(writer)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            logger.debug("IPC client disconnected: %s", peer)