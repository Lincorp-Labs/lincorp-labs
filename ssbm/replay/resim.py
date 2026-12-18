"""Exact re-simulation of a Slippi replay in the real engine, done the way Slippi's own playback does it.

Slippi playback (slippi-ssbm-asm Playback/Core with Dolphin's EXI_DeviceSlippi/SlippiPlayback) does
three things; this module does the same with code placed in the Tournament Mode region (gmtou_0 and
gmtou_1, 0x801910E0-0x8019AF4C, never run unless Tournament mode is entered):

  match   RestoreGameInfo hooks fn_8016E730+0x18 (the match setup, StartMeleeData* in r31): after the
          call it replaces, it sets the RNG `seed` (0x804D5F90) to Game Start's seed and copies the
          0x138-byte Game Info Block over the StartMeleeData, zeroing +0x40..+0x5B. Hook A does the same.
          The scene must also load the right stage and characters, so the block's first 0xF0 bytes go
          through ssbm.engine.gecko's Match Setup at onEnterDebugVs as well.
  inputs  RestoreGameFrame hooks Fighter_procInput+0x3CC (where recording reads pre-frame data) and
          writes the frame's processed inputs into the leader's Fighter (lstick, cstick, triggers,
          held_buttons) and the raw stick bytes into HSD's raw pad ring (gmMain_8046B108, index at
          HSD_PadLibData+1) for UCF; followers (Nana) are left to the game. Hook B does the same.
          Hook C keeps Slippi's frame index (IncrementFrameIndex, fn_8016CFE0+0x2B4: -123 when the
          scene frame counter gm_80479D58 is 0, else +1); the worker writes each coming frame's
          entry into a 4-slot ring that hook B reads by that index.
  codes   the replay's own Gecko list minus Slippi's deny list (the injection lists shipped in Slippi
          playback Dolphin's Sys/Slippi/InjectionLists, read-only, plus the same hardcoded entries),
          applied the way RestoreGameInfo applies them: 04 and 06 writes, C2 bodies relocated with a
          branch in and a branch back. Gameplay codes (UCF, neutral spawns, frozen stages, Nana
          determinism, player-data zeroing) come from here.

Like Slippi, hook C also restores each frame's recorded RNG seed (Frame Start) before the player
procs run; Slippi online re-seeds every frame, so online replays need it. Hook B checks the RNG
against each player's recorded pre-frame seed, which pins down the first frame where the
simulation itself (not just a position) departs from the recording.

Observation: the scene loop (gm_801A4D34) runs one logic frame per queued pad poll and catches up
after lag, and Felk's frame callback lands before or after the fighter procs depending on how heavy
the frame is, so a live read can be one frame behind. Hook D (Fighter_procCamera+0x48, where
recording reads post-frame data) marks each fighter's finished frame and snapshots the fields
post-frame data has into a 4-frame ring; every frame of every fighter is compared with the replay
from those snapshots and the first divergence is reported. Inputs are unaffected: hook B restores
them inside the logic frame.

    with ReSim("game.slp") as rs:          # boots, stops at the end of frame -123
        report = rs.advance_to(2400)       # verified frame by frame
        rs.handoff(2400, "moment.sav")     # exact state at frame 2400, hooks disarmed, saved to disk

    sc = exact_moment("game.slp", 2400)   # the same in a hidden engine; sc["source"]["state_file"]

CLI: python -m ssbm.replay.resim data/replays/samples/techTester.slp [--to 600] [--visible] [--no-codes]
     python -m ssbm.replay.resim game.slp --moment 2400          # -> data/engine/states/game-2400.sav
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import struct
import sys
import time
from pathlib import Path

from ..config import DATA
from ..engine import layout as L
from ..engine.felk import Engine, EngineError
from ..engine.gecko import MatchSpec
from ..engine.ppc import Asm, branch
from . import slp

REGION, REGION_END = 0x801910E0, 0x8019AF4C
SENTINEL = 0x7FFFFFFF
# block: +0 frame index, +4 last entry tag seen by hook B, +8 input restores done, +12 RNG mismatches
# seen at player input procs, +16 first frame with such a mismatch, +20 the scene frame counter when
# hook C last ran, +0x24 frame to park after (hook E), +0x28 parked flag, +0x40/+0x50 per port:
# last frame each leader/follower finished (hook D); then the ring of input entries, then hook D's
# ring of post-frame snapshots
STOP, PARKED, STOP_NONE = 0x24, 0x28, 0x7FFFFFFE
DONE_LEADER, DONE_FOLLOWER = 0x40, 0x50
RING = 0x60
PORT_REC = 36                   # flags, raw x/y/cx/cy, pad, lstick x/y, cstick x/y, trigger, buttons, pre seed
ENTRY = 12 + 4 * PORT_REC       # tag, seed valid, frame-start seed, 4 port records
# snapshot fields, in the order post-frame data has them: (Fighter field, word offset, type, post-frame name)
SNAP_FIELDS = [("motion_id", 0, "s32", "action_state"), ("cur_pos", 0, "f32", "x"), ("cur_pos", 4, "f32", "y"),
               ("facing_dir", 0, "f32", "facing"), ("x1830_percent", 0, "f32", "percent"),
               ("cur_anim_frame", 0, "f32", "state_frame"), ("shield_health", 0, "f32", "shield")]
SNAP_REC = 4 + 4 * len(SNAP_FIELDS)                 # frame tag + fields
SNAP = RING + 4 * ENTRY                             # slot ((frame & 3) * 8 + port * 2 + follower)
STRUCT = SNAP + 4 * 8 * SNAP_REC
CODE = STRUCT + 0x138
FIRST_FRAME = -123
STATES = DATA / "engine" / "states"

INJECTION_LISTS = Path(os.path.expandvars(r"%APPDATA%\Slippi Launcher\playback\Sys\Slippi\InjectionLists"))
# SlippiPlayback.cpp generateDenylist() / EXI_DeviceSlippi.cpp prepareGeckoList()
HARD_DENY = {0x802FEF88, 0x8006C5D8, 0x8016D30C, 0x8016E9B4, 0x802F6690, 0x802F71E0, 0x80071960, 0x800CC818,
             0x8008A478, 0x8038ADD0, 0x80023FFC}


def _sym(name: str) -> int:
    return L.symbols()[name].address


def _dol():
    from .. import iso
    from ..dol import Dol
    with iso.open_default() as d:
        return Dol(d.dol())


# ---- Gecko list -------------------------------------------------------------------------------
def gecko_codes(raw: bytes):
    """(codetype, address, code bytes) for each code, sized as prepareGeckoList does."""
    i = 0
    while i + 8 <= len(raw):
        ct = raw[i] & 0xFE
        addr = (struct.unpack_from(">I", raw, i)[0] & 0x01FFFFFF) | 0x80000000
        size = 8
        if ct in (0xC0, 0xC2):
            size = 8 + struct.unpack_from(">I", raw, i + 4)[0] * 8
        elif ct == 0x08:
            size = 16
        elif ct == 0x06:
            size = 8 + ((struct.unpack_from(">I", raw, i + 4)[0] + 7) & ~7)
        if ct == 0xFE:          # FF000000 00000000 terminator
            return
        yield ct, addr, raw[i:i + size]
        i += size


def denylist(path: Path = INJECTION_LISTS) -> dict[int, bool]:
    if not path.is_dir():
        raise FileNotFoundError(f"Slippi injection lists not found at {path}; install Slippi Launcher's playback "
                                "Dolphin, or re-simulate without the replay's codes (--no-codes on the command line, "
                                "ReSim(..., codes=False) in Python)")
    deny = {a: True for a in HARD_DENY}

    def order(p: str) -> int:
        tail = Path(p).stem.split("-")[-1]
        return int(tail) if tail.isdigit() else 0

    for f in sorted(glob.glob(str(path / "*.json")), key=order):
        for inj in json.loads(Path(f).read_text(encoding="utf-8")).get("Details", []):
            try:
                a = int(inj.get("InjectionAddress") or "", 16)
            except ValueError:
                continue
            deny[a] = "[affects-gameplay]" not in (inj.get("Tags") or "")
    deny[0x8038ADD0] = deny[0x80023FFC] = True
    return deny


# ---- hooks ------------------------------------------------------------------------------------
def _save(a: Asm) -> None:
    a.stwu(1, -0x90, 1).stmw(3, 0x08, 1).mfcr(3).stw(3, 0x80, 1)


def _restore(a: Asm) -> None:
    a.lwz(3, 0x80, 1).mtcrf(0xFF, 3).lmw(3, 0x08, 1).addi(1, 1, 0x90)


def hook_match(seed: int, at: int, callee: int) -> Asm:
    """A: the replaced `bl callee`, then seed and StartMeleeData restore (RestoreGameInfo)."""
    a = Asm()
    a.call(callee)
    _save(a)
    a.load(3, seed).load(4, _sym("seed")).stw(3, 0, 4)
    a.load(4, REGION + STRUCT).li(5, 0)
    a.label("copy").lwzx(6, 4, 5).stwx(6, 31, 5).addi(5, 5, 4).cmpwi(5, 0x138).blt("copy")
    a.li(6, 0)
    for off in range(0x40, 0x5C, 4):
        a.stw(6, off, 31)
    _restore(a)
    a.b_abs(at + 4)
    return a


def hook_index(at: int, replaced: int) -> Asm:
    """C: Slippi's frame index, kept at block+0 (IncrementFrameIndex), then the frame's recorded
    RNG seed (Frame Start), as playback's RestoreInitialRNG proc does before any player proc."""
    a = Asm()
    a.word(replaced)
    _save(a)
    a.load(5, REGION).load(4, _sym("gm_80479D58")).lwz(4, 0, 4).stw(4, 20, 5).cmpwi(4, 0).bne("inc")
    a.li(4, FIRST_FRAME).b("store")
    a.label("inc").lwz(4, 0, 5).addi(4, 4, 1)
    a.label("store").stw(4, 0, 5)
    a.andi_(6, 4, 3).mulli(6, 6, ENTRY).add(6, 6, 5).addi(6, 6, RING)
    a.lwz(7, 0, 6).cmpw(7, 4).bne("done")
    a.lwz(7, 4, 6).cmpwi(7, 0).beq("done")
    a.lwz(7, 8, 6).load(8, _sym("seed")).stw(7, 0, 8)
    a.label("done")
    _restore(a)
    a.b_abs(at + 4)
    return a


