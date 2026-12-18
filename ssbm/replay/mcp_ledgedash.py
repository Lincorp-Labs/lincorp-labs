"""MCP tool ledgedash_review: real ledgedashes from replay sets - what each achieved, how far from the best possible
from that hang, and why (timing, angle, drop, drift), with an optional engine rebuild. Detection and the engine rebuild
live in ssbm.replay.ledgedashes; this file is only the tool (found by ssbm.mcp.tools by file name).

Other sources of attempts register in SOURCES (name -> {"attempts": fn(rep, last) -> records in ledgedashes' schema,
"inputs": fn(record) -> engine program}); a copy with the in-game lab's log adds 'lab' that way.
"""
from __future__ import annotations

import statistics as st
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from ..mcp.tools import _coach_replay, _obj, code, default_backend, tool
from . import ledgedashes as LD

S, I, N, B = {"type": "string"}, {"type": "integer"}, {"type": "number"}, {"type": "boolean"}
SL = {"anyOf": [S, {"type": "array", "items": S}]}
IL = {"anyOf": [I, {"type": "array", "items": I}]}
MADE = ("made", "made_0")
LANDED = MADE + ("made?",)
SOURCES: dict[str, dict] = {}       # extra attempt sources (see the module docstring)
FEATURES = ["hang", "d2j", "j2a", "angle", "drop", "ff", "jump_x", "drift", "jump_by", "dodge_by", "grab"]


def _pct(k, n):
    return f"{k} ({k / max(1, n):.0%})"


def _dist(vals, hist=True):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    q = lambda p: v[min(len(v) - 1, int(p * len(v)))]
    out = {"n": len(v), "median": st.median(v), "p25": q(.25), "p75": q(.75)}
    if hist and len(set(v)) <= 25:
        out["hist"] = dict(sorted(Counter(v).items()))
    return out


def _refs(char, stages, grab, cached_only=True):
    """Best plain ledgedash per stage from the cache (data/analysis/ledgedash_review); missing ones are computed only
    when cached_only is False (about a minute each on the sim, up to 4 at once)."""
    out = {}
    todo = []
    for s in stages:
        f = LD.REF_DIR / f"best_{char}_{s}_{grab}_left.json"
        if f.exists():
            out[s] = LD.best_reference(char, s, grab)
        elif not cached_only and s in ("BF", "FD", "YS", "DL", "FOD", "PS"):
            todo.append(s)
    if todo:
        with ThreadPoolExecutor(min(4, len(todo))) as ex:
            for s, r in zip(todo, ex.map(lambda s_: LD.best_reference(char, s_, grab, backend=default_backend()), todo)):
                out[s] = r
    return out


def _loss(a, ref):
    """Frame accounting of a made attempt against the best from a hang 1 drop: GALINT = x49C - hang - d2a, so the
    shortfall = (hang - 1) + (d2j - best's) + (j2a - best's) + the rest (air time after the dodge: angle, drift, ECB)."""
    b = ref.get("best") or {}
    if a.get("galint") is None or not b or b.get("airdodge_after_jump") is None:
        return None
    d2a_ref = b["actionable_frame"] - 2          # rows: 1 = CliffWait's first frame, 2 = a hang-1 drop
    loss = ref["galint"] - a["galint"]
    parts = {"hang": a["hang"] - 1, "jump": a["d2j"] - b["jump_after_drop"], "dodge": a["j2a"] - b["airdodge_after_jump"]}
    parts["air"] = (a["d2a"] - d2a_ref) - parts["jump"] - parts["dodge"]
    return loss, parts


def _why_guess(a, low_y):
    """A failed attempt, without the engine: dodged lower than 95% of this set's made attempts on the stage -> timing
    (too early: a dodge 4-9 units below the stage dies at every angle from flat down);
    otherwise angle or drift (high enough that other made ones landed from there). The engine check decides for real."""
    if a.get("d2j") is None or a.get("j2a") is None:
        return "no jump or no dodge"
    if a.get("dodge_y") is None or low_y is None:
        return None
    return "timing (dodged low)" if a["dodge_y"] < low_y else "angle or drift"


