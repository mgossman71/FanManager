"""Last-resort fan restore, run by systemd as ExecStopPost of fanmanager-ctrl.

ExecStopPost runs however the daemon ended -- clean stop, crash, OOM-kill or
SIGKILL -- so this is what guarantees fans are never left parked in manual
mode by a dead daemon. It is idempotent: after a clean stop it finds nothing
to do.

Rule: every configured channel whose output is in manual (1) or full-speed
(0) mode is handed back to firmware (its original_enable, default 5).

    python -m fanmanager.ctrl.restore [--db PATH] [--dry-run]
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys

from fanmanager.ctrl.channels import FIRMWARE_AUTO_MODES, load_channel_configs
from fanmanager.hal.base import HardwareBackend
from fanmanager.hal.hwmon.backend import HwmonBackend

logger = logging.getLogger("fanmanager.restore")


async def restore(backend: HardwareBackend, db_path: str, dry_run: bool = False) -> int:
    restored = 0
    for ch in load_channel_configs(db_path):
        try:
            enable = await backend.read_pwm_enable(ch.controller_id, ch.pwm_attr)
            if enable in FIRMWARE_AUTO_MODES:
                continue
            logger.warning("%s: enable=%d -> %d%s", ch.pwm_attr, enable,
                           ch.original_enable, " (dry run)" if dry_run else "")
            if not dry_run:
                await backend.write_pwm_enable(ch.controller_id, ch.pwm_attr, ch.original_enable)
            restored += 1
        except Exception:
            logger.exception("Failed to restore %s", ch.pwm_attr)
    return restored


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=os.environ.get("FANMANAGER_DB_PATH",
                                                   "/var/lib/fanmanager/fanmanager.db"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    n = asyncio.run(restore(HwmonBackend(), args.db, args.dry_run))
    logger.info("Restore complete: %d channel(s) handed back to firmware", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
