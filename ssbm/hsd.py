"""HSD archive (.dat) container, per the decomp's sysdolphin/baselib/archive.h.

Layout: 0x20-byte header {file_size, data_size, nb_reloc, nb_public, nb_extern, version[4],
pad[2]}, then the data block, the relocation table (u32 offsets of pointer slots in the
data block), public roots (offset, symbol-string offset), extern refs (same shape), and
the symbol string table. Every pointer stored in the data block is an offset relative to
the data block; a slot is only a pointer if it appears in the relocation table.
"""
from __future__ import annotations

import struct
from functools import cached_property

HEADER = 0x20


class Archive:
    def __init__(self, raw: bytes, name: str = "?"):
        self.name = name
        self.raw = raw
        (self.file_size, self.data_size, self.nb_reloc, self.nb_public,
         self.nb_extern) = struct.unpack(">5I", raw[:0x14])
        if self.file_size != len(raw):
            raise ValueError(f"{name}: header size {self.file_size} != file size {len(raw)}")
        self.data = raw[HEADER:HEADER + self.data_size]
        p = HEADER + self.data_size
        self.relocs = list(struct.unpack(f">{self.nb_reloc}I", raw[p:p + 4 * self.nb_reloc]))
        p += 4 * self.nb_reloc
        pub = struct.unpack(f">{2 * self.nb_public}I", raw[p:p + 8 * self.nb_public])
        p += 8 * self.nb_public
        ext = struct.unpack(f">{2 * self.nb_extern}I", raw[p:p + 8 * self.nb_extern])
        p += 8 * self.nb_extern
        self._strings = raw[p:]
        self.public = {self._sym(pub[i + 1]): pub[i] for i in range(0, len(pub), 2)}
        self.extern = {self._sym(ext[i + 1]): ext[i] for i in range(0, len(ext), 2)}

    def _sym(self, off: int) -> str:
        end = self._strings.index(b"\0", off)
        return self._strings[off:end].decode("ascii", "replace")

    @cached_property
    def reloc_set(self) -> frozenset[int]:
        return frozenset(self.relocs)

    # ---- typed reads at data-block offsets ---------------------------------
    def u8(self, off: int) -> int:
        return self.data[off]

    def u16(self, off: int) -> int:
        return struct.unpack_from(">H", self.data, off)[0]

    def s16(self, off: int) -> int:
        return struct.unpack_from(">h", self.data, off)[0]

    def u32(self, off: int) -> int:
        return struct.unpack_from(">I", self.data, off)[0]

    def s32(self, off: int) -> int:
        return struct.unpack_from(">i", self.data, off)[0]

    def f32(self, off: int) -> float:
        return struct.unpack_from(">f", self.data, off)[0]

    def ptr(self, off: int) -> int | None:
        """Pointer stored at `off`: target offset, or None if the slot is not relocated (NULL)."""
        if off not in self.reloc_set:
            return None
        return self.u32(off)

    def cstr(self, off: int) -> str:
        end = self.data.index(b"\0", off)
        return self.data[off:end].decode("ascii", "replace")

    def floats(self, off: int, n: int) -> list[float]:
        return list(struct.unpack_from(f">{n}f", self.data, off))