def _summary(recs, ref):
    n = len(recs)
    made = [r for r in recs if r["outcome"] == "made"]
    out = {"n": n, "made_with_intangibility": _pct(len(made), n),
           "outcomes": {k: _pct(v, n) for k, v in Counter(r["outcome"] for r in recs).most_common()},
           "galint": _dist([r["galint"] for r in recs if r["outcome"] in MADE]),
           "galint_if_hang1": _dist([r["galint_h1"] for r in recs if r["outcome"] in MADE], hist=False),
           "inputs": {
               "drop": {k: _pct(v, n) for k, v in Counter(r["drop"] for r in recs).most_common(6)},
               "fastfall_before_jump": _pct(sum(bool(r.get("ff")) for r in recs), n),
               "hang": _dist([r["hang"] for r in recs], hist=False),
               "drop_to_jump": _dist([r["d2j"] for r in recs]),
               "jump_to_dodge": _dist([r["j2a"] for r in recs]),
               "angle": _dist([r["angle"] for r in recs], hist=False),
               "neutral_dodge": _pct(sum(r["angle"] is None for r in recs), n),
               "jump_by": {k: _pct(v, n) for k, v in Counter(r.get("jump_by") for r in recs).most_common(4)},
               "dodge_by": {k: _pct(v, n) for k, v in Counter(r.get("dodge_by") for r in recs).most_common(4)},
               "jump_stick_x_toward": _dist([r.get("jump_x") for r in recs], hist=False)}}
    if ref:
        b = ref["best"]
        out["best_possible"] = {"galint": ref["galint"], "jump_after_drop": b["jump_after_drop"],
                                "airdodge_after_jump": b["airdodge_after_jump"], "angle": b["angle_deg_down"],
                                "drift": b["drift"], "hang_grab": ref.get("grab"),
                                "carried_ecb_bottom": ref["hang"]["carried_ecb_bottom"]}
        ls = [x for x in (_loss(r, ref) for r in recs if r["outcome"] in MADE) if x]
        if ls:
            out["shortfall_made"] = {"median_frames": st.median(x[0] for x in ls),
                                     **{k: round(st.median(x[1][k] for x in ls), 2) for k in ("hang", "jump", "dodge", "air")}}
    fails = [r for r in recs if r["outcome"] not in LANDED]
    ys = sorted(r["dodge_y"] for r in recs if r["outcome"] in MADE and r.get("dodge_y") is not None)
    low_y = ys[len(ys) // 20] if len(ys) >= 20 else None
    if fails and low_y is not None:
        out["failures_why_guess"] = {"made_dodge_y_p5": low_y,
                                     **dict(Counter(_why_guess(r, low_y) for r in fails).most_common())}
    return out


def _consistent(recs, min_att, min_gal):
    """Player-games (one port in one game) with min_att+ attempts, all made with intangibility and mean GALINT
    min_gal+, against the poor ones (mean GALINT 2 or less, or under 75% made): their inputs side by side (the
    ledgedash_inputs study's split)."""
    by: dict = {}
    for r in recs:
        by.setdefault((r["_game"], r["_port"]), []).append(r)
    mean = lambda xs: st.mean([x["galint"] or 0 for x in xs])
    good = [xs for xs in by.values() if len(xs) >= min_att and all(x["outcome"] == "made" for x in xs)
            and mean(xs) >= min_gal]
    poor = [xs for xs in by.values() if len(xs) >= min_att and (mean(xs) <= 2 or
                                                                 sum(x["outcome"] == "made" for x in xs) / len(xs) < .75)]

    def prof(G):
        X = [x for xs in G for x in xs]
        if not X:
            return {"player_games": 0}
        n = len(X)
        return {"player_games": len(G), "attempts": n, "galint_mean": round(mean(X), 2),
                "drop": {k: _pct(v, n) for k, v in Counter(x["drop"] for x in X).most_common(4)},
                "timing_d2j_j2a": {f"+{a}/+{b}": _pct(v, n) for (a, b), v in
                                   Counter((x["d2j"], x["j2a"]) for x in X).most_common(5)},
                "angle": _dist([x["angle"] for x in X], hist=False),
                "jump_by": {k: _pct(v, n) for k, v in Counter(x["jump_by"] for x in X).most_common(3)},
                "dodge_by": {k: _pct(v, n) for k, v in Counter(x["dodge_by"] for x in X).most_common(3)},
                "jump_stick_x_toward": _dist([x["jump_x"] for x in X], hist=False),
                "within_game_sd": {"j2a": round(st.median(st.pstdev([x["j2a"] for x in xs]) for xs in G), 2),
                                   "angle": round(st.median(st.pstdev([x["angle"] for x in xs if x["angle"] is not None]
                                                                      or [0]) for xs in G), 1)},
                "example": {k: G[0][0][k] for k in ("_game", "_clock", "_port")}}
    return {"rule": f"{min_att}+ attempts in one game, all made, mean GALINT {min_gal}+", "consistent": prof(good),
            "poor": prof(poor)}


def _quality(r, good_at):
    if r["outcome"] == "made?":
        return None
    if r["outcome"] not in MADE:
        return "fail"
    return "good" if (r["galint"] or 0) >= good_at else "weak"


def _short(r):
    keep = ["stage", "side", "hang", "drop", "ff", "d2j", "jump_x", "j2a", "angle", "dodge_y", "outcome", "galint",
            "galint_h1", "grab", "grab_from", "lab_galint", "lab_grade_suspect", "lab_big", "lab_mode", "_game", "_clock", "_frame", "_port",
            "_rep", "_t"]
    return {k: r[k] for k in keep if k in r and r[k] is not None}


@tool(_obj({"source": S, "char": SL, "vs": SL, "stage": SL, "since": S, "until": S, "me": B, "rep": IL, "last": I,
            "group_by": {"type": "array", "items": S}, "good_galint": I, "consistent": {"type": "object"},
            "check": {"anyOf": [S, {"type": "object"}, {"type": "array", "items": {"type": "object"}}]},
            "check_max": I, "grab": S, "bottom": N, "refs": B, "list": I, "backend": S}, ["source"]),
      """Review REAL ledgedashes (seconds on a replay set, ~1 min with engine checks): every plain ledgedash attempt
(CliffWait -> drop -> double jump -> air dodge) with what it achieved (GALINT = intangible frames on the first
actionable frame on stage; galint_h1 = as if dropped on the earliest frame; or died / regrab / hit / made_0 = landed with
none left), its inputs (hang = CliffWait frames before the drop, drop method c-stick / stick down / away / down-toward,
fast fall before the jump, d2j drop->jump, j2a jump->dodge frames, angle below horizontal toward the stage, jump stick x,
X / Y, L / R) and how the ledge was grabbed (grab: regrab / from stage / offstage, ', up-B'; grab_from = state before the
catch, e.g. Sheik SpecialAirHiStart_1 = Shino stall).
source: a replay set ('ranked/SHEIK_master-master', 'ranked/JIGGLYPUFF_master-master', any set replay_sets lists; 'mine' =
the user's own games, for questions about their own play, me defaults true there) or, where this copy has it, 'lab' (the
in-game lab's logged ledgedash reps; rep = serial(s), last = newest N).
char / vs / since / until filter games; stage: any of the six legal stages (BF FD YS DL
FoD PS, names too), group_by ['stage'] splits by stage (results are per char+stage anyway; the engine runs on each
attempt's own stage). Any character: Jigglypuff's / Kirby's midair jumps (JumpAerialF1-5) count as the jump.
Returns per char+stage: success, GALINT distribution, input distributions, best_possible (the engine's best plain
ledgedash from a fall-grab hang, cached in data/analysis/ledgedash_review; refs:true computes missing stages, ~1 min each),
shortfall_made (median frames lost to hang / jump / dodge timing / air = angle+drift+ECB), failures_why_guess; coach
(what separates good (GALINT >= good_galint, default best-3 or 5) from weak and failed: decided_by, demo and counter with
game + clock); consistent (player-games with 4+ attempts all made and mean GALINT 5+ vs poor ones: drop, timing, angle,
buttons, spread; consistent:{min_attempts, min_galint}); group_by: any attempt fields (e.g. ['grab_from'], ['drop']).
check: engine rebuild on the sim from a hang on the same stage/side (grab 'fall' by default or bottom = a carried ECB
bottom; the replay does not record the real one) replaying the recorded sticks, then varying dodge frame -2..+6 (further back when it was late) x angle
-40..80 (and the jump on the frame after the drop): 'failures' / 'all' (up to check_max, default 6) or
{game, frame} / {rep} / {index} picks; each gives rebuilt outcome, matches_record, best_variant, nearest_fix /
nearest_gain (smallest input change), verdict for a failure (timing = a later/earlier dodge at the played angle fixes it,
angle = another angle at the played frame does) and best_possible. list: return N attempts (default all for lab, 0 else).""")
def ledgedash_review(source: str, char=None, vs=None, stage=None, since=None, until=None, me: bool | None = None,
                     rep=None, last: int | None = None, group_by=None, good_galint: int | None = None,
                     consistent: dict | None = None, check=None, check_max: int = 6, grab: str = "fall",
                     bottom: float | None = None, refs: bool = False, list: int | None = None,  # noqa: A002
                     backend: str | None = None) -> dict:
    t0 = time.time()
    from ..engine.ledgedash import stage_code
    stg = [stage_code(x) for x in ([stage] if isinstance(stage, str) else stage or [])]
    lab = source in SOURCES
    if lab:
        recs = [r for r in SOURCES[source]["attempts"](rep, last) if not stg or r["stage"] in stg]
        for r in recs:
            r["galint_h1"] = r["galint"] + r["hang"] - 1 if r["galint"] else r["galint"]
            if r["outcome"] == "made" and r["galint"] == 0:
                r["outcome"] = "made_0"
            if r.get("lab_grade_suspect"):
                r["outcome"] = "made?"          # landed; the lab's GALINT is not one (see lab_grade_suspect)
    else:
        from . import corpus as C
        chars = [code(c) for c in ([char] if isinstance(char, str) else char or [])] or None
        vss = [code(c) for c in ([vs] if isinstance(vs, str) else vs or [])] or None
        ids = [k for k, v in LD.STAGE_BY_ID.items() if v in stg] or None
        mine = C.me_for(source, me is None or me)
        recs = C.scan(source, LD.detect, char=chars, vs=vss, stage=ids, since=since, until=until,
                      me=mine)
    errs = [r["error"] for r in recs if "error" in r]
    recs = [r for r in recs if "error" not in r]
    for i, r in enumerate(recs):
        r["_i"] = i
    out = {"source": source, "attempts": len(recs)}
    if not lab:
        out["player_games"] = len({(r["_game"], r["_port"]) for r in recs})
    keys = sorted({(r["_char"], r["stage"]) for r in recs if r.get("stage")})
    ref_by = {}
    for c in sorted({k[0] for k in keys}):
        ref_by.update({(c, s): v for s, v in _refs(c, [k[1] for k in keys if k[0] == c], grab, not refs).items()})
    out["by"] = {f"{c} {s}": _summary([r for r in recs if (r["_char"], r["stage"]) == (c, s)], ref_by.get((c, s)))
                 for c, s in keys if lab or sum((r["_char"], r["stage"]) == (c, s) for r in recs) >= 3}
    if len(keys) > 1 and not lab:
        out["all"] = {k: v for k, v in _summary(recs, None).items() if k in ("n", "made_with_intangibility", "galint")}
    if recs and len(recs) >= 20:
        ga = good_galint
        if ga is None:
            bests = [v["galint"] for v in ref_by.values() if v.get("galint")]
            ga = max(1, min(bests) - 3) if bests else 5
        for r in recs:
            r["result"] = _quality(r, ga)
        show, means = "good", f"made with GALINT {ga}+"
        if sum(r["result"] == "good" for r in recs) < 20:     # too few good ones (Puff: real dodges ~6 frames late)
            if sum(r["outcome"] == "made" for r in recs) >= 20:  # any intangibility left vs none / failed
                for r in recs:
                    r["result"] = r["result"] and ("intangible" if r["outcome"] == "made" else "not")
                show, means = "intangible", "landed with any GALINT (too few reached %d)" % ga
            else:
                for r in recs:
                    r["result"] = r["result"] and ("landed" if r["result"] != "fail" else "fail")
                show, means = "landed", "landed on stage (too few reached GALINT %d)" % ga
        out["coach"] = {"show_means": means,
                        **_coach_replay(recs, {"outcome": "result", "show": show, "features": FEATURES})}
        for k in ("demo", "counter"):
            if k in out["coach"]:
                out["coach"][k] = _short({**out["coach"][k], **next(r for r in recs if r["_game"] == out["coach"][k]["_game"]
                                                                    and r["_clock"] == out["coach"][k]["_clock"])})
        for k in ("demo_more", "counter_more"):
            out["coach"].pop(k, None)
        if not lab:
            cs = consistent or {}
            out["consistent"] = _consistent(recs, int(cs.get("min_attempts", 4)), float(cs.get("min_galint", 5)))
    if group_by:
        groups: dict = {}
        for r in recs:
            groups.setdefault(" | ".join(str(r.get(k)) for k in group_by), []).append(r)
        out["groups"] = {}
        for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:15]:
            s = _summary(v, None)
            m = [r for r in v if r["outcome"] in MADE]
            out["groups"][k] = {"n": s["n"], "made_with_intangibility": s["made_with_intangibility"],
                                "outcomes": s["outcomes"], "galint": s["galint"], "galint_if_hang1": s["galint_if_hang1"],
                                "hang": s["inputs"]["hang"], "drop_to_jump": s["inputs"]["drop_to_jump"],
                                "jump_to_dodge": s["inputs"]["jump_to_dodge"], "angle": s["inputs"]["angle"],
                                "top_galint_if_hang1": sorted((r["galint_h1"] for r in m), reverse=True)[:3]}
    if check:
        out["engine"] = _checks(recs, source, check, check_max, grab, bottom, ref_by, backend or default_backend())
    n_list = list if list is not None else (len(recs) if lab else 0)
    if n_list:
        out["list"] = [_short(r) for r in recs[-n_list:]]
    if errs:
        out["errors"] = errs[:5]
    out["seconds"] = round(time.time() - t0, 1)
    return out


