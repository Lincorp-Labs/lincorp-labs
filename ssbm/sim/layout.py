"""GameCube <-> sim struct layouts, from the compiler: how a Dolphin address inside a game object maps onto the same
member in melee-sim-light's native memory.

Inputs (scripts/simlight/layout_dump.sh, in WSL; `python -m ssbm.sim layout` reruns it):
  data/simlight/layout/gc.txt, gc_typedefs.txt            clang --target=ppc32-none-eabi on the decomp's headers
  data/simlight/layout/native.txt, native_typedefs.txt    clang x86-64 on the sim's own headers (its build flags)
Each is `-fdump-record-layouts-complete` (every record, nested members expanded with their offsets and bitfield bit
ranges) plus the TypedefDecl lines of `-ast-dump` (to see through typedefs such as Mtx = f32[3][4]).

A root record (Fighter, StaticPlayer, HSD_GObj) is flattened on each side into leaves: one per scalar, pointer or
bitfield member, arrays expanded element by element. The two leaf trees are paired member by member: by name, then by
position among the remaining siblings when the counts agree (the sim's decomp snapshot renamed some members, e.g.
Fighter.player_idx -> player_id). Pairing is checked three ways: the decomp's `/* fp+XXX */` annotations against the
GC offsets (ssbm.engine.layout reads the same comments), the sizes of both roots against the running sim
(msl_hook_sizes), and empirically (`python -m ssbm.sim check-layout`: the same scenario in Dolphin and the sim, every
paired leaf compared every frame).

Unions: every member is kept; ssbm.sim.memory picks one per access (Fighter.u, the character variables, by the
fighter's character code, whose lowercase spelling names the member, e.g. u.sk for Sheik; elsewhere the members
that agree on the native location, or the one whose type matches the read).

The result is cached in data/simlight/layout/map.json (keyed by the dumps' hashes). Stdlib only: the WSL worker
imports it too.

Another build of the sim has its own folder of dumps and its own map: SSBM_SIM_LAYOUT names it (active_dir()). The
native Windows build (ssbm.sim.native) dumps into data/simlight/win/layout with the same two clang runs, and writes
native_abi.json there ({"long": 4}: Windows' `long` is 4 bytes, Linux's 8), which overrides TARGET["native"].
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

LAYOUT_DIR = Path(__file__).resolve().parents[2] / "data" / "simlight" / "layout"      # the WSL build's


def active_dir() -> Path:
    """The dumps and the map this process uses: SSBM_SIM_LAYOUT (set for the native Windows build's workers and by
    ssbm.sim.native.activate), else the WSL build's."""
    return Path(os.environ.get("SSBM_SIM_LAYOUT") or LAYOUT_DIR)


ROOTS = {"Fighter": "struct Fighter", "StaticPlayer": "struct _StaticPlayer", "HSD_GObj": "struct HSD_GObj"}

# builtin C types: (size, kind) per target; kind i = signed int, u = unsigned, f = float, d = double
_INTS = {"char": ("i", 1), "signed char": ("i", 1), "unsigned char": ("u", 1), "_Bool": ("u", 1),
         "short": ("i", 2), "unsigned short": ("u", 2), "int": ("i", 4), "unsigned int": ("u", 4),
         "long long": ("i", 8), "unsigned long long": ("u", 8)}
TARGET = {"gc": {"ptr": 4, "long": 4, "big": True}, "native": {"ptr": 8, "long": 8, "big": False}}

_LINE = re.compile(r"^\s*(\d+)(?::(\d+)-(\d+))?\s\|(\s*)(.*?)\s*$")
_TYPEDEF = re.compile(r"TypedefDecl 0x[0-9a-f]+ <.*?> (?:col|line):[\d:]+ (?:referenced )?(\w+) '([^']*)'(?::'([^']*)')?")
_ARRAY = re.compile(r"^(.*?)\s*\[(\d+)\]$")
# an anonymous record as clang spells it in a member's type ("struct (unnamed struct at f.h:101:16)") and in a dump
# header ("struct StaleMoveTable::(unnamed at f.h:101:16)"): the same declaration, keyed by its source location. Its
# parentheses must not read as a function pointer (they did: StaticPlayer.stale_moves.StaleMoves[i] became 8-byte
# pointers on the sim's side and went unpaired, 2026-11-09)
_ANON = re.compile(r"\((?:unnamed|anonymous)(?: struct| union)? at ([^)]+)\)")