def hook_inputs(at: int, replaced: int) -> Asm:
    """B: the frame's processed inputs into the leader's Fighter, raw bytes into the pad ring."""
    f = L.fighter_offset
    a = Asm()
    _save(a)
    a.load(4, REGION).lwz(5, 0, 4)                                  # r5 = frame index
    a.andi_(6, 5, 3).mulli(6, 6, ENTRY).add(6, 6, 4).addi(6, 6, RING)
    a.lwz(7, 0, 6).stw(7, 4, 4).cmpw(7, 5).bne("exit")              # entry tag must be this frame
    a.lbz(8, f("player_idx"), 31).cmplwi(8, 3).bgt("exit")
    a.mulli(9, 8, L.STATIC_PLAYER_SIZE).load(10, _sym("player_slots")).add(9, 9, 10)
    a.lwz(9, L.STATIC_PLAYER["player_entity"][0], 9).cmpwi(9, 0).beq("exit")
    a.lwz(9, L.GOBJ_USER_DATA, 9).cmpw(9, 31).bne("exit")           # leaders only (not Nana)
    a.mulli(8, 8, PORT_REC).add(8, 8, 6).addi(8, 8, 12)             # r8 = this port's record
    a.lbz(9, 0, 8).andi_(10, 9, 1).beq("exit")
    a.lwz(10, 32, 8).load(11, _sym("seed")).lwz(11, 0, 11).cmpw(10, 11).beq("rng_ok")   # RNG as recorded?
    a.lwz(10, 12, 4).addi(10, 10, 1).stw(10, 12, 4)
    a.lwz(10, 16, 4).load(11, SENTINEL).cmpw(10, 11).bne("rng_ok")
    a.stw(5, 16, 4)
    a.label("rng_ok")
    for k, field, extra in ((8, "lstick", 0), (12, "lstick", 4), (16, "cstick", 0), (20, "cstick", 4),
                            (24, "triggers", 0), (28, "held_buttons", 0)):
        a.lwz(10, k, 8).stw(10, f(field) + extra, 31)
    a.lwz(10, 8, 4).addi(10, 10, 1).stw(10, 8, 4)
    a.andi_(10, 9, 2).beq("exit")
    a.load(11, _sym("HSD_PadLibData")).lbz(11, 1, 11).subi(11, 11, 1).cmpwi(11, 0).bge("idx")
    a.addi(11, 11, 5)
    a.label("idx").mulli(11, 11, 0x30).load(12, _sym("gmMain_8046B108")).add(12, 12, 11)
    a.lbz(11, f("pad_port"), 31).mulli(11, 11, 0xC).add(12, 12, 11)
    for k in range(4):
        a.lbz(10, 1 + k, 8).stb(10, 2 + k, 12)
    a.label("exit")
    _restore(a)
    a.word(replaced)
    a.b_abs(at + 4)
    return a


