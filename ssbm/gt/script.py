"""Fighter command scripts ("subaction events"): decode and time them like the engine does.

Sources (doldecomp/melee):
  - lb/lbcommand.c         generic commands 0-9 (timers, loops, goto/subroutine)
  - ft/ftaction.c          fighter commands >= 10: handler table ftAction_803C06E8 and the
                           word-length table ftAction_803C0870 (parsed at import, not copied)
  - lb/types.h             bitfield layouts (spawn_hitbox_0..4, set_throw_hitbox_*, ...)
  - ft/ftaction.c:ftAction_80073240   the per-tick runner whose timer logic `time_script`
                           reproduces literally (frame_speed_mul = 1).

Opcode = first byte >> 2. Bitfields are allocated MSB-first (Metrowerks PPC), so a field of
width n at bit position p (from the MSB) is (word >> (32 - p - n)) & (2**n - 1).
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from functools import lru_cache

from ..config import DECOMP
from ..hsd import Archive

F32_MAX = 3.4028234663852886e38
GENERIC_LEN = [1, 1, 1, 1, 1, 2, 1, 2, 1, 1]  # ft/types.h DAT_SCRIPT(..., 1,1,1,1,1,2,1,2,1,1)

NAMES = {
    0: "end", 1: "sync_timer", 2: "async_timer", 3: "set_loop", 4: "exec_loop",
    5: "subroutine", 6: "return", 7: "goto", 8: "wait_anim_loop", 9: "bg_flash",
    10: "gfx", 11: "hitbox", 12: "hitbox_damage", 13: "hitbox_size", 14: "hitbox_flag",
    15: "hitbox_remove", 16: "hitbox_clear", 17: "sfx", 18: "smash_sfx", 19: "set_cmd_var",
    20: "flag_x2210_b3b4", 21: "flag_x2210_b1", 22: "flag_x2210_b2", 23: "allow_interrupt",
    24: "flag_x2210_b0", 25: "set_airborne_state", 26: "body_state", 27: "hurtbox_state_all",
    28: "hurtbox_state", 29: "jab_combo", 30: "jab_rapid", 31: "model_flags",
    32: "model_revert", 33: "model_remove", 34: "throw", 35: "held_item_vis",
    36: "article_vis", 37: "fighter_vis", 38: "random_sfx", 40: "tex_anim", 41: "part_anim",
    43: "rumble", 51: "self_damage", 56: "smash_charge", 58: "wind",
}


@lru_cache(maxsize=None)
def fighter_lengths() -> list[int]:
    text = (DECOMP / "src" / "melee" / "ft" / "ftaction.c").read_text(encoding="utf-8")
    m = re.search(r"ftAction_803C0870\[[^\]]*\]\s*=\s*\{(.*?)\};", text, re.S)
    if not m:
        raise LookupError("ftAction_803C0870 length table not found in decomp")
    return [int(x, 10) for x in re.findall(r"\d+", m[1])]


def cmd_words(op: int) -> int:
    if op < 10:
        return GENERIC_LEN[op]
    lens = fighter_lengths()
    if op - 10 >= len(lens):
        raise ValueError(f"opcode {op} outside fighter command table")
    return lens[op - 10]


def _bits(word: int, spec: list[tuple[str, int, bool]]) -> dict[str, int]:
    out, pos = {}, 0
    for name, width, signed in spec:
        v = (word >> (32 - pos - width)) & ((1 << width) - 1)
        if signed and v >> (width - 1):
            v -= 1 << width
        if not name.startswith("_"):
            out[name] = v
        pos += width
    return out


HITBOX_W0 = [("_op", 6, False), ("id", 3, False), ("hit_group", 3, False), ("only_hit_grabbed", 1, False),
             ("bone", 8, False), ("use_common_bone_ids", 1, False), ("damage", 10, False)]
HITBOX_W3 = [("angle", 9, False), ("kbg", 9, False), ("wkb", 9, False), ("item_hit_interaction", 1, False),
             ("ignore_thrown_fighters", 1, False), ("ignore_fighter_scale", 1, False),
             ("clank", 1, False), ("rebound", 1, False)]
HITBOX_W4 = [("bkb", 9, False), ("element", 5, False), ("shield_damage", 8, True),
             ("sfx_severity", 3, False), ("sfx_kind", 5, False), ("hit_grounded", 1, False),
             ("hit_aerial", 1, False)]
ELEMENTS = {0: "normal", 1: "fire", 2: "electric", 3: "slash", 4: "coin", 5: "ice", 6: "sleep",
            7: "sleep_long", 8: "grab", 9: "grounded", 10: "cape", 11: "empty", 12: "disable",
            13: "darkness", 14: "screw_attack", 15: "flower", 16: "none"}  # UNVERIFIED names, ids are raw


def decode(op: int, words: list[int]) -> dict:
    w = words
    if op in (1, 2, 3):
        return {"value": w[0] & 0x3FFFFFF}
    if op == 11:
        d = _bits(w[0], HITBOX_W0)
        size, bx = struct.unpack(">Hh", w[1].to_bytes(4, "big"))
        by, bz = struct.unpack(">hh", w[2].to_bytes(4, "big"))
        d.update(size=size / 256, offset=[bx / 256, by / 256, bz / 256])
        d.update(_bits(w[3], HITBOX_W3))
        d.update(_bits(w[4], HITBOX_W4))
        return d
    if op in (12, 13):
        d = _bits(w[0], [("_op", 6, False), ("id", 3, False), ("value", 23, False)])
        if op == 13:
            d["value"] = d["value"] / 256
        return d
    if op == 14:
        return _bits(w[0], [("_op", 6, False), ("id", 24, False), ("type", 1, False), ("value", 1, False)])
    if op == 15:
        return {"id": w[0] & 0x3FFFFFF}
    if op == 19:
        return _bits(w[0], [("_op", 6, False), ("idx", 2, False), ("value", 24, False)])
    if op in (25, 26, 27):
        return {"state": w[0] & 0x3FFFFFF}
    if op == 28:
        return _bits(w[0], [("_op", 6, False), ("bone", 8, False), ("state", 18, False)])
    if op == 34:
        d = _bits(w[0], [("_op", 6, False), ("kind", 3, False), ("damage", 23, False)])
        d.update(_bits(w[1], [("angle", 9, False), ("kbg", 9, False), ("wkb", 9, False)]))
        d.update(_bits(w[2], [("bkb", 9, False), ("element", 4, False), ("sfx_severity", 3, False),
                              ("sfx_kind", 4, False)]))
        return d
    if op == 51:
        return _bits(w[0], [("_op", 6, False), ("damage", 26, True)])
    if op == 56:
        d = _bits(w[0], [("_op", 6, False), ("charge_frames", 10, False), ("charge_rate", 16, False)])
        d["damage_mul"] = d.pop("charge_rate") / 256
        d.update(_bits(w[1], [("color_anim", 8, False)]))
        return d
    return {}


@dataclass
class Command:
    off: int  # data-block offset of the first word
    op: int
    words: list[int]
    fields: dict
    target: int | None = None  # goto/subroutine destination offset

    @property
    def name(self) -> str:
        return NAMES.get(self.op, f"op{self.op}")


def read_command(ar: Archive, off: int) -> Command:
    op = ar.u8(off) >> 2
    n = cmd_words(op)
    words = [ar.u32(off + 4 * i) for i in range(n)]
    # an unrelocated goto/subroutine pointer is NULL; the engine then nulls the script
    # pointer (CommandInfo.x8.u = NULL) and the script simply stops
    target = ar.ptr(off + 4) if op in (5, 7) else None
    return Command(off, op, words, decode(op, words), target)


def disassemble(ar: Archive, start: int, limit: int = 4096) -> list[Command]:
    """Linear listing from `start` until end/return/goto (not following branches)."""
    out, off = [], start
    for _ in range(limit):
        c = read_command(ar, off)
        out.append(c)
        if c.op in (0, 6, 7):
            break
        off += 4 * len(c.words)
    else:
        raise ValueError(f"{ar.name}: script at {start:#x} did not terminate in {limit} commands")
    return out


@dataclass
class Fired:
    tick: int  # 0 = the run inside Fighter_ChangeMotionState
    cmd: Command


@dataclass
class Timeline:
    fired: list[Fired] = field(default_factory=list)
    ended_at_tick: int | None = None
    wrapped: bool = False   # the animation wrapped (looping state) within the simulated ticks
    runaway: bool = False   # a tick executed >10k commands; stopped (engine would hang)


def time_script(ar: Archive, start: int, anim_frames: float | None = None,
                max_ticks: int | None = None) -> Timeline:
    """Run the script with ftAction_80073240's timer semantics, anim rate 1, anim_start 0.

    Tick t runs with cur_anim_frame = t, wrapping at the animation length for looping
    states (Run, Wait...): their scripts end in a goto back to async timers that are only
    sane once the frame counter wraps. Tick 0 is the run made by
    Fighter_ChangeMotionState with the timer reset to 0. By default one animation cycle
    (plus one tick) is simulated. Mapping ticks to engine frames depends on how the state
    was entered; see `tick_to_frame`.
    """
    tl = Timeline()
    ip: int | None = start
    timer = 0.0
    stack: list = []  # CommandInfo.event_return as a Python list
    length = int(round(anim_frames)) if anim_frames and anim_frames >= 1 else None
    if max_ticks is None:
        max_ticks = (length + 1) if length else 600
    for tick in range(max_ticks):
        if length and tick >= length:
            tl.wrapped = True
        frame_count = float(tick % length) if length else float(tick)
        if ip is None:
            break
        if timer != F32_MAX:
            timer -= 1.0
        guard = 0
        while True:
            if ip is None:
                break
            if timer == F32_MAX:
                if frame_count >= 1.0:
                    break
                timer = -frame_count
            elif timer > 0.0:
                break
            guard += 1
            if guard > 10000:
                tl.runaway = True
                return tl
            c = read_command(ar, ip)
            tl.fired.append(Fired(tick, c))
            nxt = ip + 4 * len(c.words)
            if c.op == 0:
                ip = None
                tl.ended_at_tick = tick
            elif c.op == 1:
                timer += c.fields["value"]
                ip = nxt
            elif c.op == 2:
                timer = c.fields["value"] - frame_count
                ip = nxt
            elif c.op == 3:
                stack.append(nxt)
                stack.append(c.fields["value"])
                ip = nxt
            elif c.op == 4:
                stack[-1] -= 1
                if stack[-1] != 0:
                    ip = stack[-2]
                else:
                    stack.pop()
                    stack.pop()
                    ip = nxt
            elif c.op == 5:
                stack.append(nxt)
                ip = c.target  # None = NULL subroutine: script stops
            elif c.op == 6:
                ip = stack.pop()
            elif c.op == 7:
                ip = c.target
            elif c.op == 8:
                timer = F32_MAX
                ip = nxt
            else:
                ip = nxt
            if timer == F32_MAX:
                break
    return tl


def tick_to_frame(tick: int, entry: str) -> int:
    """Engine frame (1 = first frame of the state) on which a script tick executes.

    'normal':  Fighter_procInput changes state after Fighter_procAnim already ran this frame,
               so tick 0 is frame 1 and tick t is frame t+1.
    'catchup': the entry function calls ftAnim_8006EBA4 right after the change (see
               gt/entry.py), so ticks 0 and 1 both run on frame 1 and tick t is frame t.
    """
    if entry == "catchup":
        return max(1, tick)
    return tick + 1
