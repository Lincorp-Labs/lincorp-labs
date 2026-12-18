"""DWARF type information of a COFF object file as text, in llvm-dwarfdump's surface syntax (stdlib only).

melee-sim-light's build generates two C files from the debug information of two small objects (tools/build/
generate_native_dat_layout.py, generate_match_reloc_layout.py: the host layout of the structs the game files are
translated into). Upstream reads it with `readelf --debug-dump=info` or `llvm-dwarfdump --debug-info`; a native
Windows build has neither (zig ships clang, no binutils), and the objects are COFF. `dump(path)` gives the lines
upstream's parser reads from llvm-dwarfdump: one line per DIE (`0x0000002a:   DW_TAG_member`, depth as indentation),
one per attribute (`DW_AT_name\t("x")`, `DW_AT_type\t(0x00000040 "")`, `DW_AT_byte_size\t(0x08)`,
`DW_AT_encoding\t(DW_ATE_signed)`), and the unit header with `addr_size = 0x08`. ssbm.sim.native hands it to
upstream's generators in place of the tool's output.

DWARF 2 to 4, 32-bit format, one or more compile units (clang -gdwarf-4, which upstream's Makefile asks for).
Relocations of .debug_info are applied (COFF keeps the addend in place: value + the symbol's value).
"""
from __future__ import annotations

import struct
from pathlib import Path

TAGS = {0x01: "array_type", 0x04: "enumeration_type", 0x05: "formal_parameter", 0x0B: "lexical_block", 0x0D: "member",
        0x0F: "pointer_type", 0x11: "compile_unit", 0x13: "structure_type", 0x15: "subroutine_type", 0x16: "typedef",
        0x17: "union_type", 0x18: "unspecified_parameters", 0x21: "subrange_type", 0x24: "base_type",
        0x26: "const_type", 0x28: "enumerator", 0x2E: "subprogram", 0x34: "variable", 0x35: "volatile_type",
        0x37: "restrict_type", 0x3B: "unspecified_type"}
ATTRS = {0x01: "sibling", 0x02: "location", 0x03: "name", 0x0B: "byte_size", 0x0C: "bit_offset", 0x0D: "bit_size",
         0x10: "stmt_list", 0x11: "low_pc", 0x12: "high_pc", 0x13: "language", 0x1B: "comp_dir", 0x1C: "const_value",
         0x22: "lower_bound", 0x25: "producer", 0x27: "prototyped", 0x2F: "upper_bound", 0x37: "count",
         0x38: "data_member_location", 0x3A: "decl_file", 0x3B: "decl_line", 0x3C: "declaration", 0x3E: "encoding",
         0x3F: "external", 0x49: "type", 0x6B: "data_bit_offset", 0x88: "alignment"}
ENCODINGS = {1: "address", 2: "boolean", 3: "complex_float", 4: "float", 5: "signed", 6: "signed_char", 7: "unsigned",
             8: "unsigned_char"}
_REL_SECREL, _REL_ADDR64, _REL_ADDR32, _REL_ADDR32NB = 0x000B, 0x0001, 0x0002, 0x0003


class DwarfError(RuntimeError):
    pass


