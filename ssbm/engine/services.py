"""Engine services: ask the game itself to do things that have no input, through a mailbox read by
a hook at the entry of Fighter_procInput (the fighter's input proc, priority 3; at entry only r3 =
gobj and LR are live, so the hook may call game functions).

  request_motion(eng, slot, msid, frame=0.0)   the leader of `slot` calls
      Fighter_ChangeMotionState(gobj, msid, flags, frame, rate, blend, NULL) on its next input
      proc: a state entered through the game's own state change (tumble, knockdown, any state
      the applier cannot reach with inputs), not by writing the motion id

The hook and mailbox live in the upper part of the Tournament Mode code region (0x8019A0E0 on),
below which ssbm.replay.resim puts its hooks. Engines get them with Engine.launch(services=True);
available() tells whether an engine has them.

Mailbox per port (32 bytes): +0 request flag, +4 msid, +8 motion flags, +12 anim start (f32),
+16 anim speed (f32), +20 anim blend (f32), +24 requests served (u32).
"""
from __future__ import annotations

import struct

from . import layout as L
from .ppc import Asm, branch

TOURNAMENT = (0x801910E0, 0x8019AF4C)        # gmtou_0/gmtou_1 .text: never runs unless Tournament mode does
SERVICES = TOURNAMENT[0] + 0x9000
MBOX = 32
CODE = SERVICES + 4 * MBOX


def _sym(name: str) -> int:
    return L.symbols()[name].address


def build() -> list[tuple[int, bytes]]:
    at = _sym("Fighter_procInput")
    from .. import iso
    from ..dol import Dol
    with iso.open_default() as d:
        replaced = Dol(d.dol()).u32(at)
    if replaced != 0x7C0802A6:                                       # mflr r0
        raise RuntimeError(f"Fighter_procInput does not start with mflr r0 ({replaced:08X})")
    a = Asm()
    a.mflr(0).stw(0, 4, 1).stwu(1, -0x90, 1).stmw(3, 0x08, 1)       # r3 = gobj
    a.lwz(31, L.GOBJ_USER_DATA, 3)                                   # r31 = Fighter
    a.lbz(4, L.fighter_offset("player_idx"), 31).cmplwi(4, 3).bgt("exit")
    a.mulli(5, 4, L.STATIC_PLAYER_SIZE).load(6, _sym("player_slots")).add(5, 5, 6)
    a.lwz(5, L.STATIC_PLAYER["player_entity"][0], 5).cmpw(5, 3).bne("exit")   # leaders only
    a.mulli(4, 4, MBOX).load(5, SERVICES).add(30, 5, 4)             # r30 = this port's mailbox
    a.lwz(4, 0, 30).cmpwi(4, 1).bne("exit")
    a.li(4, 0).stw(4, 0, 30)
    a.lwz(3, 0x08, 1).lwz(4, 4, 30).lwz(5, 8, 30).lfs(1, 12, 30).lfs(2, 16, 30).lfs(3, 20, 30).li(6, 0)
    a.call(_sym("Fighter_ChangeMotionState"))
    a.lwz(4, 24, 30).addi(4, 4, 1).stw(4, 24, 30)
    a.label("exit")
    a.lmw(3, 0x08, 1).addi(1, 1, 0x90).lwz(0, 4, 1).mtlr(0)
    a.word(replaced)
    a.b_abs(at + 4)
    body = a.assemble(CODE)
    assert CODE + len(body) <= TOURNAMENT[1]
    return [(SERVICES, bytes(4 * MBOX)), (CODE, body), (at, branch(at, CODE))]


def available(eng) -> bool:
    if getattr(eng, "backend", "dolphin") == "sim":      # built into the sim engine (msl_engine_hook.c)
        return True
    at = _sym("Fighter_procInput")
    return eng.bytes(reads=[(at, 4)])[0] == branch(at, CODE)


def request_motion(eng, slot: int, msid: int, frame: float = 0.0, rate: float = 1.0, blend: float = 0.0,
                   flags: int = 0) -> None:
    if getattr(eng, "backend", "dolphin") == "sim":
        eng.call("motion", slot=slot, msid=msid, flags=flags, frame=frame, rate=rate, blend=blend)
        return
    box = SERVICES + slot * MBOX
    eng.bytes(writes=[(box + 4, struct.pack(">iIfff", msid, flags, frame, rate, blend))])
    eng.mem(writes=[("u32", box, 1)])


def served(eng, slot: int) -> int:
    if getattr(eng, "backend", "dolphin") == "sim":
        return eng.call("served", slot=slot)["served"]
    return eng.mem([("u32", SERVICES + slot * MBOX + 24)])[0]
