"""MCP tool `exchange` (registered on ssbm.mcp.tools by file name; wraps ssbm.analysis.exchange):
attacker move X against defender response Y over spacings, coach-style. Engine work is in exchange.py."""
from __future__ import annotations

from ..mcp.tools import B, N, S, SL, _obj, code, default_backend, tool


class _Exchange:
    """ssbm.analysis.exchange, imported at its first use. The engine modules under it read the decomp when they are
    imported, so importing it here kept this tool from registering on a PC whose setup had not run yet, and a server
    or app started before setup then lacked the tool until it was restarted."""

    def __getattr__(self, name):
        from . import exchange
        return getattr(exchange, name)


E = _Exchange()

NUM_OR_LIST = {"anyOf": [N, {"type": "array", "items": N}]}
TIMING = {"anyOf": [S, N, {"type": "array", "items": N}]}
SPACING = {"anyOf": [N, S, {"type": "array", "items": N}]}
MEASURE = ("d = centres apart at the start (defender at x 0 facing the attacker). adv = defender's first free frame "
           "(a jump, tried every frame) minus the attacker's first shield / jump: + = attacker acts first. punish = the "
           "defender option, pressed on its earliest accepted frame, hits or grabs first against every attacker answer "
           "(shield, jump, jab, spot dodge, and the follow-up when given). Aerials: best timing per spacing shown.")


def _rng(vals: list) -> str | int | float | None:
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    lo, hi = min(vals), max(vals)
    f = lambda x: int(x) if float(x).is_integer() else x
    return f(lo) if lo == hi else f"{f(lo)}..{f(hi)}"


def _row(raw: dict, c: tuple) -> dict:
    r = raw["info"][c]
    out = {"d": c[2], "result": r["result"]}
    if raw["timed"] and c[3] is not None:
        out["t"] = c[3]
    if r.get("when") and raw["how"] in ("sh", "fh"):
        out["when"] = r["when"]
    for k in ("hits", "adv", "kb", "damage", "y"):
        if r.get(k) is not None and not (k == "hits" and r[k] == 1) and not (k == "y" and raw["how"] == "ground"):
            out[k] = r[k]
    if r.get("escape_between_hits"):
        out["free_between_hits"] = True
        out["punish_between_hits"] = r.get("punish_between_hits", [])
    if r.get("crossed_up"):
        out["crossed_up"] = True
    out["punish"] = r.get("punish", [])
    if r.get("then"):
        out["then"] = r["then"]
    return out


def _groups(rows: list[dict]) -> list[dict]:
    """Consecutive spacings with the same result, punishes and follow-up outcome merged into one line."""
    out = []
    for r in rows:
        key = (r["result"], tuple(r.get("punish", [])), (r.get("then") or {}).get("result"), r.get("free_between_hits"),
               r.get("crossed_up"))
        if out and out[-1]["_k"] == key:
            out[-1]["_rows"].append(r)
        else:
            out.append({"_k": key, "_rows": [r]})
    res = []
    for g in out:
        rs = g["_rows"]
        e = {"d": _rng([r["d"] for r in rs]), "result": rs[0]["result"]}
        for k in ("adv", "t", "y", "kb", "damage", "hits"):
            v = _rng([r.get(k) for r in rs])
            if v is not None:
                e[k] = v
        if rs[0].get("when"):
            e["when"] = "/".join(sorted({r["when"] for r in rs if r.get("when")}))
        if rs[0].get("crossed_up"):
            e["crossed_up"] = True
        if rs[0].get("free_between_hits"):
            e["free_between_hits"] = True
            e["punish_between_hits"] = sorted({o for r in rs for o in r.get("punish_between_hits", [])})
        e["punish"] = list(g["_k"][1])
        if rs[0].get("then"):
            e["then"] = rs[0]["then"]["result"]
            gaps = _rng([r["then"].get("gap") for r in rs])
            if gaps is not None:
                e["then_gap"] = gaps
        res.append(e)
    return res


