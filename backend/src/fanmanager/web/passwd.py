"""Set the FanManager admin password.

    fanmanager-passwd                 # prompt for a password
    fanmanager-passwd --generate      # generate one and print it once
    fanmanager-passwd --if-unset --generate   # installer: only when none is set

Writes FANMANAGER_ADMIN_PASSWORD_HASH (and a JWT secret if missing) into the
config file, then you restart fanmanager-web.
"""
from __future__ import annotations

import argparse
import getpass
import os
import secrets
import sys
from pathlib import Path

from fanmanager.web.auth import INSECURE_JWT_SECRETS, hash_password

DEFAULT_CONFIG = "/etc/fanmanager/config.env"
HASH_KEY = "FANMANAGER_ADMIN_PASSWORD_HASH"
JWT_KEY = "FANMANAGER_JWT_SECRET"


def _read(path: Path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


def _get(lines: list[str], key: str) -> str | None:
    for ln in lines:
        if ln.startswith(key + "="):
            return ln.split("=", 1)[1].strip()
    return None


def _set(lines: list[str], key: str, value: str) -> list[str]:
    out = [ln for ln in lines if not ln.startswith(key + "=")]
    out.append(f"{key}={value}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Set the FanManager admin password")
    ap.add_argument("--config", default=os.environ.get("FANMANAGER_CONFIG", DEFAULT_CONFIG))
    ap.add_argument("--generate", action="store_true", help="generate a random password")
    ap.add_argument("--if-unset", action="store_true", help="do nothing if a password exists")
    args = ap.parse_args(argv)

    path = Path(args.config)
    lines = _read(path)
    if args.if_unset and _get(lines, HASH_KEY):
        print("Admin password already set; leaving it unchanged.")
        return 0

    if args.generate:
        password = secrets.token_urlsafe(12)
    else:
        password = getpass.getpass("New admin password: ")
        if len(password) < 8:
            print("Password must be at least 8 characters.", file=sys.stderr)
            return 1
        if getpass.getpass("Repeat: ") != password:
            print("Passwords do not match.", file=sys.stderr)
            return 1

    lines = _set(lines, HASH_KEY, hash_password(password))
    if (_get(lines, JWT_KEY) or "") in INSECURE_JWT_SECRETS:
        lines = _set(lines, JWT_KEY, secrets.token_hex(32))

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    os.chmod(tmp, 0o640)
    try:
        # Keep the web service user able to read it (group fanmanager).
        import grp
        os.chown(tmp, 0, grp.getgrnam("fanmanager").gr_gid)
    except (KeyError, PermissionError, ImportError):
        pass
    os.replace(tmp, path)

    if args.generate:
        print("=" * 56)
        print(f"  FanManager login:  admin / {password}")
        print("  (shown once -- change it any time with fanmanager-passwd)")
        print("=" * 56)
    else:
        print("Admin password updated.")
    print("Restart the web service to apply:  systemctl restart fanmanager-web")
    return 0


if __name__ == "__main__":
    sys.exit(main())
