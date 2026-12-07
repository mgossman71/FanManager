"""WebSocket live-update connection tests.

Regression guard: under `from __future__ import annotations`, the handler's
`websocket: WebSocket` annotation must resolve or FastAPI 403s every upgrade.
Also: the socket now requires a valid JWT (?token=), like the REST API.
"""
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from fanmanager.web.app import create_app
from fanmanager.web.auth import hash_password
from fanmanager.web.config import Settings


def _app(tmp_path):
    return create_app(Settings(
        db_path=str(tmp_path / "t.db"), ctrl_socket=str(tmp_path / "ctrl.sock"), port=0,
        jwt_secret="w" * 64, admin_password_hash=hash_password("pw-for-tests"),
        static_dir="/nonexistent",
    ))


def test_websocket_streams_with_token(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        token = client.post("/api/v1/auth/login",
                            json={"username": "admin", "password": "pw-for-tests"}).json()["token"]
        with client.websocket_connect(f"/api/v1/ws?token={token}") as ws:
            data = ws.receive_json()
            assert {"fans", "temps", "status", "rpms"} <= set(data)


def test_websocket_rejects_missing_token(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/api/v1/ws") as ws:
                ws.receive_json()
        assert exc.value.code == 4401
