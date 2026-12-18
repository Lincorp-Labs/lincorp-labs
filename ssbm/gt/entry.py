"""Which motion states run their script twice on their first frame ("catch-up").

Fighter_procAnim runs before Fighter_procInput, so a state entered from input normally
gets one script tick on its first frame (the one inside Fighter_ChangeMotionState). Many
entry functions then call ftAnim_8006EBA4 (advance animation + run script) immediately,
giving the new state a second tick on that same frame - every ground attack, aerial,
most specials, dash, rolls, airdodge... That shifts every later event one frame earlier.

This scans the decomp's fighter sources for `Fighter_ChangeMotionState(gobj, MSID, ...)`
and checks whether `ftAnim_8006EBA4(` follows before the next state change or the end of
the function. Constant MSIDs are attributed directly; a variable MSID (e.g. AttackAir's
EnterFromMsid) is attributed to every state whose name starts with the file's stem.
The result is evidence, not proof - the engine harness is the authority.
"""
from __future__ import annotations

import re
from collections import defaultdict
from functools import lru_cache

from ..config import DECOMP

FT = DECOMP / "src" / "melee" / "ft"
_CALL = re.compile(r"Fighter_ChangeMotionState\s*\(")
_MSID = re.compile(r"^ft\w\w_MS_\w+$")


def _args(text: str, start: int) -> tuple[list[str], int]:
    depth, i, cur, args = 1, start, [], []
    while depth:
        c = text[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                break
        if c == "," and depth == 1:
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    args.append("".join(cur).strip())
    return args, i + 1


def _function_end(text: str, pos: int) -> int:
    m = re.compile(r"^\}", re.M).search(text, pos)
    return m.start() if m else len(text)


def _stem(path_name: str) -> str | None:
    m = re.match(r"ftCo_(\w+)\.c$", path_name)
    return m[1] if m else None


@lru_cache(maxsize=None)
def scan() -> dict[str, dict]:
    """state name -> {"catchup": [sites], "normal": [sites], "variable": [sites]}"""
    sites: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    variable: list[tuple[str, str, bool]] = []
    for path in FT.rglob("*.c"):
        text = path.read_text(encoding="utf-8", errors="replace")
        for m in _CALL.finditer(text):
            args, after = _args(text, m.end())
            if len(args) < 2:
                continue
            msid = args[1]
            nxt_call = _CALL.search(text, after)
            end = min(_function_end(text, after), nxt_call.start() if nxt_call else len(text))
            catch = "ftAnim_8006EBA4(" in text[after:end]
            line = text.count("\n", 0, m.start()) + 1
            site = f"{path.relative_to(FT).as_posix()}:{line}"
            if _MSID.match(msid):
                sites[msid]["catchup" if catch else "normal"].append(site)
            else:
                variable.append((path.name, site, catch))
    out = {k: {kk: list(vv) for kk, vv in v.items()} for k, v in sites.items()}
    out["__variable__"] = {"sites": [{"file": f, "site": s, "catchup": c} for f, s, c in variable]}
    return out


def _generic(site: str) -> bool:
    """Sites in the shared fighter code (ft/*.c, kinds/ftCommon/) - the path every fighter takes."""
    return "/" not in site.split(":")[0] or site.startswith("kinds/ftCommon/")


def timing_for_state(state_name: str | None, kind_dir: str | None = None) -> tuple[str, list[str]]:
    """('catchup'|'normal'|'mixed'|'unknown', evidence sites) for a motion-state enum name.

    Shared states (ftCo_MS_*) are decided by the shared entry code - constant-msid sites and
    the variable-msid helpers such as ftCo_AttackAir_EnterFromMsid together. A character's
    own files only count for that character's states (or when no shared evidence exists):
    e.g. Link's dair re-entry in ftlinkattackair.c must not override everyone's dair.
    """
    if not state_name:
        return "unknown", []
    data = scan()
    rec = data.get(state_name) or {}
    short = state_name.split("_MS_", 1)[-1]
    var = [v for v in data["__variable__"]["sites"] if (st := _stem(v["file"])) and short.startswith(st)]
    shared = state_name.startswith("ftCo_MS_")
    c = [x for x in rec.get("catchup", []) if not shared or _generic(x)]
    n = [x for x in rec.get("normal", []) if not shared or _generic(x)]
    c += [v["site"] for v in var if v["catchup"]]
    n += [v["site"] for v in var if not v["catchup"]]
    if not c and not n and shared:  # fall back to character-specific evidence
        c = [x for x in rec.get("catchup", []) if kind_dir is None or f"kinds/{kind_dir}/" in x]
        n = [x for x in rec.get("normal", []) if kind_dir is None or f"kinds/{kind_dir}/" in x]
    if c and not n:
        return "catchup", c
    if n and not c:
        return "normal", n
    if c and n:
        return "mixed", c + n
    hits = var
    if hits:
        kinds = {h["catchup"] for h in hits}
        if kinds == {True}:
            return "catchup", [h["site"] for h in hits]
        if kinds == {False}:
            return "normal", [h["site"] for h in hits]
        return "mixed", [h["site"] for h in hits]
    return "unknown", []
