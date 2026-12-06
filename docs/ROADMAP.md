# Development Roadmap — Phase 1

| # | Milestone | Scope | Status |
|---|-----------|-------|--------|
| M1 | Scaffolding | Project structure, build tooling, simulation fixtures, docs | ✅ |
| M2 | HAL | HardwareBackend interface, HwmonBackend, SimulationBackend, stable identity | ✅ |
| M3 | Control Daemon | fanmanager-ctrl with IPC server, basic PWM/RPM read/write | ✅ |
| M4 | Discovery Engine | Full hwmon scan, controller inventory, fan/temp enumeration | ✅ |
| M5 | Web Backend | FastAPI, SQLite, auth, fan CRUD, curve CRUD, IPC client | ✅ |
| M6 | Curve Engine | Evaluation loop: hysteresis, ramp rates, min/max, emergency | ✅ |
| M7 | Safety Engine | Watchdog, sensor failure, conflict detection, emergency mode | ✅ |
| M8 | Identification Wizard | Test sessions with auto-restore, confirm/cancel, metadata | ✅ |
| M9 | Frontend Dashboard | React SPA: fan cards, sliders, mode selectors, real-time updates | ✅ |
| M10 | Curve Editor | Interactive drag-and-drop curve editor | ⬜ |
| M11 | Profiles | Built-in profiles, profile switching UI wiring | 🔶 |
| M12 | Deployment | systemd units, install/uninstall scripts, CLI | ✅ |

Legend: ✅ complete · 🔶 partial · ⬜ not started

## Phase 2 (Planned)

- Comprehensive temperature sensor discovery (GPU, NVMe, SMART, IPMI)
- Historical data storage and charts
- Prometheus metrics
- Multi-host centralized dashboard
- Advanced thermal management