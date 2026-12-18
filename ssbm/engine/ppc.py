"""A minimal PowerPC (Gekko) assembler for the few hooks this project injects.

    a = Asm()
    a.lis(3, 0x8048); a.lwz(5, -0x62A8, 3)
    a.label("loop"); a.addi(5, 5, 4); a.cmpwi(5, 0x138); a.blt("loop")
    a.b_abs(0x8016E74C)                 # branch back into the game
    code = a.assemble(base=0x801910E0)  # bytes, big-endian

Only the instructions the hooks use are implemented; encodings follow the PowerPC UISA
(D-form, X-form, I/B-form branches). Branch targets are labels in the same body or
absolute addresses, resolved relative to `base`.
"""
from __future__ import annotations

import struct


def _d(op: int, rt: int, ra: int, d: int) -> int:
    return (op << 26) | (rt << 21) | (ra << 16) | (d & 0xFFFF)


def _x(rt: int, ra: int, rb: int, xo: int, rc: int = 0) -> int:
    return (31 << 26) | (rt << 21) | (ra << 16) | (rb << 11) | (xo << 1) | rc


def _spr(n: int) -> int:
    return ((n & 0x1F) << 5) | (n >> 5)


def hi(v: int) -> int:
    """Upper half for lis/ori pairs (ori is unsigned, so no carry adjustment)."""
    return (v >> 16) & 0xFFFF


def lo(v: int) -> int:
    return v & 0xFFFF


# condition helpers for bc: (BO, BI) on cr0
_COND = {"lt": (12, 0), "ge": (4, 0), "gt": (12, 1), "le": (4, 1), "eq": (12, 2), "ne": (4, 2)}


