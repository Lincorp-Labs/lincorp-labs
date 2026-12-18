"""MCP tool shield_episodes: every shield hit in a replay set (shield up -> hits into shield stun -> how they left
shield), counted and rated per exit option in seconds over the frame cache. Detection lives in
ssbm.replay.shield_episodes (pure, corpus-based); this file is only the tool (found by ssbm.mcp.tools by file name).
"""
from __future__ import annotations

import statistics as st
import time
from collections import Counter
from functools import partial

from ..mcp.tools import _coach_replay, _obj, code, tool
from . import shield_episodes as SE

S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
SL = {"anyOf": [S, {"type": "array", "items": S}]}
STAGES = {"bf": 31, "battlefield": 31, "fd": 32, "finaldestination": 32, "final": 32, "ys": 8, "yoshis": 8,
          "yoshisstory": 8, "dl": 28, "dreamland": 28, "dl64": 28, "fod": 2, "fountain": 2, "fountainofdreams": 2,
          "ps": 3, "stadium": 3, "pokemonstadium": 3}
COACH_FEATURES = ["exit", "delay", "opp_busy", "dist", "move", "plat", "shield", "jump_dir"]
KEEP = ["stage", "char", "opp", "hit", "hits", "move", "prev_move", "gap", "plat", "pct", "shield", "dist", "opp_dy",
        "exit", "delay", "via", "jump_dir", "follow", "then", "then_delay", "opp_busy", "race", "race_at", "dmg", "stock",
        "_game", "_clock", "_frame", "_port"]


def _list(v):
    return None if v is None else [v] if isinstance(v, (str, int)) else list(v)


def _stage_ids(stage):
    out = []
    for s in _list(stage) or []:
        if isinstance(s, int) or str(s).isdigit():
            out.append(int(s))
            continue
        k = str(s).lower().replace(" ", "").replace("'", "").replace(".", "")
        if k not in STAGES:
            raise ValueError(f"unknown stage {s!r} (BF FD YS DL FoD PS)")
        out.append(STAGES[k])
    return out or None


def _match(v, pats) -> bool:
    """v against filter values; 'jump*' = prefix, 'none' matches None."""
    if pats is None:
        return True
    for p in pats:
        p = str(p)
        if p.lower() == "none" and v is None:
            return True
        if v is not None and (str(v) == p or (p.endswith("*") and str(v).startswith(p[:-1]))):
            return True
    return False


def _pct(k, n):
    return f"{k / max(1, n):.0%}"


def _med(xs):
    xs = [x for x in xs if x is not None]
    return round(st.median(xs), 1) if xs else None


def _q(xs, p):
    xs = sorted(x for x in xs if x is not None)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None


def _eg(r):
    return f"{r['_game']} {r['_clock']} f{r['_frame']} p{r['_port']}"


def _row(rs, n_all, compact=False):
    n = len(rs)
    gh = [r for r in rs if r["race"] in ("got hit", "trade")]
    ht = [r for r in rs if r["race"] == "hit them"]
    ds = [r["delay"] for r in rs]
    md = _med(ds)
    row = {"n": n, "share": _pct(n, n_all), "delay": md, "delay_iqr": [_q(ds, .25), _q(ds, .75)],
           "opp_busy": _med([r["opp_busy"] for r in rs]), "got_hit": _pct(len(gh), n), "hit_them": _pct(len(ht), n),
           "net": f"{(len(ht) - len(gh)) / max(1, n) * 100:+.0f}",
           "dmg_taken": _med([r.get("dmg") for r in gh]), "dmg_dealt": _med([r.get("dmg") for r in ht])}
    if compact:
        return {k: row[k] for k in ("n", "share", "delay", "got_hit", "hit_them", "net")}
    dirs = Counter(r["jump_dir"] for r in rs if r["jump_dir"])
    if dirs:
        row["dir"] = {k: _pct(v, n) for k, v in dirs.most_common()}
    then = Counter(r["then"] for r in rs if r["then"])
    if then:
        row["then"] = {k: _pct(v, n) for k, v in then.most_common(5)}
    typical = min(rs, key=lambda r: abs(r["delay"] - (md or 0)))
    row["eg"] = _eg(typical)
    return row


def _table(recs, key, min_n, n_all=None, compact=False):
    n_all = n_all or len(recs)
    by: dict = {}
    for r in recs:
        by.setdefault(key(r), []).append(r)
    out, rare = {}, {}
    for k, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        if len(rs) >= min_n:
            out[str(k)] = _row(rs, n_all, compact)
        else:
            rare[str(k)] = len(rs)
    if rare:
        out["(rare)"] = rare
    return out


def _episodes(recs):
    """One record per shield block: its last hit's record, the moves as a string."""
    out, cur = [], []
    for r in recs:
        cur.append(r)
        if r["hit"] == r["hits"]:
            e = dict(r)
            e["string"] = " > ".join(x["move"] for x in cur[-r["hits"]:])
            out.append(e)
            cur = []
    return out


