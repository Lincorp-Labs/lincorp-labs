"""Controller values: what a scripted input becomes inside the game.

Felk's set_gc_buttons takes floats in [-1, 1] and writes raw stick bytes lround(128 + 127 x)
(Source/Core/Core/HW/GCPadEmu.cpp MapFloat): halves round up, so -0.5 is -63 and +0.5 is +64
(checked against Dolphin's own poll, 2026-12-13; Python's round, half to even, gave -64). The game then (sysdolphin controller.c):
  - HSD_PadClamp, type 0 (gmmain.c: shift 1, min 0, max 80): if the raw offset vector is
    longer than 80, scale it back onto radius 80 (angle preserved; s8 truncation);
  - HSD_PadScale: normalized = raw offset / scale_stick, scale_stick = 80 (gmmain.c:51).
Fighter code then applies its own deadzones (PlCo: 0.28 horizontal/vertical...).

Use `stick(vx, vy)` to ask for exact in-game normalized values: it returns the Felk floats
whose raw bytes reproduce them (raw = round(80 v)).
"""
from __future__ import annotations

import math


def raw_offset(x: float) -> int:
    """Felk float -> raw stick offset from center (128): Dolphin's lround of the positive sum 128 + 127 x."""
    return math.floor(127 * max(-1.0, min(1.0, x)) + 0.5)


def raw_trigger(v: float) -> int:
    """Felk float -> raw analog trigger byte (MapFloat, lround(255 v))."""
    return math.floor(255 * max(0.0, min(1.0, v)) + 0.5)


def ingame(x: float, y: float) -> tuple[float, float]:
    """Felk floats -> the game's normalized stick after clamp and scale."""
    rx, ry = raw_offset(x), raw_offset(y)
    r = math.hypot(rx, ry)
    if r > 80:
        rx, ry = int(rx * 80 / r), int(ry * 80 / r)  # s8 assignment truncates toward zero
    return rx / 80, ry / 80


def stick(vx: float, vy: float = 0.0) -> dict:
    """Felk inputs {"StickX", "StickY"} producing in-game normalized (vx, vy)."""
    return {"StickX": round(80 * vx) / 127, "StickY": round(80 * vy) / 127}


def cstick(vx: float, vy: float = 0.0) -> dict:
    return {"CStickX": round(80 * vx) / 127, "CStickY": round(80 * vy) / 127}
