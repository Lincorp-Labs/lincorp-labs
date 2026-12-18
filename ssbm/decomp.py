"""Read names and constants out of the doldecomp/melee source tree.

The decomp is the authority for what the engine calls things: motion-state enums
(ftCo_MS_* and each fighter's ftXx_MS_*), FighterKind, and struct field names. This
module only parses C enums with a deliberately small evaluator (ints, hex, previously
defined enumerators, + - << |), and fails loudly on anything else.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from .config import DECOMP

SRC = DECOMP / "src"
FT = SRC / "melee" / "ft"

def read_source(path: Path) -> str:
    """A file of the decomp clone as text. Before setup there is no clone, and the engine modules read it when they
    are imported: the error then names the fix instead of a header file nobody has heard of."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise FileNotFoundError(f"{path} is missing: the decompilation's source is not fetched yet (or not at the "
                                "tested commit). Run: python -m ssbm.doctor setup") from None


_ENUM = re.compile(r"typedef\s+enum\s+(\w+)\s*\{(.*?)\}\s*(\w+)\s*;", re.S)
_TOKEN = re.compile(r"^[\w\s+\-<>|()xXa-fA-F]*$")


def _strip(body: str) -> str:
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    body = re.sub(r"//[^\n]*", "", body)
    # drop preprocessor lines inside enums (e.g. #ifndef M2CTX ... #endif)
    return "\n".join(l for l in body.splitlines() if not l.strip().startswith("#"))


def parse_enums(text: str, known: dict[str, int] | None = None) -> dict[str, dict[str, int]]:
    """All `typedef enum X {...} X;` blocks in `text` -> {enum name: {member: value}}."""
    known = dict(known or {})
    out: dict[str, dict[str, int]] = {}
    for m in _ENUM.finditer(text):
        name, body = m[1], _strip(m[2])
        members: dict[str, int] = {}
        nxt = 0
        for item in body.split(","):
            item = item.strip()
            if not item:
                continue
            if "=" in item:
                k, expr = (s.strip() for s in item.split("=", 1))
                if not _TOKEN.match(expr):
                    raise ValueError(f"{name}.{k}: unsupported expression {expr!r}")
                v = eval(expr, {"__builtins__": {}}, {**known, **members})  # noqa: S307 - restricted
            else:
                k, v = item, nxt
            members[k] = int(v)
            nxt = int(v) + 1
        out[name] = members
        known.update(members)
    return out


@lru_cache(maxsize=None)
def common_motion_states() -> dict[str, int]:
    text = read_source(FT / "kinds" / "ftCommon" / "forward.h")
    enums = parse_enums(text)
    for name, members in enums.items():
        if "ftCo_MS_Count" in members:
            return members
    raise LookupError("ftCo_MS enum not found")


@lru_cache(maxsize=None)
def fighter_kinds() -> dict[str, int]:
    text = read_source(FT / "forward.h")
    return parse_enums(text)["FighterKind"]


@lru_cache(maxsize=None)
def _all_fighter_enums() -> dict[str, dict[str, dict[str, int]]]:
    """Enums of every kinds/*/forward.h, resolving cross-references (e.g. ftCo_SM_Count,
    Crazy Hand's use of ftMh_MS_Count) by retrying until no file makes progress."""
    common_text = read_source(FT / "kinds" / "ftCommon" / "forward.h")
    known: dict[str, int] = {}
    common = parse_enums(common_text, known)
    for members in common.values():
        known.update(members)
    pending = {p.parent.name: p.read_text(encoding="utf-8")
               for p in (FT / "kinds").glob("*/forward.h") if p.parent.name != "ftCommon"}
    out: dict[str, dict[str, dict[str, int]]] = {"ftCommon": common}
    while pending:
        progressed = False
        for kind_dir, text in list(pending.items()):
            try:
                enums = parse_enums(text, known)
            except NameError:
                continue
            out[kind_dir] = enums
            for members in enums.values():
                known.update(members)
            del pending[kind_dir]
            progressed = True
        if not progressed:
            raise NameError(f"unresolvable enum references in: {sorted(pending)}")
    return out


def fighter_motion_states(kind_dir: str) -> dict[str, int]:
    """Special motion states of one fighter, e.g. kind_dir='ftFox' -> {'ftFx_MS_SpecialNStart': 341, ...}."""
    out: dict[str, int] = {}
    for members in _all_fighter_enums().get(kind_dir, {}).values():
        # *_MS_SelfCount is the enum's member count (relative to 341), not a state: it landed on a common state id
        # (Sheik 24 = KneeBend read "SelfCount" in a state log, Fox 35, Falcon 23, Peach 30; found 2026-11-19)
        out.update({k: v for k, v in members.items() if "_MS_" in k and not k.endswith("_MS_SelfCount")})
    return out


def invert(d: dict[str, int]) -> dict[int, str]:
    inv: dict[int, str] = {}
    for k, v in d.items():
        inv.setdefault(v, k)  # first name wins for aliases like *_Count
    return inv