class LayoutError(RuntimeError):
    pass


@dataclass
class Node:
    """A member as the record dump lists it: offset in bytes (bit range for a bitfield), type text, name, and the
    nested members clang expanded under it (records and unions embedded by value)."""
    off: int
    type: str
    name: str
    depth: int
    bits: tuple[int, int] | None = None
    kids: list["Node"] = field(default_factory=list)


@dataclass
class Record:
    name: str
    size: int
    align: int
    members: list[Node]


@dataclass
class Leaf:
    path: str             # dotted member path from the root, array elements as [i]
    off: int              # bytes from the root
    size: int             # bytes (the storage unit for a bitfield)
    kind: str             # i u f d p (pointer)
    bits: tuple[int, int] | None = None   # bitfield: (first bit, width) in the target's allocation order
    union: str | None = None              # the path of the innermost union this leaf sits in, plus the member: "u|sk"


def parse_records(text: str) -> dict[str, Record]:
    """Every record of a clang -fdump-record-layouts-complete output, by its header text ("struct Fighter")."""
    out: dict[str, Record] = {}
    for block in text.split("*** Dumping AST Record Layout")[1:]:
        lines = [ln for ln in block.splitlines() if ln.strip()]
        head = _LINE.match(lines[0])
        if not head:
            continue
        name = head.group(5)
        size = align = None
        stack: list[Node] = []
        top: list[Node] = []
        for ln in lines[1:]:
            if "[sizeof=" in ln:
                m = re.search(r"sizeof=(\d+), align=(\d+)", ln)
                size, align = int(m[1]), int(m[2])
                break
            m = _LINE.match(ln)
            if not m:
                continue
            off, b0, b1, indent, rest = m.groups()
            depth = (len(indent) - 1) // 2
            if " " not in rest:
                continue
            typ, nm = rest.rsplit(" ", 1)
            node = Node(int(off), typ.strip(), nm, depth, (int(b0), int(b1) - int(b0) + 1) if b0 is not None else None)
            while stack and stack[-1].depth >= depth:
                stack.pop()
            (stack[-1].kids if stack else top).append(node)
            stack.append(node)
        if size is not None:
            out.setdefault(name, Record(name, size, align, top))
    return out


def parse_typedefs(text: str) -> dict[str, str]:
    out = {}
    for m in _TYPEDEF.finditer(text):
        name, typ, desugared = m.groups()
        # 'struct Vec':'Vec' (elaborated sugar): the desugared text is the name itself, the first one is the type
        out.setdefault(name, typ if not desugared or desugared == name else desugared)
    return out