def _pick(recs, check, check_max):
    if check == "failures":
        return [r for r in recs if r["outcome"] in ("died", "regrab", "other")][:check_max]   # a hit is not the dash's
    if check == "all":
        return recs[:check_max]
    picks = check if isinstance(check, (list, tuple)) else [check]
    out = []
    for p in picks:
        for r in recs:
            if ("index" in p and r["_i"] == p["index"]) or ("rep" in p and r.get("_rep") == p["rep"]) or (
                    "game" in p and r.get("_game") == p["game"] and ("frame" not in p or r["_frame"] == p["frame"])):
                out.append(r)
    return out[:check_max]


def _checks(recs, source, check, check_max, grab, bottom, ref_by, backend):
    picks = _pick(recs, check, check_max)
    if not picks:
        return {"note": "no attempt matched the check"}
    by_stage: dict = {}
    for r in picks:
        by_stage.setdefault((r["_char"], r["stage"] or "FD"), []).append(r)

    def one(key):
        c, s = key
        sc = LD._new_scene(c, s, backend)
        try:
            res = []
            for r in by_stage[key]:
                prog = SOURCES[source]["inputs"](r) if source in SOURCES else LD.replay_inputs(source, r)
                try:
                    chk = LD.engine_check(r, prog, sc, grab, bottom, ref_by.get(key))
                except Exception as e:  # noqa: BLE001 - one bad rebuild must not lose the others
                    chk = {"error": f"{type(e).__name__}: {e}"}
                res.append({"attempt": _short(r), **chk})
            return res
        finally:
            sc.close()

    with ThreadPoolExecutor(min(4, len(by_stage))) as ex:
        res = [x for rs in ex.map(one, by_stage) for x in rs]
    v = Counter(x.get("verdict") for x in res if x.get("verdict"))
    return {"checked": len(res), "verdicts": dict(v), "matches_record": sum(bool(x.get("matches_record")) for x in res),
            "results": res}