def hook_done(at: int, replaced: int) -> Asm:
    """D: at the post-frame point (Fighter_procCamera+0x48, where recording sends post-frame data,
    r31 = Fighter): mark "this fighter finished this frame" and snapshot the fields post-frame data
    has into a 4-frame ring. Felk's frame callback can land anywhere in a logic frame, so verification
    reads these snapshots instead of live state. Sleeping fighters (the inactive Zelda/Sheik) are
    skipped, as recording does."""
    a = Asm()
    _save(a)
    a.lbz(3, 0x221F, 31).andi_(3, 3, 0x10).bne("exit")             # is_sleeping, tested as recording does
    a.load(4, REGION).lwz(5, 0, 4)
    a.lbz(6, L.fighter_offset("player_idx"), 31).cmplwi(6, 3).bgt("exit")
    a.mulli(7, 6, L.STATIC_PLAYER_SIZE).load(8, _sym("player_slots")).add(7, 7, 8)
    a.mulli(10, 6, 2)                                               # r10 = port * 2 (+1 for a follower)
    a.mulli(6, 6, 4).add(9, 4, 6)
    a.lwz(8, L.STATIC_PLAYER["player_entity"][0], 7).cmpwi(8, 0).beq("follower")
    a.lwz(8, L.GOBJ_USER_DATA, 8).cmpw(8, 31).bne("follower")
    a.stw(5, DONE_LEADER, 9).b("snap")
    a.label("follower").stw(5, DONE_FOLLOWER, 9).addi(10, 10, 1)
    a.label("snap").andi_(11, 5, 3).mulli(11, 11, 8).add(11, 11, 10).mulli(11, 11, SNAP_REC).add(11, 11, 4)
    a.addi(11, 11, SNAP).stw(5, 0, 11)
    for i, (field, extra, _t, _name) in enumerate(SNAP_FIELDS):
        a.lwz(12, L.fighter_offset(field) + extra, 31).stw(12, 4 + 4 * i, 11)
    a.label("exit")
    _restore(a)
    a.word(replaced)
    a.b_abs(at + 4)
    return a