class Types:
    """Resolves type text to (size, kind) or a record/array for one target."""

    def __init__(self, records: dict[str, Record], typedefs: dict[str, str], target: str,
                 wrapped: dict[str, int] | None = None, abi: dict | None = None):
        """wrapped: type text -> n for the records clang never dumps under a usable name (an anonymous struct behind
        a typedef, e.g. Vec2, used only in arrays): the dump has `struct __lay_<n> { <type> e; }`, whose member e is
        that type expanded. abi: sizes that differ from TARGET[target] for the build that was dumped (native_abi.json)."""
        self.records, self.typedefs, self.t = records, typedefs, {**TARGET[target], **(abi or {})}
        self.wrapped: dict[str, Record] = {}
        for typ, n in (wrapped or {}).items():
            w = records.get(f"struct __lay_{n}")
            if w and w.members:
                e = w.members[0]
                self.wrapped[typ] = self.wrapped[self.canon(typ)] = Record(typ, w.size, w.align, e.kids)
        self.missing: set[str] | None = None      # collect unresolved type texts instead of raising (dump rounds)
        self.anon: dict[str, Record] = {}         # anonymous records by source location (_ANON)
        for name, r in records.items():
            m = _ANON.search(name)
            if m:
                self.anon.setdefault(m[1], r)

    def canon(self, typ: str) -> str:
        typ = _ANON.sub(lambda m: "__anon@" + m[1], typ)
        typ = re.sub(r"\b(const|volatile|restrict|__restrict)\b", "", typ).strip()
        typ = " ".join(typ.split())
        for _ in range(20):
            if "(*" in typ:                        # a pointer to an array or a function: a pointer
                return typ
            m = _ARRAY.match(typ)
            if m:
                return f"{self.canon(m[1])}[{m[2]}]"
            if "*" in typ or "(" in typ:
                return typ
            if typ in self.typedefs and self.typedefs[typ] != typ:
                typ = " ".join(re.sub(r"\b(const|volatile)\b", "", self.typedefs[typ]).split())
                continue
            return typ
        raise LayoutError(f"typedef loop at {typ!r}")

    def scalar(self, typ: str) -> tuple[int, str] | None:
        c = self.canon(typ)
        if "*" in c or "(" in c:
            return self.t["ptr"], "p"
        if c.startswith("enum "):
            return 4, "i"                          # -fno-short-enums on both sides
        if c in ("float",):
            return 4, "f"
        if c in ("double", "long double"):
            return 8, "d"
        if c in ("long", "unsigned long"):
            return self.t["long"], "u" if c.startswith("unsigned") else "i"
        if c in _INTS:
            k, n = _INTS[c]
            return n, k
        return None

    def record(self, typ: str) -> Record | None:
        c = self.canon(typ)
        a = re.match(r"^(?:struct |union )?__anon@(\S+)$", c)
        if a:
            return self.anon.get(a[1])
        return (self.records.get(c) or self.records.get(f"struct {c}") or self.records.get(f"union {c}")
                or self.wrapped.get(typ) or self.wrapped.get(c))

    def array(self, typ: str) -> tuple[str, int] | None:
        c = self.canon(typ)
        if "(*" in c:
            return None
        m = _ARRAY.match(c)
        return (m[1], int(m[2])) if m else None

    def size(self, typ: str) -> int:
        s = self.scalar(typ)
        if s:
            return s[0]
        r = self.record(typ)
        if r:
            return r.size
        a = self.array(typ)
        if a:
            return self.size(a[0]) * a[1]
        if self.missing is not None:
            self.missing.add(typ)
            return 0
        raise LayoutError(f"unknown type {typ!r} ({self.canon(typ)!r})")


@dataclass
class Tree:
    """A member resolved for pairing: a leaf, or children (record/union members, array elements)."""
    name: str
    leaf: Leaf | None = None
    kids: list["Tree"] = field(default_factory=list)
    is_union: bool = False


def build_tree(types: Types, typ: str, name: str, base: int, path: str, nested: list[Node] | None = None,
               bits: tuple[int, int] | None = None, union: str | None = None, origin: int = 0) -> Tree:
    """base: this member's offset from the root. A record dump gives offsets from its own start, so `origin` is where
    the dump being read sits in the root: members listed inline (nested) are origin + their offset; a record taken
    from its own dump (an array element, a member clang did not expand) starts a new origin at base."""
    arr = types.array(typ)
    if arr:
        et, n = arr
        es = types.size(et)
        return Tree(name, kids=[build_tree(types, et, f"[{i}]", base + i * es, f"{path}[{i}]", None, None, union,
                                           base + i * es) for i in range(n)])
    sc = types.scalar(typ)
    if sc and not nested:
        size, kind = sc
        if bits is not None:
            # clang lists a bitfield at a byte with its bit numbers counted from that byte (they can pass 7); the
            # storage unit is the declared type's size, aligned down; bits are in the target's allocation order
            unit = size
            start = base & ~(unit - 1)
            first = (base - start) * 8 + bits[0]
            return Tree(name, Leaf(path, start, unit, kind, (first, bits[1]), union))
        return Tree(name, Leaf(path, base, size, kind, None, union))
    rec = types.record(typ)
    if nested:
        members, org = nested, origin
    else:
        members, org = (rec.members if rec else None), base
    if members is None and types.missing is not None:
        types.missing.add(typ)
        return Tree(name)
    if members is None:
        raise LayoutError(f"{path}: cannot resolve type {typ!r} ({types.canon(typ)!r})")
    is_union = types.canon(typ).startswith("union") or (rec is not None and rec.name.startswith("union"))
    kids = []
    for mem in members:
        u = f"{path}|{mem.name}" if is_union else union
        kids.append(build_tree(types, mem.type, mem.name, org + mem.off, f"{path}.{mem.name}" if path else mem.name,
                               mem.kids or None, mem.bits, u, org))
    return Tree(name, kids=kids, is_union=is_union)


