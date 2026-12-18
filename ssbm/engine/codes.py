"""Gameplay codes for engine launches: UCF by default, the way Melee is played on Slippi and at tournaments.

Engine.launch(codes=...) adds them as patches written at the first frame (felk_worker), like ssbm.replay.resim
does for a replay's own Gecko list:

  "ucf"     UCF's two gameplay hooks only
  "slippi"  the whole Gecko list of a modern Slippi online game minus Slippi's playback deny list: UCF plus the
            online-only changes (Pokemon Stadium hooks, spawn and other hooks); needs Slippi Launcher's
            playback Dolphin installed for the deny list
  "green"   UnclePunch's "Turn Green When Actionable" (cosmetic: a green overlay in Wait and Fall, the states
            you can act from; Slippi lists it as online-safe, its playback deny list drops it as non-gameplay)
  "purple"  this project's jab-cancel tint: purple while a jab can be cancelled (dash, crouch, jump, tilts...)
  "lred"    Slippi's own "Flash Red on Failed L-Cancel" (red flash on a missed L-cancel), its text read from Slippi
            Launcher's netplay Sys GALE01r2.ini (LRED_NAME below)
  "peacharmor"  a joke mod: Peach's double jump
            gets Yoshi's double-jump armor (PEACH_ARMOR below); not a real-game code, never a default
  "vsync"   this project's 60:60 timing: the game's logic runs once per screen refresh (59.94 Hz) instead of on
            its own 60.0 Hz pad alarm, so every logic frame is drawn and polled exactly once (VSYNC below)
  "none"    vanilla 1.02
Kinds combine with commas; the default is "ucf,green,vsync" (actionable frames visible in every engine run, test
and GIF; every logic frame drawn and polled once).

The codes are taken from data/replays/samples/ranked_game1_tiebreak.slp (a ranked game, Slippi 3.x; its game
info records UCF dashback = 1 and shield drop = 1 for both players). UCF's hooks in that list, identified by
the function they patch (ssbm.engine.layout symbols):
  0x800C9A44  ftCo_Turn_IASA + 0x4C       dashback fix
  0x800998A4  ftCo_80099894 + 0x10        shield drop fix (the spotdodge-out-of-shield entry)
"""
from __future__ import annotations

import os
import struct
from pathlib import Path

from ..config import DATA, _local_config

def _reference() -> Path:
    """Any ranked Slippi replay with UCF on carries the hooks: SSBM_CODES_REPLAY, else `codes_replay` in local.toml,
    else the bundled sample, else the first public ranked game fetched by ssbm.replay.ranked (data/replays/ranked)."""
    ref = os.environ.get("SSBM_CODES_REPLAY") or _local_config().get("codes_replay")
    if ref:
        return Path(ref)
    sample = DATA / "replays" / "samples" / "ranked_game1_tiebreak.slp"
    if sample.is_file():
        return sample
    try:
        return next(iter(sorted((DATA / "replays" / "ranked").glob("*/*.slp"))), sample)
    except OSError:
        return sample


REFERENCE = _reference()


def refresh_reference() -> Path:
    """Resolve REFERENCE again (a ranked game fetched, or codes_replay set, since this module was imported) and drop the
    cached patches; returns it."""
    global REFERENCE
    REFERENCE = _reference()
    _cache.clear()
    return REFERENCE
UCF = {0x800C9A44: "dashback (ftCo_Turn_IASA)", 0x800998A4: "shield drop (ftCo_80099894)"}
DEFAULT = os.environ.get("SSBM_CODES", "ucf,green,vsync")
# placed in the Tournament Mode region above where ssbm.replay.resim builds (it passes codes="none")
# and below ssbm.engine.services
BASE = 0x801910E0 + 0x7000

_cache: dict[str, list[tuple[int, bytes]]] = {}

# https://blippi.gg/codes; External/GreenDuringWait/fall.asm (0x800CC818) and wait.asm (0x8008A478). In the
# online scene (0x0208) it colors only the local player; elsewhere every fighter.
_GREEN_BODY = """3CE08048 80E79D30 54E7443E 2C070208 40820018 80EDB61C 88E70000 891F000C 7C074000 40820058
48000049 7CA802A6 C0250000 D03F04BC C0250004 D03F04C4 38600000 907F04C0 907F04B8 907F04C8 907F04CC 907F04D0
907F04D4 38600001 889F0504 50643E30 989F0504 48000010 4E800021 437F0000 43340000 {last} 60000000 00000000"""
GREEN = [(0xC2, 0x800CC818, bytes.fromhex("".join(_GREEN_BODY.format(last="80010024").split()))),
         (0xC2, 0x8008A478, bytes.fromhex("".join(_GREEN_BODY.format(last="8001002C").split())))]


