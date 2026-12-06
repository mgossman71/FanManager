# Project Checkpoint

Last updated: 2026-12-06

## Current State

Phase 1 foundation complete and tested. 58 passing tests.

## Completed

- M1 Scaffolding: project structure, build tooling, simulation fixtures, docs
- M2 HAL: HardwareBackend interface, HwmonBackend, SimulationBackend, stable identity
- M3 Control Daemon: fanmanager-ctrl with JSON-RPC Unix socket IPC server
- M4 Discovery Engine: full hwmon scan, controller inventory, fan/temp enumeration
- M5 Web Backend: FastAPI, SQLite (WAL), JWT auth, fan/curve/profile/safety CRUD
- M6 Curve Engine: interpolation, hysteresis, ramp rates, min/max, emergency override
- M7 Safety Engine: emergency cooling, sensor monitoring, conflict detection, restore
- M8 Identification Wizard: start/sweep/confirm/cancel with auto-restore timer
- M9 Frontend Dashboard: React + Vite + Tailwind, dark-mode fan cards, live WS
- M12 Deployment: systemd units, install/uninstall/upgrade scripts, CLI, Makefile

## Remaining (Phase 1 polish / validation)

- M10 Curve Editor: interactive drag-and-drop UI (Recharts wired)
- M11 Profile switching wiring in UI + persistence
- Fan channel mapping UI (independent PWM<->RPM assignment)
- Full fan identification wizard UI flow
- End-to-end validation on live pve4 hardware

## Blocked

- (none)

## Key Decisions Made

- Two-process architecture: fanmanager-ctrl (root) + fanmanager-web (unprivileged)
- JSON-RPC 2.0 over Unix domain socket for IPC
- PWM normalized to 0-100% in application, HAL handles raw conversion (0-255)
- Stable hardware ID = SHA-256 of sysfs device symlink target (survives reboot)
- Fan channels decouple PWM from RPM (independent mapping)
- Curve engine runs in ctrl daemon, not web app (survives web outage)
- SQLite with WAL mode for persistence
- Simulation fixtures mirror real sysfs structure for cross-platform dev
- Missing RPM (fan3=0) treated as "no feedback", NOT fan failure

## Test Coverage (58 passing)

- test_discovery.py: controller enumeration, stable IDs, channel counts
- test_pwm.py: pct<->raw conversion, read/write, restore, overlay
- test_rpm_and_temps.py: CPU/chassis RPM, hub no-RPM case, all temp categories
- test_curves.py: interpolation edge cases, built-in curves
- test_identification.py: wizard start/sweep/confirm/cancel + auto-restore
- test_safety.py: emergency on/off/idempotent, status
- test_api.py: health, hardware, curves CRUD, profiles, auth (E2E over ASGI)

## Notes

- Development on macOS (ARM64), deployment on Proxmox VE 8/9 (Linux x86_64)
- Use `make cli-discover` / `cli-status` for simulation-mode hardware inspection
- Target hardware: ASUS TUF Z390-PLUS GAMING, NCT6798D, pve4
- Frontend builds to frontend/dist (154KB JS), served by FastAPI StaticFiles
- Default port 8095, login admin/admin (CHANGE IN PRODUCTION)