def hook_park(at: int, replaced: int) -> Asm:
    """E: right after HSD_GObj_RunProcs in the scene loop (gm_801A4D34), i.e. when every proc of
    the frame has run and the next logic frame has not consumed its pad poll yet: if the frame to
    park after (block+0x24) is the current frame, raise the parked flag and spin until the worker
    changes it. A savestate taken while parked holds an exact boundary between two logic frames."""
    a = Asm()
    _save(a)
    a.load(4, REGION).lwz(5, STOP, 4).lwz(6, 0, 4).cmpw(5, 6).bne("out")
    a.li(7, 1).stw(7, PARKED, 4)
    a.label("spin").lwz(5, STOP, 4).cmpw(5, 6).beq("spin")
    a.li(7, 0).stw(7, PARKED, 4)
    a.label("out")
    _restore(a)
    a.word(replaced)
    a.b_abs(at + 4)
    return a


def _after_call(dol, func: str, callee: str, span: int = 0x600) -> int:
    """Address of the instruction following `bl callee` inside `func`."""
    start, target = _sym(func), _sym(callee)
    for a in range(start, start + span, 4):
        w = dol.u32(a)
        if w >> 26 == 18 and w & 1:
            off = w & 0x03FFFFFC
            if a + (off - 0x04000000 if off & 0x02000000 else off) == target:
                return a + 4
    raise EngineError(f"no call to {callee} found in {func}")


PLAYBACK_INI = Path(os.path.expandvars(r"%APPDATA%\Slippi Launcher\playback\Sys\GameSettings\GALE01r2.ini"))
SHOW_NAMES = "$Optional: Show Player Names"
PDB_PTR = 0x804D6660            # playbackDataBuffer(r13), r13 - 0x5040 (lbl_804D6660, .sbss)


