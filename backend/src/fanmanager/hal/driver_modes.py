"""Per-driver meaning of pwmN_enable, and the one safe way to hand a fan back.

hwmon standardises the *files* but not every *value*: 0 and 1 are universal
("full speed / off" and "manual"), but the firmware-automatic modes differ:

  nct67xx / w836xx (Nuvoton, Winbond): 2 thermal cruise, 3 speed cruise,
                                       4 SmartFan III, 5 SmartFan IV
  nct6683/6686/6687 (Nuvoton eSIO, MSI): 2 automatic; old releases of the
                                       out-of-tree nct6687d driver used 99
                                       and reject 2 -- so try 2, then 99
  it87 (ITE: Gigabyte, many ASRock):   2 automatic
  f71882fg family (Fintek):            2 automatic, 3 thermostat
  thinkpad, dell_smm, amdgpu, radeon:  2 automatic

Writing a mode a driver doesn't know fails with EINVAL, so a hardcoded "5"
would leave non-Nuvoton fans parked in manual. Everything that restores a fan
goes through ``write_restore``, which tries the valid candidates in order and,
if the driver rejects all of them, runs the fan at 100% rather than leave it
at a possibly-low manual speed.
"""
from __future__ import annotations

import logging
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

MANUAL = 1

# (name prefixes, auto modes, default restore mode)
# Order matters: the first matching prefix wins ("nct6687" before "nct6").
_FAMILIES: list[tuple[tuple[str, ...], frozenset[int], int]] = [
    (("nct6683", "nct6686", "nct6687"), frozenset({2, 99}), 2),
    (("nct6", "nct5", "w836", "w8379"), frozenset({2, 3, 4, 5}), 5),
    (("it8", "it87"), frozenset({2}), 2),
    (("f71", "f81"), frozenset({2, 3}), 2),
    (("thinkpad", "dell_smm", "amdgpu", "radeon", "nouveau"), frozenset({2}), 2),
]
_GENERIC = (frozenset({2}), 2)

GPU_DRIVERS = ("amdgpu", "radeon", "nouveau", "nvidia", "i915", "xe")


def _family(driver: str) -> tuple[frozenset[int], int]:
    d = (driver or "").lower()
    for prefixes, modes, default in _FAMILIES:
        if d.startswith(prefixes):
            return modes, default
    return _GENERIC


def auto_modes(driver: str) -> frozenset[int]:
    return _family(driver)[0]


def default_auto(driver: str) -> int:
    return _family(driver)[1]


def is_auto(driver: str, enable: Optional[int]) -> bool:
    return enable in auto_modes(driver)


def valid_enables(driver: str) -> frozenset[int]:
    return auto_modes(driver) | {0, MANUAL}


def sanitize_restore(driver: str, recorded: Optional[int]) -> int:
    """A firmware-auto mode valid for this driver: the recorded one if it is."""
    return int(recorded) if is_auto(driver, recorded) else default_auto(driver)


def restore_candidates(driver: str, recorded: Optional[int] = None) -> list[int]:
    """Modes to try, best first: what the firmware was using, the driver's
    default, then 2 (automatic on every known driver) as a last attempt."""
    out: list[int] = []
    order = [recorded if is_auto(driver, recorded) else None, default_auto(driver),
             *sorted(auto_modes(driver)), 2]
    for m in order:
        if m is not None and int(m) not in out:
            out.append(int(m))
    return out


def is_gpu(driver: str) -> bool:
    return (driver or "").lower().startswith(GPU_DRIVERS)


async def driver_map(backend) -> dict[str, str]:
    """stable_id -> driver/chip name (the hwmon `name`)."""
    return {c.stable_id: c.name for c in await backend.discover_controllers()}


async def write_restore(backend, stable_id: str, attr: str,
                        candidates: Iterable[int]) -> Optional[int]:
    """Hand an output back to firmware. Returns the mode that took, or None if
    every candidate was rejected -- in which case the fan is left at manual
    100% (loud, but never parked at a low speed) and a CRITICAL is logged."""
    candidates = list(candidates)
    candidates_set = set(candidates)
    tried = []
    for mode in candidates:
        tried.append(mode)
        try:
            await backend.write_pwm_enable(stable_id, attr, mode)
            back = await backend.read_pwm_enable(stable_id, attr)
            # Some drivers normalise on read (nct6687d: write 99, read 2).
            if back == mode or back in candidates_set:
                return mode
            logger.warning("%s: wrote enable=%d but it reads back %s", attr, mode, back)
        except OSError as e:
            logger.warning("%s: driver rejected enable=%d (%s)", attr, mode, e)
    logger.critical("%s: driver rejected every automatic mode %s; leaving the fan at "
                    "100%% manual so it cannot overheat", attr, tried)
    try:
        await backend.write_pwm_enable(stable_id, attr, MANUAL)
        await backend.write_pwm(stable_id, attr, 100.0)
    except OSError:
        logger.critical("%s: could not even set 100%% manual", attr)
    return None
