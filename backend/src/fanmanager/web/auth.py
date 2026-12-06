"""Authentication for the web API.

Single admin account. The password is stored as a salted scrypt hash in
/etc/fanmanager/config.env (FANMANAGER_ADMIN_PASSWORD_HASH), written by
``fanmanager-passwd`` (python -m fanmanager.web.passwd). Every /api/v1 route
except login and health requires a Bearer JWT; the WebSocket takes the same
token as a ``?token=`` query parameter (browsers cannot set WS headers).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1
INSECURE_JWT_SECRETS = {"", "change-me-in-production"}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R,
                        p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password_hash(password: str, encoded: str) -> bool:
    try:
        algo, n, r, p, salt_hex, dk_hex = encoded.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex),
                            n=int(n), r=int(r), p=int(p), dklen=len(dk_hex) // 2)
        return hmac.compare_digest(dk.hex(), dk_hex)
    except (ValueError, TypeError):
        return False


class AuthManager:
    def __init__(self, secret: str, algorithm: str = "HS256",
                 username: str = "admin", password_hash: str = "",
                 token_hours: int = 24):
        if secret in INSECURE_JWT_SECRETS:
            # Never sign with a published default. A per-process secret means
            # tokens die on restart, which is an acceptable failure mode.
            logger.warning("FANMANAGER_JWT_SECRET not set; using a random per-process secret")
            secret = secrets.token_hex(32)
        self._secret = secret
        self._algorithm = algorithm
        self._username = username
        self._hash = password_hash
        self._token_hours = token_hours
        if not password_hash:
            logger.error("No admin password configured (FANMANAGER_ADMIN_PASSWORD_HASH). "
                         "Login is disabled until you run: fanmanager-passwd")

    @property
    def configured(self) -> bool:
        return bool(self._hash)

    def verify_password(self, username: str, password: str) -> bool:
        if not self._hash:
            return False
        user_ok = hmac.compare_digest(username, self._username)
        pw_ok = verify_password_hash(password, self._hash)
        return user_ok and pw_ok

    def create_token(self, username: str) -> str:
        now = datetime.now(timezone.utc)
        payload = {"sub": username, "iat": now, "exp": now + timedelta(hours=self._token_hours)}
        return jwt.encode(payload, self._secret, algorithm=self._algorithm)

    def verify_token(self, token: str) -> str:
        try:
            payload = jwt.decode(token, self._secret, algorithms=[self._algorithm])
            return payload["sub"]
        except jwt.ExpiredSignatureError:
            raise HTTPException(status_code=401, detail="Token expired")
        except (jwt.InvalidTokenError, KeyError):
            raise HTTPException(status_code=401, detail="Invalid token")


async def require_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> str:
    """Router-level dependency: reject any request without a valid JWT."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Not authenticated",
                            headers={"WWW-Authenticate": "Bearer"})
    auth: AuthManager = request.app.state.auth
    return auth.verify_token(credentials.credentials)
