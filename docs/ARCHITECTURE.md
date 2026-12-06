# FanManager — Architecture

## Overview

A web-based fan management application for Proxmox VE hosts that discovers hardware
monitoring controllers via Linux sysfs, provides fan speed control through a modern
dashboard, and enforces safety mechanisms appropriate for production hypervisors.

## Privilege Separation

```
┌──────────────────────────────────────────────────┐
│  fanmanager-web (user: fanmanager)                      │
│  FastAPI :8095 + React SPA + SQLite             │
└──────────────────────┬───────────────────────────┘
                       │ Unix socket (JSON-RPC 2.0)
┌──────────────────────┴───────────────────────────┐
│  fanmanager-ctrl (root)                              │
│  HAL → sysfs reads/writes + curve engine + safety │
└──────────────────────────────────────────────────┘
```

## Hardware Abstraction Layer

All hardware I/O goes through `HardwareBackend` abstract interface.
Implementations: `HwmonBackend` (sysfs), `SimulationBackend` (test fixtures).
PWM values normalized to 0.0–100.0% at the HAL boundary.

## Stable Hardware Identity

Sysfs paths (`/sys/class/hwmon/hwmonN`) change between reboots.
Stable ID = SHA-256 of the `device` symlink target path, which maps to
the physical PCI/LPC device and remains consistent.

## Fan Channel Model

Fan channels decouple PWM outputs from RPM tachometer inputs.
A channel may have a PWM output with no RPM feedback (hubs, splitters).
Channels classified as: DETECTED_RPM, USER_CONFIRMED, CONTROLLABLE_NO_RPM,
UNVERIFIED, DISABLED, MONITOR_ONLY.

## Safety Engine

Runs inside the control daemon. Implements:
- Minimum PWM floor per channel
- Emergency full-speed on overheating
- Sensor failure detection → revert to hardware auto mode
- Control conflict detection (fancontrol, etc.)
- Identification test auto-restore
- Never write 0% to CPU fan
- Missing RPM ≠ fan failure
- No speed changes during discovery

## Database

SQLite with WAL mode. Tables: controllers, fan_channels, fan_curves,
cooling_profiles, identification_sessions, temperature_sensors,
metrics_history, app_settings.

## Target Hardware

Primary test target: ASUS TUF Z390-PLUS GAMING, Nuvoton NCT6798D,
7 RPM inputs, 6 PWM outputs, 4 physical fans across 3 headers,
fan hub on CHA_FAN2 (pwm3, no RPM feedback).