def _say(g: dict) -> str:
    s = f"d {g['d']}: {g['result']}"
    if g.get("adv") is not None:
        s += f", adv {g['adv']}"
    if g.get("kb") is not None:
        s += f", kb {g['kb']}"
    if g.get("crossed_up"):
        s += ", ends behind him"
    if "then" in g:
        s += f"; then {g['then']}" + (f" (defender free {g['then_gap']} f before it)" if g.get("then_gap") is not None else "")
    if g["result"] not in ("whiff", "attacker off the platform"):
        s += "; punished by " + ", ".join(g["punish"]) if g["punish"] else "; nothing punishes"
    if g.get("free_between_hits"):
        s += "; free between hits" + (": " + ", ".join(g["punish_between_hits"]) if g["punish_between_hits"] else "")
    return s


def _demo(raw: dict, c: tuple, attacker: str, defender: str, option: str | None) -> dict:
    """engine_scene spec of one run: the option vs the attacker's shield answer, or the move vs the held response."""
    V = raw["V"][c]
    r = raw["info"][c]
    resp = c[0]
    if option:
        tl = raw["plan"][c][0][option]
        dst = E.d_steps(resp, press_at=raw["press"].get(c), tail=tl, w=r["_opt_w"][option])[0]
        ast = E.a_steps(V, "then" if raw["then_steps"] else "shield", raw["then_steps"], raw["then_w"].get(c, 0))[0]
    else:
        dst = E.d_steps(resp, press_at=raw["press"].get(c))[0]
        ast = (E.a_steps(V, "then", raw["then_steps"], raw["then_w"][c])[0] if c in raw["then_w"]
               else E.a_steps(V, "shield")[0])
    n = (r.get("d_free") or r.get("last") or 30) + 45
    st = E.RESPONSES[resp]["preset"]

    def cap(steps):   # the engine_scene form, every open-ended hold cut to the run length
        return [{**{k: v for k, v in s.items() if k != "pad"}, **({"hold": s["pad"]} if "pad" in s else {}),
                 **({"frames": min(s["frames"], n)} if "frames" in s else {})} for s in steps]
    return {"chars": [attacker, defender], "stage": raw["stage"],
            "place": [{"x": round(raw["x0"] - c[2], 3), "y": raw["y0"], "facing": V.facing, "state": "standing"},
                      {"x": raw["x0"], "y": raw["y0"], "facing": -1, "state": st, "percent": c[1]}],
            "inputs": [cap(ast), cap(dst)], "frames": n, "compact": True,
            "watch": {"defender_hitlag": ["p2", "hitlag", ">", 0], "attacker_hitlag": ["p1", "hitlag", ">", 0],
                      "attacker_grabbed": ["p1", "motion", "in", ["Capture*"]]}}