def smoke(check):
    """Fast facts: a slice of master Sheik games detects ledgedashes whose GALINT agrees with the replay's hurtbox
    state; Jigglypuff's ledgedashes (her midair jump is JumpAerialF1) are found too. A checkout without a set skips its
    check (Puff: the ranked Sheik set's Puff games, else the ranked Puff set)."""
    import itertools
    from . import corpus as C

    def games(sets, char, n):
        for name in sets:
            if C.load_index(name):
                gs = list(itertools.islice(C.games(name, char=char, update=False), n))
                if gs:
                    return gs
        return []
    gs = games(["ranked/SHEIK_master-master"], "Sk", 150)
    if not gs:
        check("ledgedash_review Sheik checks (no ranked Sheik set here: skipped)", True)
    else:
        recs = [r for g in gs for r in LD.detect(g)]
        hb = [r["hb_ok"] for r in recs if "hb_ok" in r]
        check("ledgedash_review detects master Sheik ledgedashes", len(recs) > 100, f"{len(recs)} in {len(gs)} games")
        check("ledgedash_review GALINT agrees with the replay hurtbox", hb and all(hb), f"{sum(hb)}/{len(hb)}")
    gs = games(["ranked/SHEIK_master-master", "ranked/JIGGLYPUFF_master-master"], "Pr", 120)
    if not gs:
        check("ledgedash_review Jigglypuff check (no set with Puff games here: skipped)", True)
        return
    pr = [r for g in gs for r in LD.detect(g)]          # Puff's midair jump is JumpAerialF1, not JumpAerialF
    check("ledgedash_review detects Jigglypuff ledgedashes", len(pr) > 50 * len(gs) / 120     # 50 in 120 games
          and all(r.get("hb_ok", True) for r in pr[:40]),
          f"{len(pr)} in {len(gs)} games")
