"""Gecko codes for booting the real game straight into a configured match.

  Boot To Match [UnclePunch]   041A45A0 3800000E
      0x801A45A0 is in gm_801A4510 (top-level mode loop) where the boot mode is set;
      0x0E = GM_DEBUG_VS (gm/forward.h). Slippi playback patches the same instruction.
  Skip Memcard Prompt [UnclePunch]
  Match Setup (C2 at 0x801B148C, onEnterDebugVs+0xD4, after the debug defaults are written)
      lis r3,0x8048 / ori r3,r3,0x0530        r3 = gmVsMelee_StartData (0x80480530, 0x138 bytes)
      bl +0x20 -> blrl -> mflr r4             r4 = address of the embedded data block
      li r5,0xF0 ; memcpy (0x800031F4)        copy rules (0x60) + 4 PlayerInitData (4 x 0x24)
      b +0xF8                                 skip the data
      lmw r27,0x14(r1)                        the instruction the hook replaced
  Layout and the working code come from ssbm_gym's gen_code.py (Gurvan) and MeleeChess's
  generator; field meanings from the decomp's mn/types.h (StartMeleeRules, PlayerInitData).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

from .. import decomp

BOOT_TO_MATCH = ["041A45A0 3800000E"]
SKIP_MEMCARD = ["C21AF6F4 00000004", "2C1D000F 40820014", "3D80801B 618C01AC",
                "7D8903A6 4E800420", "2C1D0000 00000000"]

# rules header (0x60 bytes) as in the working code; +0x0E u16 = external stage id
_RULES = bytes.fromhex(
    "0808024C" "00000000" "000000FF" "00000000"
    "00000000" "00000000" "00000000" "00000000"
    "FFFFFFFF" "FFFFFFFF" "00000000" "3F800000"
    "3F800000" "3F800000" "00000000" "00000000"
    "00000000" "00000000" "00000000" "00000000"
    "00000000" "00000000" "00000000" "00000000"
)
_PLAYER_TAIL = bytes.fromhex("00FF0000" "09007800")  # +0x4..+0xB as in the working code
_EMPTY = bytes.fromhex("09030400" "00FF0000" "09007800" "40000401" "00000000"
                       "00000000" "3F800000" "3F800000" "3F800000")

# external (CSS/"StartMelee") stage ids for the stage files we extract
STAGE_EXT_ID = {"GrIz.dat": 0x02, "GrPs.dat": 0x03, "GrSt.dat": 0x08, "GrOp.dat": 0x1C,
                "GrOy.dat": 0x1D, "GrKg.dat": 0x1E, "GrNBa.dat": 0x1F, "GrNLa.dat": 0x20}
# fighter code -> decomp CharacterKind enum name (external/CSS character id)
CODE_TO_CKIND = {
    "Ca": "CKind_Captain", "Dk": "CKind_Donkey", "Fx": "CKind_Fox", "Gw": "CKind_GameWatch",
    "Kb": "CKind_Kirby", "Kp": "CKind_Koopa", "Lk": "CKind_Link", "Lg": "CKind_Luigi",
    "Mr": "CKind_Mario", "Ms": "CKind_Mars", "Mt": "CKind_Mewtwo", "Ns": "CKind_Ness",
    "Pe": "CKind_Peach", "Pk": "CKind_Pikachu", "Pp": "CKind_PopoNana", "Pr": "CKind_Purin",
    "Ss": "CKind_Samus", "Ys": "CKind_Yoshi", "Zd": "CKind_Zelda", "Sk": "CKind_Seak",
    "Fc": "CKind_Falco", "Cl": "CKind_CLink", "Dr": "CKind_DrMario", "Fe": "CKind_Emblem",
    "Pc": "CKind_Pichu", "Gn": "CKind_Ganon",
    "Bo": "CKind_Boy", "Gl": "CKind_Girl",   # the wireframes (VS-loadable; used for reference renders)
}


def ckind_id(code: str) -> int:
    kinds = decomp.parse_enums((decomp.FT / "forward.h").read_text(encoding="utf-8"))["CharacterKind"]
    name = CODE_TO_CKIND[code]
    if name not in kinds:  # tolerate small naming differences in the decomp enum
        alt = {k.lower(): v for k, v in kinds.items()}
        return alt[name.lower()]
    return kinds[name]


@dataclass
class Slot:
    code: str                 # fighter code, e.g. "Sk"
    human: bool = True        # True: driven by controller input (scripted); False: game CPU
    stocks: int = 4
    color: int = 0
    cpu_level: int = 9
    nametag: int = 0x78       # card-data name slot shown over the fighter; 0x78: none (the text
                              # itself must be in RAM before the match starts, see Engine patches)
    team: int = 0             # PlayerInitData.team (+0x9, mn/types.h): 0 red, 1 blue, 2 green; read in teams matches


@dataclass
class MatchSpec:
    stage: str = "GrNBa.dat"
    slots: list[Slot | None] = field(default_factory=lambda: [Slot("Fx"), Slot("Fx", color=1)])
    raw: bytes | None = None   # a complete StartMelee block (e.g. a replay's Game Info Block) instead
    stock: bool = False        # stock match (StartMeleeRules.is_stock): stock icons, KOs take stocks
    teams: bool = False        # StartMeleeRules.is_teams (+0x8): each Slot's team counts
    friendly_fire: bool = True # StartMeleeRules.friendly_fire (byte 1, last bit): teammates hit each other (tournament)


def _player_block(s: Slot | None) -> bytes:
    if s is None:
        return _EMPTY
    head = bytes([ckind_id(s.code), 0 if s.human else 1, s.stocks, s.color])
    cpu = bytes([0x40, 0x00, 0x04, s.cpu_level])
    tail = bytes(8) + struct.pack(">fff", 1.0, 1.0, 1.0)
    ptail = _PLAYER_TAIL[:5] + bytes([s.team & 0xFF, s.nametag & 0xFF]) + _PLAYER_TAIL[7:]   # +0x9 team, +0xA nametag
    return head + ptail + cpu + tail


def match_setup_lines(spec: MatchSpec) -> list[str]:
    if spec.raw is not None:
        data = bytes(spec.raw[:0xF0])
    else:
        rules = bytearray(_RULES)
        rules[0x0E:0x10] = struct.pack(">H", STAGE_EXT_ID[spec.stage])
        if spec.stock:
            # match_kind (top 3 bits of byte 0) = 1, stock, as Slippi-recorded stock games have
            # (their header starts 32 01 86); and is_stock, the first bit of byte 2
            rules[0] = (rules[0] & 0x1F) | (1 << 5)
            rules[2] |= 0x80
        if spec.teams:
            rules[8] = 1
            rules[1] = (rules[1] | 0x01) if spec.friendly_fire else (rules[1] & ~0x01)
        slots = list(spec.slots) + [None] * (4 - len(spec.slots))
        data = bytes(rules) + b"".join(_player_block(s) for s in slots[:4])
    assert len(data) == 0xF0, len(data)
    head = bytes.fromhex("3C608048" "60630530" "48000021" "7C8802A6" "38A000F0" "3D808000"
                         "618C31F4" "7D8903A6" "4E800421" "480000F8" "4E800021")
    tail = bytes.fromhex("BB610014" "60000000" "00000000")
    body = head + data + tail
    assert len(body) % 8 == 0
    lines = [f"C21B148C {len(body) // 8:08X}"]
    lines += [f"{body[i:i + 4].hex().upper()} {body[i + 4:i + 8].hex().upper()}" for i in range(0, len(body), 8)]
    return lines


def game_ini(spec: MatchSpec, extra: dict[str, list[str]] | None = None) -> str:
    codes = {"Boot To Match [UnclePunch]": BOOT_TO_MATCH,
             "Skip Memcard Prompt [UnclePunch]": SKIP_MEMCARD,
             "Match Setup [ssbm]": match_setup_lines(spec)}
    codes.update(extra or {})
    out = ["[Gecko]"]
    for name, lines in codes.items():
        out.append(f"${name}")
        out += lines
    # Dolphin splits "$Name [Creator]" into name and creator and matches the enabled list
    # against the bare name, so the [Creator] part must not appear here
    out.append("[Gecko_Enabled]")
    out += [f"${name.split('[', 1)[0].strip()}" for name in codes]
    return "\n".join(out) + "\n"
