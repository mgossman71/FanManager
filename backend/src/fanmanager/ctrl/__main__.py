"""Entry point: python -m fanmanager.ctrl"""
import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

from fanmanager.ctrl.main import ControlDaemon
from fanmanager.hal.hwmon.backend import HwmonBackend
from fanmanager.hal.simulation.backend import SimulationBackend
from fanmanager.ipc.protocol import DEFAULT_SOCKET

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)


async def main() -> None:
    sim_mode = os.environ.get("FANMANAGER_SIM_MODE", "0") == "1"
    fixture_dir = os.environ.get("FANMANAGER_SIM_FIXTURE_DIR", "")
    socket_path = os.environ.get("FANMANAGER_CTRL_SOCKET", DEFAULT_SOCKET)
    db_path = os.environ.get("FANMANAGER_DB_PATH", "/var/lib/fanmanager/fanmanager.db")

    if sim_mode and fixture_dir:
        backend = SimulationBackend(Path(fixture_dir))
        print(f"[SIMULATION MODE] Using fixtures from: {fixture_dir}")
    else:
        backend = HwmonBackend()

    daemon = ControlDaemon(backend, socket_path=socket_path, db_path=db_path, sim_mode=sim_mode)

    loop = asyncio.get_event_loop()
    stop = asyncio.Event()

    def _signal_handler(sig, frame):
        print("\nShutting down...")
        stop.set()

    signal.signal(signal.SIGTERM, _signal_handler)
    signal.signal(signal.SIGINT, _signal_handler)

    await daemon.start()
    await stop.wait()
    await daemon.stop()


if __name__ == "__main__":
    asyncio.run(main())