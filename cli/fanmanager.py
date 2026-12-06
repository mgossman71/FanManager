#!/usr/bin/env python3
"""FanManager CLI — diagnostics and emergency fan control."""
import argparse
import asyncio
import json
import sys
import os
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend", "src"))

from fanmanager.hal.hwmon.backend import HwmonBackend
from fanmanager.hal.simulation.backend import SimulationBackend
from fanmanager.hal.base import HardwareBackend


async def discover(backend: HardwareBackend) -> None:
    controllers = await backend.discover_controllers()
    print(f"Found {len(controllers)} controller(s):\n")
    for c in controllers:
        print(f"  {c.name} (driver: {c.driver})")
        print(f"    Path: {c.sysfs_path}")
        print(f"    Stable ID: {c.stable_id}")

        fans = await backend.list_fan_inputs(c.stable_id)
        pwms = await backend.list_pwm_outputs(c.stable_id)
        temps = await backend.list_temp_sensors(c.stable_id)

        if fans:
            print(f"    RPM inputs: {', '.join(f'{f.attr}={f.label}' for f in fans)}")
        if pwms:
            print(f"    PWM outputs: {', '.join(f'{p.attr}=mode:{p.current_enable}' for p in pwms)}")
        if temps:
            print(f"    Temp sensors: {', '.join(f'{t.attr}={t.label}' for t in temps)}")
        print()


async def show_status(backend: HardwareBackend) -> None:
    controllers = await backend.discover_controllers()
    for c in controllers:
        caps = await backend.controller_capabilities(c.stable_id)
        if not caps.supports_pwm:
            continue
        print(f"=== {c.name} ===")
        pwms = await backend.list_pwm_outputs(c.stable_id)
        for p in pwms:
            reading = await backend.read_pwm(c.stable_id, p.attr)
            rpm = await backend.read_rpm(c.stable_id, f"fan{p.channel_index}")
            rpm_str = f"{rpm.value} RPM" if rpm and rpm.value > 0 else "no RPM"
            print(f"  {p.attr}: {reading.value_pct:.1f}% (mode:{reading.enable_mode}) | {rpm_str}")
        print()


async def set_pwm_cmd(backend: HardwareBackend, stable_id: str, attr: str, pct: float) -> None:
    await backend.write_pwm_enable(stable_id, attr, 1)
    await backend.write_pwm(stable_id, attr, pct)
    print(f"Set {attr} to {pct:.1f}% on {stable_id}")


async def restore_cmd(backend: HardwareBackend, stable_id: str, attr: str, mode: int) -> None:
    await backend.write_pwm_enable(stable_id, attr, mode)
    print(f"Restored {attr} to auto mode {mode} on {stable_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description="FanManager CLI")
    parser.add_argument("--sim", action="store_true", help="Use simulation mode")
    parser.add_argument("--fixtures", default="", help="Fixture directory for sim mode")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("discover", help="Discover hardware controllers")
    sub.add_parser("status", help="Show current fan/PWM/temperature status")

    p_set = sub.add_parser("set-pwm", help="Set PWM on a channel")
    p_set.add_argument("controller_id", help="Stable controller ID")
    p_set.add_argument("attr", help="PWM attribute (e.g. pwm3)")
    p_set.add_argument("pct", type=float, help="PWM percentage (0-100)")

    p_restore = sub.add_parser("restore", help="Restore auto mode on a channel")
    p_restore.add_argument("controller_id", help="Stable controller ID")
    p_restore.add_argument("attr", help="PWM attribute (e.g. pwm3)")
    p_restore.add_argument("mode", type=int, help="Enable mode value to restore")

    args = parser.parse_args()

    if args.sim:
        fixture_dir = args.fixtures
        if not fixture_dir:
            fixture_dir = os.path.join(os.path.dirname(__file__), "..", "backend", "tests", "fixtures", "pve4")
        backend = SimulationBackend(Path(fixture_dir))
        print(f"[SIMULATION MODE: {fixture_dir}]")
    else:
        backend = HwmonBackend()

    if args.command == "discover":
        asyncio.run(discover(backend))
    elif args.command == "status":
        asyncio.run(show_status(backend))
    elif args.command == "set-pwm":
        asyncio.run(set_pwm_cmd(backend, args.controller_id, args.attr, args.pct))
    elif args.command == "restore":
        asyncio.run(restore_cmd(backend, args.controller_id, args.attr, args.mode))


if __name__ == "__main__":
    main()