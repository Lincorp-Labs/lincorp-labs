"""main.dol access by virtual address, plus the decomp's symbol map.

The DOL header holds 7 text + 11 data sections: file offsets at 0x00, load addresses
at 0x48, sizes at 0x90 (18 u32be each). `Dol.read(addr, n)` maps a GameCube virtual
address to the file. Symbols come from the decomp's config/GALE01/symbols.txt, lines like
    ftData_MotionStateList = .data:0x803C2800; // type:object size:0x2AA0 scope:global
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path

from .config import DECOMP


@dataclass(frozen=True)
class Section:
    offset: int
    address: int
    size: int


class Dol:
    def __init__(self, data: bytes):
        self.data = data
        offs = struct.unpack(">18I", data[0x00:0x48])
        addrs = struct.unpack(">18I", data[0x48:0x90])
        sizes = struct.unpack(">18I", data[0x90:0xD8])
        self.sections = [Section(o, a, s) for o, a, s in zip(offs, addrs, sizes) if s]
        self.bss_address, self.bss_size, self.entry = struct.unpack(">III", data[0xD8:0xE4])

    def read(self, addr: int, n: int) -> bytes:
        for s in self.sections:
            if s.address <= addr and addr + n <= s.address + s.size:
                o = s.offset + (addr - s.address)
                return self.data[o:o + n]
        raise KeyError(f"address {addr:#010x}+{n:#x} not in any DOL section")

    def u32(self, addr: int) -> int:
        return struct.unpack(">I", self.read(addr, 4))[0]

    def f32(self, addr: int) -> float:
        return struct.unpack(">f", self.read(addr, 4))[0]

    def cstr(self, addr: int, limit: int = 256) -> str:
        raw = self.read(addr, limit) if self._fits(addr, limit) else self._read_until_end(addr)
        return raw.split(b"\0", 1)[0].decode("ascii", "replace")

    def _fits(self, addr: int, n: int) -> bool:
        return any(s.address <= addr and addr + n <= s.address + s.size for s in self.sections)

    def _read_until_end(self, addr: int) -> bytes:
        for s in self.sections:
            if s.address <= addr < s.address + s.size:
                return self.read(addr, s.address + s.size - addr)
        raise KeyError(f"address {addr:#010x} not in any DOL section")


@dataclass(frozen=True)
class Symbol:
    name: str
    section: str
    address: int
    size: int | None
    kind: str | None


_SYM = re.compile(
    r"^(?P<name>\S+)\s*=\s*(?P<sec>\.\w+):0x(?P<addr>[0-9A-Fa-f]+);\s*//(?P<rest>.*)$"
)


def load_symbols(path: Path | None = None) -> dict[str, Symbol]:
    path = path or DECOMP / "config" / "GALE01" / "symbols.txt"
    out: dict[str, Symbol] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _SYM.match(line.strip())
        if not m:
            continue
        rest = m["rest"]
        size = re.search(r"size:0x([0-9A-Fa-f]+)", rest)
        kind = re.search(r"type:(\w+)", rest)
        out[m["name"]] = Symbol(
            m["name"], m["sec"], int(m["addr"], 16),
            int(size[1], 16) if size else None, kind[1] if kind else None,
        )
    return out