def _player_names(rep: slp.Replay, cursor: int, writes: list, info: dict) -> int:
    """Slippi playback's own "Show Player Names" code (Playback/Show Player Names/InitInGame.asm, at
    0x8016E9B4), compiled as Slippi Launcher's playback Dolphin ships it: at match start it draws each
    port's display name under its HUD slot with the game's text and the nametag backing. It reads the
    names from the playback data buffer (PDB_DISPLAY_NAMES, 4 x 31 bytes as the replay stores them),
    so the names go in our region and the buffer pointer is set so that offset lands on them."""
    lines, on, section = [], False, ""
    for ln in PLAYBACK_INI.read_text(encoding="utf-8").splitlines():
        if ln.startswith(("$", "[")):      # [Gecko_Enabled] lists the same name: only [Gecko]'s entry has code
            on = ln.startswith(SHOW_NAMES) and section == "[Gecko]"
            section = ln if ln.startswith("[") else section
        elif on and ln[:1] not in ("*", ""):
            lines.append(ln.split("#")[0].split())
    code = bytes.fromhex("".join(a + b for a, b in lines))
    if code[0] != 0xC2 or struct.unpack_from(">I", code, 0)[0] & 0x01FFFFFF | 0x80000000 != 0x8016E9B4:
        raise EngineError(f"{SHOW_NAMES} in {PLAYBACK_INI} is not the C2 code at 0x8016E9B4")
    addr = 0x8016E9B4
    # PDB_DISPLAY_NAMES as this build has it (0x570 in Launcher's 2026-10 build; the asm repo's HEAD makes it
    # 0x730): read from the code's `addi r3, r26, PDB_DISPLAY_NAMES`, r26 holding the buffer pointer
    adds = [w & 0xFFFF for w in struct.unpack(f">{(len(code) - 8) // 4}I", code[8:]) if w >> 16 == 0x387A]
    if len(adds) != 1:
        raise EngineError(f"{SHOW_NAMES}: expected one addi r3,r26,PDB_DISPLAY_NAMES, found {len(adds)}")
    pdb_names = adds[0]
    # the buffer pointer is .sbss, cleared after our patches land, so the hook stores it first (r11/r12 are free
    # at this function's epilogue); the code's own branches are relative or absolute, so shifting it is safe
    names_at = cursor + 16 + len(code) - 8
    pdb = names_at - pdb_names
    pre = struct.pack(">IIII", 0x3D800000 | (PDB_PTR >> 16), 0x3D600000 | (pdb >> 16),
                      0x616B0000 | (pdb & 0xFFFF), 0x916C0000 | (PDB_PTR & 0xFFFF))
    body = bytearray(pre + code[8:])
    body[-4:] = branch(cursor + len(body) - 4, addr + 4)
    writes += [(cursor, bytes(body)), (addr, branch(addr, cursor))]
    cursor += len(body)
    assert cursor == names_at
    buf = b"".join(p.get("display_name", "").encode("shift_jis")[:30].ljust(31, b"\0") for p in rep.players[:4])
    writes.append((cursor, buf))
    info["names"] = [p.get("display_name", "") for p in rep.players[:4]]
    return cursor + len(buf) + (-len(buf) % 4)


def build_patches(rep: slp.Replay, codes: bool = True, names: bool = False) -> tuple[list[tuple[int, bytes]], dict]:
    dol = _dol()
    at_a = _sym("fn_8016E730") + 0x18
    at_b = _sym("Fighter_procInput") + 0x3CC
    at_c = _sym("fn_8016CFE0") + 0x2B4
    at_d = _sym("Fighter_procCamera") + 0x48
    at_e = _after_call(dol, "gm_801A4D34", "HSD_GObj_RunProcs")
    ins_a, ins_b, ins_c, ins_d, ins_e = (dol.u32(x) for x in (at_a, at_b, at_c, at_d, at_e))
    if ins_a >> 26 != 18 or not ins_a & 1:
        raise EngineError(f"{at_a:#x} is not a bl ({ins_a:08X}): wrong game revision?")
    off = ins_a & 0x03FFFFFC
    callee = at_a + (off - 0x04000000 if off & 0x02000000 else off)
    # lbz r0,0x2219(r31) / stb r3,0x8(r31) / lwz r0,0x1C(r1): the instructions Slippi's hooks replace;
    # lwz r3,0(r25): the scene loop loading its frame counter after HSD_GObj_RunProcs
    if (ins_b, ins_c, ins_d, ins_e) != (0x881F2219, 0x987F0008, 0x8001001C, 0x80790000):
        raise EngineError(f"unexpected instructions at the hooks: {ins_b:08X} {ins_c:08X} {ins_d:08X} {ins_e:08X}")
    block = bytearray(CODE)
    struct.pack_into(">i", block, 0, SENTINEL)
    struct.pack_into(">i", block, 16, SENTINEL)
    struct.pack_into(">i", block, STOP, STOP_NONE)
    for k in range(8):
        struct.pack_into(">i", block, DONE_LEADER + 4 * k, SENTINEL)
    for k in range(4 * 8):
        struct.pack_into(">i", block, SNAP + k * SNAP_REC, SENTINEL)
    for k in range(4):
        struct.pack_into(">i", block, RING + k * ENTRY, -0x7FFFFFF0)    # tags no frame can have
    block[STRUCT:STRUCT + 0x138] = rep.game_info.ljust(0x138, b"\0")
    writes: list[tuple[int, bytes]] = []
    cursor = REGION + CODE
    for at, asm in ((at_a, hook_match(rep.seed, at_a, callee)), (at_b, hook_inputs(at_b, ins_b)),
                    (at_c, hook_index(at_c, ins_c)), (at_d, hook_done(at_d, ins_d)), (at_e, hook_park(at_e, ins_e))):
        body = asm.assemble(cursor)
        writes += [(cursor, body), (at, branch(at, cursor))]
        cursor += len(body)
    info = {"hooks": {"match": hex(at_a), "inputs": hex(at_b), "frame_index": hex(at_c), "frame_done": hex(at_d),
                      "park": hex(at_e)},
            "kept": [], "denied": 0,
            "skipped": []}
    if codes and rep.gecko_codes:
        deny = denylist()
        for ct, addr, code in gecko_codes(rep.gecko_codes):
            if deny.get(addr):
                info["denied"] += 1
                continue
            if ct == 0x04:
                writes.append((addr, code[4:8]))
            elif ct == 0x06:
                n = struct.unpack_from(">I", code, 4)[0]
                writes.append((addr, code[8:8 + n]))
            elif ct == 0xC2:
                body = bytearray(code[8:])
                body[-4:] = branch(cursor + len(body) - 4, addr + 4)
                writes += [(cursor, bytes(body)), (addr, branch(addr, cursor))]
                cursor += len(body)
            else:
                info["skipped"].append(f"{ct:02X} {addr:08X}")      # prepareGeckoList skips these too
                continue
            info["kept"].append(f"{ct:02X} {addr:08X} {len(code)}")
    if names:
        cursor = _player_names(rep, cursor, writes, info)
    from ..engine.services import SERVICES
    if cursor > SERVICES:
        raise EngineError(f"re-sim patches overflow into ssbm.engine.services by {cursor - SERVICES} bytes")
    info["region_used"] = cursor - REGION
    return [(REGION, bytes(block))] + writes, info