def summarize(raw: dict, attacker: str, defender: str, demo: bool = True) -> dict:
    info = raw["info"]
    out = {}
    for resp, subs in raw["sub"].items():
        for p in (raw["pcts"][:1] if resp in E.SHIELDS else raw["pcts"]):
            chosen = [c for c in raw["chosen"] if c[0] in subs and c[1] == p]
            by_d: dict = {}
            for c in chosen:          # best_di: the defender's best DI per spacing (least attacker advantage)
                cur = by_d.get(c[2])
                key = lambda x: (-(info[x].get("adv") if info[x].get("adv") is not None else 99), len(info[x].get("punish", [])))
                if cur is None or key(c) > key(cur):
                    by_d[c[2]] = c
            whiffs = sorted({c[2] for c in raw["cells"] if c[0] in subs and c[1] == p} - set(by_d))
            rows = []
            for d in sorted(set(by_d) | set(whiffs)):
                if d in by_d:
                    rw = _row(raw, by_d[d])
                    if resp == "best_di":
                        rw["result"] = f"{rw['result']} ({by_d[d][0]})"
                    rows.append(rw)
                else:
                    rows.append({"d": d, "result": "whiff", "punish": []})
            label = resp if resp in E.SHIELDS or len(raw["pcts"]) == 1 and not p else f"{resp} @ {p:g}%"
            for r in rows:      # cells the attacker could not stand at (off the platform) say so
                c0 = next((c for c in raw["cells"] if c[0] in subs and c[1] == p and c[2] == r["d"]), None)
                if r["result"] == "whiff" and c0 and info.get(c0, {}).get("result") == "attacker off the platform":
                    r["result"] = "attacker off the platform"
            groups = _groups(rows)
            hitting = [r for r in rows if r["result"] not in ("whiff", "attacker off the platform")]
            e: dict = {"connects": _rng([r["d"] for r in hitting]) if hitting else "never",
                       "summary": [_say(g) for g in groups]}
            if resp not in E.SHIELDS:
                e["percent"] = p
            e["by_spacing"] = [{k: v for k, v in g.items()} for g in groups]
            if hitting:
                bc = max((by_d[r["d"]] for r in hitting), key=lambda c: (info[c].get("adv") if info[c].get("adv") is not None else -99,
                                                                       -len(info[c].get("punish", []))))
                e["attacker_best"] = {**_row(raw, bc), "options_that_beat_some_answers": info[bc].get("_partial", {})}
                tips = []
                for a, b2 in zip(groups, groups[1:]):
                    if a["punish"] != b2["punish"] or a["result"] != b2["result"]:
                        da, db = str(a["d"]).split("..")[-1], str(b2["d"]).split("..")[0]
                        tip = f"d {da} -> {db}: {a['result']} -> {b2['result']}" if a["result"] != b2["result"] else f"d {da} -> {db}"
                        if a["punish"] != b2["punish"]:
                            tip += f"; punish {', '.join(a['punish']) or 'none'} -> {', '.join(b2['punish']) or 'none'}"
                        if a.get("adv") is not None and b2.get("adv") is not None and a["adv"] != b2["adv"]:
                            tip += f" (adv {a['adv']} -> {b2['adv']})"
                        tips.append(tip)
                if tips:
                    e["tipper"] = tips[:3]
                if demo:
                    cnt: dict = {}
                    for r in hitting:
                        for o in r.get("punish", []):
                            cnt.setdefault(o, []).append(r["d"])
                    if cnt:
                        o = max(cnt, key=lambda k: len(cnt[k]))
                        ds = cnt[o]
                        dc = by_d[ds[len(ds) // 2]]
                        e["demo"] = {"what": f"{defender} {o} against {attacker}'s {raw['move']} at d {dc[2]}"
                                             + (" (attacker shields after)" if not raw["then_steps"] else " (attacker does the follow-up)"),
                                     "engine_scene": _demo(raw, dc, attacker, defender, o)}
                    else:
                        e["demo"] = {"what": f"{attacker}'s {raw['move']} at d {bc[2]}, nothing punishes",
                                     "engine_scene": _demo(raw, bc, attacker, defender, None)}
            out[label] = e
    return out


@tool(_obj({"attacker": S, "defender": S, "move": S, "how": S, "timing": TIMING, "fastfall": B, "lcancel": B,
            "drift": S, "then": S, "responses": SL, "spacing": SPACING, "percent": NUM_OR_LIST, "stage": S,
            "options": {"type": "array", "items": S}, "backend": S, "demo": B, "platform": S, "x": N},
           ["attacker", "defender", "move"]),
      """How attacker move X goes against defender response Y, in the engine (sim, ~10-60 s; the first call boots 3 engines):
per spacing whether it hits / is shielded / pokes the shield, the frame advantage, crouch-cancel knockback and whether the
defender stays grounded, and which defender options ACTUALLY punish (each run on its earliest frame against every attacker
answer: shield, jump, jab, spot dodge, and the follow-up). Coach-style: grouped spacing ranges, the attacker's best spacing,
what tips it, and a demo as an engine_scene spec. Use it for any 'X on shield / vs crouch cancel / can he punish' question.
move: 'up tilt', 'nair', 'dair', 'shine', 'jab', 'down smash', 'dash attack', 'grab', 'neutral special', ...
how: 'ground' (default for ground moves) | 'sh' (short hop, default for aerials) | 'fh' | Peach floats 'hyperfloat',
'float0' (0.0 float), 'subfloat' (1.6), 'fhfloat' (2.2). timing: aerial frames after leaving the ground (floats: after the
float's 2nd frame), a number, a list, or 'rising' | 'apex' | 'falling' (default: every frame, best kept per spacing).
fastfall (default true; floats: flick in the hit's hitlag), lcancel (default true), drift 'none'|'toward'|'back' (from the
aerial on). then: a follow-up pressed as early as possible after landing ('shine', 'jab', 'grab', 'down smash').
responses (default ['shield']): 'shield', 'powershield', 'cc' (crouch, stick down: crouch cancel + ASDI down), 'stand'
(no input), 'asdi' (standing, down from the hit), 'sdi_away', 'sdi_in', 'di_away', 'di_in', 'best_di' (the defender's best
of the standing ones per spacing). spacing: centres apart at the start, list or 'lo:hi:step' (defaults: ground 2-32,
aerials 0-28, floats 4-40, step 2). percent: the defender's (number or list; matters for cc / standing).
stage: FD (default) BF YS DL FoD PS; platform 'left' | 'right' | 'top' puts the defender on that platform's centre (the
attacker d to its left; spacings past the platform's edge say 'attacker off the platform'; FoD's moving platforms are not
placeable, its main stage is; PS is its base layout), x moves the defender (e.g. near Yoshi's slanted edges).
Any character either side, Jigglypuff included (her out-of-shield set: jump Rest, jump Pound, shield-drop Rest, no up-B).
options: limit the defender options tried (names as in the output).""")
def exchange(attacker: str, defender: str, move: str, how: str | None = None, timing=None, fastfall: bool = True,
             lcancel: bool = True, drift: str = "none", then: str | None = None, responses=None, spacing=None,
             percent=None, stage: str = "FD", options=None, backend: str | None = None, demo: bool = True,
             platform: str | None = None, x: float | None = None) -> dict:
    a, d = code(attacker), code(defender)
    backend = backend or default_backend()
    raw = E.exchange(a, d, move, how, timing, fastfall, lcancel, drift, then, responses, spacing, percent, stage,
                     backend, option_list=options, platform=platform, x=x)
    res = {"attacker": a, "defender": d, "move": raw["move"], "how": raw["how"], "stage": stage, "backend": backend,
           **({"platform": {"which": platform, **raw["platform"]}} if raw["platform"] else {}),
           **({"defender_x": raw["x0"]} if raw["x0"] and not raw["platform"] else {}),
           "settings": {k: v for k, v in (("fastfall", fastfall), ("lcancel", lcancel), ("drift", drift), ("then", then))
                        if raw["how"] != "ground" or k == "then"},
           "measure": MEASURE, "responses": summarize(raw, a, d, demo), "seconds": raw["seconds"]}
    if raw["then_steps"] is None:
        res["settings"].pop("then", None)
    return res


SMOKE_NEEDS = ("sim",)          # scripts/mcp_smoke.py skips smoke() until the sim is built


def smoke(check) -> None:
    """Facts the tool must reproduce (~10 s each on the sim with boot): shield_safety's Fox up tilt on shield (-7 at 17
    units, data/analysis/shield/advantage-Fx.json), Peach's hyperfloat nair vs Fox's crouch cancel (-5
    with the fast fall, clean hit) and on his shield (+2), and a Jigglypuff platform shield drop."""
    r = exchange("Fx", "Fx", "up tilt", spacing=[17], demo=False)
    g = r["responses"]["shield"]["by_spacing"][0]
    check("exchange: Fox up tilt on shield at 17 = -7", g.get("adv") == -7, g)
    r = exchange("Pe", "Fx", "nair", how="hyperfloat", timing=[0], responses=["cc", "shield"], percent=30,
                 spacing=[10], demo=False)
    cc_ = r["responses"]["cc @ 30%"]["by_spacing"][0]
    sh = r["responses"]["shield"]["by_spacing"][0]
    check("exchange: Peach hyperfloat nair (ff) vs CC 30% = -5, shield +2", cc_.get("adv") == -5 and sh.get("adv") == 2,
          {"cc": cc_, "shield": sh})
    # Jigglypuff on Battlefield's left platform: Fox's jab on her shield is punished by shield drop -> Rest (engine
    # replay of the demo, 2026-12-04: Pass on 9, Rest on 10, Fox 28% and launched)
    r = exchange("Fx", "Pr", "jab", stage="BF", platform="left", spacing=[8], demo=False)
    g = r["responses"]["shield"]["by_spacing"][0]
    check("exchange: Puff on BF's platform, shield drop -> Rest punishes Fox's jab", "shield drop, rest" in g["punish"], g)