# "purple" (this project's jab-cancel tint, analogous to green for actionable frames): at the top of the three jab IASA callbacks (ftCo_Attack11/12/13_IASA, each starting with mflr r0),
# when fp->allow_interrupt (Fighter +0x2218 bit 0x80) is set, the same colour overlay the green code writes
# (+0x4B8 R, +0x4BC G, +0x4C0 B, +0x4C4 A as floats, +0x4C8..0x4D4 cleared, enable bit 0x80 of +0x504) in purple.
# Jabs 1 and 2 then take dash, crouch, jump, turn, walk, tilts and smashes; jab 3 hands over to Wait's IASA.
JAB_IASA = {0x8008ACD8: "ftCo_Attack11_IASA", 0x8008B07C: "ftCo_Attack12_IASA", 0x8008B390: "ftCo_Attack13_IASA"}


# "vsync" (60:60 timing). Melee polls the pad, and so runs a logic frame, on a
# periodic alarm of OSSecondsToTicks(1/60) (lb_80019628), while the screen refreshes at 60000/1001 Hz: about once per
# 1,000 frames two logic frames fall into one refresh (3,200 idle frames ran 3,203 logic frames), one of them is never
# drawn (a capture lost logic frame 148 that way, repeatably) and the pad hook (ssbm.engine.padhook) cannot
# serve it. lb_80019628 runs every frame (lb_80019894) and re-arms the alarm whenever the requested period
# (lb_804329F0 +0x38, set by lb_80019880 from the scene and match setup with the game speed) changes, to the smallest
# requested period (entries +0x00 and +0x18) capped at the 1/60 constant (sdata2 0x804D7CA0, read only by
# lb_80019628 and its init lb_80019AAC). So: lb_80019880 stretches the period it is given by 1001/1000 (1/60 s =
# 675,000 ticks of the 40.5 MHz timebase -> 675,675, one refresh), the second entry is one refresh and the cap a hair
# above it. The game's logic per frame is untouched; only which logic frames get a picture (and a poll) changes.
VSYNC_TICKS = 162_000_000 // 4 * 1001 // 60000          # 675675
VSYNC_CAP = 0x3C88AB7D                                   # f32 just above 1001/60000 s (x 40.5 MHz = 675675.05)
SET_PERIOD = 0x80019880                                  # lb_80019880(u64 period): stw r4,0x3C / stw r3,0x38


# "peacharmor": ftYs_JumpAerial_Enter sets fp->dmg.armor1 (Fighter +0x18B4, read by ftCo_Damage as knockback armor)
# to ftYoshiAttributes x8 (120.0, data/gt/fighters/Ys.json special_attributes) after its motion change, which clears
# armor1 (Fighter_ChangeMotionState). ftPe_JumpAerial_Enter gets the same store after its own motion change, at its
# last field write (fp->phys_cb = ftCo_JumpAerial_Phys_Cb, stw r0,0x21A4(r31) with r31 = fp). The armor lasts as
# Yoshi's does: until the next motion change (an aerial, the fall at the jump's end, a hit that gets through).
PEACH_ARMOR = 120.0


def _peach_armor() -> tuple[int, bytes]:
    from . import layout as L
    from .ppc import Asm
    from ..replay import resim
    store = 0x901F0000 | L.fighter_offset("phys_cb")      # stw r0,phys_cb(r31)
    dol = resim._dol()
    start = L.symbols()["ftPe_JumpAerial_Enter"].address
    at = next((a for a in range(start, start + 0x150, 4) if dol.u32(a) == store), None)
    if at is None:
        raise RuntimeError(f"ftPe_JumpAerial_Enter: no {store:08X} (stw r0,phys_cb(r31)); wrong game revision?")
    a = Asm()
    a.word(store)                        # the replaced instruction
    a.lis(3, struct.unpack(">I", struct.pack(">f", PEACH_ARMOR))[0] >> 16)
    a.stw(3, L.fighter_offset("armor1"), 31)   # fp->dmg.armor1 (r3 is free: the function returns void right after)
    a.word(0)                            # the branch back (filled in by patches)
    return at, a.assemble(base=0)