def root_tree(types: Types, root: str) -> Tree:
    rec = types.records.get(root)
    if rec is None:
        raise LayoutError(f"record {root!r} not in the dump")
    kids = [build_tree(types, m.type, m.name, m.off, m.name, m.kids or None, m.bits, None, 0) for m in rec.members]
    return Tree(root, kids=kids)


def _anchors(a: list[str], b: list[str]) -> list[tuple[int, int]]:
    """Index pairs of equal names in order (longest common subsequence): the members both sides still call the same."""
    n, m = len(a), len(b)
    L = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            L[i][j] = L[i + 1][j + 1] + 1 if a[i] == b[j] else max(L[i + 1][j], L[i][j + 1])
    out, i, j = [], 0, 0
    while i < n and j < m:
        if a[i] == b[j]:
            out.append((i, j))
            i, j = i + 1, j + 1
        elif L[i + 1][j] >= L[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def _leaves(t: Tree) -> list[Leaf]:
    return [t.leaf] if t.leaf else [x for k in t.kids for x in _leaves(k)]


def _pair_by_offset(gap_g: list[Tree], gap_n: list[Tree], gbase: int, nbase: int, out: list, unpaired: list) -> None:
    """Members left between two name matches whose counts differ: their leaves paired by offset from the enclosing
    record's start, same size and a compatible kind. The sim's snapshot of Fighter.input spells the decomp's
    lstick[3], ..., held_buttons[3], pressed_buttons as lstick, lstick1, x630, ..., held_inputs, x660, x664, x668: the
    same bytes under other names and shapes (2026-10-13: the buttons were unreadable on the sim)."""
    nat = {x.off - nbase: x for t in gap_n for x in _leaves(t) if x.union is None}
    for g in (x for t in gap_g for x in _leaves(t)):
        n = nat.get(g.off - gbase)
        if (n is not None and g.union is None and n.size == g.size and (g.bits is None) == (n.bits is None)
                and (g.kind == n.kind or {g.kind, n.kind} <= {"i", "u"})):
            out.append((g, n))
        else:
            unpaired.append((g.path, "no native member"))


def pair(gc: Tree, nat: Tree, out: list, unpaired: list) -> None:
    """Leaves of gc and nat that are the same member: (gc Leaf, native Leaf). Members are matched by name in order;
    between two name matches, the members left on each side are matched by position when their counts agree (a
    member renamed in one decomp snapshot), else by offset within a record whose leaves start at the same place on
    both sides (_pair_by_offset), else reported unpaired."""
    if gc.leaf or nat.leaf:
        if gc.leaf and nat.leaf:
            g, n = gc.leaf, nat.leaf
            compatible = (g.kind == n.kind or {g.kind, n.kind} <= {"i", "u"}) and (g.bits is None) == (n.bits is None)
            if compatible:
                out.append((g, n))
                return
        unpaired.append((gc.leaf.path if gc.leaf else gc.name, "type differs"))
        return
    ga, na = gc.kids, nat.kids
    anchors = _anchors([k.name for k in ga], [k.name for k in na]) + [(len(ga), len(na))]
    pi, pj = 0, 0
    for ai, aj in anchors:
        gap_g, gap_n = ga[pi:ai], na[pj:aj]
        if gap_g and len(gap_g) == len(gap_n):
            for a, b in zip(gap_g, gap_n):
                pair(a, b, out, unpaired)
        elif gap_g and gap_n and not gc.is_union and not nat.is_union and len(ga) < 64:
            # a small record (not Fighter itself, whose gaps span unrelated members): its leaves by offset
            gl, nl = _leaves(gc), _leaves(nat)
            _pair_by_offset(gap_g, gap_n, min(x.off for x in gl), min(x.off for x in nl), out, unpaired)
        else:
            unpaired += [(k.name, "no native member") for k in gap_g]
        if ai < len(ga):
            pair(ga[ai], na[aj], out, unpaired)
        pi, pj = ai + 1, aj + 1


# ---- the dumps (run in WSL: python3 ssbm/sim/layout.py dump) ------------------------------------------------------
HEADERS = ["melee/ft/types.h", "melee/pl/player.h", "melee/it/types.h", "melee/lb/types.h"]
REPO = Path(__file__).resolve().parents[2]
SIM_SRC = Path.home() / "melee-sim-light"


def _clang(target: str) -> tuple[list[str], Path]:
    if target == "gc":            # the decomp's own lint flags (configure.py clang_flags_base)
        d = REPO / "external" / "melee-decomp"
        return (["clang", "-xc", "-std=c99", "-nostdinc", "-fno-builtin", "--target=ppc32-none-eabi", "-DLINT",
                 "-fno-short-enums", "-Isrc", "-Ilibs/doldecomp/include", "-isystem", "src/MSL", "-isystem",
                 "libs/dolphin/include", "-isystem", "libs/dolphin/src", "-isystem", "build/GALE01/include", "-w",
                 "-fsyntax-only"], d)
    s = "src"                     # the sim's Makefile CPPFLAGS / CFLAGS for the python-release library
    return (["clang", "-xc", "-std=gnu11", "-fgnu89-inline", "-fno-short-enums", "-DBUGFIX", "-DMSL_CORE_NATIVE",
             "-DMSL_CORE_SHARED", "-include", f"{s}/platform/compat.h", f"-I{s}", f"-I{s}/platform/include",
             f"-I{s}/melee", f"-I{s}/melee/ft/chara", f"-I{s}/sysdolphin", f"-I{s}/Runtime",
             f"-I{s}/extern/dolphin/include", "-Ibuild/melee_core/python-release/generated",
             "-Ibuild/melee_core/python/generated", "-Ibuild/melee_core/native/generated", "-w", "-fsyntax-only"],
            SIM_SRC)


def dump(target: str, out_dir: Path | None = None, rounds: int = 8, clang: tuple[list[str], Path] | None = None,
         abi: dict | None = None) -> list[str]:
    """Write <target>.txt, <target>_typedefs.txt, <target>_wrapped.json; returns the type texts left unresolved.
    clang: (command up to the dump options, working directory) in place of _clang(target), for a build made with
    another toolchain; abi: that build's sizes where they differ from TARGET[target], written to <target>_abi.json."""
    import subprocess
    import tempfile
    out_dir = out_dir or active_dir()
    args, cwd = clang or _clang(target)
    quiet = {"creationflags": 0x08000000} if os.name == "nt" else {}      # no console window from a windowed app
    wrapped: dict[str, int] = {}
    left: list[str] = []
    for _ in range(rounds):
        src = "".join(f'#include "{h}"\n' for h in HEADERS)
        src += "".join(f"struct __lay_{n} {{ {typ} e; }};\n" for typ, n in wrapped.items())
        with tempfile.NamedTemporaryFile("w", suffix=".c", delete=False) as f:
            f.write(src)
        try:
            rec = subprocess.run(args + ["-Xclang", "-fdump-record-layouts-complete", f.name], cwd=cwd,
                                 capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL, **quiet)
            ast = subprocess.run(args + ["-Xclang", "-ast-dump", f.name], cwd=cwd, capture_output=True, text=True,
                                 errors="replace", stdin=subprocess.DEVNULL, **quiet)
        finally:
            Path(f.name).unlink()
        if rec.returncode or ast.returncode:
            raise LayoutError(f"clang ({target}) failed: {(rec.stderr or ast.stderr)[-2000:]}")
        tds = "\n".join(ln for ln in ast.stdout.splitlines() if "TypedefDecl" in ln)
        types = Types(parse_records(rec.stdout), parse_typedefs(tds), target, wrapped, abi)
        types.missing = set()
        for root in ROOTS.values():
            root_tree(types, root)
        # an anonymous struct behind a typedef can only be named by the typedef ("struct Vec2" -> Vec2)
        by_value = {v: k for k, v in types.typedefs.items() if v.startswith(("struct ", "union "))}
        new = sorted({by_value.get(x, x) for x in types.missing} - set(wrapped))
        new = [x for x in new if "(unnamed" not in x]
        left = sorted(types.missing - set(new))
        if not new:
            break
        for x in new:
            wrapped[x] = len(wrapped)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{target}.txt").write_text(rec.stdout, encoding="utf-8")
    (out_dir / f"{target}_typedefs.txt").write_text(tds, encoding="utf-8")
    (out_dir / f"{target}_wrapped.json").write_text(json.dumps(wrapped), encoding="utf-8")
    if abi:
        (out_dir / f"{target}_abi.json").write_text(json.dumps(abi), encoding="utf-8")
    else:
        (out_dir / f"{target}_abi.json").unlink(missing_ok=True)
    return left


PAIRING = "-offset1-anon"      # bumped when pair() changes: part of the cache key


def _hash(*paths: Path) -> str:
    h = hashlib.sha1()
    for p in paths:
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


def build(layout_dir: Path | None = None) -> dict:
    layout_dir = layout_dir or active_dir()
    files = [layout_dir / f for f in ("gc.txt", "gc_typedefs.txt", "gc_wrapped.json", "native.txt",
                                      "native_typedefs.txt", "native_wrapped.json")]
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        raise LayoutError(f"layout dumps missing ({', '.join(missing)}): run python -m ssbm.sim layout")
    abi_file = layout_dir / "native_abi.json"          # written by a dump of a build whose sizes differ (Windows: long)
    abi = json.loads(abi_file.read_text(encoding="utf-8")) if abi_file.exists() else None
    key = _hash(*files, *([abi_file] if abi else [])) + PAIRING
    cache = layout_dir / "map.json"
    if cache.exists():
        got = json.loads(cache.read_text(encoding="utf-8"))
        if got.get("key") == key:
            return got
    gt = Types(parse_records(files[0].read_text(encoding="utf-8", errors="replace")),
               parse_typedefs(files[1].read_text(encoding="utf-8", errors="replace")), "gc",
               json.loads(files[2].read_text(encoding="utf-8")))
    nt = Types(parse_records(files[3].read_text(encoding="utf-8", errors="replace")),
               parse_typedefs(files[4].read_text(encoding="utf-8", errors="replace")), "native",
               json.loads(files[5].read_text(encoding="utf-8")), abi)
    roots = {}
    for short, rec in ROOTS.items():
        pairs, unpaired = [], []
        pair(root_tree(gt, rec), root_tree(nt, rec), pairs, unpaired)
        roots[short] = {
            "gc_size": gt.records[rec].size, "native_size": nt.records[rec].size,
            "leaves": [[g.off, g.size, g.kind, list(g.bits) if g.bits else None,
                        n.off, n.size, n.kind, list(n.bits) if n.bits else None, g.path, g.union]
                       for g, n in pairs],
            "unpaired": unpaired,
        }
    out = {"key": key, "roots": roots}
    cache.write_text(json.dumps(out), encoding="utf-8")
    return out


def check_annotations(m: dict) -> list[str]:
    """The decomp's /* fp+XXX */ comments (ssbm.engine.layout) against the computed GC offsets of Fighter's top-level
    members: a disagreement means the GC side of the map is wrong. Returns the problems (empty: all agree)."""
    from ..engine import layout as L
    first: dict[str, int] = {}
    for g_off, *_r, path, _u in m["roots"]["Fighter"]["leaves"]:
        top = path.split(".")[0].split("[")[0]
        first[top] = min(first.get(top, 1 << 30), g_off)
    probs = []
    for name, (off, _t) in L.fighter_fields().items():
        if name.startswith("coll_"):
            continue
        if name in first and first[name] != off:
            probs.append(f"{name}: annotation fp+{off:X}, clang {first[name]:X}")
    return probs


if __name__ == "__main__":      # in WSL: python3 ssbm/sim/layout.py dump
    import sys
    if sys.argv[1:] == ["dump"]:
        for tgt in ("gc", "native"):
            rest = dump(tgt)
            print(f"{tgt}: written" + (f"; unresolved (left as gaps): {rest[:20]}" if rest else ""))
    else:
        print(__doc__)
