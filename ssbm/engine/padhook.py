"""Scripted inputs delivered inside the game's logic frame, not through Dolphin's controller.

Why: the scene loop (gm_801A4D34) runs a logic frame for each controller poll in HSD's pad queue, and the polls come
from a periodic OS alarm at 1/60 s (lb_80019... OSSetPeriodicAlarm), while Felk's frameadvance callback, where the
worker sets the controller, follows the video interrupt at 59.94 Hz. The two drift past each other: on 2026-10-13 a
Sheik clip on Yoshi's Story ran with every poll capturing the input set at the point before it until frame 356, then
the one before that for the rest of the run (no torn rows, the queue never held more than one poll). A scripted line
then plays one frame late on Dolphin from there on (a jump out of a landing pressed a frame later), while the sim, fed
per logic frame, does not slip. Slippi's playback avoids the same thing by restoring each frame's inputs from inside
the frame.

What: a hook at the entry of lb_800198E0 (the loop's call of HSD_PadRenewMasterStatus, once per logic frame, before
the game reads the queue). When the block below is armed for a port and its tag equals the logic-frame counter
(gm_80479D58 +0, which the loop increments later in the same iteration, so it still holds the value the worker read
at the preceding point), the queue entry about to be read (queue[qread]) gets the worker's PADStatus for that port.
Melee's own processing (clamping, scaling, press detection, UCF's raw history) then runs on it as on a real poll.
Before overwriting, the hook keeps Dolphin's own polled entry, so the worker can tell, every frame, whether its
encoding matches what Dolphin would have delivered (equal, or equal to the previous frame's: the drift).

Block (BLOCK): +0 port mask (bit p), +4 tag, +8 4 x PADStatus (12 bytes), +0x38 entries injected, +0x3C tag
mismatches, +0x40 the counter at the last mismatch, +0x44 frames with an empty queue, +0x48 4 x Dolphin's own entry.
"""
from __future__ import annotations

from . import layout as L
from .pad import raw_offset, raw_trigger
from .ppc import Asm, branch
from .services import TOURNAMENT

BLOCK = TOURNAMENT[0] + 0x9400               # above ssbm.engine.services (0x9000..~0x9200)
CODE = BLOCK + 0x80
TAG, ENTRIES, INJECTED, MISMATCH, LAST_MISMATCH, EMPTY, ORIG = 0x4, 0x8, 0x38, 0x3C, 0x40, 0x44, 0x48
STATUS = 12                                  # sizeof(PADStatus)
QUEUE_ENTRY = 4 * STATUS                     # HSD_PadData: stat[4]

# PADStatus.button bits (dolphin/pad.h)
BUTTONS = {"Left": 0x1, "Right": 0x2, "Down": 0x4, "Up": 0x8, "Z": 0x10, "R": 0x20, "L": 0x40,
           "A": 0x100, "B": 0x200, "X": 0x400, "Y": 0x800, "Start": 0x1000}


def _sym(name: str) -> int:
    return L.symbols()[name].address


def build() -> list[tuple[int, bytes]]:
    at = _sym("lb_800198E0")
    from .. import iso
    from ..dol import Dol
    with iso.open_default() as d:
        replaced = Dol(d.dol()).u32(at)
    if replaced != 0x7C0802A6:                                       # mflr r0
        raise RuntimeError(f"lb_800198E0 does not start with mflr r0 ({replaced:08X})")
    a = Asm()
    a.mflr(0).stw(0, 4, 1).stwu(1, -0x40, 1).stmw(26, 0x08, 1)
    a.load(31, BLOCK).lwz(30, 0, 31).cmpwi(30, 0).beq("exit")       # r30 = port mask
    a.load(29, _sym("gm_80479D58")).lwz(29, 0, 29)                   # r29 = logic frames run
    a.lwz(28, TAG, 31).cmpw(28, 29).bne("mismatch")
    a.load(27, _sym("HSD_PadLibData"))
    a.lbz(26, 3, 27).cmpwi(26, 0).beq("empty")                       # qcount
    a.lbz(26, 1, 27).mulli(26, 26, QUEUE_ENTRY).lwz(28, 8, 27).add(28, 28, 26)   # r28 = &queue[qread]
    for p in range(4):
        a.andi_(26, 30, 1 << p).beq(f"skip{p}")
        for w in range(0, STATUS, 4):
            a.lwz(26, p * STATUS + w, 28).stw(26, ORIG + p * STATUS + w, 31)
            a.lwz(26, ENTRIES + p * STATUS + w, 31).stw(26, p * STATUS + w, 28)
        a.label(f"skip{p}")
    a.lwz(26, INJECTED, 31).addi(26, 26, 1).stw(26, INJECTED, 31).b("exit")
    a.label("mismatch")
    a.lwz(26, MISMATCH, 31).addi(26, 26, 1).stw(26, MISMATCH, 31).stw(29, LAST_MISMATCH, 31).b("exit")
    a.label("empty")
    a.lwz(26, EMPTY, 31).addi(26, 26, 1).stw(26, EMPTY, 31)
    a.label("exit")
    a.lmw(26, 0x08, 1).addi(1, 1, 0x40).lwz(0, 4, 1).mtlr(0)
    a.word(replaced)
    a.b_abs(at + 4)
    body = a.assemble(CODE)
    assert CODE + len(body) <= TOURNAMENT[1]
    return [(BLOCK, bytes(0x80)), (CODE, body), (at, branch(at, CODE))]


def _s8(v: float) -> int:
    """Felk's float -> the stick byte's offset from centre (GCPadEmu MapFloat: lround(128 + 127 x)), as a byte."""
    return raw_offset(float(v)) & 0xFF


def status(pad: dict | None) -> bytes:
    """The PADStatus a poll returns for a Felk input dict (None or {} = neutral). Checked against Dolphin's own polls
    every frame by the worker (padhook ORIG); see encode() in felk_worker for the copy it runs."""
    pad = pad or {}
    b = sum(bit for k, bit in BUTTONS.items() if pad.get(k))
    tl = raw_trigger(float(pad.get("TriggerLeft", 0.0)))
    tr = raw_trigger(float(pad.get("TriggerRight", 0.0)))
    return bytes([b >> 8, b & 0xFF, _s8(pad.get("StickX", 0.0)), _s8(pad.get("StickY", 0.0)),
                  _s8(pad.get("CStickX", 0.0)), _s8(pad.get("CStickY", 0.0)), tl, tr, 0, 0, 0, 0])
