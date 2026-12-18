"""Runtime addresses and struct offsets, taken from the decomp (NTSC 1.02).

  Fighter      every `/* fp+XXX */ <type> <name>;` annotation in ft/types.h struct Fighter
  StaticPlayer pl/player.h (offsets in its comments; the first three fields are 0x0/0x4/0x8)
  globals      config/GALE01/symbols.txt (player_slots, ...)
"""
from __future__ import annotations

import re
from functools import lru_cache

from ..config import DECOMP
from ..dol import load_symbols

GOBJ_USER_DATA = 0x2C  # HSD_GObj.user_data -> Fighter*
STATIC_PLAYER_SIZE = 0xE90
STATIC_PLAYER = {  # name: (offset, struct code)
    "player_state": (0x00, ">i"), "ckind": (0x04, ">i"), "pkind": (0x08, ">i"),
    "facing_direction": (0x40, ">f"), "costume_id": (0x44, ">B"), "team": (0x47, ">B"),
    "pad_port": (0x48, ">B"), "cpu_level": (0x49, ">B"), "damage_percent": (0x60, ">h"),
    "stocks": (0x8E, ">b"), "player_entity": (0xB0, ">I"), "sub_entity": (0xB4, ">I"),
}

_ANN = re.compile(r"/\*\s*fp\+([0-9A-Fa-f]+)\s*\*/\s*([\w\s\*]+?)\s+(\w+)(\[[^\]]*\])?\s*;")


@lru_cache(maxsize=1)
def fighter_fields() -> dict[str, tuple[int, str]]:
    """Fighter field -> (offset from the Fighter base, C type). Includes the embedded
    CollData (lb/types.h, annotated with absolute fp+ offsets) under a "coll_" prefix,
    e.g. coll_cur_pos = 0x6F4, coll_floor = 0x83C (SurfaceData; .index is its first s32)."""
    text = (DECOMP / "src" / "melee" / "ft" / "types.h").read_text(encoding="utf-8")
    start = text.index("struct Fighter {")
    body = text[start:text.index("\n};", start)]
    out: dict[str, tuple[int, str]] = {}
    for off, typ, name, _arr in _ANN.findall(body):
        out.setdefault(name, (int(off, 16), " ".join(typ.split())))
    lb = (DECOMP / "src" / "melee" / "lb" / "types.h").read_text(encoding="utf-8")
    cstart = lb.index("struct CollData {")
    cbody = lb[cstart:lb.index("\n};", cstart)]
    for off, typ, name, _arr in _ANN.findall(cbody):
        out.setdefault("coll_" + name, (int(off, 16), " ".join(typ.split())))
    return out


def fighter_offset(name: str) -> int:
    try:
        return fighter_fields()[name][0]
    except KeyError:
        raise KeyError(f"Fighter field {name!r} not annotated in the decomp") from None


@lru_cache(maxsize=None)
def fighter_var_offset(kind_dir: str, member: str) -> int:
    """Fighter offset of a character variable: `member` of struct <kind_dir>_FighterVars in
    ft/kinds/<kind_dir>/types.h, from its /* fp+XXX */ annotation (e.g. ("ftPeach", "attacks4_motion_id") -> 0x2234,
    Peach's remembered forward smash item; ("ftSeak", "x0") -> Sheik's stored needles). Raises when not annotated."""
    text = (DECOMP / "src" / "melee" / "ft" / "kinds" / kind_dir / "types.h").read_text(encoding="utf-8")
    head = f"struct {kind_dir}_FighterVars {{"
    if head not in text:
        raise KeyError(f"{head} not in ft/kinds/{kind_dir}/types.h")
    body = text[text.index(head):]
    body = body[:body.index("};")]
    m = re.search(r"/\*\s*fp\+([0-9A-Fa-f]+)\s*\*/[^;]*?\b" + re.escape(member) + r"\s*;", body)
    if not m:
        raise KeyError(f"{kind_dir}_FighterVars.{member} not annotated in the decomp")
    return int(m.group(1), 16)


@lru_cache(maxsize=1)
def symbols():
    return load_symbols()


def player_slot(slot: int) -> int:
    return symbols()["player_slots"].address + slot * STATIC_PLAYER_SIZE
