"""Last-resort fan restore, run by systemd as ExecStopPost of fanmanager-ctrl.

ExecStopPost runs however the daemon ended -- clean stop, crash, OOM-kill or
SIGKILL -- so this is what guarantees fans are never left parked in manual
mode by a dead daemon. It is idempotent: after a clean stop it finds nothing
to do.

Rule: every configured channel whose output is not in one of its driver's
firmware-automatic modes (see hal/driver_modes.py) is handed back to firmware.

    python -m fanmanager.ctrl.restore [--db PATH] [--dry-run]
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys

from fanmanager.ctrl.channels import load_channel_configs
from fanmanager.hal.driver_modes import driver_map, is_auto, write_restore
from fanmanager.hal.base import HardwareBackend
from fanmanager.hal.hwmon.backend import HwmonBackend

logger = logging.getLogger("fanmanager.restore")


async def restore(backend: HardwareBackend, db_path: str, dry_run: bool = False) -> int:
    restored = 0
    drivers = await driver_map(backend)
    for ch in load_channel_configs(db_path, drivers):
        if ch.controller_id not in drivers:
            continue   # chip not present: nothing to restore
        try:
            enable = await backend.read_pwm_enable(ch.controller_id, ch.pwm_attr)
            if is_auto(ch.driver, enable):
                continue
            candidates = ch.restore_candidates()
            logger.warning("%s (%s): enable=%d -> firmware %s%s", ch.pwm_attr, ch.driver or "?",
                           enable, candidates, " (dry run)" if dry_run else "")
            if not dry_run:
                await write_restore(backend, ch.controller_id, ch.pwm_attr, candidates)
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
