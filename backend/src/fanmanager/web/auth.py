"""Authentication for the web API."""
from __future__ import annotations

import hashlib
import time
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

_bearer = HTTPBearer(auto_error=False)

# Default admin credentials (hashed) — username: admin, password: admin
_DEFAULT_USER = "admin"
_DEFAULT_HASH = hashlib.sha256(b"admin").hexdigest()


class AuthManager:
    def __init__(self, secret: str, algorithm: str = "HS256"):
        self._secret = secret
        self._algorithm = algorithm
        self._users: dict[str, str] = {_DEFAULT_USER: _DEFAULT_HASH}

    def verify_password(self, username: str, password: str) -> bool:
        stored = self._users.get(username)
        if not stored:
            return False
        return hashlib.sha256(password.encode()).hexdigest() == stored

    def create_token(self, username: str) -> str:
        payload = {
            "sub": username,
            "exp": datetime.now(timezone.utc) + timedelta(hours=24),
            "iat": datetime.now(timezone.utc),
        }
        return jwt.encode(payload, self._secret, algorithm=self._algorithm)

    def verify_token(self, token: str) -> str:
        try:
            payload = jwt.decode(token, self._secret, algorithms=[self._algorithm])
            return payload["sub"]
        except jwt.ExpiredSignatureError:
            raise HTTPException(status_code=401, detail="Token expired")
        except jwt.InvalidTokenError:
            raise HTTPException(status_code=401, detail="Invalid token")


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    auth: AuthManager = Depends(lambda: None),
) -> str:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    # The auth manager is injected via app state
    return credentials.credentials