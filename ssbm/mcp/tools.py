"""The melee tools an agent calls instead of writing scripts: JSON in, JSON out, one schema each (served over MCP by
ssbm.mcp.server, callable from the shell with `python -m ssbm.mcp call NAME '{...}'`).

Why: looking up frame data, reading the repo's JSON outputs, scanning replays and setting up engine scenes are the
same few jobs every time. Each tool here is one of them, built on the existing modules (ssbm.replay.corpus,
ssbm.engine.quick, data/gt, NOTES.md), so the answer is consistent and the call is one line.

Tools here: lookup (NOTES / study READMEs), frame_data, shield, states, replay_sets, replay_query, engine_scene, ledgedash;
more register from ssbm/<package>/mcp_<topic>.py files (see the end of this module).
"""
from __future__ import annotations

import itertools
import json
import os
import re
import statistics as st
from collections import Counter
from functools import lru_cache, partial
from pathlib import Path

from ..config import DATA

ROOT = Path(__file__).resolve().parents[2]
TOOLS: dict[str, dict] = {}


def tool(schema: dict, desc: str):
    def deco(fn):
        TOOLS[fn.__name__] = {"fn": fn, "description": desc.strip(), "inputSchema": schema}
        return fn
    return deco


def _obj(props: dict, required: list | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


S, I, N, B = {"type": "string"}, {"type": "integer"}, {"type": "number"}, {"type": "boolean"}
SL = {"anyOf": [S, {"type": "array", "items": S}]}


# ---- characters and states -------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _codes() -> dict[str, str]:
    from ..scenario import CAST
    out = {}
    for code, name in CAST.items():
        for k in (code, name, name.replace(" ", "")):
            out[k.lower()] = code
    for code, name in CAST.items():      # last words only where unambiguous ("Dr. Mario" must not take "mario")
        out.setdefault(name.split()[-1].lower(), code)
    out.update({"falcon": "Ca", "cf": "Ca", "puff": "Pr", "jiggs": "Pr", "ics": "Pp", "icies": "Pp", "ic": "Pp",
                "doc": "Dr", "ganon": "Gn", "dk": "Dk", "gnw": "Gw", "gw": "Gw", "yl": "Cl", "younglink": "Cl",
                "ylink": "Cl", "bowser": "Kp", "pika": "Pk", "mew2": "Mt"})
    return out


def code(c: str) -> str:
    k = str(c).strip().lower().replace(".", "").replace("&", "").replace("  ", " ")
    m = _codes().get(k) or _codes().get(k.replace(" ", ""))
    if not m:
        raise ValueError(f"unknown character {c!r}")
    return m


def _names(c: str) -> dict[int, str]:
    from ..replay.corpus import state_names
    return state_names(c)


def state_ids(c: str, names) -> list[int]:
    """State names (short decomp names, "Guard*" = every state starting with Guard, or ids) -> ids for fighter c."""
    names = [names] if isinstance(names, (str, int)) else list(names)
    by = {v: k for k, v in _names(c).items()}
    out = []
    for n in names:
        if isinstance(n, int):
            out.append(n)
        elif n.endswith("*"):
            hit = [i for s, i in by.items() if s.startswith(n[:-1])]
            if not hit:
                raise ValueError(f"{c}: no state starts with {n[:-1]!r}")
            out += hit
        elif n in by:
            out.append(by[n])
        else:
            close = [s for s in by if n.lower() in s.lower()][:12]
            raise ValueError(f"{c}: no state {n!r}" + (f"; close: {close}" if close else ""))
    return sorted(set(out))


@tool(_obj({"char": S, "query": S}, ["char"]),
      "Action state ids and short decomp names for a fighter (common + its own; the ids replays and the engine use). "
      "query filters by substring, e.g. {'char':'Sk','query':'Guard'}.")
def states(char: str, query: str = "") -> dict:
    c = code(char)
    return {"char": c, "states": {str(i): n for i, n in sorted(_names(c).items()) if query.lower() in n.lower()}}


# ---- knowledge lookup --------------------------------------------------------------------------------------------------
NOTES_FILES = ("NOTES.md", "docs/FINDINGS.md")      # '## ' sections searched by lookup, where present
def _terms(q: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9%]+", q.lower()) if len(t) > 1]


@tool(_obj({"query": S, "limit": I}, ["query"]),
      "Search what we already know before measuring anything: NOTES.md sections (validated findings) and "
      "any scripts/studies/*/README.md the checkout has (past one-off studies). Returns titles, line "
      "numbers and the best-matching paragraph. Use first on every scenario question.")
def lookup(query: str, limit: int = 6) -> dict:
    terms = _terms(query)
    if not terms:
        return {"results": []}
    res = []
    for name in NOTES_FILES:                    # a checkout may have either (the public repo ships docs/FINDINGS.md)
        if not (ROOT / name).is_file():
            continue
        text = (ROOT / name).read_text(encoding="utf-8")
        line = 1
        for chunk in re.split(r"(?m)^(?=## )", text):
            start, line = line, line + chunk.count("\n")
            if not chunk.startswith("## ") or chunk.startswith("## Index"):
                continue
            title = chunk.split("\n", 1)[0][3:]
            res.append((name, start, title, chunk))
    for rd in sorted((ROOT / "scripts" / "studies").glob("*/README*")):
        t = rd.read_text(encoding="utf-8", errors="replace")
        res.append((str(rd.relative_to(ROOT)).replace("\\", "/"), 1, rd.parent.name, t))
    scored = []
    for src, ln, title, body in res:
        tl, bl = title.lower(), body.lower()
        s = sum(3 * tl.count(t) + min(bl.count(t), 20) for t in terms) + 5 * sum(t in tl for t in terms)
        cover = sum(t in bl or t in tl for t in terms)
        if cover:
            scored.append((cover, s, src, ln, title, body))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    out = []
    for cover, s, src, ln, title, body in scored[:limit]:
        paras = [p for p in re.split(r"\n\s*\n", body) if p.strip()]
        best = max(paras, key=lambda p: sum(p.lower().count(t) for t in terms))
        out.append({"source": src, "line": ln, "title": title, "matched_terms": f"{cover}/{len(terms)}",
                    "excerpt": best.strip()[:900]})
    return {"results": out}


# ---- frame data ---------------------------------------------------------------------------------------------------------
_DROP = {"torn_rows", "rows", "frames_recorded", "events", "missed", "torn", "late", "dummy_motions", "script_hitboxes", "reference",
         "spawn_offset", "spawn_velocity", "cmd_var0_set"}


def _trim(v, depth=0):
    if isinstance(v, dict):
        return {k: _trim(x, depth + 1) for k, x in v.items() if k not in _DROP}
    if isinstance(v, list):
        if v and all(isinstance(x, dict) and "damage" in x for x in v):     # hitboxes: one line per distinct window
            seen = {}
            for h in v:
                key = (json.dumps(h.get("frames") or [h.get("start"), h.get("end")]), h.get("angle"))
                seen.setdefault(key, h)
            return [{k: h[k] for k in ("damage", "angle", "kbg", "bkb", "wkb", "frames", "start", "end", "shield_damage")
                     if k in h} for h in seen.values()]
        if len(v) > 40 and all(isinstance(x, dict) for x in v):
            return [_trim(x, depth + 1) for x in v[:5]] + [f"... {len(v) - 5} more"]
        if len(v) > 60:
            return v[:20] + [f"... {len(v) - 20} more"]
        return [_trim(x, depth + 1) for x in v]
    return v


_ALIASES = {"nair": "neutral air", "fair": "forward air", "bair": "back air", "uair": "up air", "dair": "down air",
            "ftilt": "forward tilt", "utilt": "up tilt", "uptilt": "up tilt", "dtilt": "down tilt", "fsmash": "forward smash",
            "usmash": "up smash", "upsmash": "up smash", "dsmash": "down smash", "da": "dash attack",
            "neutral b": "neutral special", "side b": "side special", "up b": "up special", "down b": "down special",
            "spotdodge": "spot dodge", "airdodge": "air dodge", "fthrow": "forward throw", "bthrow": "back throw",
            "uthrow": "up throw", "dthrow": "down throw", "shine": "down special", "needles": "neutral special",
            "jab1": "jab"}


@tool(_obj({"char": S, "move": S}, ["char"]),
      "Engine-measured frame data for a fighter (data/gt/live, measured in the engine): per move first active frame, "
      "actionable frame, intangibility, hitboxes (frames, damage, angle, knockback); aerial landing lag and auto-cancel "
      "windows; throws by percent; ledge options; specials incl. projectiles. Without move: the move list and "
      "jumpsquat/attributes. Move names: 'nair', 'up tilt', 'down special', 'back throw', 'ledge roll', ...")
def frame_data(char: str, move: str | None = None) -> dict:
    c = code(char)
    for sub, how in (("fighters", f"python -m ssbm.gt.fighters export --only {c}"),
                     ("live", f"python -m ssbm.gt.live --only {c} --sections moves,landing,throws,ledge; "
                              f"python -m ssbm.gt.live_specials --only {c}")):
        if not (DATA / "gt" / sub / f"{c}.json").exists():
            raise FileNotFoundError(f"data/gt/{sub}/{c}.json is not generated yet: {how} (python -m ssbm.doctor "
                                    "shows what this checkout has)")
    live = json.loads((DATA / "gt" / "live" / f"{c}.json").read_text(encoding="utf-8"))
    static = json.loads((DATA / "gt" / "fighters" / f"{c}.json").read_text(encoding="utf-8"))
    for sec in ("moves", "landing", "throws", "ledge", "specials"):   # a section not measured yet reads as empty
        live.setdefault(sec, {})
    if not move:
        attrs = {k: static["attributes"][k] for k in ("jump_startup_time", "max_jumps", "gravity", "terminal_velocity",
                                                       "fast_fall_velocity", "weight", "dash_initial_velocity",
                                                       "dash_max_velocity", "jump_v_initial_velocity",
                                                       "hop_v_initial_velocity", "air_jump_v_multiplier")
                 if k in static["attributes"]}
        return {"char": c, "moves": list(live["moves"]), "landing": list(live["landing"].get("aerials", {})),
                "throws": list(live["throws"].get("throws", {})), "ledge": list(live["ledge"].get("options", {})),
                "attributes": attrs, "measured": live.get("measured")}
    m = move.strip().lower()
    m = _ALIASES.get(m.replace("-", " "), m)
    out = {"char": c, "move": m}
    if m in live["moves"]:
        out["move_data"] = _trim(live["moves"][m])
    if m in live["landing"].get("aerials", {}):
        a = live["landing"]["aerials"][m]
        out["landing"] = _trim({k: a[k] for k in ("lag", "landing_map") if k in a})
    if m in live["specials"].get("moves", {}):
        out["special"] = _trim(live["specials"]["moves"][m])
    if m in live["throws"].get("throws", {}):
        out["throw"] = _trim(live["throws"]["throws"][m])
    if m in ("grab", "pummel"):
        out["grab"] = _trim(live["throws"].get(m))
    led = {k: v for k, v in live["ledge"].get("options", {}).items() if m.replace("ledge", "").strip() in k}
    if m.startswith(("ledge", "cliff")) or (led and len(out) == 2):
        out["ledge"] = _trim(led or live["ledge"].get("options"))
    if len(out) == 2:
        out["error"] = f"no move {move!r}; moves: {list(live['moves'])}"
    else:
        out["frames"] = "frame 1 = the press; 'actionable' = first frame a new action starts (tested in the engine)"
    return out


# ---- shield ------------------------------------------------------------------------------------------------------------
@tool(_obj({"attacker": S, "defender": S, "move": S}, ["attacker"]),
      "On-shield frame advantage and out-of-shield punishes, measured in the engine (data/analysis/shield). "
      "attacker alone: each move's best spacing/timing advantage (vs Fox's shield). With defender (pairs among Ca Fc "
      "Fx Ms Pe Pr Sk, and Pr against the whole cast both ways except Pp; a missing pair says which exist): per move "
      "variant, the out-of-shield options that hit whatever the attacker does (punished_by) and those that "
      "hit only if he shields / only if he jumps on his first free frame. advantage = defender's first jump-out-of-shield "
      "frame minus the attacker's first shield/jump frame (aerials short-hopped, fast-fallen, L-cancelled). "
      "connects_after_hit: frames from the last shield hit to the punish (over ~20 = a slow option that only catches "
      "an attacker who waits); misses_shield / never_reached: variants that do not reach this defender's shield.")
def shield(attacker: str, defender: str | None = None, move: str | None = None) -> dict:
    a = code(attacker)
    d = code(defender) if defender else None
    raw = (move or "").strip().lower()
    long_ = _ALIASES.get(raw, raw)
    short = {v: k for k, v in _ALIASES.items() if k in ("nair", "fair", "bair", "uair", "dair")}.get(long_, raw)
    names = {raw, long_, short} - {""}
    hit = lambda k: not names or any(k == n or k.startswith(n + " @") for n in names)
    base = DATA / "analysis" / "shield"
    out: dict = {"attacker": a}
    f = base / f"advantage-{a}.json"
    if f.exists():
        adv = json.loads(f.read_text(encoding="utf-8"))
        out["advantage_defender"] = adv.get("defender")
        out["advantage_measure"] = adv.get("measure")
        out["moves"] = {k: v for k, v in adv["moves"].items() if hit(k)}
    else:
        out["advantage_error"] = f"no advantage table for {a} (data/analysis/shield/advantage-{a}.json)"
    build = f"python -m ssbm.app packs build shield --char {a}   (about 20 minutes; the app's Analysis packs menu runs the same)"
    if d:
        p = base / f"punish-{a}-on-{d}.json"
        if not p.exists():
            out["punish_error"] = f"no punish table for {a} on {d}'s shield; have: " + (", ".join(
                sorted(x.stem[7:] for x in base.glob(f"punish-{a}-on-*.json"))) or "none")
        else:
            pu = json.loads(p.read_text(encoding="utf-8"))
            out["punish_measure"] = pu.get("measure")
            rows = {}
            for k, v in pu["moves"].items():
                if not hit(k):
                    continue
                oos = {o: r for o, r in v.get("oos", {}).items() if isinstance(r, dict)}
                rows[k] = {"advantage": v.get("advantage_after_last_hit"), "punished_by": v.get("punished_by", []),
                           "hits_if_attacker_shields": [o for o, r in oos.items() if r.get("shield")],
                           "hits_if_attacker_jumps": [o for o, r in oos.items() if r.get("jump")]}
            out["punish"] = rows
    if "advantage_error" in out or "punish_error" in out:
        out["build"] = build
    return out


# ---- replays -------------------------------------------------------------------------------------------------------------
@tool(_obj({}), "Replay sets in the frame cache (games, dates). 'mine' is the user's own games (for questions about "
               "their own play); every other set is a folder under data/replays, e.g. ranked/SHEIK_master-master "
               "(master-rank Sheik games, fetched with python -m ssbm.replay.ranked fetch SHEIK master-master --max 300 "
               "--build). An empty list means no set is fetched yet.")
def replay_sets() -> dict:
    from ..replay import corpus as C
    out = {}
    for d in sorted(C.CACHE.iterdir()) if C.CACHE.exists() else []:
        f = d / "index.json"
        if f.exists():
            g = json.loads(f.read_text(encoding="utf-8")).get("games", {})
            ok = [m for m in g.values() if not m.get("error")]
            ds = sorted((m.get("start") or "")[:10] for m in ok if m.get("start"))
            out[d.name.replace("__", "/")] = {"games": len(ok), "from": ds[0] if ds else None, "to": ds[-1] if ds else None}
    return out


def _who(g, who):
    return g.me if who in ("me", "focus", "self") else g.opp


def _series(g, who, field):
    if field == "dist":
        return abs(g.post(g.me, "x") - g.post(g.opp, "x"))
    if field.startswith("pre."):
        return g.pre(_who(g, who), field[4:])
    return g.post(_who(g, who), field)


_OPS = {">": "gt", "<": "lt", ">=": "ge", "<=": "le", "==": "eq", "=": "eq", "!=": "ne", "not in": "notin",
        "gt": "gt", "lt": "lt", "ge": "ge", "le": "le", "eq": "eq", "ne": "ne", "in": "in", "notin": "notin"}


_FN = {"gt": lambda a, b: a > b, "lt": lambda a, b: a < b, "ge": lambda a, b: a >= b, "le": lambda a, b: a <= b,
       "eq": lambda a, b: a == b, "ne": lambda a, b: a != b, "in": lambda a, b: a in b, "notin": lambda a, b: a not in b}


def _cmp(a, op, b):
    return _FN[_OPS[op]](a, b)


def _ids_for(g, who, names):
    return set(state_ids(g.char(_who(g, who)), names))


def _query_game(spec, g):
    import numpy as np
    from ..replay import corpus as C
    ev = spec["event"]
    who = ev.get("who", "me")
    port = _who(g, who)
    if port is None:
        return []
    stv = g.post(port, "action_state")
    i_min = -g.f0
    if "enters" in ev:
        idx = C.entered(stv, list(_ids_for(g, who, ev["enters"])))
    elif ev.get("hit"):
        idx = C.hit_frames(g, port)
    elif "field" in ev:
        x = _series(g, who, ev["field"])
        idx = C.starts(np.asarray([_cmp(v, ev["op"], ev["value"]) for v in x.tolist()]))
    else:
        raise ValueError("event needs enters, hit or field/op/value")
    if "from" in ev:
        fr = _ids_for(g, who, ev["from"])
        idx = [i for i in idx if i > 0 and int(stv[i - 1]) in fr]
    sts = {w: g.post(_who(g, w), "action_state") for w in ("me", "opp")}
    nm = {w: _names(g.char(_who(g, w))) for w in ("me", "opp")}
    pct = {w: g.post(_who(g, w), "percent") for w in ("me", "opp")}
    n = g.n

    def first_hit(w, i, within, anchor=False):
        p = pct[w]
        for j in range(i + (0 if anchor and i > 0 else 1), min(n, i + 1 + within)):
            if p[j] > p[j - 1] + 0.01:
                return j - i
        return None

    out = []
    for i in idx:
        i = int(i)
        if i < i_min:
            continue
        ok = True
        for wc in spec.get("where", []):
            j = i + int(wc.get("at", 0))
            if not 0 <= j < n:
                ok = False
                break
            w = wc.get("who", "me")
            if "state" in wc or "in" in wc and "field" not in wc:
                names = wc.get("state") or wc.get("in")
                hit = int(sts[w][j]) in _ids_for(g, w, names)
                ok = hit != bool(wc.get("not"))
            else:
                ok = bool(_cmp(float(_series(g, w, wc["field"])[j]), wc["op"], wc["value"]))
            if not ok:
                break
        if not ok:
            continue
        rec = {}
        for name, ms in spec.get("measure", {}).items():
            w = ms.get("who", "me")
            within = int(ms.get("within", 60))
            if "state_at" in ms:
                j = i + int(ms["state_at"])
                rec[name] = nm[w].get(int(sts[w][j]), str(int(sts[w][j]))) if 0 <= j < n else None
            elif "field" in ms:
                j = i + int(ms.get("at", 0))
                v = float(_series(g, w, ms["field"])[j]) if 0 <= j < n else float("nan")
                rec[name] = None if v != v else round(v, 3)
            elif "until_in" in ms or "until_not_in" in ms:
                ids = _ids_for(g, w, ms.get("until_in") or ms["until_not_in"])
                want = "until_in" in ms
                rec[name] = next((j - i for j in range(i + 1, min(n, i + 1 + within)) if (int(sts[w][j]) in ids) == want),
                                 None)
            elif "next_state" in ms:
                skip = _ids_for(g, w, ms["skip"]) if ms.get("skip") else set()
                s0 = int(sts[w][i])
                j = next((j for j in range(i + 1, min(n, i + 1 + within))
                          if int(sts[w][j]) != s0 and int(sts[w][j]) not in skip), None)
                rec[name] = None if j is None else nm[w].get(int(sts[w][j]), str(int(sts[w][j])))
                if j is not None and ms.get("with_delay"):
                    rec[name + "_at"] = j - i
            elif "first_hit" in ms:
                rec[name] = first_hit(ms["first_hit"], i, within, ms.get("anchor"))
            elif "race" in ms:
                a, b = first_hit("me", i, within, ms.get("anchor")), first_hit("opp", i, within, ms.get("anchor"))
                # a: frames until the focus player is damaged, b: until the opponent is
                rec[name] = ("neither" if a is None and b is None else "me hit" if a is not None and (b is None or a < b)
                             else "opp hit" if b is not None and (a is None or b < a) else "trade")
            else:
                raise ValueError(f"measure {name}: unknown kind {ms}")
        rec["_game"] = Path(g.path).name
        rec["_clock"] = g.clock(i)
        rec["_frame"], rec["_port"] = int(g.frame(i)), g.me   # for rendering the moment (replay path, frame, port)
        rec["_opp"] = g.char(g.opp) if g.opp is not None else None
        rec["_char"] = g.char(g.me)
        out.append(rec)
    return out


def _agg(recs: list[dict], keys: list[str]) -> dict:
    out = {"n": len(recs)}
    for k in keys:
        vals = [r.get(k) for r in recs]
        nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if nums and len(nums) >= len([v for v in vals if v is not None]):
            nums.sort()
            q = lambda p: nums[min(len(nums) - 1, int(p * len(nums)))]
            out[k] = {"n": len(nums), "missing": len(vals) - len(nums), "median": st.median(nums),
                      "mean": round(st.mean(nums), 2), "p10": q(.1), "p25": q(.25), "p75": q(.75), "p90": q(.9),
                      "hist": dict(Counter(nums).most_common(12)) if len(set(nums)) <= 40 else None}
        else:
            c = Counter("none" if v is None else v for v in vals)
            out[k] = {str(v): f"{cnt} ({cnt / max(1, len(vals)):.0%})" for v, cnt in c.most_common(12)}
    return out


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def _rate_split(pts: list, min_side: float = 0.1) -> dict | None:
    """pts [(x, is_show)]: the threshold where the show rate differs most between the two sides (each side at least
    min_side of the events)."""
    pts = sorted(pts)
    n = len(pts)
    if n < 20:
        return None
    tot = sum(s for _, s in pts)
    best, below = None, 0
    for i in range(n - 1):
        below += pts[i][1]
        if pts[i][0] == pts[i + 1][0]:
            continue
        k = i + 1
        if k < min_side * n or n - k < min_side * n:
            continue
        lo, hi = below / k, (tot - below) / (n - k)
        if best is None or abs(lo - hi) > best[0]:
            best = (abs(lo - hi), pts[i][0], pts[i + 1][0], lo, hi, k)
    if best is None:
        return None
    _, a, b, lo, hi, k = best
    return {"at_or_below": a, "show_rate_below": f"{lo:.0%} of {k}", "above": b, "show_rate_above": f"{hi:.0%} of {n - k}",
            "gap": round(abs(lo - hi), 3)}


def _coach_replay(recs: list, spec: dict) -> dict:
    """Coach-style summary of replay events: drop what is not a real exchange, say what separates the times the
    'show' outcome happened from the rest, and give one typical example of it and its nearest counterexample (game +
    clock, to watch)."""
    key = spec["outcome"]
    drop = set(map(str, spec.get("drop") or []))
    real = [r for r in recs if r.get(key) is not None and str(r.get(key)) not in drop]
    dropped = Counter(str(r.get(key)) for r in recs if r.get(key) is None or str(r.get(key)) in drop)
    out = {"events": len(recs), "real": len(real), "dropped": dict(dropped),
           "outcomes": {k: f"{v} ({v / max(1, len(real)):.0%})" for k, v in Counter(str(r[key]) for r in real).most_common()}}
    if not real:
        return out
    show = str(spec.get("show") or Counter(str(r[key]) for r in real).most_common(1)[0][0])
    base = sum(str(r[key]) == show for r in real) / len(real)
    out["show"], out["base_rate"] = show, f"{base:.0%}"
    feats = spec.get("features") or [k for k in real[0] if not k.startswith("_") and k != key]
    num_feats, decided = [], []
    for f in feats:
        vals = [r.get(f) for r in real]
        if sum(_num(v) for v in vals) >= 0.8 * sum(v is not None for v in vals) and any(_num(v) for v in vals):
            sp = _rate_split([(r[f], str(r[key]) == show) for r in real if _num(r.get(f))])
            if sp:
                num_feats.append(f)
                decided.append({"by": f, "kind": "threshold", **sp})
        else:
            c, w = Counter(), Counter()
            for r in real:
                v = str(r.get(f))
                c[v] += 1
                w[v] += str(r[key]) == show
            floor = max(10, int(0.02 * len(real)))
            cats = sorted(((v, w[v] / n, n) for v, n in c.items() if n >= floor), key=lambda t: -t[1])
            if len(cats) >= 2:
                leak = [v for v, p, n in cats if p in (0.0, 1.0)]
                if leak:   # a value that always or never goes the show way is usually the outcome itself
                    out.setdefault("likely_outcome_not_cause", {})[f] = leak
                decided.append({"by": f, "kind": "category", "gap": round(cats[0][1] - cats[-1][1], 3),
                                "show_rate": {v: f"{p:.0%} of {n}" for v, p, n in
                                              (cats if len(cats) <= 8 else cats[:4] + cats[-4:])}})
    decided.sort(key=lambda d: -d["gap"])
    out["decided_by"] = [d for d in decided if d["gap"] >= 0.05][:5]
    out["no_effect"] = [d["by"] for d in decided if d["gap"] < 0.05]   # under 5 points either way
    good = [r for r in real if str(r[key]) == show]
    bad = [r for r in real if str(r[key]) != show]
    scale = {}
    for f in num_feats:
        xs = sorted(r[f] for r in real if _num(r.get(f)))
        scale[f] = (xs[3 * len(xs) // 4] - xs[len(xs) // 4]) or 1.0
    med = {f: st.median([r[f] for r in good if _num(r.get(f))] or [0]) for f in num_feats}
    cat_mode = {d["by"]: Counter(str(r.get(d["by"])) for r in good).most_common(1)[0][0]
                for d in decided if d["kind"] == "category"}

    def dist(r, ref_num, ref_cat):
        d = sum(abs(r[f] - ref_num[f]) / scale[f] if _num(r.get(f)) else 3 for f in num_feats)
        return d + sum(1.5 for f, v in ref_cat.items() if str(r.get(f)) != v)

    def brief(r):
        return {k: v for k, v in r.items() if k in feats or k == key or k.startswith("_")}

    demo = min(good, key=lambda r: dist(r, med, cat_mode))
    out["demo"] = brief(demo)   # the typical way it happens: closest to the winners' medians / usual categories
    if bad:
        ref = {f: demo[f] for f in num_feats if _num(demo.get(f))}
        refc = {f: str(demo.get(f)) for f in cat_mode}
        num_ok = [f for f in num_feats if f in ref]
        near = sorted(bad, key=lambda r: sum(abs(r[f] - ref[f]) / scale[f] if _num(r.get(f)) else 3 for f in num_ok)
                      + sum(1.5 for f, v in refc.items() if str(r.get(f)) != v))
        out["counter"] = brief(near[0])   # the nearest real event that went the other way
        out["counter_more"] = [brief(r) for r in near[1:3]]   # spares, if one will not re-sim for a clip
    out["demo_more"] = [brief(r) for r in sorted(good, key=lambda r: dist(r, med, cat_mode))[1:3]]
    return out


@tool(_obj({
    "set": S, "char": SL, "vs": SL, "me": B, "stage": {"type": "array", "items": I}, "since": S, "until": S,
    "event": {"type": "object"}, "where": {"type": "array", "items": {"type": "object"}},
    "measure": {"type": "object"}, "group_by": {"type": "array", "items": S}, "examples": I, "compare": S,
    "coach": {"type": "object"}},
    ["set", "event"]),
    """Count and measure a situation across real games in seconds (the replay frame cache). Spec:
set: 'mine' | 'ranked/SHEIK_master-master' | any folder under data/replays (replay_sets lists them); compare: a second set run with the same spec (e.g. mine vs
ranked/SHEIK_master-master); char / vs: focus and opponent characters; me: true = focus is the user (config.me_code, set 'mine').
event (anchor frames): {who:'me'|'opp', enters:['GuardSetOff'], from:['Guard*']} or {who, hit:true} (takes damage) or
{who, field:'y', op:'<', value:-10} (condition becomes true). State names are short decomp names, 'Name*' = prefix.
where (filters at an offset from the anchor): [{who:'opp', state:['AttackAirN','AttackAirLw'], at:0}, {who:'me',
field:'dist', op:'<', value:20}], fields = any replay post field (x y percent shield self_vy hitlag airborne ...),
'pre.joy_y' etc. for inputs, 'dist' = |x difference|; not:true negates a state filter.
measure (per event): {who, state_at:N} state name N frames after; {who, field, at} value; {who, until_in:[..]} or
{who, until_not_in:['Guard*']} frames until; {who, next_state:true, skip:['Guard*'], with_delay:true} what they did next;
{first_hit:'me'|'opp', within:60} frames until that player is damaged; {race:true, within:60} who got hit first
('me hit' = the focus player was hit first); anchor:true on either counts damage on the event frame itself (a move whose
hit lands on its first frame, e.g. Puff's Rest: entering the state and the damage share a frame).
group_by: measure names; examples: how many sample events to return (with game file and in-game clock).
Example: the user's shield hit by Falco nair/dair, what they do after: set mine, me true, char Sk, vs Fc, event {who:'me',
enters:['GuardSetOff']}, where [{who:'opp', state:['AttackAirN','AttackAirLw','LandingAirN','LandingAirLw'], at:0}],
measure {act:{who:'me', next_state:true, skip:['Guard*'], with_delay:true}, out:{race:true}}, group_by ['act'].
coach {outcome:'out', drop:['neither'], show:'opp hit', features:['dist','opp_y','act']}: answer like a coach instead
of a table. Events whose outcome is null or in drop are not real exchanges (counted only). Then: decided_by (each
feature ranked by how much the show rate differs: a numeric one split at its best threshold, 'show 61% of 400 at or
below 12 vs 18% above', a categorical one by show rate per value), demo (the typical event where show happened: nearest
the winners' medians and usual categories, with game file and clock to watch it) and counter (the nearest real event
that went the other way). Features are measure names (add measures for the things that might matter, decided before the exchange: a value that is always / never the show outcome, such as the Fox being grabbed, is flagged in likely_outcome_not_cause). With coach,
overall / groups / examples are omitted.""")
def replay_query(set: str, event: dict, char=None, vs=None, me: bool = False, stage=None, since=None, until=None,
                 where=None, measure=None, group_by=None, examples: int = 3, compare: str | None = None,
                 coach: dict | None = None) -> dict:
    from ..replay import corpus as C
    spec = {"event": event, "where": where or [], "measure": measure or {}}
    chars = [code(c) for c in ([char] if isinstance(char, str) else char or [])] or None
    vss = [code(c) for c in ([vs] if isinstance(vs, str) else vs or [])] or None
    result = {}
    for s in [set] + ([compare] if compare else []):
        filt = dict(char=chars, vs=vss, stage=stage, since=since, until=until, me=C.me_for(s, me))
        recs = C.scan(s, partial(_query_game, spec), **filt)
        errs = [r["error"] for r in recs if "error" in r]
        recs = [r for r in recs if "error" not in r]
        keys = list((measure or {}).keys()) + sorted({k for r in recs for k in r if k.endswith("_at")})
        games = len({r["_game"] for r in recs})
        if coach:
            result[s] = {"games_with_event": games, **_coach_replay(recs, coach)}
            if errs:
                result[s]["errors"] = errs[:5]
            continue
        r = {"events": len(recs), "games_with_event": games, "overall": _agg(recs, keys)}
        if group_by:
            groups: dict = {}
            for x in recs:
                groups.setdefault(" | ".join(str(x.get(k)) for k in group_by), []).append(x)
            r["groups"] = {k: _agg(v, [m for m in keys if m not in group_by])
                           for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:20]}
        if examples:
            r["examples"] = recs[:: max(1, len(recs) // examples)][:examples] if recs else []
        if errs:
            r["errors"] = errs[:5] + ([f"... {len(errs) - 5} more"] if len(errs) > 5 else [])
        result[s] = r
    return result


# ---- engine -------------------------------------------------------------------------------------------------------------
_SCENES: dict = {}                # (p1, p2, stage, backend) -> Scene, least recently used first; each is one engine
_PLACED: dict = {}
# engine_scene keeps one engine per pair of fighters and stage it has been asked about. At most SCENE_CAP stay open:
# asking about one more closes the least recently used (it is launched again when asked for). A caller that runs
# other engines next to these lowers it (the app's GUI: 2); SSBM_SCENE_CAP sets it for a server.
SCENE_CAP = max(1, int(os.environ.get("SSBM_SCENE_CAP") or 8))


def default_backend() -> str:
    """engine_scene's backend when the call names none (ssbm.engine.sim.backend_default: SSBM_ENGINE, else the sim
    where it is built, else Dolphin, so a setup with one engine answers)."""
    from ..engine.sim import backend_default
    return backend_default()


def _scene(c1, c2, stage, backend):
    from ..engine.quick import Scene
    k = (c1, c2, stage, backend)
    if k in _SCENES:
        _SCENES[k] = _SCENES.pop(k)              # used now: last in line to be closed
        return _SCENES[k]
    while len(_SCENES) >= SCENE_CAP:
        _close_scene(next(iter(_SCENES)))
    _SCENES[k] = Scene(c1, c2, stage=stage, backend=backend, name=f"mcp-{c1}-{c2}")
    return _SCENES[k]


def _close_scene(k: tuple) -> None:
    """Close one kept scene's engine and forget the states placed on it."""
    sc = _SCENES.pop(k, None)
    for key in [p for p in _PLACED if tuple(json.loads(p)[:3]) == ([k[0], k[1]], k[2], k[3])]:
        _PLACED.pop(key, None)
    if sc is not None:
        try:
            sc.close()
        except Exception:
            pass


def close_engines():
    for s in _SCENES.values():
        try:
            s.close()
        except Exception:
            pass
    _SCENES.clear()
    _PLACED.clear()


def _subst(v, env):
    if isinstance(v, str) and v.startswith("$"):
        m = re.fullmatch(r"\$(\w+)\s*([+-]\s*\d+(?:\.\d+)?)?", v)
        if m and m[1] in env:
            x = env[m[1]] + (float(m[2].replace(" ", "")) if m[2] else 0)
            return int(x) if float(x).is_integer() else x
        return v
    if isinstance(v, dict):
        return {k: _subst(x, env) for k, x in v.items()}
    if isinstance(v, list):
        return [_subst(x, env) for x in v]
    return v


def _cond(c, chars, slot):
    who, fld, op, val = c
    tgt = slot if who == "self" else 1 - slot if who == "other" else (0 if who == "p1" else 1)
    if fld == "motion" and (isinstance(val, str) or (isinstance(val, list) and any(isinstance(x, str) for x in val))):
        ids = state_ids(chars[tgt], val)
        op = {"eq": "in", "==": "in", "=": "in", "ne": "notin", "!=": "notin"}.get(op, op)
        val = ids
    who = who if who in ("self", "other") else tgt
    return [who, fld, _OPS[op], val]


def _steps(prog, chars, slot):
    out = []
    for s in prog or []:
        s = dict(s)
        if "hold" in s:
            s["pad"] = s.pop("hold")
        s.setdefault("pad", {})
        if "until" in s:
            s["until"] = [_cond(c, chars, slot) for c in s["until"]]
            s.setdefault("max", 120)
        if "until_any" in s:
            s["until_any"] = [[_cond(c, chars, slot) for c in g] for g in s["until_any"]]
            s.setdefault("max", 120)
        if "until" not in s and "until_any" not in s:
            s.setdefault("frames", 1)
        out.append(s)
    return out


def _pred(p, chars):
    if p and isinstance(p[0], list):   # several conditions on the same frame: all must hold
        fs = [_pred(q, chars) for q in p]
        return lambda r: all(f(r) for f in fs)
    who, fld, op, val = p
    slot = 0 if who == "p1" else 1
    if fld == "motion" and (isinstance(val, str) or (isinstance(val, list) and any(isinstance(x, str) for x in val))):
        val, op = set(state_ids(chars[slot], val)), {"eq": "in", "==": "in", "ne": "notin", "!=": "notin"}.get(op, op)
    lab = "p1" if slot == 0 else "p2"
    return lambda r: _cmp(r[lab][fld], op, val)


def _summarize(rows, chars, watch, fields_out, every):
    from ..engine.trace import seq
    out = {}
    for lab, c in (("p1", chars[0]), ("p2", chars[1])):
        nm = _names(c)
        prev, s = None, []
        for r in rows:
            m = r[lab]["motion"]
            if m != prev:
                s.append(f"{nm.get(m, m)}@{r['j']}")
                prev = m
        hits = [r["j"] for a, r in zip(rows, rows[1:]) if r[lab]["percent"] > a[lab]["percent"] + 0.01]
        last = rows[-1][lab]
        out[lab] = {"seq": " ".join(s), "damaged_at": hits, "end": {k: round(last[k], 2) for k in ("x", "y", "percent")}}
    for name, p in (watch or {}).items():
        start = 0
        if isinstance(p, dict):   # {after: 'shield_hit', when: cond}: first frame after an earlier watch
            a = out.get("watch", {}).get(p["after"])
            if a is None:
                out.setdefault("watch", {})[name] = None
                continue
            start, p = a + 1, p["when"]
        f = _pred(p, chars)
        out.setdefault("watch", {})[name] = next((r["j"] for r in rows[start:] if f(r)), None)
    if fields_out:
        out["rows"] = [{"j": r["j"], **{lab: {k: (round(r[lab][k], 3) if isinstance(r[lab][k], float) else r[lab][k])
                                               for k in fields_out} for lab in ("p1", "p2")}}
                       for r in rows[::max(1, every)]]
    return out


def _first_of(w: dict, names) -> int | None:
    vals = [w.get(n) for n in ([names] if isinstance(names, str) else names)]
    vals = [v for v in vals if v is not None]
    return min(vals) if vals else None


def _derive(rows, out, chars, values, compare):
    """values {name: [who, field, watch(es), offset]}: a field at a watch frame (+offset; several watches = the
    earliest that fired); compare {name: [watch_a, op, watch_b]}: frames compared, a watch that never fired counts as
    never (so ['ac','<','lc'] is true when ac fired and lc did not)."""
    w = out.get("watch", {})
    for name, (who, fld, at, *off) in (values or {}).items():
        j = _first_of(w, at)
        j = None if j is None else j + (int(off[0]) if off else 0)
        if j is None or not 0 <= j < len(rows):
            out.setdefault("values", {})[name] = None
            continue
        v = rows[j][who][fld]
        if fld == "motion":
            v = _names(chars[0 if who == "p1" else 1]).get(v, v)
        out.setdefault("values", {})[name] = round(v, 3) if isinstance(v, float) else v
    big = 10 ** 9
    for name, (x, op, y) in (compare or {}).items():
        a, b = _first_of(w, x), _first_of(w, y)
        out.setdefault("compare", {})[name] = (None if a is None and b is None
                                               else _cmp(big if a is None else a, op, big if b is None else b))


def _feat(run: dict, f):
    """A candidate explanation for a run's outcome: a vary knob, a race k, a values name, or [watch_a, '-', watch_b]
    (frames between two watches)."""
    if isinstance(f, list):
        w = run.get("watch") or {}
        a, b = _first_of(w, f[0]), _first_of(w, f[2])
        return None if a is None or b is None else a - b
    for src in ("vars", "earliest", "values"):
        v = (run.get(src) or {}).get(f)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return v
    return None


def _fname(f) -> str:
    return f"{f[0]} - {f[2]} (frames)" if isinstance(f, list) else str(f)


def _split(pts: list) -> dict:
    """pts [(x, label)]: per-label range, and for two labels the threshold that separates them best."""
    rng = {}
    for x, lab in pts:
        lo, hi = rng.get(lab, (x, x))
        rng[lab] = (min(lo, x), max(hi, x))
    out = {"ranges": {k: list(v) if v[0] != v[1] else v[0] for k, v in rng.items()}, "wrong": None}
    labs = sorted(rng)
    xs = sorted({x for x, _ in pts})
    if len(labs) != 2 or len(xs) < 2:
        return out
    best = None
    for low in labs:
        high = labs[1] if low == labs[0] else labs[0]
        for a, b in zip(xs, xs[1:]):
            err = sum(1 for x, lab in pts if (lab == low) != (x <= a))
            if best is None or err < best[0]:
                best = (err, low, high, a, b)
    err, low, high, a, b = best
    out.update(wrong=err, rule=f"{high} when >= {b}, {low} when <= {a}", low=low, high=high)
    return out


def _brief(run: dict) -> dict:
    keep = {k: run[k] for k in ("vars", "earliest", "outcome", "watch", "values") if run.get(k)}
    for lab in ("p1", "p2"):
        if lab in run:
            keep[lab] = {"seq": run[lab]["seq"], "damaged_at": run[lab]["damaged_at"]}
    return keep


def _coach(runs: list, spec: dict, vary: dict) -> dict:
    """Keep only real exchanges, then show the setup done right and the change that tips it (see engine_scene)."""
    outcomes = spec["outcomes"]
    dropped, real = Counter(), []
    for r in runs:
        if r.get("dropped"):
            dropped[r["dropped"]] += 1
            continue
        w = r.get("watch") or {}
        fired = {lab: _first_of(w, n) for lab, n in outcomes.items()}
        fired = {k: v for k, v in fired.items() if v is not None}
        if not fired:
            r["dropped"] = "no exchange: no outcome fired"
            dropped[r["dropped"]] += 1
            continue
        first = min(fired.values())
        win = [k for k, v in fired.items() if v == first]
        r["outcome"] = win[0] if len(win) == 1 else "trade"
        real.append(r)
    res = {"real": len(real), "dropped": dict(dropped), "outcomes": dict(Counter(r["outcome"] for r in real))}
    if not real:
        return res
    show = spec.get("show") or next(iter(outcomes))
    knobs = [k for k in (spec.get("knobs") or vary) if k in vary]
    cands = [*(spec.get("features") or []), *knobs, *sorted({k for r in real for k in (r.get("earliest") or {})})]
    expl = []
    for f in cands:
        pts = [(x, r["outcome"]) for r in real if (x := _feat(r, f)) is not None]
        if pts:
            expl.append({"by": _fname(f), "n": len(pts), "knob": f in knobs, **_split(pts), "_f": f})
    expl.sort(key=lambda e: (e["wrong"] is None, (e["wrong"] or 0) / e["n"], e["knob"]))
    good = [r for r in real if r["outcome"] == show]
    res["decided_by"] = [{k: v for k, v in e.items() if k not in ("_f", "low", "high")} for e in expl[:4]]
    if not good:
        res["demo"] = None
        res["note"] = f"'{show}' never happens in a real exchange of this sweep"
        return res
    def step(a, b, k):
        return abs(vary[k].index(a["vars"][k]) - vary[k].index(b["vars"][k]))

    # the demo is the forgiving version a coach would show: the winning run whose neighbours (one step of any knob)
    # also win, ties to the middle of the winning region, not an edge cell that works by luck
    by_vars = {json.dumps(r["vars"], sort_keys=True): r for r in runs}

    def margin(r):
        n = w = 0
        for k in knobs:
            i = vary[k].index(r["vars"][k])
            for j in (i - 1, i + 1):
                if 0 <= j < len(vary[k]):
                    m = by_vars.get(json.dumps({**r["vars"], k: vary[k][j]}, sort_keys=True))
                    n += 1
                    w += bool(m and m.get("outcome") == show)
        return w / n if n else 1.0

    mid = {k: st.median(vary[k].index(r["vars"][k]) for r in good) for k in knobs}
    demo = max(good, key=lambda r: (margin(r), -sum(abs(vary[k].index(r["vars"][k]) - mid[k]) for k in knobs)))
    res["demo"] = {**_brief(demo), "neighbours_that_also_work": f"{round(100 * margin(demo))}%"}
    res["works_region"] = {k: sorted({r["vars"][k] for r in good if all(r["vars"][o] == demo["vars"][o]
                                                                           for o in knobs if o != k)}) for k in knobs}

    pairs = []   # the tipper: one knob, one step, from a winning run to a losing one, closest to the demo
    for a in good:
        for b in real:
            if b["outcome"] == show:
                continue
            diff = [k for k in knobs if a["vars"].get(k) != b["vars"].get(k)]
            if len(diff) == 1 and step(a, b, diff[0]) == 1:
                pairs.append((sum(step(a, demo, k) for k in knobs), a, b, diff[0]))
    if pairs:
        _, a, b, k = min(pairs, key=lambda p: p[0])
        res["tipper"] = {"knob": k, "from": a["vars"][k], "to": b["vars"][k],
                         "works": _brief(a), "fails": _brief(b)}
    res["from_demo"] = {}
    for k in knobs:   # each knob alone from the demo
        row = {}
        for v in vary[k]:
            m = next((r for r in runs if r.get("vars") == {**demo["vars"], k: v}), None)
            row[str(v)] = None if m is None else m.get("outcome") or m.get("dropped")
        res["from_demo"][k] = row
    return res


@tool(_obj({
    "chars": {"type": "array", "items": S}, "stage": S, "place": {"type": "array"}, "inputs": {"type": "array"},
    "frames": I, "watch": {"type": "object"}, "values": {"type": "object"}, "compare": {"type": "object"},
    "require": {"type": "array", "items": S}, "vary": {"type": "object"}, "earliest": {"type": "object"},
    "race": {"type": "object"}, "coach": {"type": "object"}, "compact": B, "show_runs": I, "rows": {"type": "array", "items": S}, "every": I, "backend": S},
    ["chars"]),
    """Run a two-fighter scene in the engine (melee-sim-light by default, Dolphin where the sim is not built; backend
'sim' | 'dolphin' picks one; the engine stays up between calls, so a call after the first is milliseconds).
Everything is in the spec: no script or file needed. Spec:
chars ['Sk','Fx'] (p1 = slot 0, p2 = slot 1); stage FD BF YS DL FoD PS, or PS-fire / PS-grass / PS-rock /
PS-water (Stadium held in that transformation, Dolphin only); place [{x,y,facing,percent,jumps_used,
state:'standing'|'crouch'|'shield'|'grabbing'|'airborne'|'jump'|'ledge_hang'|'tumble'|'lying' (the last two on the sim
only; any other state is refused)}, {...}] (facing defaults toward each
other; x defaults -10 / 10). inputs [p1_steps, p2_steps]; a step is {hold:{A:true}, frames:1} or {hold:{StickY:-1},
until:[['self','hitlag','>',0]], max:60}; pads A B X Y Z L R StickX StickY CStickX CStickY TriggerLeft TriggerRight;
condition fields motion frame x y vx vy airborne percent hitlag hitstun shield jumps hitboxes; who self|other|p1|p2;
motion values may be state names (['Catch*']). A fighter with no steps gets no input (a crouch preset stands up: hold
StickY -1). frames: how long to run (default 90). Frames count from 0 = the first frame after placing.
watch {name: ['p2','motion','in',['LandingAirN']]} -> first frame each holds (null = never); a list of conditions = all
on the same frame ([['p2','motion','in',['SpecialLw*']],['p2','hitlag','>',0]] = the shine connected, shield or body);
{after:'shield_hit', when:cond} = the first frame after an earlier watch (e.g. when she leaves GuardSetOff).
values {name: ['p2','frame','land',-1]} -> a field at a watch's frame + offset (a list of watches = the earliest that
fired; 'frame' = animation frame, 'motion' comes back as a name). compare {name: ['ac','<','lc']} -> watch frames
compared, never-fired = never. require ['shield_hit'] drops runs where a listed watch never fired.
vary {k:[0,1,2], d:[20,30]}: every combination; '$k' / '$k+2' anywhere in place/inputs is replaced.
earliest {param:'k', range:[0,40], ok:['p2','motion','in',['Catch*']]}: smallest k for which ok holds on some frame.
race {p1:{param:'g', range:[0,30], ok:[...]}, p2:{param:'s', range:[0,15], ok:[...]}}: each side's earliest k found
with the other side's param set to frames (it never acts), then both at their earliest in one run (the race).
An ok (earliest or race) may be {after:'move_hit', when:cond}: cond on a frame after that watch first fired.
Output: tally (over runs: how often each compare is true / false, and each watch fired) and per run vars, watch,
values, compare, earliest/race ks, plus state sequences and damage frames unless compact:true; show_runs N keeps only
N runs (spread over the sweep; 0 = tally only); rows [fields] (+every N) adds per-frame values. Runs dropped by
require / a failed race or earliest search are counted by reason in tally.dropped.
coach {outcomes:{'shine':'sheik_shined','grab':'fox_grabbed'}, show:'shine', features:['nair_hit_frame',
['land','-','shield_hit']], knobs:['w','d']}: answer like a coach, not a grid. Runs that are not a real exchange are
dropped and only counted by reason (a require watch that never fired, a race side that never succeeds on its own, no
outcome watch fired); each real run's outcome is the outcome watch that fired first. Output coach: decided_by (each
feature / knob / race k ranked by how cleanly one threshold splits the outcomes, e.g. 'shine when >= 13, grab when <=
11', wrong = runs on the wrong side), demo (a 'show' run well inside its side: the setup done right, with sequences),
tipper (one step of one knob from a winning run that flips it, both runs side by side), from_demo (each knob alone from
the demo). Put the attacker's success condition in race ok (the shine connects, not just starts) so whiffs drop out as
not real. With coach, runs and tally are omitted unless show_runs is given.""")
def engine_scene(chars, stage: str = "FD", place=None, inputs=None, frames: int = 90, watch=None, values=None,
                 compare=None, require=None, vary=None, earliest=None, race=None, coach=None,
                 compact: bool = False,
                 show_runs: int | None = None, rows=None,
                 every: int = 1, backend: str | None = None) -> dict:
    if not backend and "-" in stage:          # a Pokemon Stadium form ("PS-grass") exists only on Dolphin
        backend = "dolphin"
    backend = backend or default_backend()
    chars = [code(c) for c in chars]
    if len(chars) != 2:
        raise ValueError("chars: exactly two fighters")
    sc = _scene(chars[0], chars[1], stage, backend)
    vary = vary or {}
    combos = [dict(zip(vary, vals)) for vals in itertools.product(*vary.values())] if vary else [{}]
    if len(combos) > 2000:
        raise ValueError(f"{len(combos)} combinations; keep it under 2000")

    def run(env):
        pl = _subst(place or [{}, {}], env)
        key = json.dumps([chars, stage, backend, pl], sort_keys=True)
        if key not in _PLACED:
            _PLACED[key] = sc.place(p1=pl[0] if pl else None, p2=pl[1] if len(pl) > 1 else None)
        ins = _subst(inputs or [[], []], env)
        return sc.run(_PLACED[key], p1=_steps(ins[0], chars, 0) if ins else None,
                      p2=_steps(ins[1], chars, 1) if len(ins) > 1 else None, n=int(frames))

    def holds(cnd):
        """rows -> whether cnd holds on some frame; cnd {after: watch, when: cond} = on a frame after that watch's
        first (an aerial's own approach jump is no jump away from the grab after it)."""
        if isinstance(cnd, dict):
            first, when = _pred((watch or {})[cnd["after"]], chars), _pred(cnd["when"], chars)

            def f(rws):
                a = next((i for i, r in enumerate(rws) if first(r)), None)
                return a is not None and any(when(r) for r in rws[a + 1:])
            return f
        p = _pred(cnd, chars)
        return lambda rws: any(p(r) for r in rws)

    def search(env, spec):
        ok = holds(spec["ok"])
        lo, hi = spec.get("range", [0, 40])
        for k in range(int(lo), int(hi) + 1):
            rws = run({**env, spec["param"]: k})
            if ok(rws):
                return k, rws
        return None, None

    def finish(res, rws):
        full = _summarize(rws, chars, watch, rows, every)
        _derive(rws, full, chars, values, compare)
        if compact:
            full = {k: v for k, v in full.items() if k in ("watch", "values", "compare", "rows")}
        res.update(full)
        return res

    out = {"chars": chars, "stage": sc.stage, "backend": backend, "runs": []}
    if getattr(sc, "ps", None):
        out["stadium_form"] = sc.ps
    for env in combos:
        if race:
            never = {sp["param"]: int(frames) for sp in race.values()}
            ks = {}
            for sp in race.values():
                other = {p: v for p, v in never.items() if p != sp["param"]}
                ks[sp["param"]] = search({**env, **other}, sp)[0]
            res = {"vars": env, "earliest": ks}
            if all(v is not None for v in ks.values()):
                finish(res, run({**env, **ks}))
            else:
                res["dropped"] = "never works on its own: " + ", ".join(
                    f"{side} {sp['param']}" for side, sp in race.items() if ks[sp["param"]] is None)
        elif earliest:
            k, rws = search(env, earliest)
            res = {"vars": env, earliest["param"]: k, "earliest": {earliest["param"]: k}}
            if rws:
                finish(res, rws)
            else:
                res["dropped"] = f"earliest {earliest['param']} never works"
        else:
            res = finish({"vars": env}, run(env))
        miss = [n for n in (require or []) if (res.get("watch") or {}).get(n) is None]
        if miss and not res.get("dropped"):
            res["dropped"] = "never fired: " + ", ".join(miss)
        out["runs"].append(res)
    every_run = out["runs"]
    coached = _coach(every_run, coach, vary) if coach else None
    out["runs"] = [r for r in every_run if not r.get("dropped")]
    tally: dict = {"runs": len(out["runs"])}
    drops = Counter(r["dropped"] for r in every_run if r.get("dropped"))
    if drops:
        tally["dropped"] = dict(drops)
    for name in (compare or {}):
        c = Counter(str(r.get("compare", {}).get(name)) for r in out["runs"])
        tally[name] = {"true": c.get("True", 0), "false": c.get("False", 0), "neither fired": c.get("None", 0)}
    for name in (values or {}):
        vs = [r.get("values", {}).get(name) for r in out["runs"]]
        nums = sorted(v for v in vs if isinstance(v, (int, float)))
        tally.setdefault("values", {})[name] = (
            {"min": nums[0], "median": st.median(nums), "max": nums[-1], "n": len(nums)} if nums
            else dict(Counter(str(v) for v in vs).most_common(8)))
    for name in (watch or {}):
        tally.setdefault("watch_fired", {})[name] = sum(1 for r in out["runs"]
                                                       if (r.get("watch") or {}).get(name) is not None)
    out = {"tally": tally, **out}
    if coached is not None:
        out = {"coach": coached, **out}
        if show_runs is None:
            out.pop("runs")
            out.pop("tally")
    if show_runs is not None:
        rs = out["runs"]
        out["runs"] = rs[::max(1, len(rs) // show_runs)][:show_runs] if show_runs > 0 else []
    return out


# ---- ledgedash -------------------------------------------------------------------------------------------------------
@tool(_obj({"char": S, "stages": {"type": "array", "items": S}, "grabs": {"type": "array", "items": S},
            "bottoms": {"type": "array", "items": N}, "side": S, "backend": S, "steps": B}, ["char"]),
      """Max GALINT from a plain ledgedash, searched on the engine (ssbm.engine.ledgedash; sim by default, ~1 min for all
six legal stages in parallel, ~6,000 runs each). Use it for any 'how much GALINT / best ledgedash / does this ledge grab
or ECB setup help' question. stages: BF FD YS DL FoD PS (default all);
grabs: how the ledge was caught, 'fall' (default, falling onto it), 'quick' (straight off stage, ECB bottom 0), 'upb'
(the up-B catch with the highest bottom); bottoms: carried ECB bottoms to write at the hang instead (what a setup would
be worth); side left|right. Returns per stage the GALINT, the hang's carried ECB bottom, best inputs (drop with c-stick
on CliffWait's 2nd frame, jump N frames later, drift, airdodge N frames after the jump, angle in degrees below
horizontal, actionable frame), how forgiving the ties are, and the jump-on best; steps=true adds the best run's step
program (engine_scene inputs) for a demo. Regrabs, bonks and other routes onto the ledge are not covered.""")
def ledgedash(char: str, stages=None, grabs=None, bottoms=None, side: str = "left", backend: str | None = None,
              steps: bool = False) -> dict:
    from ..engine.ledgedash import run_all
    c = code(char)
    r = run_all(c, stages, grabs or ["fall"], [float(b) for b in bottoms] if bottoms else [None], side,
                backend or default_backend())
    best_steps = None
    if r["max"]:
        best_steps = r["detail"][r["max"]["stage"]][r["max"]["setup"]].get("steps")
    for rs in r["detail"].values():
        for x in rs.values():
            x.pop("steps", None)
            x.get("hang", {}).pop("states", None)
    if steps and best_steps:
        r["max"]["steps"] = best_steps
    r["backend"] = backend or default_backend()
    return r


# ---- tools that live next to what they wrap -----------------------------------------------------------------------------
# Tools built on modules outside ssbm/mcp live in files named ssbm/<package>/mcp_<topic>.py next to what they wrap, and
# register with the same @tool decorator (from ssbm.mcp.tools import tool). They are found by file name, not imported
# here by name, so this module imports none of them: these are optional plugin modules, a checkout that lacks one
# simply has fewer tools, and a plugin may extend a tool through a hook of its module
# (a source in ssbm.replay.mcp_ledgedash.SOURCES, ssbm.engine.mcp_tightness.REPLAY). A module may define smoke(check)
# for scripts/mcp_smoke.py. PRIVATE_TOOL_MODULES (the old name) lists every such module that loaded.
PRIVATE_TOOL_MODULES: list[str] = []


def _load_private_tools() -> None:
    import importlib
    import sys as _sys
    for f in sorted((ROOT / "ssbm").glob("*/mcp_*.py")):
        if f.parent.name == "mcp":
            continue
        name = f"ssbm.{f.parent.name}.{f.stem}"
        try:
            importlib.import_module(name)
            PRIVATE_TOOL_MODULES.append(name)
        except Exception as e:  # noqa: BLE001 - one broken extra must not take the shared tools down
            print(f"[mcp] tools in {name} not loaded: {type(e).__name__}: {e}", file=_sys.stderr)


def call(name: str, args: dict | None = None):
    if name not in TOOLS:
        raise KeyError(f"unknown tool {name!r}; tools: {', '.join(TOOLS)}")
    try:
        return TOOLS[name]["fn"](**(args or {}))
    except SystemExit as e:
        # the libraries under the tools leave with a message where a command line would (ssbm.replay.corpus: "no
        # replay set 'x'"). In a tool call that ended the MCP server and the app; it is an error like any other.
        raise LookupError(str(e) or "the tool exited") from None


_load_private_tools()