class Asm:
    def __init__(self) -> None:
        self.items: list = []     # int words, or ("b", target, link) / ("bc", cond, target)
        self.labels: dict[str, int] = {}

    def word(self, w: int) -> "Asm":
        self.items.append(w & 0xFFFFFFFF)
        return self

    def data(self, b: bytes) -> "Asm":
        assert len(b) % 4 == 0
        for i in range(0, len(b), 4):
            self.word(struct.unpack_from(">I", b, i)[0])
        return self

    def label(self, name: str) -> "Asm":
        self.labels[name] = len(self.items)
        return self

    # ---- D-form -----------------------------------------------------------------
    def addi(self, rd, ra, v): return self.word(_d(14, rd, ra, v))
    def li(self, rd, v): return self.addi(rd, 0, v)
    def subi(self, rd, ra, v): return self.addi(rd, ra, -v)
    def addis(self, rd, ra, v): return self.word(_d(15, rd, ra, v))
    def lis(self, rd, v): return self.addis(rd, 0, v)
    def ori(self, ra, rs, v): return self.word(_d(24, rs, ra, v))
    def andi_(self, ra, rs, v): return self.word(_d(28, rs, ra, v))
    def mulli(self, rd, ra, v): return self.word(_d(7, rd, ra, v))
    def cmpwi(self, ra, v, crf=0): return self.word((11 << 26) | (crf << 23) | (ra << 16) | (v & 0xFFFF))
    def cmplwi(self, ra, v, crf=0): return self.word((10 << 26) | (crf << 23) | (ra << 16) | (v & 0xFFFF))
    def lwz(self, rd, d, ra): return self.word(_d(32, rd, ra, d))
    def lbz(self, rd, d, ra): return self.word(_d(34, rd, ra, d))
    def stw(self, rs, d, ra): return self.word(_d(36, rs, ra, d))
    def stwu(self, rs, d, ra): return self.word(_d(37, rs, ra, d))
    def stb(self, rs, d, ra): return self.word(_d(38, rs, ra, d))
    def lmw(self, rd, d, ra): return self.word(_d(46, rd, ra, d))
    def lfs(self, frd, d, ra): return self.word(_d(48, frd, ra, d))
    def stfs(self, frs, d, ra): return self.word(_d(52, frs, ra, d))
    def stmw(self, rs, d, ra): return self.word(_d(47, rs, ra, d))

    def load(self, rd: int, value: int) -> "Asm":
        return self.lis(rd, hi(value)).ori(rd, rd, lo(value))

    # ---- X-form -----------------------------------------------------------------
    def cmpw(self, ra, rb, crf=0): return self.word((31 << 26) | (crf << 23) | (ra << 16) | (rb << 11))
    def add(self, rd, ra, rb): return self.word(_x(rd, ra, rb, 266))
    def lwzx(self, rd, ra, rb): return self.word(_x(rd, ra, rb, 23))
    def addc(self, rd, ra, rb): return self.word(_x(rd, ra, rb, 10))
    def addze(self, rd, ra): return self.word(_x(rd, ra, 0, 202))
    def divwu(self, rd, ra, rb): return self.word(_x(rd, ra, rb, 459))
    def stwx(self, rs, ra, rb): return self.word(_x(rs, ra, rb, 151))
    def mr(self, ra, rs): return self.word(_x(rs, ra, rs, 444))
    def mflr(self, rd): return self.word(_x(rd, 0, 0, 339) | (_spr(8) << 11))
    def mtlr(self, rs): return self.word(_x(rs, 0, 0, 467) | (_spr(8) << 11))
    def mtctr(self, rs): return self.word(_x(rs, 0, 0, 467) | (_spr(9) << 11))
    def mfcr(self, rd): return self.word(_x(rd, 0, 0, 19))
    def mtcrf(self, mask, rs): return self.word((31 << 26) | (rs << 21) | (mask << 12) | (144 << 1))
    def bctrl(self): return self.word(0x4E800421)
    def blr(self): return self.word(0x4E800020)
    def nop(self): return self.word(0x60000000)

    # ---- branches ---------------------------------------------------------------
    def b(self, target, link: bool = False) -> "Asm":
        self.items.append(("b", target, link))
        return self

    def b_abs(self, address: int) -> "Asm":
        return self.b(address)

    def bl(self, target) -> "Asm":
        return self.b(target, link=True)

    def call(self, address: int, scratch: int = 12) -> "Asm":
        """Absolute call through CTR (position independent)."""
        return self.load(scratch, address).mtctr(scratch).bctrl()

    def _bc(self, cond: str, target) -> "Asm":
        self.items.append(("bc", cond, target))
        return self

    def beq(self, t): return self._bc("eq", t)
    def bne(self, t): return self._bc("ne", t)
    def blt(self, t): return self._bc("lt", t)
    def bge(self, t): return self._bc("ge", t)
    def bgt(self, t): return self._bc("gt", t)
    def ble(self, t): return self._bc("le", t)

    # ---- output -----------------------------------------------------------------
    def __len__(self) -> int:
        return 4 * len(self.items)

    def _target(self, t, base: int) -> int:
        return base + 4 * self.labels[t] if isinstance(t, str) else t

    def assemble(self, base: int) -> bytes:
        out = []
        for i, it in enumerate(self.items):
            pc = base + 4 * i
            if isinstance(it, int):
                out.append(it)
            elif it[0] == "b":
                off = self._target(it[1], base) - pc
                assert -(1 << 25) <= off < (1 << 25) and off % 4 == 0, hex(off)
                out.append((18 << 26) | (off & 0x03FFFFFC) | int(it[2]))
            else:
                bo, bi = _COND[it[1]]
                off = self._target(it[2], base) - pc
                assert -(1 << 15) <= off < (1 << 15) and off % 4 == 0, hex(off)
                out.append((16 << 26) | (bo << 21) | (bi << 16) | (off & 0xFFFC))
        return b"".join(struct.pack(">I", w) for w in out)


def branch(src: int, dst: int) -> bytes:
    """A single `b dst` instruction placed at src."""
    off = dst - src
    assert -(1 << 25) <= off < (1 << 25) and off % 4 == 0
    return struct.pack(">I", (18 << 26) | (off & 0x03FFFFFC))
