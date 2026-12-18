"""Items in the running game: the engine layer's view of turnips, lasers, needles and the rest.

Items are GObjs on their own p-link list (HSD_GObjPLinkHead[HSD_GOBJ_PLINK_ITEM = 9],
sysdolphin gobj.h; each GObj's next at +8, its user data, the Item struct, at +0x2C). The Item
fields read here are the decomp's (melee/it/types.h), whose names carry their offsets past the
first ones: kind +0x10, msid (state) +0x24, facing +0x2C, x40_vel +0x40, pos +0x4C,
ground_or_air +0xC0, owner (a fighter GObj) +0x518, x5CC_currentAnimFrame +0x5CC,
xD44_lifeTimer +0xD44, the first hitbox's state +0x5D4 and damage +0x5E0.

items(eng) walks the list once (a few memory round trips), so it suits frame-by-frame probes,
not the worker's fixed per-frame trace.
"""
from __future__ import annotations

import re
from functools import lru_cache

from ..config import DECOMP

PLINK_HEAD = 0x804D782C          # HSD_GObjPLinkHead (symbols.txt: .sbss)
PLINK_ITEM = 9
GOBJ_NEXT, GOBJ_USER_DATA = 0x8, 0x2C
FIELDS = {"kind": ("s32", 0x10), "msid": ("s32", 0x24), "facing": ("f32", 0x2C),
          "vx": ("f32", 0x40), "vy": ("f32", 0x44), "x": ("f32", 0x4C), "y": ("f32", 0x50),
          "airborne": ("s32", 0xC0), "owner": ("u32", 0x518), "anim_frame": ("f32", 0x5CC),
          "life": ("f32", 0xD44),
          # the first of four hitboxes (ItemHitbox x5D4, x710, x84C, x988: a HitCapsule each):
          # its state (0 off, 1 on: lb/forward.h HitCapsuleState) and damage
          "hitbox": ("s32", 0x5D4), "hit_damage": ("f32", 0x5E0)}
MAX_ITEMS = 64


@lru_cache(maxsize=1)
def item_kinds() -> dict[int, str]:
    """ItemKind value -> name (melee/it/forward.h, e.g. It_Kind_Peach_Turnip): the enum's
    entries in order, each value also in its hex comment ("/* 00 */ It_Kind_Capsule,"); the
    aliases at its end (It_Kind_Common_Start = ...) are left out."""
    text = (DECOMP / "src" / "melee" / "it" / "forward.h").read_text(encoding="utf-8")
    body = text[text.index("typedef enum ItemKind {"):]
    body = body[:body.index("} ItemKind;")]
    out, n = {}, 0
    for m in re.finditer(r"(?:/\*\s*([0-9A-Fa-f]+)\s*\*/\s*)?(It_Kind_\w+)\s*(=)?", body):
        if m.group(3):
            break
        n = int(m.group(1), 16) if m.group(1) else n
        out[n] = m.group(2)
        n += 1
    return out


def items(eng) -> list[dict]:
    """Every live item: its GObj address, kind (and name), state, position, velocity, ground or
    air, owner GObj, animation frame, life timer."""
    head = eng.mem([("u32", PLINK_HEAD)])[0]
    if not 0x80000000 <= head < 0x81800000:
        return []
    g = eng.mem([("u32", head + 4 * PLINK_ITEM)])[0]
    out = []
    names = item_kinds()
    while 0x80000000 <= g < 0x81800000 and len(out) < MAX_ITEMS:
        nxt, ip = eng.mem([("u32", g + GOBJ_NEXT), ("u32", g + GOBJ_USER_DATA)])
        if 0x80000000 <= ip < 0x81800000:
            vals = eng.mem([(t, ip + off) for t, off in FIELDS.values()])
            it = dict(zip(FIELDS, vals))
            it["gobj"] = g
            it["name"] = names.get(it["kind"], str(it["kind"])).replace("It_Kind_", "")
            out.append(it)
        g = nxt
    return out