# ---- per-frame input entries ---------------------------------------------------------------------
def port_record(pre: dict | None) -> bytes:
    if not pre:
        return bytes(PORT_REC)
    raw = [pre.get(k, 0) for k in ("raw_x", "raw_y", "raw_cx", "raw_cy")]   # missing in old replays: 0, as Slippi
    return struct.pack(">B4b3x5fII", 3, *raw, pre["joy_x"], pre["joy_y"], pre["cstick_x"], pre["cstick_y"],
                       pre["trigger"], pre["buttons"], pre["seed"])


def input_entries(rep: slp.Replay) -> dict[int, bytes]:
    out = {}
    for f, fr in rep.frames.items():
        head = struct.pack(">iII", f, fr.seed is not None, fr.seed or 0)
        out[f] = head + b"".join(port_record(fr.pre.get(p)) for p in range(4))
    return out


# ---- running and verifying ---------------------------------------------------------------------
class ReSim:
    def __init__(self, path: str | Path, name: str = "resim0", video: str = "Null", speed: float = 0.0,
                 visible: bool = False, codes: bool = True, names: bool = False):
        self.path = str(path)
        self.rep = slp.parse(path)
        self.patches, self.info = build_patches(self.rep, codes=codes, names=names)
        self.kw = dict(name=name, video=video, speed=speed, visible=visible)
        self.eng: Engine | None = None
        self.frame: int | None = None
        self.who: list[tuple[str, int, int]] = []    # (label, port, fighter pointer)
        self.checked: dict[tuple[str, int], set] = {}

    def __enter__(self) -> "ReSim":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        if self.eng:
            self.eng.close()

    def start(self, timeout: float = 120.0) -> int:
        self.eng = Engine.launch(MatchSpec(raw=self.rep.game_info), patches=self.patches, codes="none", **self.kw)
        ents = input_entries(self.rep)
        self.eng.call("resim", block=REGION, ring=RING, entry=ENTRY, entries={str(k): v.hex() for k, v in ents.items()},
                      timeout=120)
        r = self.eng.call("until", addr=REGION, ne=SENTINEL, max=20000, timeout=timeout)
        self.frame = self.frame_index()
        if self.frame == SENTINEL:
            raise EngineError(f"the frame-index hook never ran (waited {r['waited']} frames): match did not start?")
        self._find_fighters()
        return self.frame

    def frame_index(self) -> int:
        return self.eng.mem([("s32", REGION)])[0]

    def _find_fighters(self) -> None:
        self.who = []
        for port in self.rep.active_ports():
            base = L.player_slot(port)
            for label, off in (("leader", L.STATIC_PLAYER["player_entity"][0]),
                               ("follower", L.STATIC_PLAYER["sub_entity"][0])):
                g = self.eng.mem([("u32", base + off)])[0]
                if 0x80000000 <= g < 0x81800000:
                    self.who.append((label, port, self.eng.mem([("u32", g + L.GOBJ_USER_DATA)])[0]))

    def _ops(self) -> list:
        ops = [("s32", REGION), ("u32", _sym("seed")), ("u32", REGION + 8), ("u32", REGION + 12), ("s32", REGION + 16)]
        for label, port, _fp in self.who:
            for k in range(4):
                base = REGION + SNAP + ((k * 8) + port * 2 + (label == "follower")) * SNAP_REC
                ops.append(("s32", base))
                ops += [(t, base + 4 + 4 * i) for i, (_f, _x, t, _n) in enumerate(SNAP_FIELDS)]
        return ops

    def advance(self, frames: int, chunk: int = 600, rep: dict | None = None) -> dict:
        """Run `frames` frame callbacks (after lag the game runs two logic frames in one, so the
        frame index may advance by more), comparing every finished frame with the replay.
        Returns the report (`rep` continues an earlier one)."""
        rep = rep or {"from": self.frame, "frames_checked": 0, "first_divergence": None, "mismatches": {}}
        left = frames
        while left > 0:
            n = min(chunk, left)
            rows = self.eng.run([{}] * n, trace=self._ops())
            for row in rows:
                self._check(row, rep)
            left -= n
            last = rows[-1]
            self.frame = last[1]
            rep.update(restores=last[3], rng_mismatches_at_input=last[4],
                       rng_first_mismatch_frame=None if last[5] == SENTINEL else last[5])
        rep["to"] = self.frame
        leaders = [self.checked.get(("leader", p), set()) for p in self.rep.active_ports()]
        rep["frames_unchecked"] = [f for f in range(rep["from"], self.frame + 1)
                                   if f in self.rep.frames and not all(f in c for c in leaders)][:20]
        return rep

    def advance_to(self, frame: int, rep: dict | None = None) -> dict:
        """Advance until the frame index reaches `frame` (it may pass it by the frames of a lag
        catch-up in the last callback). A game whose frame index stops moving (the match ended, or
        the stall of NOTES 2026-10-31) raises instead of spinning until a caller's time limit."""
        still = 0
        while rep is None or self.frame < frame:
            was = self.frame
            rep = self.advance(max(1, frame - self.frame), rep=rep)
            still = still + 1 if self.frame == was else 0
            if still >= 3:
                raise EngineError(f"the game stopped advancing at frame {self.frame} (wanted {frame})")
        return rep

    def handoff(self, frame: int, state_file: str | Path | None = None) -> dict:
        """Re-simulate (verified) up to `frame`, park the game right after frame `frame` (hook E: all
        procs done, the next frame's pad poll not consumed), and disarm the input hooks so the
        fighters read the pads again. The engine then holds the replay's exact state at a frame
        boundary; `state_file` also writes it to disk, where search workers and the studio load it.
        Call release() (after load_file, too) to let the game continue."""
        # stop short (a lag catch-up can run two logic frames per callback), then let hook E park
        # exactly after `frame`
        report = self.advance_to(frame - 20) if frame - 20 > self.frame else {}
        self.eng.mem(writes=[("s32", REGION + STOP, frame)])
        r = self.eng.until([(REGION + PARKED, "eq", 1)], max_frames=600)
        if not r["met"]:
            raise EngineError(f"the game never parked after frame {frame}")
        self.disarm()
        self.frame = frame
        out = {"frame": frame, "verify": report}
        if state_file:
            Path(state_file).parent.mkdir(parents=True, exist_ok=True)
            self.eng.save_file(state_file)
            out["state_file"] = str(state_file)
        return out

    def release(self) -> None:
        release(self.eng)

    def disarm(self) -> None:
        """No more recorded inputs or seeds: invalidate the ring and stop the worker's feed."""
        self.eng.call("resim", entries=None)
        self.eng.bytes(writes=[(REGION + RING + k * ENTRY, struct.pack(">i", -0x7FFFFFF0)) for k in range(4)])

    def scenario_at(self, frame: int) -> dict:
        from .convert import frame_to_scenario
        sc = frame_to_scenario(self.rep, frame)
        sc["source"] = {"replay": self.path, "frame": frame, "exact": True}
        return sc


    def _check(self, row: list, rep: dict) -> None:
        k = 6
        width = 1 + len(SNAP_FIELDS)
        for label, port, _fp in self.who:
            seen = self.checked.setdefault((label, port), set())
            for _slot in range(4):
                snap = row[k:k + width]
                k += width
                f = snap[0]
                if f == SENTINEL or f in seen:
                    continue
                seen.add(f)
                fr = self.rep.frames.get(f)
                post = None if fr is None else (fr.post.get(port) if label == "leader"
                                                else (fr.followers.get(port) or {}).get("post"))
                if not post:
                    continue
                if label == "leader":
                    rep["frames_checked"] += 1
                for (_field, _x, _t, name), v in zip(SNAP_FIELDS, snap[1:]):
                    if name not in post:
                        continue
                    want = post[name]
                    bad = (v != want) if name in ("action_state", "x", "y", "facing", "percent") else abs(v - want) > 1e-4
                    if bad:
                        key = f"{label}{port + 1}.{name}"
                        rep["mismatches"][key] = rep["mismatches"].get(key, 0) + 1
                        if rep["first_divergence"] is None or f < rep["first_divergence"]["frame"]:
                            rep["first_divergence"] = {"frame": f, "who": f"{label} P{port + 1}", "field": name,
                                                       "engine": v, "replay": want}


