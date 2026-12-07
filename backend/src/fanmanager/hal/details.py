"""Read-only "what is this header?" details from hwmon + DMI.

Pure parsing helpers shared by the real and simulated backends. Nothing here
writes to hardware.
"""
from __future__ import annotations

from typing import Callable, Optional

Reader = Callable[[str], Optional[str]]   # attr filename -> stripped contents or None

# nct67xx pwmN_mode: 1 = PWM (4-pin), 0 = DC (3-pin voltage control)
_MODE = {"0": "dc", "1": "pwm"}


def _int(v: Optional[str]) -> Optional[int]:
    try:
        return int(v) if v not in (None, "") else None
    except ValueError:
        return None


def read_pwm_firmware(read: Reader, idx: int) -> dict:
    """The BIOS/SmartFan configuration of output pwm<idx>, as far as the driver
    exposes it. Keys are omitted when the driver doesn't provide them."""
    p = f"pwm{idx}"
    out: dict = {}
    mode = read(f"{p}_mode")
    if mode in _MODE:
        out["drive"] = _MODE[mode]
    sel = _int(read(f"{p}_temp_sel"))
    if sel:
        out["temp_sel"] = sel
        label = read(f"temp{sel}_label")
        out["temp_source"] = label or f"temp{sel}"
        mdeg = _int(read(f"temp{sel}_input"))
        if mdeg is not None:
            out["temp_source_c"] = mdeg / 1000.0
    target = _int(read(f"{p}_target_temp"))
    if target:
        out["target_temp_c"] = target / 1000.0
    # Weighted-temperature registers are only exposed on some outputs; on
    # ASUS boards it is the CPU_FAN header (LHM labels it "CPU (Weighted)").
    if read(f"{p}_weight_temp_sel") is not None:
        out["has_weight_control"] = True
    points = []
    for n in range(1, 8):
        pwm, temp = _int(read(f"{p}_auto_point{n}_pwm")), _int(read(f"{p}_auto_point{n}_temp"))
        if pwm is None or temp is None:
            break
        points.append({"temp": temp / 1000.0, "pwm_pct": round(pwm / 255 * 100, 1)})
    if points:
        out["bios_curve"] = points
    return out


def read_board(read: Reader) -> dict:
    """DMI board identity (world-readable under /sys/class/dmi/id)."""
    return {k: v for k in ("board_vendor", "board_name") if (v := read(k))}
