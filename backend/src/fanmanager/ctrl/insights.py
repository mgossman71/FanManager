"""Header insights: "which fan is which?" from evidence the host already has.

The nct67xx driver exposes no header names, so a user just sees pwm1..pwm6.
This module combines three independent, read-only sources and reports each
piece of evidence with its provenance and a confidence level:

  1. Board profile  -- DMI board name -> known header layout (cited source).
  2. BIOS config    -- what the firmware's SmartFan setup says about a header:
                       temperature source, curve shape, CPU-only registers.
  3. Tach           -- whether a fan actually reports RPM on that header.

It never guesses silently: every conclusion lists the evidence behind it, and
the Identify wizard (physical confirmation) always outranks it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional

# ----------------------------------------------------------------- profiles

ROLE_NAMES = {
    "cpu": "CPU fan", "chassis": "Chassis fan", "pump": "Pump",
    "chipset": "Chipset fan", "other": "Fan", "unknown": "Unknown",
}


def role_for_header(header: str) -> str:
    h = header.upper()
    if h.startswith("CPU"):
        return "cpu"
    if "PUMP" in h:
        return "pump"
    if h.startswith("CHA") or "CHASSIS" in h:
        return "chassis"
    if "CHIPSET" in h or h.startswith("PCH"):
        return "chipset"
    return "other"


@dataclass(frozen=True)
class BoardProfile:
    name: str
    matches: Callable[[str, str, str], bool]   # (vendor, board, chip) -> bool
    headers: dict                               # fanN / pwmN index -> header label
    source: str
    exact: bool                                 # profile is for this exact board model


def _asus(vendor: str) -> bool:
    return "ASUS" in vendor.upper()


def _model(pattern: str) -> Callable[[str, str, str], bool]:
    rx = re.compile(pattern, re.I)
    return lambda v, b, c: _asus(v) and bool(rx.search(b))


# Index = the N in fanN/pwmN (1-based). Sources are LibreHardwareMonitor's
# SuperIOHardware.cs board table, which maps 0-based chip channels.
_LHM = "LibreHardwareMonitor board table"
BOARD_PROFILES: list[BoardProfile] = [
    BoardProfile(
        "ASUS ROG Maximus XI Hero / Formula", _model(r"MAXIMUS XI (HERO|FORMULA)"),
        {1: "CHA_FAN1", 2: "CPU_FAN", 3: "CHA_FAN2", 4: "CHA_FAN3",
         5: "HIGH_AMP_FAN", 6: "W_PUMP+", 7: "AIO_PUMP"},
        _LHM, exact=True),
    BoardProfile(
        "ASUS TUF Gaming X570-Plus", _model(r"TUF GAMING X570-PLUS"),
        {1: "CHA_FAN1", 2: "CPU_FAN", 3: "CHA_FAN2", 4: "CHA_FAN3",
         5: "CHIPSET_FAN", 6: "AIO_PUMP", 7: "CPU_OPT"},
        _LHM, exact=True),
    BoardProfile(
        "ASUS ROG Strix Z790-E Gaming WiFi II", _model(r"STRIX Z790-E GAMING WIFI II"),
        {1: "CHA_FAN1", 2: "CPU_FAN", 3: "CHA_FAN2", 4: "CHA_FAN3",
         5: "CHA_FAN4", 6: "CHA_FAN5", 7: "AIO_PUMP"},
        _LHM, exact=True),
    # Family rule: other ASUS Z390 boards with the same NCT6798D share the
    # first four channels with the Maximus XI; channels 5-7 vary by model.
    BoardProfile(
        "ASUS Z390 + NCT6798D (family)",
        lambda v, b, c: _asus(v) and "Z390" in b.upper() and c == "nct6798",
        {1: "CHA_FAN1", 2: "CPU_FAN", 3: "CHA_FAN2", 4: "CHA_FAN3"},
        _LHM + " (ROG Maximus XI Hero: same Z390 chipset and NCT6798D chip); "
               "not verified for this exact model", exact=False),
]


def find_profile(board: dict, chip: str) -> Optional[BoardProfile]:
    vendor, name = board.get("board_vendor", ""), board.get("board_name", "")
    for p in BOARD_PROFILES:
        if p.matches(vendor, name, chip):
            return p
    return None


# ----------------------------------------------------------------- analysis

EMPTY_DUTY_PCT = 25.0   # at or above this duty, a connected fan with a tach spins


def _is_cpu_source(label: str) -> bool:
    return bool(re.search(r"peci|cpu|package|tctl", label or "", re.I))


def analyze_header(idx: int, pwm_attr: str, firmware: dict, duty_pct: Optional[float],
                   enable: Optional[int], rpm: Optional[int],
                   profile: Optional[BoardProfile]) -> dict:
    evidence: list[dict] = []
    score: dict[str, float] = {}

    def add(kind: str, text: str, role: Optional[str] = None, weight: float = 0.0):
        evidence.append({"kind": kind, "text": text, "supports": role})
        if role:
            score[role] = score.get(role, 0.0) + weight

    # 1. board profile
    header = profile.headers.get(idx) if profile else None
    if header:
        role = role_for_header(header)
        add("board", f"Board profile says {pwm_attr} is {header} ({profile.name}; source: {profile.source}).",
            role, 3.0 if profile.exact else 2.0)

    # 2. BIOS configuration
    src = firmware.get("temp_source")
    if src:
        cpu_src = _is_cpu_source(src)
        add("bios", f"BIOS SmartFan follows {src}"
                    + (" (CPU temperature). ASUS also defaults chassis fans to the CPU, so this alone is weak."
                       if cpu_src else " (a board sensor, not the CPU)."),
            "cpu" if cpu_src else None, 0.5)
    if firmware.get("has_weight_control"):
        add("bios", "Exposes the weighted-temperature registers ASUS uses for the CPU_FAN header.",
            "cpu", 2.0)
    curve = firmware.get("bios_curve") or []
    if curve:
        lo = min(p["pwm_pct"] for p in curve)
        if lo >= 99:
            add("bios", "BIOS runs this header at a fixed 100% — typical of a pump header (AIO_PUMP / W_PUMP).",
                "pump", 1.0)
        else:
            pts, seen = [], set()
            for p in curve:
                key = round(p["pwm_pct"])
                if key in seen:
                    continue
                seen.add(key)
                pts.append(f"{p['pwm_pct']:.0f}% @ {p['temp']:.0f}°C")
                if p["pwm_pct"] >= 99:
                    break
            add("bios", "BIOS curve: " + " → ".join(pts) + ".")
    if firmware.get("drive") == "dc":
        add("bios", "Header is in DC (voltage) mode — usually a 3-pin case fan.")

    # 3. tach
    fan_attr = f"fan{idx}"
    presence = "unknown"
    if rpm is not None and rpm > 0:
        presence = "detected"
        add("tach", f"{fan_attr} reads {rpm} RPM — a fan with a speed sensor is connected here.")
    elif rpm == 0 and duty_pct is not None and duty_pct >= EMPTY_DUTY_PCT:
        presence = "probably_empty"
        add("tach", f"{fan_attr} reads 0 RPM while this header is driven at {duty_pct:.0f}% — "
                    "probably nothing connected (or a fan/hub without a tach wire).")
    elif rpm == 0:
        add("tach", f"{fan_attr} reads 0 RPM, but the duty is low ({duty_pct or 0:.0f}%) so the fan may simply be stopped.")

    role, best = "unknown", 0.0
    for r, s in score.items():
        if s > best:
            role, best = r, s
    contested = len([s for s in score.values() if s >= 1.0]) > 1
    confidence = "high" if best >= 4 else "medium" if best >= 2 else "low" if best > 0 else "none"
    if contested:
        confidence = "low"
        evidence.append({"kind": "note", "text": "Evidence points in different directions — use Identify to confirm.",
                         "supports": None})

    if header:
        base = ROLE_NAMES.get(role_for_header(header), "Fan")
        num = re.search(r"(\d+)$", header)
        suggested = f"{base}{' ' + num.group(1) if num and role_for_header(header) == 'chassis' else ''} ({header})"
    elif role != "unknown":
        suggested = f"{ROLE_NAMES[role]}? ({pwm_attr})"
    else:
        suggested = f"Header {idx}"

    return {
        "pwm_attr": pwm_attr, "index": idx, "board_header": header,
        "likely_role": role, "role_name": ROLE_NAMES[role], "confidence": confidence,
        "presence": presence, "suggested_name": suggested,
        "duty_pct": duty_pct, "enable": enable, "tach": {"attr": fan_attr, "rpm": rpm},
        "firmware": firmware, "evidence": evidence,
    }


async def collect_insights(backend) -> dict:
    """Gather facts from the backend (read-only) and analyze every PWM header."""
    board = await backend.read_board_info()
    controllers = []
    for ctrl in await backend.discover_controllers():
        pwms = await backend.list_pwm_outputs(ctrl.stable_id)
        if not pwms:
            continue
        profile = find_profile(board, ctrl.name)
        fans = {f.channel_index: f for f in await backend.list_fan_inputs(ctrl.stable_id)}
        headers = []
        for p in pwms:
            reading = await backend.read_pwm(ctrl.stable_id, p.attr)
            rpm = None
            if p.channel_index in fans:
                r = await backend.read_rpm(ctrl.stable_id, fans[p.channel_index].attr)
                rpm = r.value if r else None
            firmware = await backend.read_pwm_details(ctrl.stable_id, p.attr)
            h = analyze_header(p.channel_index, p.attr, firmware, reading.value_pct,
                               reading.enable_mode, rpm, profile)
            h["controller_id"] = ctrl.stable_id
            h["controllable"] = p.controllable
            if not p.controllable:
                h["evidence"].insert(0, {
                    "kind": "note", "supports": None,
                    "text": f"The loaded {ctrl.name} driver exposes this header read-only: "
                            "FanManager can show its speed but cannot set it."})
            headers.append(h)
        pwm_idx = {p.channel_index for p in pwms}
        tach_only = []
        for idx, f in sorted(fans.items()):
            if idx in pwm_idx:
                continue
            r = await backend.read_rpm(ctrl.stable_id, f.attr)
            label = profile.headers.get(idx) if profile else None
            tach_only.append({"attr": f.attr, "rpm": r.value if r else None, "board_header": label})
        controllers.append({
            "stable_id": ctrl.stable_id, "chip": ctrl.name,
            "profile": None if profile is None else
                {"name": profile.name, "source": profile.source, "exact": profile.exact},
            "headers": headers, "tach_only": tach_only,
        })
    return {"board": board, "controllers": controllers}