def release(eng: Engine) -> None:
    """Let a parked game continue: clear the park request and throw away the pad polls queued
    while it spun (HSD_PadFlushQueue THROWAWAY: qread = qwrite, qcount = 0), so the next logic frame
    takes the next poll, i.e. the inputs set from now on."""
    lib = _sym("HSD_PadLibData")
    qwrite = eng.mem([("u8", lib + 2)])[0]
    eng.mem(writes=[("u8", lib + 1, qwrite), ("u8", lib + 3, 0), ("s32", REGION + STOP, STOP_NONE)])


def is_parked(eng: Engine) -> bool:
    return eng.mem([("u32", REGION + PARKED)])[0] == 1


def exact_moment(path: str | Path, frame: int, state_file: str | Path | None = None, name: str = "resim0") -> dict:
    """Re-simulate a replay to `frame` in a hidden engine and save the exact state; returns the
    scenario description of that frame (for option menus and the studio) with the state file and
    the verification report in its source."""
    state_file = Path(state_file) if state_file else STATES / f"{Path(path).stem}-{frame}.sav"
    with ReSim(path, name=name) as rs:
        out = rs.handoff(frame, state_file)
        sc = rs.scenario_at(frame)
    sc["source"].update(state_file=str(state_file), verify=out["verify"])
    return sc


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.replay.resim")
    ap.add_argument("replay")
    ap.add_argument("--to", type=int, help="last frame to simulate (default: the replay's last frame)")
    ap.add_argument("--visible", action="store_true")
    ap.add_argument("--no-codes", action="store_true", help="skip the replay's Gecko codes")
    ap.add_argument("--name", default="resim0")
    ap.add_argument("--moment", type=int, help="stop at this frame, disarm and save the exact state to disk")
    args = ap.parse_args(argv)
    t0 = time.time()
    if args.moment is not None:
        sc = exact_moment(args.replay, args.moment, name=args.name)
        print(json.dumps({"state_file": sc["source"]["state_file"], "verify": sc["source"]["verify"],
                          "players": [{k: p[k] for k in ("port", "character", "x", "y", "percent")} | {"state": p["state"]}
                                      for p in sc["players"]], "seconds": round(time.time() - t0, 1)}, indent=1))
        return 0
    rs = ReSim(args.replay, name=args.name, codes=not args.no_codes, visible=args.visible,
               video="D3D11" if args.visible else "Null", speed=1.0 if args.visible else 0.0)
    print(json.dumps({"replay": args.replay, "version": rs.rep.version, "frames": [rs.rep.first_frame, rs.rep.last_frame],
                      "codes": {"kept": len(rs.info["kept"]), "denied": rs.info["denied"], "skipped": rs.info["skipped"]},
                      "region_used": rs.info["region_used"]}))
    with rs:
        print(f"match started; engine at frame {rs.frame}; fighters {[(l, p + 1, hex(fp)) for l, p, fp in rs.who]}")
        report = rs.advance_to(args.to if args.to is not None else rs.rep.last_frame)
    report["seconds"] = round(time.time() - t0, 1)
    print(json.dumps(report, indent=1))
    return 0 if report["first_divergence"] is None else 1


if __name__ == "__main__":
    sys.exit(_main())
