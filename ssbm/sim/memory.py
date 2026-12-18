"""The GameCube address space, served from melee-sim-light's native memory (runs in the WSL worker).

Every engine-protocol read and write names a Dolphin address and a GC type ("f32", "u8", ...). Here an address is
found in a region (a fighter's Fighter struct, its HSD_GObj, a static player block, the RNG seed), the region's
GC offset is mapped to the paired native member(s) (ssbm.sim.layout), and the value is converted: big-endian
<-> little-endian, 32-bit <-> 64-bit pointers, bitfields re-packed in the other allocation order. A read of a GC
member with no sim counterpart, or of an address outside every region, raises with the member path: a wrong
number must never come back silently.

Regions (GC base addresses):
  Fighter of player k   SYNTH_FIGHTER + k * 0x4000   (synthetic: fighter_ptrs() returns these)
  HSD_GObj of player k  SYNTH_GOBJ + k * 0x100       (StaticPlayer.player_entity reads return these)
  StaticPlayer k        player_slots + k * 0xE90      (the real GC address: callers compute it from the symbols)
  seed                  the symbol's real address     (u32: the match's RNG seed)

Pointers read from a mapped struct come back as the synthetic address of the object they point to when it is a
region base (a fighter's GObj or Fighter), 0 for NULL, else OPAQUE | low bits (an address that raises if read).
"""
from __future__ import annotations

import ctypes
import struct
from bisect import bisect_right

SYNTH_FIGHTER = 0x81000000
SYNTH_GOBJ = 0x81020000
OPAQUE = 0x817F0000
GC_FMT = {"u8": ">B", "s8": ">b", "u16": ">H", "s16": ">h", "u32": ">I", "s32": ">i", "f32": ">f"}
_NFMT = {("i", 1): "<b", ("i", 2): "<h", ("i", 4): "<i", ("i", 8): "<q", ("u", 1): "<B", ("u", 2): "<H",
         ("u", 4): "<I", ("u", 8): "<Q", ("f", 4): "<f", ("d", 8): "<d", ("p", 8): "<Q", ("p", 4): "<I"}
_GFMT = {("i", 1): ">b", ("i", 2): ">h", ("i", 4): ">i", ("i", 8): ">q", ("u", 1): ">B", ("u", 2): ">H",
         ("u", 4): ">I", ("u", 8): ">Q", ("f", 4): ">f", ("d", 8): ">d", ("p", 4): ">I"}


class MemoryError_(RuntimeError):
    pass


def _bits_img(off: int, size: int, units: list, fetch) -> bytes:
    """The GC bytes over [off, off + size) of bitfield storage units (a "bits" plan: AddressSpace._plan), each
    native unit's bits re-packed in the GC's order; fetch(n_off, n_size) gives a native unit's bytes."""
    img = bytearray(size)
    for g_off, g_size, parts in units:
        unit_val = 0
        for n_off, n_size, fs in parts:
            u = int.from_bytes(fetch(n_off, n_size), "little")
            for first, width, signed, g_width, shift in fs:
                v = (u >> first) & ((1 << width) - 1)
                if signed and v >> (width - 1):
                    v -= 1 << width
                unit_val |= (v & ((1 << g_width) - 1)) << shift
        gb = unit_val.to_bytes(g_size, "big")
        for k in range(g_size):
            pos = g_off + k - off
            if 0 <= pos < size:
                img[pos] = gb[k]
    return bytes(img)


class RootMap:
    """One root record's paired leaves, indexed by GC byte."""

    def __init__(self, name: str, spec: dict):
        self.name, self.gc_size = name, spec["gc_size"]
        self.leaves = [tuple(x) for x in spec["leaves"]]
        self.unpaired = {p for p, _why in spec["unpaired"]}
        self.by_byte: list[list[int]] = [[] for _ in range(self.gc_size)]
        for i, (g_off, g_size, *_rest) in enumerate(self.leaves):
            for b in range(g_off, min(g_off + g_size, self.gc_size)):
                self.by_byte[b].append(i)
        # paths of all GC members (paired or not) by start offset, for error messages
        starts = sorted((x[0], x[8]) for x in self.leaves)
        self._starts = [s for s, _ in starts]
        self._paths = [p for _, p in starts]

    def near(self, off: int) -> str:
        i = bisect_right(self._starts, off) - 1
        return self._paths[i] if i >= 0 else "?"


