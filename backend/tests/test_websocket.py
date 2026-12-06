"""WebSocket live-update connection tests.

Regression guard: under `from __future__ import annotations`, the websocket
handler's `websocket: WebSocket` annotation is a postponed string. When
`WebSocket` was only imported *inside* create_app, FastAPI could not resolve the
forward reference and treated the parameter as a required query arg, rejecting
every upgrade with HTTP 403 before accept(). This test asserts the socket
connects and delivers a frame.
"""
from starlette.testclient import TestClient

from fanmanager.web.app import create_app
from fanmanager.web.config import Settings


def test_websocket_connects_and_streams(tmp_path):
    settings = Settings(
        db_path=str(tmp_path / "t.db"),
        ctrl_socket=str(tmp_path / "ctrl.sock"),
        port=0,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        with client.websocket_connect("/api/v1/ws") as ws:
            data = ws.receive_json()
            assert {"fans", "temps", "status"} <= set(data)
