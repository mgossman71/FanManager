# Project Checkpoint

Last updated: 2026-12-06

## Current state

Fan control works end to end (UI → API → DB → `channels.apply` → root daemon → sysfs),
with safety fail-safes and enforced login. 108 tests pass; the core ones run the real
daemon behind the real API on a snapshot of pve4's actual `/sys/class/hwmon`.

> The previous checkpoint claimed "Phase 1 complete, 58 tests" while no fan could be
> controlled from the UI. The 2026-12-06 review found why; every finding below now has
> a regression test in `backend/tests/test_control_path.py`.

## How control works (read this before changing anything)

- **Web never writes hardware.** It validates, persists the channel's desired state
  (`control_mode`, `manual_pwm_pct`, `curve_id`, min/max) and calls IPC `channels.apply`.
  Raw `hal.write_*` is not served over IPC.
- **The daemon reconciles.** `ControlDaemon.apply_channels` re-reads the DB (read-only)
  and makes the hardware match: `auto` → `pwmN_enable = original_enable` (firmware),
  `manual` → enable=1 then duty cycle, `curve` → `CurveEngine`.
- **One write path.** All daemon writes go through `ControlDaemon.write_manual`. It enforces
  min PWM, refuses during emergency and identification, and records each output for restore.
- **Restore is layered.** Clean stop → `restore_all()`. Any exit (crash or SIGKILL) → systemd
  `ExecStopPost=python -m fanmanager.ctrl.restore` → every channel left in manual (1) or
  full-speed (0) goes back to `original_enable` (5 = SmartFan IV if unknown).
- **Emergency is a latch.** The curve engine pauses, and manual/identification are refused.
  It trips automatically at CPU ≥ 95 °C, or when CPU temps are unreadable for 3 polls while
  FanManager drives any fan, and clears automatically at ≤ 85 °C. A manual emergency must be
  ended manually. While it is active, channel changes are saved and applied when it clears.
- **Curves** use temperature hysteresis on the target and per-second ramp limits starting
  from the fan's real speed. With no valid sources they fail safe to `emergency_pwm`.
  Readings outside 1–125 °C are ignored (pve4's PCH_* report 0).

## Review findings → status (2026-12-06)

| # | Finding | Status |
|---|---------|--------|
| 1 | Mode dropdown no-op for manual/curve | Fixed |
| 2 | `CurveEngine._row_to_channel` missing | Fixed (`ctrl/channels.py`) |
| 3 | Daemon read DB only at boot | Fixed (`channels.apply`) |
| 4 | Selecting a curve never applied it | Fixed |
| 5 | Profiles only flipped a flag | Fixed |
| 6 | Curve engine overwrote emergency | Fixed |
| 7 | Restore list frozen at boot; no crash restore | Fixed (+ ExecStopPost) |
| 8 | `original_enable` captured 0/1 | Fixed + DB migration; pve4 pwm3/4/6 reset live |
| 9 | Dead "CPU fan ≥ min" guard | Fixed (min enforced per channel, daemon-side) |
| 10 | No fail-safe on sensor loss | Fixed |
| 11 | Emergency only ≥ 100 °C, never cleared | Fixed (95 / 85 °C) |
| 12 | PWM written before enable=1 | Fixed |
| 13 | Ramp started from 0% | Fixed |
| 14 | No auth (admin/admin, CORS *) | Fixed (JWT on API + WS, scrypt, `fanmanager-passwd`) |
| 15 | IPC client never reconnected | Fixed |
| 16 | ~15 IPC calls per WS frame; blocking pgrep | Fixed (`status.live`, `to_thread`) |
| 17 | Identification vs curve engine race | Fixed (output lock) |
| 18 | Fixtures didn't match pve4 | Added `fixtures/pve4_live` snapshot |
| — | `IpcServer.stop()` hangs on Python ≥ 3.12 (would skip restore) | Fixed |

## Header insights ("which fan is which")

`GET /api/v1/hardware/insights` (`ctrl/insights.py`, read-only) combines a board profile
(DMI → LibreHardwareMonitor header map), the BIOS SmartFan config (`pwmN_temp_sel`, the
auto-point curve, the weighted-temp registers, PWM/DC) and the tachs (0 RPM at ≥ 25% duty →
"No fan detected?"). The result is a role, a confidence level and an evidence list per
header. An Identify confirmation always wins. On pve4: pwm2 = CPU_FAN (high), pwm1 =
CHA_FAN1 (medium), pwm3–6 show no tach response.

## Other motherboards

Firmware "auto" modes are per driver (`hal/driver_modes.py`): Nuvoton 5, ITE/most others 2.
All restores go through `write_restore`, which falls back to 100% manual if a driver rejects
every automatic mode. Manual/curve control is refused without a CPU temperature sensor.
GPU controllers are skipped at sync and in emergency. Simulated fixtures:
`it87_amd` (ITE + k10temp + amdgpu) and `it87_no_cpu_sensor`. Only Nuvoton is verified on
real hardware. See README "Supported hardware".

## Remaining

- Curve editor UI (drag points); curves are currently created via API only.
- Per-channel temperature-source picker in the UI (curves default to `Package id 0`).
- Physical fan mapping on pve4: run **Identify…** on each header (only fan1/fan2 report RPM).
- Hardware validation on pve4 for each new release (see Verification below).

## Verification on pve4

```
cat /sys/class/hwmon/hwmon2/pwm{1..6}_enable           # 5 = BIOS SmartFan
journalctl -u fanmanager-ctrl -f                        # "Applied channels", restores
systemctl stop fanmanager-ctrl   # -> all channels back to 5
systemctl kill -s KILL fanmanager-ctrl   # -> ExecStopPost restores, then restart
```

## Key facts

- Target: pve4, ASUS TUF Z390-PLUS GAMING, NCT6798D at hwmon2 (numbering can change;
  channels are keyed by stable device-path ID). No fan labels exposed by the driver.
- nct6775 driver quirk: manual mode at duty 255 reads back as `pwmN_enable=0`. Restore
  logic treats 0 like 1 (ours → hand back to firmware); the simulator models this.
- Verified on pve4 hardware 2026-12-06: manual, curve, emergency hold, clean stop,
  SIGKILL + ExecStopPost restore, ctrl restart under a running web.
- Two processes: `fanmanager-ctrl` (root, sole hardware writer) + `fanmanager-web`
  (user `fanmanager`, sole DB writer). SQLite in WAL mode.
- Admin password: `fanmanager-passwd` on the host; `--generate` prints a random one.
- Dev: `make test`, `bash scripts/smoke-test.sh` (two real processes, simulation).
