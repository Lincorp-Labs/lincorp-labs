"""Named per-frame traces of fighters: which fields to read, and rows back as dicts.

The fighter fields (decomp names through ssbm.engine.layout) are defined once here; step-program
conditions (ssbm.engine.pool.COND_FIELDS) use the same map. A field is
(type, Fighter field | [(field, offset), ...] summed | None for a raw offset, extra offset).

    tr = Tracer(eng, {"me": 0, "opp": 1}, ["motion", "x", "hitlag", "airborne"])
    rows = tr.run(steps=..., n=120)            # eng.run with the trace, parsed
    rows[5]["me"]["motion"], rows[5]["j"]
    print(seq(rows, "me"))                     # Wait@0 KneeBend@3 JumpF@7 ...
    j = first(rows, lambda r: r["opp"]["hitlag"] > 0)

Motion ids are shown by name for common states (ftCo_MS_*, without the prefix); character-specific
states (ids above ftCo_MS_Count) stay numbers.
"""
from __future__ import annotations

from typing import Callable, Iterable

from . import layout as L

# name -> (type, field or summed [(field, off)] or None, extra offset)
FIELDS: dict[str, tuple] = {
    "motion": ("s32", "motion_id", 0),
    "frame": ("f32", "cur_anim_frame", 0),
    "x": ("f32", "cur_pos", 0),
    "y": ("f32", "cur_pos", 4),
    "vx": ("f32", "self_vel", 0),
    "vy": ("f32", "self_vel", 4),
    # a launched fighter rises on its knockback velocity while gravity already pulls its own below 0
    # (Sheik's down throw on Fox: self -0.23, knockback +2.6 on the release frame): "falling" is the sum
    "vy_total": ("f32", [("self_vel", 4), ("x8c_kb_vel", 4)], 0),
    "airborne": ("s32", "ground_or_air", 0),
    "facing": ("f32", "facing_dir", 0),
    "percent": ("f32", "x1830_percent", 0),
    "hitlag": ("f32", "x195c_hitlag_frames", 0),
    "shield": ("f32", "shield_health", 0),
    "hurt": ("s32", "x198C", 0),                    # hurtbox state: 2 = intangible
    # the move script's body_state (ftColl_8007B62C): 0 normal, 1 invincible, 2 intangible (rolls, spot dodge, ...);
    # "hurt" above stays 0 through a roll
    "body": ("s32", "x1988", 0),
    "intang": ("s32", "x1990", 0),                  # ledge intangibility timer
    "jumps": ("u8", "x1968_jumpsUsed", 0),
    # the four hitbox slots' states summed (HitCapsule.state, fp+0x914, 0x138 apart): 0 = no hitbox out
    "hitboxes": ("u32", [("x914", 0x138 * i) for i in range(4)], 0),
    "iasa": ("u8", None, 0x2218),                   # raw byte; bit 0x80 = allow_interrupt (not reliable: see actionable)
    # world height of the ECB's bottom point: CollData position y + ECB bottom offset y
    "ecb_bottom": ("f32", [("coll_cur_pos", 4), ("coll_ecb", 0xC)], 0),
    "ecb_bot_rel": ("f32", "coll_desired_ecb", 0xC),
    "ecb_lock": ("s32", "ecb_lock", 0),
    # this frame's controller state as the fighter read it
    "stick_x": ("f32", "lstick", 0), "stick_y": ("f32", "lstick", 4),
    "cstick_x": ("f32", "cstick", 0), "cstick_y": ("f32", "cstick", 4),
    "trigger": ("f32", "triggers", 0),
    "buttons": ("u32", "held_buttons", 0),
    "jab_count": ("s32", "x1A54", 0),               # A presses + releases counted toward rapid jab (ftCo_Attack_800D6A50)
    "jab_window": ("f32", "hitlag_mul", 0),         # frames left to press A for the next jab (checkAttack12; misnamed)
    # a hit's launch momentum (kept apart from self_vel) and, in a damage state, the hitstun frames left (the damage
    # motion vars, ftCommon_MotionVars_damage.x0; another state's var outside them): combo's KO-check stop rule
    "kb_vx": ("f32", "x8c_kb_vel", 0), "kb_vy": ("f32", "x8c_kb_vel", 4),
    "hitstun": ("f32", None, 0x2340),
}
DEFAULT = ["motion", "frame", "x", "y", "airborne", "percent", "hitlag", "iasa"]


def _parts(fp: int, spec: tuple) -> list[tuple[str, int]]:
    t, name, extra = spec
    if isinstance(name, list):
        return [(t, fp + L.fighter_offset(n) + off) for n, off in name]
    return [(t, fp + (L.fighter_offset(name) if name else 0) + extra)]


def nm(motion: int) -> str:
    from ssbm.engine.pool import NAMES          # lazy: pool imports this module
    return NAMES.get(motion, str(motion)).replace("ftCo_MS_", "")


class Tracer:
    """Fields of several fighters (label -> fighter slot) per frame."""

    def __init__(self, eng, who: dict[str, int], fields: Iterable[str] = DEFAULT, extra: dict[str, tuple] | None = None):
        self.eng = eng
        self.who = dict(who)
        self.fields = list(fields)
        self.defs = {**FIELDS, **(extra or {})}
        unknown = [f for f in self.fields if f not in self.defs]
        if unknown:
            raise KeyError(f"unknown trace fields {unknown}; known: {', '.join(self.defs)}")
        fps = eng.fighter_ptrs()
        self.ops: list = []
        self._layout: list[tuple[str, str, int]] = []      # (label, field, number of ops summed)
        for label, slot in self.who.items():
            for f in self.fields:
                parts = _parts(fps[slot], self.defs[f])
                self.ops += parts
                self._layout.append((label, f, len(parts)))

    def parse(self, raw: list[list]) -> list[dict]:
        rows = []
        for r in raw:
            row: dict = {"j": r[0], **{label: {} for label in self.who}}
            i = 1
            for label, f, k in self._layout:
                vals = r[i:i + k]
                row[label][f] = vals[0] if k == 1 else sum(vals)
                i += k
            rows.append(row)
        return rows

    def run(self, inputs: list[dict] | None = None, **kw) -> list[dict]:
        """Engine.run with this trace; j counts from 0 at the first frame of this call."""
        raw = self.eng.run(inputs or [], trace=self.ops, **kw)
        rows = self.parse(raw)
        for j, row in enumerate(rows):
            row["j"] = j
        return rows


def first(rows: list[dict], pred: Callable[[dict], bool], start: int = 0) -> int | None:
    """Index of the first row from `start` on where pred(row) holds."""
    return next((i for i in range(max(0, start), len(rows)) if pred(rows[i])), None)


def seq(rows: list[dict], *labels: str, field: str = "motion") -> str:
    """Compressed state sequence: "Wait@0 KneeBend@3 ..." (several labels: "Wait/Guard@0 ...")."""
    out, last = [], None
    for r in rows:
        cur = tuple(nm(r[lb][field]) if field == "motion" else r[lb][field] for lb in labels)
        if cur != last:
            out.append("/".join(map(str, cur)) + f"@{r['j']}")
            last = cur
    return " ".join(out)


def write_percent(eng, slot: int, percent: float) -> None:
    """Fighter damage and the HUD's (both, or the HUD shows the old number)."""
    fp = eng.fighter_ptrs()[slot]
    eng.mem(writes=[("f32", fp + L.fighter_offset("x1830_percent"), float(percent)),
                    ("s16", L.player_slot(slot) + L.STATIC_PLAYER["damage_percent"][0], int(percent))])