def sections(data: bytes) -> dict[str, bytes]:
    """The .debug_* sections of a COFF object, .debug_info with its relocations applied."""
    machine, nsec, _t, symtab, nsym, opt, _c = struct.unpack_from("<HHIIIHH", data, 0)
    if machine != 0x8664:
        raise DwarfError(f"not an x86-64 COFF object (machine 0x{machine:04X})")
    strtab = symtab + nsym * 18

    def cstr(off: int) -> str:
        return data[off:data.index(b"\0", off)].decode("latin-1")

    def symbol_value(i: int) -> int:
        return struct.unpack_from("<I", data, symtab + i * 18 + 8)[0]

    out: dict[str, bytes] = {}
    for k in range(nsec):
        h = 20 + opt + k * 40
        raw = data[h:h + 8].rstrip(b"\0").decode("latin-1")
        name = cstr(strtab + int(raw[1:])) if raw.startswith("/") else raw
        if not name.startswith(".debug_"):
            continue
        size, ptr, relptr, _ln, nrel = struct.unpack_from("<IIIIH", data, h + 16)
        body = bytearray(data[ptr:ptr + size])
        if name == ".debug_info":
            for r in range(nrel):
                va, sym, typ = struct.unpack_from("<IIH", data, relptr + r * 10)
                if typ in (_REL_SECREL, _REL_ADDR32, _REL_ADDR32NB):
                    struct.pack_into("<I", body, va, (struct.unpack_from("<I", body, va)[0] + symbol_value(sym)) & 0xFFFFFFFF)
                elif typ == _REL_ADDR64:
                    struct.pack_into("<Q", body, va, (struct.unpack_from("<Q", body, va)[0] + symbol_value(sym)) & (2 ** 64 - 1))
        out[name] = bytes(body)
    return out


def pe_symbols(path: Path) -> set[str]:
    """The names in a linked image's COFF symbol table (lld's MinGW driver writes one unless asked to strip): the
    functions and data that survived the link. A function the linker dropped as unreferenced is not in it."""
    data = Path(path).read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise DwarfError(f"{path}: not a PE image")
    symtab, nsym = struct.unpack_from("<II", data, pe + 4 + 8)
    if not symtab or not nsym:
        raise DwarfError(f"{path}: the image has no symbol table")
    strtab = symtab + nsym * 18
    out, i = set(), 0
    while i < nsym:
        e = symtab + i * 18
        if data[e:e + 4] == b"\0\0\0\0":
            off = strtab + struct.unpack_from("<I", data, e + 4)[0]
            out.add(data[off:data.index(b"\0", off)].decode("latin-1"))
        else:
            out.add(data[e:e + 8].rstrip(b"\0").decode("latin-1"))
        i += 1 + data[e + 17]                      # skip the auxiliary records
    return out


class _Reader:
    def __init__(self, data: bytes, pos: int = 0):
        self.d, self.p = data, pos

    def u(self, n: int) -> int:
        v = int.from_bytes(self.d[self.p:self.p + n], "little")
        self.p += n
        return v

    def uleb(self) -> int:
        v = shift = 0
        while True:
            b = self.d[self.p]
            self.p += 1
            v |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                return v

    def sleb(self) -> int:
        v = shift = 0
        while True:
            b = self.d[self.p]
            self.p += 1
            v |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                return v - (1 << shift) if b & 0x40 else v

    def cstr(self) -> str:
        e = self.d.index(b"\0", self.p)
        s = self.d[self.p:e].decode("utf-8", "replace")
        self.p = e + 1
        return s

    def take(self, n: int) -> bytes:
        b = self.d[self.p:self.p + n]
        self.p += n
        return b


def _abbrevs(data: bytes, off: int) -> dict[int, tuple[int, bool, list[tuple[int, int]]]]:
    r, out = _Reader(data, off), {}
    while True:
        code = r.uleb()
        if code == 0:
            return out
        tag, kids, specs = r.uleb(), bool(r.u(1)), []
        while True:
            at, form = r.uleb(), r.uleb()
            if at == 0 and form == 0:
                break
            specs.append((at, form))
        out[code] = (tag, kids, specs)