@tool(_obj({"set": S, "compare": S, "char": SL, "vs": SL, "side": S, "me": B, "stage": SL, "since": S, "until": S,
            "on_platform": B, "move": SL, "prev_move": SL, "exit": SL, "hit": S, "per": S, "within": I,
            "group_by": {"type": "array", "items": S}, "min_n": I, "coach": {"anyOf": [B, {"type": "object"}]},
            "list": I}, ["set"]),
      """Shield episodes in real games (seconds per set over the frame cache): every hit on a player's shield, what hit
it, how they left shield, and who was hit first after. set: a replay set ('ranked/SHEIK_master-master',
'ranked/JIGGLYPUFF_master-master', any folder replay_sets lists) | 'mine' (the user's own games, for questions about their own play; me defaults true
there) ; compare: a second set with the same filters. char / vs: the SHIELDER's and the attacker's characters
(side:'attack' = char is the attacker, vs the shielder; with neither, every player in every game is a shielder).
stage: BF FD YS DL FoD PS (names or ids); since / until 'YYYY-MM-DD' (ranked sets carry no dates: they drop out).
One record per hit (per:'episode' = one per shield block: its last hit, `string` = the moves, e.g. 'dair > shine').
Fields: move (the attacker's move on shield: nair fair bair uair dair jab ftilt ... shine laser pill rest; 'projectile'
= hit while he was doing something else), prev_move (previous hit in the same shield: prev_move dair + move shine =
falling aerial into shine), gap, plat (on a platform), pct, shield (HP), dist / opp_dy at the free frame, exit (held: hit
again | held: grabbed | held: hit | held: shield break | shield grab | jump nair/fair/bair/uair/dair | wavedash | jump
airdodge | jump special | jump empty | up-B | up smash (JC) | rest (Puff) | roll in | roll away | spotdodge | shield drop
(through a platform; then = what followed: aerial name, waveland, airdodge, jump, land, fall) | release (GuardOff; then =
next action, then_delay; a jump / spotdodge out of GuardOff counts as that jump / spotdodge with via 'release') |
pushed off), delay (frames from the first free frame to the exit, 0 = frame 1), jump_dir
(toward / away / up, jumps and wavedashes), follow (the aerial / special after a jump), opp_busy (attacker's busy
frames after the shielder's free frame; negative = he was free first; a shine counts as busy until he jumps), race
(within `within` frames, default 45, from the free frame: got hit / hit them / trade / neither, always the shielder's
side; grabs and shield breaks count as hits), race_at, dmg (that punish), stock.
Filters on records: on_platform, move, prev_move, exit (lists; 'jump*' = prefix, 'none' = no previous hit), hit
('first' | 'last' | 'all'). Returns per set: hits, episodes, games, moves on shield, exits = per exit option: n, share,
delay median + IQR, opp_busy, got_hit / hit_them rates, net (hit_them - got_hit points), dmg_taken / dmg_dealt
medians, dir (jumps), then (drops / releases), eg (a typical case: game, clock, frame, port; enough to
find the moment again); groups (group_by any fields, e.g. ['move'], ['prev_move'], ['opp'], ['stage'], ['plat'], each
with its own exit table, min_n default 5). coach:true (or {outcome, show, drop, features}): what separates the times the
shielder got hit from the times they hit first (decided_by, demo, counter with game + clock; default outcome race, show
'got hit', drop ['neither'], features exit delay opp_busy dist move plat shield jump_dir). list: N raw records.
Examples: Sheik vs Falco shine on shield, master Sheiks: {set:'ranked/SHEIK_master-master', char:'Sk', vs:'Fc',
move:'shine'}; jump OOS taxonomy: {set:'public', char:'Sk', exit:'jump*', group_by:['jump_dir']} (and exit:['jump
empty','wavedash'] for the empty ones); Puff platform shield drops: {set:'ranked/JIGGLYPUFF_master-master', char:'Pr',
vs:['Fx','Ms'], on_platform:true}.""")
def shield_episodes(set: str, compare: str | None = None, char=None, vs=None, side: str = "shield",  # noqa: A002
                    me: bool | None = None, stage=None, since=None, until=None, on_platform: bool | None = None,
                    move=None, prev_move=None, exit=None, hit: str = "all", per: str = "hit", within: int = 45,  # noqa: A002
                    group_by=None, min_n: int = 5, coach=None, list: int = 0) -> dict:  # noqa: A002
    from . import corpus as C
    chars = [code(c) for c in _list(char) or []] or None
    vss = [code(c) for c in _list(vs) or []] or None
    if side not in ("shield", "attack"):
        raise ValueError("side: 'shield' or 'attack'")
    stg = _stage_ids(stage)
    result = {}
    for s in [set] + ([compare] if compare else []):
        t0 = time.time()
        mine = C.me_for(s, me is None or me)
        focus, other = chars, vss          # side 'attack': detect() makes the opponent (g.opp) the shielder
        both = not (focus or other or mine)
        opts = {"side": side, "within": within, "both": both}
        recs = C.scan(s, partial(SE.detect, opts=opts), char=focus, vs=other, stage=stg, since=since, until=until,
                      me=mine)
        skipped = sum(1 for r in recs if "skipped" in r)
        errs = [r["error"] for r in recs if "error" in r and "skipped" not in r]
        recs = [r for r in recs if "error" not in r]
        n_games = len({r["_game"] for r in recs})
        if per == "episode":
            recs = _episodes(recs)
        recs = [r for r in recs if (on_platform is None or r["plat"] == on_platform) and _match(r["move"], _list(move))
                and _match(r["prev_move"], _list(prev_move)) and _match(r["exit"], _list(exit))
                and (hit == "all" or (hit == "first" and r["hit"] == 1) or (hit == "last" and r["hit"] == r["hits"]))]
        out = {"hits" if per == "hit" else "episodes": len(recs), "games": len({r["_game"] for r in recs}),
               "games_with_shield_hits": n_games}
        if per == "hit":
            out["episodes"] = sum(r["hit"] == r["hits"] for r in recs)
        out["moves"] = {k: v for k, v in Counter(r.get("string") or r["move"] for r in recs).most_common(12)}
        out["race"] = {k: _pct(v, len(recs)) for k, v in Counter(r["race"] for r in recs).most_common()}
        out["exits"] = _table(recs, lambda r: r["exit"], min_n)
        if group_by:
            groups: dict = {}
            for r in recs:
                groups.setdefault(" | ".join(str(r.get(k)) for k in group_by), []).append(r)
            out["groups"] = {}
            for k, rs in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:12]:
                if len(rs) < min_n:
                    continue
                out["groups"][k] = {"n": len(rs), "share": _pct(len(rs), len(recs)),
                                    "got_hit": _pct(sum(r["race"] in ("got hit", "trade") for r in rs), len(rs)),
                                    "hit_them": _pct(sum(r["race"] == "hit them" for r in rs), len(rs)),
                                    "delay": _med([r["delay"] for r in rs]),
                                    "exits": _table(rs, lambda r: r["exit"], max(min_n, 3), compact=True)}
        if coach:
            spec = {"outcome": "race", "show": "got hit", "drop": ["neither"], "features": COACH_FEATURES,
                    **(coach if isinstance(coach, dict) else {})}
            cr = [{k: r.get(k) for k in KEEP + (["string"] if "string" in r else [])} for r in recs]
            c = _coach_replay(cr, spec)
            for k in ("demo_more", "counter_more"):
                c.pop(k, None)
            out["coach"] = c
        if list:
            out["list"] = [{k: r[k] for k in KEEP if r.get(k) is not None} for r in recs[:list]]
        if errs:
            out["errors"] = errs[:3] + ([f"... {len(errs) - 3} more"] if len(errs) > 3 else [])
        if skipped:
            out["games_skipped_pre_2_0"] = skipped        # recorded before Slippi 2.0: the fields it needs are missing
        out["seconds"] = round(time.time() - t0, 1)
        result[s] = out
    return result


