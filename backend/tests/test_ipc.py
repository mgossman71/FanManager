"""Real Unix-socket IPC: the web client must survive a ctrl daemon restart."""
import os
import tempfile

import pytest

from fanmanager.ipc.client import CtrlClient, CtrlError, CtrlUnavailable
from fanmanager.ipc.protocol import JsonRpcResponse
from fanmanager.ipc.server import IpcServer


async def _handler(req):
    if req.method == "boom":
        return JsonRpcResponse.err(req.id, -32602, "nope")
    return JsonRpcResponse.ok(req.id, {"method": req.method})


@pytest.fixture
def sock():
    # macOS caps AF_UNIX paths at 104 bytes; pytest's tmp_path is too long.
    d = tempfile.mkdtemp(prefix="fm", dir="/tmp")
    path = os.path.join(d, "c.sock")
    yield path
    if os.path.exists(path):
        os.unlink(path)
    os.rmdir(d)


async def test_reconnects_after_daemon_restart(sock):
    server = IpcServer(sock, _handler)
    await server.start()
    client = CtrlClient(sock, timeout=2)
    assert (await client.call("a"))["method"] == "a"

    await server.stop()           # ctrl restarts...
    if os.path.exists(sock):
        os.unlink(sock)
    server = IpcServer(sock, _handler)
    await server.start()

    assert (await client.call("b"))["method"] == "b"   # ...web just carries on
    await client.disconnect()
    await server.stop()


async def test_unavailable_when_daemon_down(sock):
    client = CtrlClient(sock, timeout=1)
    with pytest.raises(CtrlUnavailable):
        await client.call("a")


async def test_daemon_errors_are_typed(sock):
    server = IpcServer(sock, _handler)
    await server.start()
    client = CtrlClient(sock, timeout=2)
    with pytest.raises(CtrlError) as exc:
        await client.call("boom")
    assert exc.value.code == -32602
    await client.disconnect()
    await server.stop()
