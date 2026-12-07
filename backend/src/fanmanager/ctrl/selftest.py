"""Post-install hardware self-test, run by scripts/install.sh.

Answers the questions that decide whether FanManager is safe on *this* board:

  1. Is there a fan controller with PWM outputs?          (else: monitoring only)
  2. Is there a CPU temperature sensor?                    (else: control refused)
  3. Can a fan be handed back to the BIOS?                 (the safety-critical part)

Test 3 takes one idle output (firmware-controlled, not configured in FanManager)
into manual mode **at the duty cycle it already has** -- so the fan's speed
does not change -- then hands it back with the same code path the daemon uses
(hal.driver_modes.write_restore) and checks the firmware accepted it.

    python -m fanmanager.ctrl.selftest [--json] [--no-handback]

Exit status: 0 = all good, 1 = usable with warnings, 2 = handback failed (do
not use manual/curve control on this board).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

from fanmanager.ctrl.channels import load_channel_configs
from fanmanager.ctrl.curve_engine import valid_temp
from fanmanager.hal.base import HardwareBackend, SensorCategory
from fanmanager.hal.driver_modes import (
    MANUAL, auto_modes, is_auto, is_gpu, restore_candidates, write_restore,
)
from fanmanager.hal.hwmon.backend import HwmonBackend

DB_DEFAULT = "/var/lib/fanmanager/fanmanager.db"


async def run(backend: HardwareBackend, db_path: str, handback: bool = True) -> dict:
    report: dict = {"controllers": [], "cpu_sensors": [], "handback": None,
                    "warnings": [], "status": "ok"}

    controllers = await backend.discover_controllers()
    for c in controllers:
        pwms = await backend.list_pwm_outputs(c.stable_id)
        fans = await backend.list_fan_inputs(c.stable_id)
        if pwms or fans:
            report["controllers"].append({
                "name": c.name, "stable_id": c.stable_id, "gpu": is_gpu(c.name),
                "pwm_outputs": [p.attr for p in pwms if p.controllable],
                "read_only_outputs": [p.attr for p in pwms if not p.controllable],
                "spinning": [f.attr for f in fans
                             if ((r := await backend.read_rpm(c.stable_id, f.attr)) and r.value > 0)],
                "auto_modes": sorted(auto_modes(c.name)),
            })
        for t in await backend.read_all_temperatures(c.stable_id):
            if t.category in (SensorCategory.CPU, SensorCategory.CORE) and valid_temp(t):
                report["cpu_sensors"].append(f"{c.name}/{t.label} {t.mdeg / 1000:.0f}°C")

    boards = [c for c in report["controllers"] if not c["gpu"] and c["pwm_outputs"]]
    read_only = [c for c in report["controllers"]
                 if not c["gpu"] and c["read_only_outputs"] and not c["pwm_outputs"]]
    if read_only:
        names = ", ".join(c["name"] for c in read_only)
        report["warnings"].append(
            f"{names}: the loaded kernel driver exposes fan speeds read-only, so FanManager can "
            "monitor these fans but not control them."
            + (" MSI NCT6687D: install the nct6687d driver for control (README: Supported hardware)."
               if any(c["name"].startswith(("nct6683", "nct6686", "nct6687")) for c in read_only) else ""))
    elif not boards:
        report["warnings"].append("No motherboard fan controller with PWM outputs was found: "
                                  "FanManager can monitor but not control fans.")
    if not report["cpu_sensors"]:
        report["warnings"].append("No CPU temperature sensor: manual/curve control will be refused.")

    if handback and boards:
        report["handback"] = await _handback_test(backend, db_path, boards)
        if not report["handback"]["ok"]:
            report["status"] = "handback_failed"
    if report["status"] == "ok" and report["warnings"]:
        report["status"] = "warnings"
    return report


async def _handback_test(backend: HardwareBackend, db_path: str, boards: list[dict]) -> dict:
    # Never touch an output FanManager is already driving.
    try:
        busy = {(c.controller_id, c.pwm_attr)
                for c in load_channel_configs(db_path) if c.control_mode != "auto"}
    except Exception:
        busy = set()
    for ctrl in boards:
        sid, driver = ctrl["stable_id"], ctrl["name"]
        for attr in ctrl["pwm_outputs"]:
            if (sid, attr) in busy:
                continue
            before = await backend.read_pwm(sid, attr)
            if not is_auto(driver, before.enable_mode):
                continue
            result = {"controller": driver, "output": attr, "original_mode": before.enable_mode,
                      "duty_raw": before.raw_value}
            try:
                await backend.write_pwm_enable(sid, attr, MANUAL)
                await backend.write_pwm(sid, attr, backend.raw_to_pct(before.raw_value))
                took_manual = await backend.read_pwm_enable(sid, attr) in (MANUAL, 0)
            except OSError as e:
                took_manual, result["error"] = False, f"manual mode rejected: {e}"
            mode = await write_restore(backend, sid, attr,
                                       restore_candidates(driver, before.enable_mode))
            after = await backend.read_pwm_enable(sid, attr)
            result.update(manual_ok=took_manual, restored_mode=mode, final_mode=after,
                          ok=mode is not None and is_auto(driver, after))
            return result
    return {"ok": True, "skipped": "no idle firmware-controlled output to test"}


def _print_human(r: dict) -> None:
    for c in r["controllers"]:
        kind = "GPU (left to its own firmware)" if c["gpu"] else "fan controller"
        ro = f", {len(c['read_only_outputs'])} read-only" if c["read_only_outputs"] else ""
        print(f"  {c['name']:<10} {kind}: {len(c['pwm_outputs'])} controllable PWM output(s){ro}, "
              f"{len(c['spinning'])} spinning fan(s), BIOS auto mode {c['auto_modes']}")
    print("  CPU temperature: " + (", ".join(r["cpu_sensors"][:3]) or "NOT FOUND"))
    h = r["handback"]
    if h and "skipped" not in h:
        verdict = "PASS" if h["ok"] else "FAIL"
        print(f"  Handback test on {h['controller']}/{h['output']}: manual at same speed -> "
              f"back to BIOS mode {h.get('restored_mode')}: {verdict}")
    elif h:
        print(f"  Handback test: skipped ({h['skipped']})")
    for w in r["warnings"]:
        print(f"  WARNING: {w}")


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="  %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="FanManager hardware self-test")
    ap.add_argument("--db", default=os.environ.get("FANMANAGER_DB_PATH", DB_DEFAULT))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-handback", action="store_true",
                    help="only inspect; don't toggle any output")
    args = ap.parse_args()
    root = os.environ.get("FANMANAGER_HWMON_ROOT")   # test hook: fake sysfs tree
    backend = HwmonBackend(Path(root)) if root else HwmonBackend()
    report = asyncio.run(run(backend, args.db, handback=not args.no_handback))
    if args.json:
        print(json.dumps(report, indent=1))
    else:
        _print_human(report)
    return {"ok": 0, "warnings": 1}.get(report["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