class Region:
    def __init__(self, gc_base: int, root: RootMap | None, native, char: str | None = None, label: str = "",
                 player: int | None = None):
        """native: a callable returning the region's current native address (re-read after a load or a step)."""
        self.gc_base, self.root, self.native, self.char, self.label = gc_base, root, native, char, label
        self.player = player
        self.gc_size = root.gc_size if root else 4


class AddressSpace:
    def __init__(self, layout_map: dict):
        self.roots = {k: RootMap(k, v) for k, v in layout_map["roots"].items()}
        self.regions: list[Region] = []
        self._bases: list[int] = []
        self.ptr_to_gc: dict[int, int] = {}     # native object address -> synthetic GC address (refreshed)
        self._plans: dict = {}
        self._rows: dict = {}                   # trace ops tuple -> row_reader
        # computed members: root -> [(gc offset, size, fn(region) -> GC bytes of that range)], for state the GameCube
        # keeps current but the sim computes only on demand (hurtbox world positions)
        self.virtual: dict[str, list] = {}

    def add_virtual(self, root: str, gc_off: int, size: int, fn) -> None:
        self.virtual.setdefault(root, []).append((gc_off, size, fn))
        self._plans.clear()
        self._rows.clear()

    # ---- regions ---------------------------------------------------------------------------------------------
    def add(self, region: Region) -> None:
        self.regions.append(region)
        self.regions.sort(key=lambda r: r.gc_base)
        self._bases = [r.gc_base for r in self.regions]
        self._plans.clear()
        self._rows.clear()

    def refresh_pointers(self) -> None:
        """Native object addresses -> synthetic GC addresses, for pointer reads (after a reset, load or step)."""
        self.ptr_to_gc = {}
        for r in self.regions:
            if r.root is not None:
                n = r.native()
                if n:
                    self.ptr_to_gc[n] = r.gc_base

    def region_of(self, addr: int) -> tuple[Region, int]:
        i = bisect_right(self._bases, addr) - 1
        if i >= 0:
            r = self.regions[i]
            if addr < r.gc_base + r.gc_size:
                return r, addr - r.gc_base
        raise MemoryError_(f"address {addr:#010x} is in no sim-mapped object (mapped: "
                           + ", ".join(f"{r.label}@{r.gc_base:#x}" for r in self.regions) + ")")

    # ---- leaves of one access ----------------------------------------------------------------------------------
    def _choose(self, r: Region, off: int, cands: list[int], want: str | None) -> int | None:
        """One leaf among those covering a GC byte (several only inside a union)."""
        rm = r.root
        if r.char is not None:                       # Fighter.u: the character's own variables
            mine = [i for i in cands if not (rm.leaves[i][9] or "").startswith("u|") or
                    rm.leaves[i][9].split("|", 1)[1].split(".")[0] == r.char.lower()]
            cands = mine or cands
        if len(cands) <= 1:
            return cands[0] if cands else None
        # bitfields sharing a storage unit are one value (_gc_bytes re-packs the whole unit); where a union also has
        # a plain word over the same bytes, the bitfields decide: the GC holds their bits from the MSB down, so a
        # byte-swapped native word would scramble them
        bf = [i for i in cands if rm.leaves[i][3]]
        if bf and len({(rm.leaves[i][0], rm.leaves[i][1]) for i in bf}) == 1:
            return bf[0]
        # union members that put this byte at the same native place with the same size are interchangeable
        shapes = {(rm.leaves[i][4] - rm.leaves[i][0], rm.leaves[i][1], rm.leaves[i][5],
                   tuple(rm.leaves[i][3] or ()), rm.leaves[i][2] == "p") for i in cands}
        if len(shapes) == 1:
            return cands[0]
        if want is not None:
            fl = want == "f32"
            typed = [i for i in cands if (rm.leaves[i][2] == "f") == fl and rm.leaves[i][1] == int(want[1:]) // 8
                     and rm.leaves[i][0] == off]
            if len(typed) == 1:
                return typed[0]
        raise MemoryError_(f"{r.label}+{off:#x}: union members disagree in the sim layout: "
                           + ", ".join(rm.leaves[i][8] for i in cands[:6]))

    def _leaves_for(self, r: Region, off: int, n: int, want: str | None, strict: bool = True) -> list[int]:
        rm = r.root
        out: list[int] = []
        if want is not None:
            # a typed read: the members covering exactly these bytes with this type decide (a union such as mv, the
            # motion-state variables, has many members over the same bytes; the hitstun counter is an f32 at +0x2340)
            fl = want == "f32"
            exact = [i for i in rm.by_byte[off] if rm.leaves[i][0] == off and rm.leaves[i][1] == n
                     and not rm.leaves[i][3] and (rm.leaves[i][2] == "f") == fl and rm.leaves[i][2] != "p"]
            if r.char is not None:
                mine = [i for i in exact if not (rm.leaves[i][9] or "").startswith("u|")
                        or rm.leaves[i][9].split("|", 1)[1].split(".")[0] == r.char.lower()]
                exact = mine or exact
            if exact and len({(rm.leaves[i][4] - rm.leaves[i][0], rm.leaves[i][5]) for i in exact}) == 1:
                return [exact[0]]
        for b in range(off, off + n):
            if b >= rm.gc_size:
                raise MemoryError_(f"{r.label}+{b:#x} is past the end of {rm.name}")
            try:
                i = self._choose(r, b, rm.by_byte[b], want)
            except MemoryError_:
                if strict:
                    raise
                continue                          # an ambiguous union byte in a raw read: left as zero
            if i is None and not strict:          # padding or a member the sim lacks: left as zero bytes
                continue
            if i is None:
                path = rm.near(b)
                raise MemoryError_(f"{r.label}+{b:#x} ({rm.name} near {path}) has no member in the sim layout")
            if not out or out[-1] != i:
                if i not in out:
                    out.append(i)
        return out

    # ---- native <-> GC values ----------------------------------------------------------------------------------
    def _native_leaf_value(self, base: int, leaf: tuple) -> int | float:
        g_off, g_size, g_kind, g_bits, n_off, n_size, n_kind, n_bits, path, _u = leaf
        raw = ctypes.string_at(base + n_off, n_size)
        if n_bits:
            unit = int.from_bytes(raw, "little")
            first, width = n_bits             # x86-64: bit fields allocated from the least significant bit
            v = (unit >> first) & ((1 << width) - 1)
            if g_kind == "i" and v >> (width - 1):
                v -= 1 << width
            return v
        v = struct.unpack(_NFMT[(n_kind, n_size)], raw)[0]
        if n_kind == "p":
            return 0 if v == 0 else self.ptr_to_gc.get(v, OPAQUE | (v & 0xFFFF))
        return v

    def _gc_bytes(self, r: Region, off: int, n: int, want: str | None, strict: bool = True) -> bytes:
        """The n bytes at GC offset off of region r, as the GameCube would hold them."""
        rm = r.root
        base = r.native()
        if not base:
            raise MemoryError_(f"{r.label}: no such object in the sim right now")
        img = bytearray(n)
        for i in self._leaves_for(r, off, n, want, strict):
            leaf = rm.leaves[i]
            g_off, g_size, g_kind, g_bits = leaf[0], leaf[1], leaf[2], leaf[3]
            if g_bits:
                # every bitfield of this storage unit (they share it): re-packed in the GC's order (from the MSB)
                unit_val = 0
                for j in rm.by_byte[g_off]:
                    lj = rm.leaves[j]
                    if lj[3] and lj[0] == g_off and lj[1] == g_size:
                        first, width = lj[3]
                        v = self._native_leaf_value(base, lj) & ((1 << width) - 1)
                        unit_val |= v << (g_size * 8 - first - width)
                gb = unit_val.to_bytes(g_size, "big")
            else:
                v = self._native_leaf_value(base, leaf)
                if g_kind in "iu" and isinstance(v, int):
                    v &= (1 << (8 * g_size)) - 1
                    gb = v.to_bytes(g_size, "big")
                else:
                    gb = struct.pack(_GFMT[(g_kind, g_size)], v)
            for k in range(g_size):
                pos = g_off + k - off
                if 0 <= pos < n:
                    img[pos] = gb[k]
        return bytes(img)

    def _write_gc_bytes(self, r: Region, off: int, data: bytes, want: str | None) -> None:
        rm = r.root
        base = r.native()
        if not base:
            raise MemoryError_(f"{r.label}: no such object in the sim right now")
        n = len(data)
        for i in self._leaves_for(r, off, n, want):
            leaf = rm.leaves[i]
            g_off, g_size, g_kind, g_bits, n_off, n_size, n_kind, n_bits, path, _u = leaf
            # the leaf's full GC bytes: the written part over its current value
            lo, hi = max(off, g_off), min(off + n, g_off + g_size)
            cur = bytearray(self._gc_bytes(r, g_off, g_size, None)) if (lo > g_off or hi < g_off + g_size) else bytearray(g_size)
            cur[lo - g_off:hi - g_off] = data[lo - off:hi - off]
            if g_bits:
                unit_val = int.from_bytes(cur, "big")
                for j in rm.by_byte[g_off]:
                    lj = rm.leaves[j]
                    if lj[3] and lj[0] == g_off and lj[1] == g_size:
                        first, width = lj[3]
                        v = (unit_val >> (g_size * 8 - first - width)) & ((1 << width) - 1)
                        nf, nw = lj[7]
                        addr = base + lj[4]
                        u = int.from_bytes(ctypes.string_at(addr, lj[5]), "little")
                        u = (u & ~(((1 << nw) - 1) << nf)) | ((v & ((1 << nw) - 1)) << nf)
                        ctypes.memmove(addr, u.to_bytes(lj[5], "little"), lj[5])
                continue
            if g_kind == "p":
                gv = int.from_bytes(cur, "big")
                inv = {gc: nat for nat, gc in self.ptr_to_gc.items()}
                if gv and gv not in inv:
                    raise MemoryError_(f"{r.label}.{path}: write of pointer {gv:#x}, which names no sim object")
                nv = inv.get(gv, 0)
                ctypes.memmove(base + n_off, struct.pack("<Q", nv), 8)
                continue
            v = struct.unpack(_GFMT[(g_kind, g_size)], bytes(cur))[0]
            if n_kind in "iu" and isinstance(v, int):
                v &= (1 << (8 * n_size)) - 1
                if n_kind == "i" and v >> (8 * n_size - 1):
                    v -= 1 << (8 * n_size)
            ctypes.memmove(base + n_off, struct.pack(_NFMT[(n_kind, n_size)], v), n_size)

    # ---- the protocol's reads and writes -------------------------------------------------------------------------
    def _plan(self, t: str, addr: int):
        """A read that is exactly one plain member of the same size and number kind compiles to one native unpack
        (the trace's per-frame reads); anything else takes the byte-image path."""
        r, off = self.region_of(addr)
        size = struct.calcsize(GC_FMT[t])
        if r.root is None:
            return ("global", r)
        for v_off, v_size, fn in self.virtual.get(r.root.name, ()):
            if v_off <= off and off + size <= v_off + v_size:
                return ("virtual", r, off - v_off, size, fn)
        leaves = self._leaves_for(r, off, size, t)
        if len(leaves) == 1:
            g_off, g_size, g_kind, g_bits, n_off, n_size, n_kind, n_bits, _p, _u = r.root.leaves[leaves[0]]
            if g_off == off and g_size == size and not g_bits and g_kind != "p" and n_kind != "p"                     and (g_kind == "f") == (t == "f32") and g_kind != "d":
                signed = t[0] == "s"
                return ("direct", r, n_off, _NFMT[(n_kind, n_size)], 8 * size, signed, t == "f32")
        # a read within bitfield storage units only (the interrupt-flags byte, Fighter+0x2218, read about twice a frame
        # by the follow-up search's trace and step conditions): the units' bitfields are found once here and re-packed per
        # read as _gc_bytes does. Until 2026-10-12 every such read took the byte-image path (~16 us, 8x a direct read)
        lv = [r.root.leaves[i] for i in leaves]
        if lv and all(x[3] for x in lv):
            units = []
            for g_off, g_size in dict.fromkeys((x[0], x[1]) for x in lv):
                parts = [r.root.leaves[j] for j in r.root.by_byte[g_off]]
                parts = [lj for lj in parts if lj[3] and lj[0] == g_off and lj[1] == g_size]
                if not all(lj[7] and lj[6] in "iu" for lj in parts):
                    return ("bytes", r, off, size)
                # per native storage unit (read once): (first bit, width, signed, GC width, GC shift) of each
                # bitfield in it, as _native_leaf_value and _gc_bytes take them
                nat: dict = {}
                for lj in parts:
                    nat.setdefault((lj[4], lj[5]), []).append((lj[7][0], lj[7][1], lj[2] == "i", lj[3][1],
                                                               g_size * 8 - lj[3][0] - lj[3][1]))
                units.append((g_off, g_size, [(n_off, n_size, fs) for (n_off, n_size), fs in nat.items()]))
            return ("bits", r, off, size, units)
        return ("bytes", r, off, size)

    def _bits(self, r: Region, off: int, size: int, units: list) -> bytes:
        """_gc_bytes for a "bits" plan: the GC bytes of the bitfield units over [off, off + size)."""
        base = r.native()
        if not base:
            raise MemoryError_(f"{r.label}: no such object in the sim right now")
        return _bits_img(off, size, units, lambda n_off, n_size: ctypes.string_at(base + n_off, n_size))

    # ---- a whole trace row in one call -------------------------------------------------------------------------
    def row_reader(self, ops: list, read=None):
        """A callable returning the values of `ops` ([(type, addr), ...]) in order, as `read` would give each, from
        one memory snapshot per struct: the direct members of a region come out of a single struct.unpack over
        the bytes between the first and the last of them, the bitfield reads from the same bytes (_bits_img), and
        anything else (a computed member, a scalar global, a union byte image, a "raw:N" image) through `read`
        (default: this space's read; the worker passes its own, which serves "raw:N"). The follow-up search's trace
        is 24 reads a frame; one call at a time cost 3.85 us each (2026-10-25), ~40% of the worker's time."""
        key = tuple((t, a) for t, a in ops)
        fn = self._rows.get(key)
        if fn is None:
            fn = self._rows[key] = self._compile_row(key, read or self.read)
        return fn

    def _compile_row(self, ops: tuple, read):
        n = len(ops)
        per_region: dict = {}                    # id(region) -> [region, [(n_off, n_size, code, post, i)], [bits...]]
        slow: list = []                          # (i, t, addr) read one by one
        for i, (t, addr) in enumerate(ops):
            if t not in GC_FMT:
                slow.append((i, t, addr))
                continue
            plan = self._plans.get((t, addr))
            if plan is None:
                plan = self._plans[(t, addr)] = self._plan(t, addr)
            if plan[0] == "direct":
                _k, r, n_off, nfmt, bits, signed, is_f = plan
                n_size = struct.calcsize(nfmt)
                code = nfmt[1:]
                post = None
                if not is_f:
                    if 8 * n_size == bits:
                        # the GC member and the sim's have one size: the mask and re-sign `read` applies are the
                        # same bytes read with the GC type's signedness
                        code = code.lower() if signed else code.upper()
                    else:                        # sizes differ (a long): the native value, then read's post-step
                        post = (bits, signed)
                ent = per_region.setdefault(id(r), [r, [], []])
                ent[1].append((n_off, n_size, code, post, i))
            elif plan[0] == "bits":
                _k, r, off, size, units = plan
                ent = per_region.setdefault(id(r), [r, [], []])
                ent[2].append((i, t, off, size, units))
            else:
                slow.append((i, t, addr))
        groups = []
        for r, direct, bits in per_region.values():
            spans = [(o, o + s) for o, s, _c, _p, _i in direct]
            spans += [(n_off, n_off + n_size) for _i, _t, _off, _size, units in bits
                      for _g, _gs, parts in units for n_off, n_size, _fs in parts]
            lo, hi = min(o for o, _e in spans), max(e for _o, e in spans)
            # one format over [lo, hi): the direct members in address order with pad bytes between; a member that
            # overlaps another (a union read with two types) is unpacked on its own
            direct.sort()
            fmt, pos, order, single = "<", lo, [], []
            for n_off, n_size, code, post, i in direct:
                if n_off < pos:
                    single.append((n_off - lo, "<" + code, post, i))
                    continue
                if n_off > pos:
                    fmt += f"{n_off - pos}x"
                fmt += code
                pos = n_off + n_size
                order.append((post, i))
            if hi > pos:
                fmt += f"{hi - pos}x"
            groups.append((r, lo, hi - lo, struct.Struct(fmt), order, single, bits))
        gc_fmt = GC_FMT

        def row() -> list:
            out: list = [None] * n
            for r, lo, size, S, order, single, bits in groups:
                base = r.native()
                if not base:
                    raise MemoryError_(f"{r.label}: no such object in the sim right now")
                buf = ctypes.string_at(base + lo, size)
                for (post, i), v in zip(order, S.unpack(buf)):
                    if post is not None:
                        b, signed = post
                        v &= (1 << b) - 1
                        v = v - (1 << b) if signed and v >> (b - 1) else v
                    out[i] = v
                for rel, f, post, i in single:
                    v = struct.unpack_from(f, buf, rel)[0]
                    if post is not None:
                        b, signed = post
                        v &= (1 << b) - 1
                        v = v - (1 << b) if signed and v >> (b - 1) else v
                    out[i] = v
                for i, t, off, sz, units in bits:
                    out[i] = struct.unpack(gc_fmt[t], _bits_img(off, sz, units, lambda o, k: buf[o - lo:o - lo + k]))[0]
            for i, t, addr in slow:
                out[i] = read(t, addr)
            return out
        return row

    def read(self, t: str, addr: int):
        plan = self._plans.get((t, addr))
        if plan is None:
            plan = self._plans[(t, addr)] = self._plan(t, addr)
        if plan[0] == "direct":
            _k, r, n_off, nfmt, bits, signed, is_f = plan
            v = struct.unpack(nfmt, ctypes.string_at(r.native() + n_off, struct.calcsize(nfmt)))[0]
            if is_f:
                return v
            v &= (1 << bits) - 1
            return v - (1 << bits) if signed and v >> (bits - 1) else v
        if plan[0] == "bits":
            return struct.unpack(GC_FMT[t], self._bits(*plan[1:]))[0]
        if plan[0] == "bytes":
            return struct.unpack(GC_FMT[t], self._gc_bytes(plan[1], plan[2], plan[3], t))[0]
        if plan[0] == "virtual":
            _k, r, rel, size, fn = plan
            return struct.unpack(GC_FMT[t], fn(r)[rel:rel + size])[0]
        return self._read_slow(t, addr)

    def _read_slow(self, t: str, addr: int):
        r, off = self.region_of(addr)
        size = struct.calcsize(GC_FMT[t])
        if r.root is None:                       # a scalar global (the seed)
            return struct.unpack(GC_FMT[t], struct.pack(">I", ctypes.c_uint32.from_address(r.native()).value)[:size])[0]
        return struct.unpack(GC_FMT[t], self._gc_bytes(r, off, size, t))[0]

    def write(self, t: str, addr: int, value) -> None:
        r, off = self.region_of(addr)
        data = struct.pack(GC_FMT[t], int(value) if t != "f32" else float(value))
        if r.root is None:
            ctypes.c_uint32.from_address(r.native()).value = int.from_bytes(data.rjust(4, b"\0"), "big")
            return
        self._write_gc_bytes(r, off, data, t)

    def read_bytes(self, addr: int, n: int) -> bytes:
        """Raw bytes (whole structs): padding and members the sim lacks come back as zeros, not errors."""
        r, off = self.region_of(addr)
        if r.root is None:
            return struct.pack(">I", ctypes.c_uint32.from_address(r.native()).value)[:n]
        return self._gc_bytes(r, off, n, None, strict=False)

    def write_bytes(self, addr: int, data: bytes) -> None:
        r, off = self.region_of(addr)
        if r.root is None:
            raise MemoryError_(f"byte writes to {r.label} are not supported")
        self._write_gc_bytes(r, off, data, None)