def smoke(check):
    """Fast facts on a slice of public games (or, without them, of the first replay set here): shield hits are found for
    both players, every exit is a known option (no 'other: ...'), races and delays are sane; a Puff slice finds platform
    shield drops."""
    import itertools
    from . import corpus as C
    sets = [s for s in ("public", "dumps", "ranked/JIGGLYPUFF_master-master", "ranked/SHEIK_master-master")
            if C.load_index(s)]
    if not sets:
        check("shield_episodes (no replay set here: skipped)", True)
        return
    recs = []
    for g in itertools.islice((g for g in C.games(sets[0], update=False) if not g.old), 60):
        recs += SE.detect(g, {"both": True})
    other = [r["exit"] for r in recs if r["exit"].startswith("other")]
    check(f"shield_episodes finds shield hits ({sets[0]})", len(recs) > 500, f"{len(recs)} hits in 60 games")
    check("shield_episodes exits are all named options", len(other) <= len(recs) // 100, f"{Counter(other).most_common(3)}")
    check("shield_episodes delays and races sane", bool(recs) and all(r["delay"] >= 0 for r in recs)
          and {r["race"] for r in recs} <= {"got hit", "hit them", "trade", "neither"},
          f"min delay {min((r['delay'] for r in recs), default=None)}")
    pr = []
    for name in ("ranked/JIGGLYPUFF_master-master", "ranked/SHEIK_master-master"):
        if C.load_index(name):
            for g in itertools.islice((g for g in C.games(name, char="Pr", update=False) if not g.old), 80):
                pr += SE.detect(g)
            break
    if not pr:
        check("shield_episodes Puff check (no set with Puff games here: skipped)", True)
        return
    drops = [r for r in pr if r["exit"] == "shield drop" and r["plat"]]
    check("shield_episodes Puff: platform shield drops found", len(drops) >= 5, f"{len(drops)} of {len(pr)} hits")
