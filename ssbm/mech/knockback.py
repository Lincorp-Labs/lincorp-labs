"""Knockback, hitstun, launch angle, DI and a point-mass launch trajectory.

Mirrors (doldecomp/melee):
  ftColl_80079AB0          knockback formula (KNOCKBACK macro), cap at x108
  ftCo_Damage_CalcKnockback crouch (kb_squat_mul), ice, smash-charge multipliers, armor, kb_min
  ftCo_8008DCE0            hitstun = max(1, int(kb * x154)); launch speed = kb * x100
  ftCo_Damage_CalcAngle    the 361 ("Sakurai") angle: x144 airborne; grounded 0 below
                           x14C, ramping to x148 degrees by x150
  ftCo_8008E5A4            DI: angle += x1A8 deg * |stick|^2 * sin^2(stick vs trajectory),
                           sign from the cross product
  ftCo_Damage_OnEveryHitlag / OnExitHitlag   SDI (sdi_pos_scale per qualifying input) and
                           ASDI (x4BC) displacement

Constants are read from data/gt/common.json (PlCo.dat via ssbm.gt.common).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import lru_cache

from ..config import DATA


@lru_cache(maxsize=1)
def C() -> dict:
    path = DATA / "gt" / "common.json"
    if not path.exists():
        from ..gt import common
        common._main([])
    return json.loads(path.read_text(encoding="utf-8"))["fields"]


@dataclass
class Hit:
    damage: float
    angle: int
    kbg: int
    bkb: int
    wkb: int = 0


def knockback(hit: Hit, target_percent: float, weight: float, *, staled_damage: float | None = None,
              crouching: bool = False, charging_smash: bool = False, on_ice_state: bool = False,
              armor: float = 0.0, attack_ratio: float = 1.0, defense_ratio: float = 1.0,
              global_ratio: float = 1.0) -> float:
    """Knockback dealt by `hit` to a target at `target_percent` (before the hit).

    As in the engine: the formula's percent term is the target's percent truncated to an
    integer plus the damage this hit adds (x1838_percentTemp); `staled_damage` is the
    damage after staleness (unk_count), defaulting to hit.damage.
    """
    c = C()
    d = hit.damage if staled_damage is None else staled_damage
    w = weight * c["xF4"]
    if hit.wkb:
        inner = c["x118"] * c["x110"] + c["x114"] * (c["x118"] * hit.wkb)
    else:
        p = int(target_percent) + d
        inner = c["x110"] * p + c["x114"] * (d * p)
    kb = defense_ratio * (attack_ratio * (global_ratio * (
        0.01 * hit.kbg * (c["x11C"] * ((c["xF8"] - (w * c["xF8"]) / (1.0 + w)) * inner) + c["x120"]) + hit.bkb)))
    kb = min(kb, c["x108"])
    if crouching:
        kb *= c["kb_squat_mul"]
    if on_ice_state:
        kb *= c["kb_ice_mul"]
    if charging_smash:
        kb *= c["kb_smashcharge_mul"]
    kb -= armor
    return max(kb, c["kb_min"])


def hitstun_frames(kb: float) -> int:
    return max(1, int(kb * C()["x154"]))


def launch_speed(kb: float) -> float:
    return kb * C()["x100"]


def launch_angle_deg(hit_angle: int, kb: float, target_airborne: bool) -> float:
    c = C()
    if hit_angle != 361:
        return float(hit_angle)
    if target_airborne:
        return math.degrees(c["x144_radians"])
    if kb < c["x14C"]:
        return 0.0
    a = c["x148"] * ((kb - c["x14C"]) / (c["x150"] - c["x14C"])) + 1
    return min(a, c["x148"])


def apply_di(angle_deg: float, stick_x: float, stick_y: float) -> float:
    """Trajectory angle after DI with the control stick at (stick_x, stick_y) in [-1, 1]."""
    if not (stick_x or stick_y):
        return angle_deg
    vx, vy = math.cos(math.radians(angle_deg)), math.sin(math.radians(angle_deg))
    kb_mag2 = vx * vx + vy * vy
    f3 = vy * stick_x + (-vx) * stick_y
    f30 = f3 * f3 / kb_mag2
    if vx * stick_y - vy * stick_x < 0:  # z of (kb_vel x stick)
        f30 = -f30
    return angle_deg + C()["x1A8"] * f30


def sdi_distance() -> float:
    return C()["sdi_pos_scale"]


def asdi_distance() -> float:
    return C()["x4BC"]


def tumble(kb: float) -> bool:
    """Damage animation level 3 (tumble-capable) per ftCo_8008D8E8 on hitstun-scaled kb."""
    return kb * C()["x154"] >= C()["x160"]


def trajectory(x: float, y: float, kb: float, angle_deg: float, gravity: float, terminal_velocity: float,
               frames: int | None = None, blast_zone: dict | None = None) -> list[tuple[float, float]]:
    """Point-mass flight after launch: knockback velocity decays by x204 per frame along
    its direction; the fighter's own vertical velocity takes gravity and is clamped at
    terminal velocity. Ignores collision, DI changes mid-flight and hitlag displacement.
    Returns positions per frame (stops when a blast zone is crossed if given)."""
    c = C()
    decay = c["x204_knockbackFrameDecay"]
    sp = launch_speed(kb)
    a = math.radians(angle_deg)
    kvx, kvy = sp * math.cos(a), sp * math.sin(a)
    svy = 0.0
    n = frames if frames is not None else max(1, hitstun_frames(kb)) + 120
    out = [(x, y)]
    for _ in range(n):
        x += kvx
        y += kvy + svy
        svy = max(svy - gravity, -terminal_velocity)
        mag = math.hypot(kvx, kvy)
        if mag > 0:
            nm = max(mag - decay, 0.0)
            kvx, kvy = kvx * nm / mag, kvy * nm / mag
        out.append((x, y))
        if blast_zone and (x < blast_zone["left"] or x > blast_zone["right"] or y > blast_zone["top"] or y < blast_zone["bottom"]):
            break
    return out