def _vsync(cursor: int) -> tuple[list[tuple[int, bytes]], int]:
    from . import layout as L
    from .ppc import Asm
    base = L.symbols()["lb_804329F0"].address
    a = Asm()
    a.li(6, 1000)
    a.divwu(6, 4, 6)                     # lo / 1000
    a.addc(4, 4, 6)                      # period += period / 1000 (u64 in r3:r4)
    a.addze(3, 3)
    a.lis(5, (base + 0x8000) >> 16)
    a.addi(5, 5, ((base & 0xFFFF) ^ 0x8000) - 0x8000)
    a.stw(3, 0x38, 5)
    a.stw(4, 0x3C, 5)
    a.blr()
    body = a.assemble(cursor)
    jump = Asm().b(cursor).assemble(SET_PERIOD)
    return [(cursor, body), (SET_PERIOD, jump), (0x804D7CA0, struct.pack(">I", VSYNC_CAP)),
            (base + 0x18, struct.pack(">Q", VSYNC_TICKS))], cursor + len(body)


def _purple_body() -> bytes:
    from .ppc import Asm
    a = Asm()
    a.lwz(4, 0x2C, 3)                    # fp = gobj->user_data
    a.lbz(5, 0x2218, 4)
    a.andi_(5, 5, 0x80)                  # allow_interrupt
    a.beq("out")
    a.lis(5, 0x8048)                     # online (scene 0x0208, as in the green code): only the local player
    a.lwz(5, -0x62D0, 5)
    a.word(0x54A5443E)                   # rlwinm r5, r5, 8, 16, 31
    a.cmpwi(5, 0x0208)
    a.bne("tint")
    a.lwz(5, -0x49E4, 13)
    a.lbz(5, 0, 5)
    a.lbz(6, 0xC, 4)
    a.cmpw(5, 6)
    a.bne("out")
    a.label("tint")
    for off, f in ((0x4B8, 0x4320), (0x4BC, 0x0000), (0x4C0, 0x437F), (0x4C4, 0x4334)):   # 160, 0, 255, alpha 180
        a.lis(5, f)
        a.stw(5, off, 4)
    a.li(5, 0)
    for off in (0x4C8, 0x4CC, 0x4D0, 0x4D4):
        a.stw(5, off, 4)
    a.lbz(5, 0x504, 4)
    a.ori(5, 5, 0x80)
    a.stb(5, 0x504, 4)
    a.label("out")
    a.word(0x7C0802A6)                   # the replaced instruction: mflr r0
    if len(a) % 8 == 0:
        a.nop()
    a.word(0)                            # the branch back (filled in by patches)
    return a.assemble(base=0)


# "lred" (Slippi's own "Optional: Flash Red on Failed L-Cancel [Achilles1515, Fizzi]"): a red flash when a landing misses its L-cancel. Its text is read from Slippi
# Launcher's netplay Sys GALE01r2.ini, so it needs the Launcher installed (as "slippi" does). Hooks 0x800C0148
# (ColorOverlay_OnStateChange, ends in its own bctr) and 0x8008D690 (the L-cancel check). Online: local player only.
LRED_NAME = "Optional: Flash Red on Failed L-Cancel"


def slippi_sys_code(name: str) -> list[tuple[int, int, bytes]]:
    """A code of Slippi's netplay Sys GALE01r2.ini as (code type, address, code bytes) entries, by its bare name."""
    p = Path(os.path.expandvars(r"%APPDATA%\Slippi Launcher\netplay\Sys\GameSettings\GALE01r2.ini"))
    lines, on = [], False
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.startswith("$"):
            if on:
                break
            on = ln[1:].split("[", 1)[0].strip() == name
        elif on and len(ln) >= 17 and all(c in "0123456789ABCDEFabcdef" for c in ln[:8] + ln[9:17]):
            lines.append(bytes.fromhex(ln[:8] + ln[9:17]))
    if not lines:
        raise LookupError(f"no code ${name} in {p}")
    data, out, i = b"".join(lines), [], 0
    while i < len(data):
        w0, w1 = struct.unpack_from(">II", data, i)
        ct, addr = w0 >> 24, 0x80000000 | (w0 & 0x01FFFFFF)
        n = 8 + (w1 * 8 if ct == 0xC2 else 0)
        out.append((ct, addr, data[i:i + n]))
        i += n
    return out