def _value(r: _Reader, form: int, addr: int, cu: int, strs: bytes):
    """One attribute value: ("int", n), ("str", s), ("ref", absolute offset), ("block", bytes) or ("flag", bool)."""
    if form == 0x01:
        return "int", r.u(addr)
    if form in (0x0B, 0x05, 0x06, 0x07):
        return "int", r.u({0x0B: 1, 0x05: 2, 0x06: 4, 0x07: 8}[form])
    if form == 0x0D:
        return "int", r.sleb()
    if form == 0x0F:
        return "int", r.uleb()
    if form == 0x17:
        return "int", r.u(4)
    if form == 0x08:
        return "str", r.cstr()
    if form == 0x0E:
        return "str", _Reader(strs, r.u(4)).cstr()
    if form in (0x11, 0x12, 0x13, 0x14):
        return "ref", cu + r.u({0x11: 1, 0x12: 2, 0x13: 4, 0x14: 8}[form])
    if form == 0x15:
        return "ref", cu + r.uleb()
    if form == 0x10:
        return "ref", r.u(4)
    if form in (0x0A, 0x03, 0x04):
        return "block", r.take(r.u({0x0A: 1, 0x03: 2, 0x04: 4}[form]))
    if form in (0x09, 0x18):
        return "block", r.take(r.uleb())
    if form == 0x0C:
        return "flag", bool(r.u(1))
    if form == 0x19:
        return "flag", True
    if form == 0x20:
        return "int", r.u(8)
    if form == 0x16:
        return _value(r, r.uleb(), addr, cu, strs)
    raise DwarfError(f"DWARF form 0x{form:02X} is not handled (DWARF 2-4 only: build the object with -gdwarf-4)")


def _text(at: str, kind: str, v) -> str:
    if kind == "str":
        return f'"{v}"'
    if kind == "ref":
        return f'0x{v:08x} ""'
    if kind == "flag":
        return "true" if v else "false"
    if kind == "block":
        if at == "data_member_location" and v[:1] == b"\x23":      # DW_OP_plus_uconst N: the member's offset
            return f"DW_OP_plus_uconst 0x{_Reader(v, 1).uleb():x}"
        return "hex:" + v.hex()                 # one token with no number in it: never read as an integer or a ref
    if at == "encoding" and v in ENCODINGS:
        return "DW_ATE_" + ENCODINGS[v]
    return str(v) if v < 0 else f"0x{v:02x}"


def dump(path: Path) -> str:
    sec = sections(Path(path).read_bytes())
    info, abbrev, strs = sec.get(".debug_info"), sec.get(".debug_abbrev"), sec.get(".debug_str", b"")
    if not info or not abbrev:
        raise DwarfError(f"{path}: no .debug_info / .debug_abbrev (compile it with -g -gdwarf-4)")
    lines = [f"{Path(path).name}:\tfile format COFF-x86-64", "", ".debug_info contents:"]
    pos = 0
    while pos < len(info):
        r = _Reader(info, pos)
        length = r.u(4)
        if length == 0xFFFFFFFF:
            raise DwarfError("64-bit DWARF is not handled")
        end = pos + 4 + length
        version = r.u(2)
        if not 2 <= version <= 4:
            raise DwarfError(f"DWARF version {version} is not handled (build the object with -gdwarf-4)")
        abbr_off, addr = r.u(4), r.u(1)
        table = _abbrevs(abbrev, abbr_off)
        lines.append(f"0x{pos:08x}: Compile Unit: length = 0x{length:08x}, format = DWARF32, version = 0x{version:04x}, "
                     f"abbr_offset = 0x{abbr_off:04x}, addr_size = 0x{addr:02x} (next unit at 0x{end:08x})")
        lines.append("")
        depth = 0
        while r.p < end:
            at_off = r.p
            code = r.uleb()
            if code == 0:
                depth = max(0, depth - 1)
                continue
            tag, kids, specs = table[code]
            pad = " " * (1 + 2 * depth)
            lines.append(f"0x{at_off:08x}:{pad}DW_TAG_{TAGS.get(tag, f'0x{tag:04x}')}")
            for at, form in specs:
                kind, v = _value(r, form, addr, pos, strs)
                name = ATTRS.get(at, f"0x{at:04x}")
                lines.append(f"{' ' * 12}{pad}  DW_AT_{name}\t({_text(name, kind, v)})")
            lines.append("")
            if kids:
                depth += 1
        pos = end
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    import sys
    sys.stdout.write(dump(Path(sys.argv[1])))
