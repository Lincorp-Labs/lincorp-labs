"""Minimal C struct reader for decomp headers, so field names track the decomp.

Handles flat structs of scalar fields, pointers, Vec2/Vec3/Vec4, fixed arrays, and
nested structs defined in the same source text. Explicit offset comments
(`/* +0A8 fp+1B8 */`) are cross-checked against the computed layout; a mismatch or an
unknown type raises, because a silently shifted field is worse than no field.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass

SCALARS: dict[str, tuple[int, str]] = {
    "float": (4, ">f"), "f32": (4, ">f"),
    "int": (4, ">i"), "s32": (4, ">i"), "enum_t": (4, ">i"), "bool": (4, ">i"),
    "u32": (4, ">I"), "ItemKind": (4, ">i"), "FighterKind": (4, ">i"), "uintptr_t": (4, ">I"),
    "FtMotionId": (4, ">i"), "MotionFlags": (4, ">I"),
    "s16": (2, ">h"), "u16": (2, ">H"), "s8": (1, ">b"), "u8": (1, ">B"), "char": (1, ">b"),
    "GXColor": (4, ">I"),  # struct {u8 r, g, b, a}
}
VECS = {"Vec2": 2, "Vec3": 3, "Vec4": 4}

_OFF = re.compile(r"/\*\s*\+?(?:0x)?([0-9A-Fa-f]+)\b[^*]*\*/")
_FIELD = re.compile(r"^(?:struct\s+)?(\w+)\s+(\**)\s*(\w+)\s*(?:\[(\w+)\])?\s*;$")


@dataclass(frozen=True)
class Field:
    offset: int
    name: str
    ctype: str  # scalar name, Vec*, "ptr", or a nested struct name
    count: int  # array length (1 = scalar)


def find_struct(text: str, name: str) -> str:
    m = re.search(r"(?:typedef\s+)?struct\s+" + re.escape(name) + r"\s*\{", text)
    if not m:
        raise LookupError(f"struct {name} not found")
    depth, i = 1, m.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[m.end():i - 1]


def _statements(body: str) -> list[tuple[int | None, str]]:
    body = re.sub(r"/\*\*.*?\*/", "", body, flags=re.S)  # doc comments carry no offsets
    out = []
    for raw in body.split(";"):
        off = _OFF.search(raw)
        stmt = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)
        stmt = re.sub(r"//[^\n]*", "", stmt)
        stmt = " ".join(stmt.split())
        if stmt:
            out.append((int(off[1], 16) if off else None, stmt + ";"))
    return out


class StructReader:
    """`lenient=True`: a field of unknown type is sized from the next field's explicit
    offset comment and decoded as raw 32-bit words ("raw:<size>")."""

    def __init__(self, text: str, lenient: bool = False):
        self.text = text
        self.lenient = lenient
        self.warnings: list[str] = []
        self._cache: dict[str, list[Field]] = {}

    def fields(self, name: str) -> list[Field]:
        if name in self._cache:
            return self._cache[name]
        out: list[Field] = []
        off = 0
        stmts = _statements(find_struct(self.text, name))
        for si, (explicit, stmt) in enumerate(stmts):
            if "{" in stmt or stmt.startswith("union"):
                raise ValueError(f"{name}: inline aggregate not supported: {stmt[:60]}")
            m = _FIELD.match(stmt)
            if not m:
                raise ValueError(f"{name}: cannot parse field {stmt!r}")
            ctype, stars, fname, arr = m.groups()
            count = int(arr, 0) if arr else 1
            if stars:
                ctype = "ptr"
            elif ctype not in SCALARS and ctype not in VECS and not ctype.startswith("raw:"):
                try:
                    self.fields(ctype)
                except (LookupError, ValueError) as e:
                    nxt = next((o for o, _ in stmts[si + 1:] if o is not None), None)
                    here = explicit if explicit is not None else off
                    if not self.lenient or nxt is None or (nxt - here) % count:
                        raise ValueError(f"{name}.{fname}: unknown type {ctype}") from e
                    ctype = f"raw:{(nxt - here) // count}"
            align = SCALARS[ctype][0] if ctype in SCALARS else 4
            off = (off + align - 1) & ~(align - 1)
            if explicit is not None and explicit != off:
                named = re.match(r"^x([0-9A-Fa-f]+)", fname)
                if named and int(named[1], 16) == off:
                    # the comment is the typo (e.g. ftCommonData `/* +804 */ Vec3 x808;`)
                    self.warnings.append(f"{name}.{fname}: comment says {explicit:#x}, name and layout say {off:#x}")
                else:
                    raise ValueError(f"{name}.{fname}: computed {off:#x} != comment {explicit:#x}")
            out.append(Field(off, fname, ctype, count))
            off += self.elem_size(ctype) * count
        self._cache[name] = out
        return out

    def elem_size(self, ctype: str) -> int:
        if ctype.startswith("raw:"):
            return int(ctype[4:])
        if ctype == "ptr":
            return 4
        if ctype in SCALARS:
            return SCALARS[ctype][0]
        if ctype in VECS:
            return 4 * VECS[ctype]
        return self.size(ctype)

    def size(self, name: str) -> int:
        fs = self.fields(name)
        if not fs:
            return 0
        last = fs[-1]
        return (last.offset + self.elem_size(last.ctype) * last.count + 3) & ~3

    def read(self, data: bytes, base: int, name: str) -> dict:
        out: dict = {}
        for f in self.fields(name):
            o = base + f.offset
            step = self.elem_size(f.ctype)
            vals = []
            for i in range(f.count):
                p = o + step * i
                if f.ctype.startswith("raw:"):
                    n = step // 4
                    vals.append({"raw_u32": [f"{w:08x}" for w in struct.unpack_from(f">{n}I", data, p)]})
                elif f.ctype == "ptr":
                    vals.append(struct.unpack_from(">I", data, p)[0])
                elif f.ctype in SCALARS:
                    vals.append(struct.unpack_from(SCALARS[f.ctype][1], data, p)[0])
                elif f.ctype in VECS:
                    vals.append(list(struct.unpack_from(f">{VECS[f.ctype]}f", data, p)))
                else:
                    vals.append(self.read(data, p, f.ctype))
            out[f.name] = vals[0] if f.count == 1 else vals
        return out
