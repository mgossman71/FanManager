# FanManager

> 🚧 **Work in progress — not finished, not production-ready.**
> Fan control has been verified on one board only (ASUS TUF Z390-PLUS, Nuvoton NCT6798D).
> Other boards are tested in simulation only, and some (e.g. MSI NCT6687D) are monitoring-only.
> Expect breaking changes. Use at your own risk; see [Status](#status).

**Native fan & thermal control for Proxmox VE.**

FanManager runs directly on a Proxmox VE 8/9 host — no Docker, no VM, no LXC —
reading temperatures and driving PWM fans through Linux `hwmon`, with a web
dashboard, an always-on control daemon, and a layered safety model that reverts
fans to firmware auto-control on shutdown.

> ⚠️ **Hardware warning.** Direct PWM control on a production hypervisor can stop
> cooling if misconfigured. FanManager is provided as-is with no warranty. Use the
> simulation mode first, verify fan mapping and curves, and never disable the safety
> engine on a host that carries real workloads.

---

## Why native (not Docker)

Cooling is safety-critical and always-on. FanManager keeps a tiny privileged
daemon (`fanmanager-ctrl`, running as root) as close to `/sys/class/hwmon` as
possible, and the unprivileged web layer talks to it over a Unix socket. This
avoids bind-mounting host sysfs read-write into a container and keeps fan
restoration tied to `systemd` lifecycle guarantees. See
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Features

- **Hardware discovery** — enumerates `hwmon` controllers, fan (RPM) inputs, PWM outputs, and temperature sensors; computes stable IDs so channels stay mapped across reboots.
- **Fan curves** — piecewise-linear temp→PWM curves with hysteresis and ramp-rate limiting. Ships with Silent / Balanced / Performance / Max Cooling presets.
- **Cooling profiles** — named per-channel bundles you can switch between in one click.
- **Identification wizard** — drive a single output and watch which RPM input responds, to map fans to headers.
- **Safety engine** — sensor-health monitoring, conflict detection, and emergency full-speed cooling on over-temp or sensor loss.
- **Web dashboard** — FastAPI backend + React (Vite) SPA with live updates over WebSocket.
- **Simulation mode** — full hardware-free dev/CI loop using recorded fixtures (`pve4`).
- **CLI** — diagnostics and emergency fan control without the web UI.

---

## Architecture

```
┌────────────────────────────────────────────────────────┐
│  Browser  ── HTTP/WS ──▶  fanmanager-web (FastAPI :8095) │
│                            unprivileged user "fanmanager"│
│                            SQLite (WAL) + static SPA     │
└───────────────────────────┬────────────────────────────┘
                            │ JSON-RPC over Unix socket
                            │ /run/fanmanager/ctrl.sock
┌───────────────────────────┴────────────────────────────┐
│  fanmanager-ctrl (root)                                  │
│  curve engine · safety engine · identification           │
│  ALL hardware I/O to /sys/class/hwmon                    │
└────────────────────────────────────────────────────────┘
```

Two processes, one purpose: the privileged daemon owns every sysfs read/write;
the web process never touches hardware directly.

---

## Requirements

- **Proxmox VE 8 or 9** (Debian-based, systemd)
- **Python 3.9+** with `venv`. The installer adds `python3-venv` if it's missing. All Python dependencies go into an **isolated virtualenv** at `/opt/fanmanager/venv`, and nothing is installed into the host's system Python.
- A fan-controller (`hwmon`) driver for your board. The installer finds and loads the right one (`nct6775`, `it87`, ...) plus the CPU temperature driver, and keeps them loaded at boot. See [Supported hardware](#supported-hardware).
- **No Node.js/npm on the host** — the dashboard is prebuilt and committed in the repo, so it is served as static files.

---

## Supported hardware

FanManager talks to fans through the standard Linux `hwmon` interface (`pwmN`,
`pwmN_enable`, `fanN_input`, `tempN_input`), so it is not tied to one motherboard.
How well it works depends on the fan-controller driver your board uses.

| Driver (hwmon `name`) | Typical boards | Firmware "auto" mode | Status |
|---|---|---|---|
| `nct67xx` (Nuvoton) | most ASUS, many MSI/ASRock | 5 (SmartFan IV; 2–4 also accepted) | **Verified on hardware** (pve4: ASUS TUF Z390-PLUS, NCT6798D) |
| `nct6683` / `nct6687` (Nuvoton NCT6687D, ID `0xd592`) | most MSI boards | 2 | **Monitoring only** with Linux's built-in driver (it can't set fan speeds); the BIOS keeps control. (The third-party `nct6687d` driver adds control and is supported if you choose to install it yourself.) |
| `it87` (ITE) | Gigabyte, many ASRock | 2 | Tested in simulation |
| `f71882fg` (Fintek) | some older boards | 2 (3 = thermostat) | Expected to work |
| `thinkpad`, `dell_smm` | laptops / Dell desktops | 2 | Expected to work |
| `amdgpu` etc. | graphics cards | 2 | Skipped by default (`/fans/sync?include_gpu=true`) |

What happens on any board:

- **Handing fans back to the BIOS** uses the right automatic mode for each driver.
  If a driver rejects every automatic mode, the fan is set to **100%**, never left at
  a low manual speed, and a CRITICAL is logged.
- **A CPU temperature sensor is required** before FanManager takes over a fan (Intel
  `coretemp`, AMD `k10temp`). Without one, manual and curve control are refused with an
  explanation, and the BIOS stays in charge.
- **Header names** ("CPU_FAN", "CHA_FAN1", ...) come from a small board table, and
  from your BIOS fan settings on Nuvoton chips. Otherwise FanManager only knows
  `pwm1…pwmN` and which tachs report RPM. Use **Identify…** to map and name headers.
- Emergency cooling drives motherboard fans only. GPU fans stay under GPU firmware.

Not supported:

- **Servers whose fans are run by a BMC** (iDRAC, iLO, IPMI). The kernel exposes no PWM
  outputs, so FanManager finds nothing to control. This is harmless.
- **Boards whose fan chip Linux can't see.** Some Super I/O chips need the driver
  loaded by hand (`modprobe nct6775` / `it87`). Some also need the kernel parameter
  `acpi_enforce_resources=lax`, and newer ITE chips may need the out-of-tree `it87`
  driver. If `ls /sys/class/hwmon/*/pwm1` shows nothing, FanManager can't control
  fans on that board.

Only the Nuvoton path has been verified on real hardware. Treat other drivers as
supported but unproven until you've run the checks in `docs/CHECKPOINT.md`
(manual → curve → emergency → stop → `kill -9`) on your machine.

---

## Install (on the Proxmox host)

One command, as root, on a fresh server:

```bash
curl -fsSL https://raw.githubusercontent.com/mgossman71/FanManager/main/scripts/bootstrap.sh | sudo bash
```

Or, if you prefer to look at the code first:

```bash
git clone https://github.com/mgossman71/FanManager.git /opt/FanManager
sudo bash /opt/FanManager/scripts/install.sh
```

That's it: one step, no questions. Each step checks first and only acts if needed, using
safe defaults (`--ask` to be prompted, `--port N` to change the web port):

| Step | What it does |
|---|---|
| Preflight | root, systemd, Debian/Proxmox |
| Python | installs `python3-venv` if missing; the app gets its own virtualenv and nothing goes into the system Python |
| CPU sensor | loads `coretemp` (Intel) or `k10temp` (AMD) and keeps it loaded at boot |
| Fan chip | tries Linux's built-in drivers (`nct6775`, `it87`, `f71882fg`, `nct6683`, ...); nothing extra is installed. If none can control your fans, it installs in monitoring mode and the BIOS keeps control |
| Conflicts | disables lm-sensors' `fancontrol` if present |
| Port | checks the web port is free |
| Install | app, dashboard, config, admin password, systemd units |
| Start | waits until both services are healthy |
| Self-test | switches one idle fan to manual **at its current speed** and back, proving the BIOS handback works on your board |
| Summary | dashboard URL, **admin password (shown once)**, warnings, next steps |

The installer never edits kernel boot options. If your board needs one (for example
`acpi_enforce_resources=lax`), it stops and prints the exact steps.

Then open **http://&lt;host&gt;:8095**, sign in as `admin`, click **Scan Hardware**, and use
**Identify…** to confirm which fan is which. Fans stay under BIOS control until you change a
fan's mode.

Forgot the password? Run `sudo fanmanager-passwd`, then `systemctl restart fanmanager-web`.
Every API route and the live WebSocket require login.

### Upgrade / uninstall

```bash
sudo bash /opt/FanManager/scripts/upgrade.sh    # git pull + re-run the installer; keeps config, password, fan settings
sudo bash scripts/uninstall.sh                  # removes services; keeps data/config
sudo bash scripts/uninstall.sh --purge          # also removes data + config
```

---

## Configuration

Runtime config lives in `/etc/fanmanager/config.env` (all variables prefixed
`FANMANAGER_`):

| Variable | Default | Purpose |
|---|---|---|
| `FANMANAGER_HOST` | `0.0.0.0` | Web bind address |
| `FANMANAGER_PORT` | `8095` | Web port |
| `FANMANAGER_DB_PATH` | `/var/lib/fanmanager/fanmanager.db` | SQLite path |
| `FANMANAGER_CTRL_SOCKET` | `/run/fanmanager/ctrl.sock` | ctrl↔web IPC socket |
| `FANMANAGER_JWT_SECRET` | *(random at install)* | Auth signing key |
| `FANMANAGER_ADMIN_PASSWORD_HASH` | *(set by `fanmanager-passwd`)* | scrypt hash of the admin password |
| `FANMANAGER_LOG_LEVEL` | `INFO` | Log verbosity |

After editing: `systemctl restart fanmanager-ctrl fanmanager-web`.

---

## Development (macOS/Linux, no hardware)

Everything runs against recorded `pve4` fixtures in simulation mode — ideal for
laptops and CI.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e "backend[dev]"

make test          # run the full test suite (60 tests)
make smoke         # live two-process IPC smoke test (starts ctrl+web in sim mode)
make cli-discover  # CLI hardware discovery against fixtures
make dev-frontend  # Vite dev server for the React UI
```

---

## CLI

```bash
python3 cli/fanmanager.py --sim discover     # list controllers (simulation)
python3 cli/fanmanager.py --sim status       # current fan/temp state
python3 cli/fanmanager.py discover           # real hardware (run as root)
```

---

## Project layout

```
backend/            Python package (pip: fanmanager)
  src/fanmanager/
    ctrl/           privileged control daemon: curve engine, safety, identification
    web/            FastAPI app, routes, auth, SQLite (WAL) store
    hal/            hardware abstraction: hwmon (real) + simulation (fixtures)
    ipc/            JSON-RPC over Unix socket (client + server)
  tests/            pytest suite + pve4 fixtures
frontend/           React + Vite + Tailwind dashboard
cli/fanmanager.py   diagnostics / emergency control
systemd/            fanmanager-ctrl.service, fanmanager-web.service
scripts/            install / upgrade / uninstall / smoke-test
docs/               architecture, roadmap, checkpoint notes
```

---

## API (v1)

| Area | Endpoints |
|---|---|
| Health | `GET /api/v1/health` |
| Hardware | `GET /api/v1/hardware/controllers` |
| Fans | `GET/POST /api/v1/fans`, `POST /api/v1/fans/sync`, mode/PWM set |
| Curves | `GET/POST/PUT/DELETE /api/v1/curves` |
| Profiles | `GET/POST /api/v1/profiles`, activate |
| Identification | `POST /api/v1/fans/identification/*` |
| Safety | `GET /api/v1/safety/state` |
| Sensors | `GET /api/v1/sensors/temperature` |

Interactive docs: **http://&lt;host&gt;:8095/api/docs**

---

## Testing

`make test` runs 60 tests (PWM conversion, RPM/temperature handling, curve
interpolation, discovery/stable-ID, safety engine, identification state machine,
and the full API surface) entirely in simulation mode — no hardware required.

---

## Safety model

- All hardware writes go through `fanmanager-ctrl`; the web layer never touches sysfs.
- The safety engine can force fans to a configurable emergency speed on over-temperature or loss of a sensor signal.
- On daemon shutdown/restart, channels are restored (auto mode) so the BIOS/firmware control resumes — fans are never left pinned in manual mode by a clean stop.

---

## Status

🚧 **Work in progress.** Not finished and not recommended for production hosts yet.

- **Works, verified on hardware (one board):** discovery, manual/curve control, emergency
  cooling, BIOS handback on stop/crash, login, header insights, Identify wizard,
  one-step install/uninstall.
- **Simulation only:** ITE (`it87`), other chips' BIOS handback.
- **Monitoring only:** MSI NCT6687D boards with Linux's built-in driver.
- **Not done:** curve editor UI, temperature-source picker, broader hardware validation.

See [`docs/CHECKPOINT.md`](docs/CHECKPOINT.md) for details.

---

## License

No license file has been added yet. Until you choose one, the project defaults to
"all rights reserved." Add a `LICENSE` before publicizing if you want others to
use, modify, or distribute it.

