"""Read the live game state from a running Dolphin into plain dicts (decomp names)."""
from __future__ import annotations

import struct
from functools import lru_cache

from .. import decomp
from ..gt.fighters import roster
from . import layout as L
from .dolphin import Dolphin

FIGHTER_READ = [  # (output key, Fighter field, kind)
    ("kind", "kind", "s32"), ("motion_id", "motion_id", "s32"), ("anim_id", "anim_id", "s32"),
    ("facing", "facing_dir", "f32"), ("self_vel", "self_vel", "vec3"), ("kb_vel", "x8c_kb_vel", "vec3"),
    ("pos", "cur_pos", "vec3"), ("prev_pos", "prev_pos", "vec3"), ("airborne", "ground_or_air", "s32"),
    ("ground_vel", "gr_vel", "f32"), ("anim_frame", "cur_anim_frame", "f32"),
    ("frame_speed", "frame_speed_mul", "f32"), ("percent", "x1830_percent", "f32"),
    ("hitlag", "x195c_hitlag_frames", "f32"), ("jumps_used", "x1968_jumpsUsed", "u8"),
    ("shield", "shield_health", "f32"), ("body_state", "x1988", "s32"),
    ("ledge_cooldown", "x2064_ledgeCooldown", "s32"),
]


@lru_cache(maxsize=None)
def _motion_names(kind: int) -> dict[int, str]:
    names = decomp.invert(decomp.common_motion_states())
    r = next((x for x in roster() if x.kind == kind), None)
    if r:
        names.update(decomp.invert(decomp.fighter_motion_states(r.kind_dir)))
    return names


@lru_cache(maxsize=1)
def _ckinds() -> dict[int, str]:
    text = (decomp.FT / "forward.h").read_text(encoding="utf-8")
    return decomp.invert(decomp.parse_enums(text)["CharacterKind"])


def read_fighter(d: Dolphin, fp: int) -> dict:
    out: dict = {"addr": f"{fp:#010x}"}
    for key, field, kind in FIGHTER_READ:
        a = fp + L.fighter_offset(field)
        if kind == "vec3":
            out[key] = d.vec(a, 3)
        elif kind == "f32":
            out[key] = d.f32(a)
        elif kind == "s32":
            out[key] = d.s32(a)
        elif kind == "u8":
            out[key] = d.u8(a)
    out["motion"] = _motion_names(out["kind"]).get(out["motion_id"])
    out["airborne"] = bool(out["airborne"])
    return out


def read_players(d: Dolphin) -> list[dict]:
    players = []
    for slot in range(4):
        base = L.player_slot(slot)
        sp = {k: struct.unpack(code, d.read(base + off, struct.calcsize(code)))[0]
              for k, (off, code) in L.STATIC_PLAYER.items()}
        if sp["player_state"] == 0 and sp["player_entity"] == 0:
            continue
        p = {"port": slot + 1, "character_kind": _ckinds().get(sp["ckind"], sp["ckind"]),
             "player_kind": sp["pkind"], "stocks": sp["stocks"], "costume": sp["costume_id"],
             "cpu_level": sp["cpu_level"], "hud_percent": sp["damage_percent"]}
        if 0x80000000 <= sp["player_entity"] < 0x81800000:
            fp = d.u32(sp["player_entity"] + L.GOBJ_USER_DATA)
            if 0x80000000 <= fp < 0x81800000:
                p["fighter"] = read_fighter(d, fp)
        players.append(p)
    return players