def gecko_text(kind: str) -> str:
    """A Dolphin/Slippi GameSettings [Gecko] entry for "purple" (python -c "from ssbm.engine import codes;
    print(codes.gecko_text('purple'))"), for a Slippi netplay or playback user folder."""
    if kind != "purple":
        raise ValueError("only purple is ours; green's text is in Slippi's own list (_GREEN_BODY)")
    body = _purple_body()
    lines = ["$Purple When Jab-Cancellable [melee project]", "*Tints a fighter purple while its jab can be cancelled",
             "*Online it tints only your own character, like Turn Green When Actionable"]
    for addr in JAB_IASA:
        code = struct.pack(">II", 0xC2000000 | (addr & 0x01FFFFFF), len(body) // 8) + body
        lines += [f"{code[i:i + 4].hex().upper()} {code[i + 4:i + 8].hex().upper()}" for i in range(0, len(code), 8)]
    return "\n".join(lines)


def patches(kind: str | None) -> list[tuple[int, bytes]]:
    """(address, bytes) patches for `kind`: "ucf", "slippi", "green", comma-combined, or "none"/None."""
    if not kind or kind == "none":
        return []
    kinds = [k.strip() for k in kind.split(",") if k.strip() and k.strip() != "none"]
    bad = [k for k in kinds if k not in ("ucf", "slippi", "green", "purple", "lred", "vsync", "peacharmor")]
    if bad:
        raise ValueError(f"unknown codes {bad}: ucf, slippi, green, purple, lred, vsync, peacharmor or none")
    key = ",".join(kinds)
    if key in _cache:
        return _cache[key]
    from ..replay import resim, slp
    from .services import SERVICES
    entries = []
    if "ucf" in kinds or "slippi" in kinds:
        if not REFERENCE.is_file():
            raise FileNotFoundError(f"the UCF codes are read from a Slippi replay, and {REFERENCE} does not exist: set "
                                    "codes_replay in local.toml (or SSBM_CODES_REPLAY) to any Slippi online game of "
                                    "yours, or SSBM_CODES=none for vanilla 1.02")
        # the code list alone (it is recorded ahead of the frames): decoding the whole game took about 2 s of every start
        gecko = slp.peek_gecko(REFERENCE.read_bytes())
        if gecko is None:
            raise ValueError(f"{REFERENCE.name} carries no Gecko code list (not a Slippi online game, or recorded by "
                             "an old Slippi version): name another replay in codes_replay")
        deny = resim.denylist() if "slippi" in kinds else {}
        for ct, addr, code in resim.gecko_codes(gecko):
            if "slippi" not in kinds and addr not in UCF:
                continue
            if deny.get(addr):
                continue
            entries.append((ct, addr, code))
    if "green" in kinds:
        entries += [(ct, addr, struct.pack(">II", (0xC2000000 | (addr & 0x01FFFFFF)), len(body) // 8) + body)
                    for ct, addr, body in GREEN]
    if "purple" in kinds:
        body = _purple_body()
        entries += [(0xC2, addr, struct.pack(">II", (0xC2000000 | (addr & 0x01FFFFFF)), len(body) // 8) + body) for addr in JAB_IASA]
    if "lred" in kinds:
        entries += slippi_sys_code(LRED_NAME)
    if "peacharmor" in kinds:
        addr, body = _peach_armor()
        entries.append((0xC2, addr, struct.pack(">II", 0xC2000000 | (addr & 0x01FFFFFF), len(body) // 8) + body))
    cursor, out, found = BASE, [], set()
    for ct, addr, code in entries:
        if ct == 0x04:
            out.append((addr, code[4:8]))
        elif ct == 0x06:
            n = struct.unpack_from(">I", code, 4)[0]
            out.append((addr, code[8:8 + n]))
        elif ct == 0xC2:
            body = bytearray(code[8:])
            body[-4:] = resim.branch(cursor + len(body) - 4, addr + 4)
            out += [(cursor, bytes(body)), (addr, resim.branch(addr, cursor))]
            cursor += len(body)
        else:
            continue
        found.add(addr)
    if "ucf" in kinds and "slippi" not in kinds and not set(UCF) <= found:
        raise RuntimeError(f"UCF hooks missing from {REFERENCE.name}: {[hex(a) for a in set(UCF) - found]}")
    if "vsync" in kinds:
        more, cursor = _vsync(cursor)
        out += more
    if cursor > SERVICES:
        raise RuntimeError(f"codes overflow into ssbm.engine.services by {cursor - SERVICES} bytes")
    _cache[key] = out
    return out
