"""Edgeguard library from Slippi replays: a game state in, the most similar real edgeguards out, and which option won.

Purpose: take a game state and match it to the known good answers from the most similar states in a library built
from Slippi replays of successful edgeguards. Other state sources could join later through the same sample format.

An episode: the opponent offstage (beyond the edge, or under the stage's floor) within HIT_GAP frames of a hit by the
edgeguarder, until the opponent holds the ledge, stands on the stage, loses the stock, or MAX_EP frames pass. Every
STEP frames of it while the edgeguarder is free (not in damage states), one sample: the state, mirrored so the
opponent's side is +x and positions measured from that edge (ex = x - edge; under the stage ex < 0, y < 0):

  opp    ex, y, vx, vy, percent, jumps left, phase (hitstun / tumble / drift / double jump / up-B startup / up-B /
         side-B / airdodge / helpless / aerial / ledge-adjacent other), up-B used yet
  me     ex, y, airborne, percent, jumps left, on stage or not
  meta   stage, frames since the last hit, opponent character, game, frame, port

and the edgeguarder's next option from that frame (the first commitment within LOOK frames: an aerial by name,
needles, chain, vanish, ledge grab, a ground attack by name, jump off, walk/drop off, "wait" when none), its delay,
whether it hit within OPT_HIT frames of its start, and the episode's outcome (ko / ledge / stage / timeout; "hit back"
when the edgeguarder was hit during it). Episodes whose KO came from the launch itself (the opponent never left
hitstun / tumble offstage) are kept and marked `launch_ko`; the query leaves them out by default.

    python -m ssbm.analysis.eglib build [--source ranked,public,summit] [--attacker Sk] [--limit N] [--workers 6]
    python -m ssbm.analysis.eglib index                    # samples -> index/<opp>.npz, what queries read
    python -m ssbm.analysis.eglib build --attacker Pr --source corpus:ranked/SHEIK_master-master,corpus:dumps,corpus:public
    python -m ssbm.analysis.eglib index --attacker Pr --sources corpus_ranked_SHEIK_master-master,corpus_dumps,corpus_public
        (a corpus:<set> source: that frame-cache set's games with the attacker; Jigglypuff has no ranked folder of her own)
    python -m ssbm.analysis.eglib report [--vs Fx] [--phase "up-B startup"]
    python -m ssbm.analysis.eglib query --slp GAME.slp --frame F [--port P] [--k 60]
    python -m ssbm.analysis.eglib query --state '{"opp":"Fx","stage":31,"o_ex":30,"o_y":-20,...}'
    python -m ssbm.analysis.eglib mine [--vs Ms]           # the user's own edgeguards (config me_code) vs the library

Outputs under data/analysis/eglib/<attacker>/: samples_<source>.jsonl (one line per sample), index/<opp>.npz,
report.md. Positions are the replay's post-frame values, so everything is the engine's own numbers.
"""
from __future__ import annotations

import argparse
import collections
import functools
import json
import math
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..config import DATA, atomic_path, me_code, write_atomic

EDGE = {2: 63.35, 3: 87.75, 8: 56.0, 28: 77.27, 31: 68.4, 32: 85.57}
STAGE = {2: "FoD", 3: "PS", 8: "YS", 28: "DL", 31: "BF", 32: "FD"}
EXT_CODE = {0: "Ca", 1: "Dk", 2: "Fx", 3: "Gw", 4: "Kb", 5: "Kp", 6: "Lk", 7: "Lg", 8: "Mr", 9: "Ms", 10: "Mt", 11: "Ns",
            12: "Pe", 13: "Pk", 14: "Pp", 15: "Pr", 16: "Ss", 17: "Ys", 18: "Zd", 19: "Sk", 20: "Fc", 21: "Cl", 22: "Dr",
            23: "Fe", 24: "Pc", 25: "Gn"}
CODE_EXT = {v: k for k, v in EXT_CODE.items()}
NAME = {"Ca": "Falcon", "Dk": "DK", "Fx": "Fox", "Gw": "G&W", "Kb": "Kirby", "Kp": "Bowser", "Lk": "Link", "Lg": "Luigi",
        "Mr": "Mario", "Ms": "Marth", "Mt": "Mewtwo", "Ns": "Ness", "Pe": "Peach", "Pk": "Pikachu", "Pp": "ICs", "Pr": "Puff",
        "Ss": "Samus", "Ys": "Yoshi", "Zd": "Zelda", "Sk": "Sheik", "Fc": "Falco", "Cl": "YLink", "Dr": "Doc", "Fe": "Roy",
        "Pc": "Pichu", "Gn": "Ganon"}
HIT_GAP, MAX_EP, STEP, LOOK, OPT_HIT = 180, 600, 3, 45, 40
ME = me_code()                    # the user's own connect code (local.toml me_code / SSBM_ME), or None
OUT = DATA / "analysis" / "eglib"
ROOT = Path(__file__).resolve().parents[2]
PHASES = ["hitstun", "tumble", "drift", "double jump", "aerial", "airdodge", "up-B startup", "up-B", "side-B", "special",
          "helpless", "other"]
AERIAL = {"AttackAirN": "nair", "AttackAirF": "fair", "AttackAirB": "bair", "AttackAirHi": "uair", "AttackAirLw": "dair"}
GROUND = {"AttackS3": "ftilt", "AttackS3Hi": "ftilt", "AttackS3Lw": "ftilt", "AttackS3S": "ftilt", "AttackLw3": "dtilt",
          "AttackHi3": "utilt", "AttackS4": "fsmash", "AttackS4S": "fsmash", "AttackS4Hi": "fsmash", "AttackS4Lw": "fsmash",
          "AttackLw4": "dsmash", "AttackHi4": "usmash", "AttackDash": "dash attack", "Attack11": "jab", "Attack12": "jab",
          "Attack13": "jab", "Attack100Start": "jab", "Attack100Loop": "jab"}


@functools.lru_cache(maxsize=32)
def _names(code):
    """Motion state names: the common ones plus the character's own, through the one table that resolves clones
    (ssbm.replay.corpus.state_names). The hand-kept clone list here lacked Young Link and Dr. Mario, whose special
    states then had no names (and so no up-B phase) until 2026-12-18. code None: the common states alone."""
    from .. import decomp
    from ..replay.corpus import state_names
    if code:
        return state_names(code)
    return {v: k.removeprefix("ftCo_MS_") for k, v in decomp.common_motion_states().items() if not k.endswith("_Count")}


def opp_phase(n: str) -> str:
    if n.startswith("DamageFall"): return "tumble"
    if n.startswith("Damage"): return "hitstun"
    if n.startswith("JumpAerial") or n.startswith("Float"): return "double jump"
    if n.startswith(("AttackAir", "LandingAir")): return "aerial"
    if n == "EscapeAir": return "airdodge"
    if n.startswith("FallSpecial"): return "helpless"
    if n.startswith("Fall") or n.startswith("Jump"): return "drift"
    if n.startswith("Special"):
        if "Hi" in n:
            return "up-B startup" if ("Hold" in n or "Start" in n) else "up-B"
        if n.startswith(("SpecialS", "SpecialAirS")): return "side-B"
        return "special"
    return "other"


def my_option(n: str) -> str | None:
    """The edgeguarder's commitment named by its first state; None for movement / waiting."""
    if n in AERIAL: return AERIAL[n]
    if n in GROUND: return GROUND[n]
    if n.startswith("Cliff"): return "ledge grab" if n == "CliffCatch" else None
    if n.startswith(("SpecialN", "SpecialAirN")): return "needles"
    if n.startswith(("SpecialS", "SpecialAirS")): return "chain"
    if n.startswith(("SpecialHi", "SpecialAirHi")): return "vanish"
    if n.startswith(("SpecialLw", "SpecialAirLw")): return "transform"
    if n.startswith(("Catch",)): return "grab"
    if n == "EscapeAir": return "airdodge"
    return None


SKIPPED = "pre-2.0"                  # _game's answer for a replay recorded before Slippi 2.0.0


def _game(args):
    """All samples of one replay file for the edgeguarder character `att` (ext id); mode 'mine' = the user's port only."""
    path, att, mode = args
    from ..replay import slp
    try:
        r = slp.parse(str(path))
    except Exception:
        return []
    if tuple(r.version) < (2, 0, 0):      # no airborne / jumps fields before Slippi 2.0: counted by build(), not raised
        return SKIPPED
    if r.stage not in EDGE:
        return []
    hum = [p for p in r.players if p["type"] == 0]
    if len(hum) != 2:
        return []
    ext = {p["port"]: p["ext_character"] for p in hum}
    if mode == "mine":
        ports = [p["port"] for p in hum if p.get("connect_code") == ME and ext[p["port"]] == att]
    else:
        ports = [p for p in ext if ext[p] == att]
    if not ports:
        return []
    edge = EDGE[r.stage]
    fr = [i for i in sorted(r.frames) if i >= 0]
    out = []
    for me in ports:
        op = next(p for p in ext if p != me)
        oc = EXT_CODE.get(ext[op], str(ext[op]))
        on, mn = _names(oc), _names(EXT_CODE.get(att))
        rows = []
        for i in fr:
            f = r.frames[i]
            m, o = f.post.get(me), f.post.get(op)
            if m and o:
                rows.append((i, m, o))
        out += _episodes(rows, edge, r.stage, oc, on, mn, me, str(path))
    return out


def _episodes(rows, edge, stage, oc, on, mn, me, path):
    samples = []
    last_hit = -10 ** 6
    ep = None
    pct_o = pct_m = None
    stk_o = None
    n = len(rows)
    for k, (i, m, o) in enumerate(rows):
        hit_now = pct_o is not None and o["percent"] is not None and o["percent"] > pct_o + 0.5 and o.get("last_hit_by") == me
        if hit_now:
            last_hit = i
        pct_o = o["percent"]
        onm = on.get(o["action_state"], str(o["action_state"]))
        off = (abs(o["x"]) > edge + 2 or o["y"] < -8) and not onm.startswith(("Cliff", "Dead", "Rebirth")) and o["action_state"] > 10
        if ep is None and off and i - last_hit <= HIT_GAP:
            ep = dict(game=path, port=me, opp=oc, stage=stage, t0=i, k0=k, side=1 if o["x"] >= 0 else -1, pct0=o["percent"],
                      left_stun=False, hit_back=False, upb=False, samples=[], hits=0)
            stk_o = o["stocks"]; pct_m = m["percent"]
        if ep is None:
            continue
        s = ep["side"]
        ph = opp_phase(onm)
        dying = o["stocks"] < stk_o or onm.startswith(("Dead", "Rebirth")) or o["action_state"] <= 10
        if not dying and ph not in ("hitstun", "tumble"):
            ep["left_stun"] = True
        if ph in ("up-B startup", "up-B", "helpless"):
            ep["upb"] = True
        if hit_now:
            ep["hits"] += 1
        if m["percent"] is not None and pct_m is not None and m["percent"] > pct_m + 0.5:
            ep["hit_back"] = True
        pct_m = m["percent"]
        end = None
        if dying:
            end = "ko"
        elif onm.startswith("Cliff"):
            end = "ledge"
        elif not o["airborne"] and abs(o["x"]) < edge and o["y"] > -5:
            end = "stage"
        elif i - ep["t0"] > MAX_EP:
            end = "timeout"
        mnm = mn.get(m["action_state"], str(m["action_state"]))
        if end is None and (i - ep["t0"]) % STEP == 0 and not mnm.startswith(("Damage", "Dead", "Rebirth")):
            # the edgeguarder's next commitment within LOOK frames
            opt, dly, at = "wait", None, None
            for j in range(k + 1, min(n, k + 1 + LOOK)):
                jn = mn.get(rows[j][1]["action_state"], str(rows[j][1]["action_state"]))
                pj = mn.get(rows[j - 1][1]["action_state"], "")
                c = my_option(jn)
                if c and jn != pj:
                    opt, dly, at = c, rows[j][0] - i, j
                    break
                jm = rows[j][1]
                if abs(jm["x"]) > edge and jm["airborne"] and abs(rows[j - 1][1]["x"]) <= edge:
                    opt, dly, at = ("jump off" if jn.startswith(("Jump", "KneeBend")) else "drop off"), rows[j][0] - i, j
                    break
            hit = False
            if at is not None:
                p0 = rows[at][2]["percent"]
                for j in range(at, min(n, at + OPT_HIT)):
                    if rows[j][2]["percent"] > p0 + 0.5 and rows[j][2].get("last_hit_by") == me:
                        hit = True; break
                    p0 = rows[j][2]["percent"]
            ep["samples"].append(dict(
                f=i, since=min(i - last_hit, 600),
                o_ex=round(o["x"] * s - edge, 1), o_y=round(o["y"], 1),
                o_vx=round(((o.get("self_air_vx") or 0) + (o.get("kb_vx") or 0)) * s, 2),
                o_vy=round((o.get("self_vy") or 0) + (o.get("kb_vy") or 0), 2),
                o_pct=round(o["percent"], 1), o_jumps=o.get("jumps_remaining"), o_phase=ph, o_state=onm, o_upb=ep["upb"],
                m_ex=round(m["x"] * s - edge, 1), m_y=round(m["y"], 1), m_air=bool(m["airborne"]),
                m_pct=round(m["percent"], 1), m_jumps=m.get("jumps_remaining"), m_state=mnm,
                opt=opt, dly=dly, hit=hit))
        if end:
            ep.update(end=end, t1=i, launch_ko=(end == "ko" and not ep["left_stun"]))
            for smp in ep["samples"]:
                smp.update(game=path, port=me, opp=oc, stage=stage, t0=ep["t0"], end=end, launch_ko=ep["launch_ko"],
                           hit_back=ep["hit_back"], ep_hits=ep["hits"])
                samples.append(smp)
            ep = None
    return samples


def _paths(source: str, att_code: str):
    if source == "ranked":
        from ..replay.ranked import FOLDER       # the dataset's folder names (CPTFALCON, JIGGLYPUFF, ...), not ours
        return sorted((ROOT / "data/replays/ranked").glob(f"{FOLDER.get(att_code, att_code.upper())}_*/*.slp"))
    if source == "public":
        return sorted(p for d in (ROOT / "data/replays/public").glob("*") if d.is_dir() for p in d.glob("*.slp"))
    if source == "summit":
        return sorted((ROOT / "data/replays/dumps").rglob("*.slp"))
    if source == "mine":
        from ..config import slippi_replay_dir
        return sorted(slippi_replay_dir().rglob("*.slp"))
    if source.startswith("dir:"):
        return sorted(Path(source[4:]).rglob("*.slp"))
    if source.startswith("corpus:"):
        # a replay frame-cache set (ssbm.replay.corpus): only its games with the attacker, from the cache's index
        # (Jigglypuff's games sit in the Sheik ranked folder and the dumps); reference sets only
        from ..replay import corpus as C
        name = source[7:]
        if name == "mine":
            raise SystemExit("corpus:mine: the library is built from reference sets only (public, ranked, tournament)")
        return sorted({Path(g.path) for g in C.games(name, char=att_code, update=False)})
    raise SystemExit(f"unknown source {source}")


def build(sources, att_code, limit=None, workers=6):
    att = CODE_EXT[att_code]
    d = OUT / att_code; d.mkdir(parents=True, exist_ok=True)
    for src in sources:
        ps = _paths(src, att_code)
        if src == "public":       # only games with the attacker: the folder names carry both characters
            key = {"Sk": "ZELDA_SHEIK"}.get(att_code, NAME[att_code].upper())
            ps = [p for p in ps if key in p.parent.name]
        if limit: ps = ps[:limit]
        name = src.replace(":", "_").replace("/", "_").replace("\\", "_")[:40]
        n = skipped = 0
        # whole or not at all: index() reads every line, and a stopped build used to leave half a source behind
        with atomic_path(d / f"samples_{name}.jsonl") as tmp, open(tmp, "w") as fh, ProcessPoolExecutor(workers) as ex:
            for g, rows in enumerate(ex.map(_game, [(p, att, "mine" if src == "mine" else "ref") for p in ps], chunksize=4)):
                if rows == SKIPPED:
                    skipped += 1
                    continue
                for s in rows:
                    fh.write(json.dumps(s) + "\n"); n += 1
                if g % 1000 == 0:
                    print(f"{src}: {g}/{len(ps)} games, {n} samples", flush=True)
        print(f"{src}: {len(ps)} games, {n} samples" + (f", {skipped} pre-2.0 games skipped" if skipped else "")
              + f" -> {d / f'samples_{name}.jsonl'}", flush=True)


# ---------------------------------------------------------------- index and matching

NUM = ["o_ex", "o_y", "o_vx", "o_vy", "o_pct", "m_ex", "m_y", "since"]
W = dict(o_ex=1 / 8, o_y=1 / 8, o_vx=1 / 0.6, o_vy=1 / 0.6, o_pct=1 / 25, m_ex=1 / 12, m_y=1 / 12, since=1 / 60)
CAT = dict(o_phase=2.5, o_jumps=1.5, o_upb=1.5, m_air=1.0, stage=0.7)
ENDS = ["ko", "ledge", "stage", "timeout"]
SOURCES = ("ranked", "public", "summit")
PRIOR, MIN_BEST = 5, 3


def opt_label(s):
    """The edgeguarder's airdodge from the stage is a wavedash, not an edgeguard option of its own."""
    return "wavedash" if s["opt"] == "airdodge" and s["m_ex"] < 0 and not s["m_air"] else s["opt"]


def index(att_code, sources=SOURCES):
    """samples_<src>.jsonl -> index/<opp>.npz (columns) + index/meta.json (games, options, sources): what a query
    reads, seconds instead of minutes."""
    import array
    import numpy as np
    d = OUT / att_code; idx = d / "index"; idx.mkdir(exist_ok=True)
    games, gid, opts, oid = [], {}, [], {}
    cols = collections.defaultdict(lambda: collections.defaultdict(lambda: array.array("f")))
    icol = collections.defaultdict(lambda: collections.defaultdict(lambda: array.array("i")))
    n = 0
    for si, src in enumerate(sources):
        f = d / f"samples_{src}.jsonl"
        if not f.exists(): continue
        for line in open(f):
            s = json.loads(line)
            c, ic = cols[s["opp"]], icol[s["opp"]]
            for k in NUM: c[k].append(s[k])
            g = s["game"]
            if g not in gid: gid[g] = len(games); games.append(g)
            o = opt_label(s)
            if o not in oid: oid[o] = len(opts); opts.append(o)
            for k, v in (("game", gid[g]), ("port", s["port"]), ("f", s["f"]), ("t0", s["t0"]), ("opt", oid[o]),
                         ("dly", -1 if s["dly"] is None else s["dly"]), ("hit", int(s["hit"])), ("end", ENDS.index(s["end"])),
                         ("back", int(s["hit_back"])), ("launch", int(s["launch_ko"])), ("src", si),
                         ("o_phase", PHASES.index(s["o_phase"])), ("o_jumps", -1 if s["o_jumps"] is None else s["o_jumps"]),
                         ("o_upb", int(s["o_upb"])), ("m_air", int(s["m_air"])), ("stage", s["stage"])):
                ic[k].append(v)
            n += 1
            if n % 1000000 == 0: print(f"{n} samples indexed", flush=True)
    for oc in cols:
        with atomic_path(idx / f"{oc}.npz") as tmp, open(tmp, "wb") as fh:
            np.savez(fh, **{k: np.frombuffer(v, dtype=np.float32) for k, v in cols[oc].items()},
                     **{k: np.frombuffer(v, dtype=np.int32) for k, v in icol[oc].items()})
    write_atomic((idx / "meta.json"), json.dumps(dict(games=games, opts=opts, sources=list(sources))))
    print(f"{n} samples, {len(cols)} opponents -> {idx}")


class Lib:
    """The index, one opponent loaded on first use (launch-only KOs left out)."""

    def __init__(self, att_code):
        self.dir = OUT / att_code / "index"
        self.meta = json.loads((self.dir / "meta.json").read_text(encoding="utf-8"))
        self._by = {}

    def opp(self, oc):
        import numpy as np
        if oc not in self._by:
            f = self.dir / f"{oc}.npz"
            if not f.exists():
                self._by[oc] = None
            else:
                z = dict(np.load(f))
                keep = z["launch"] == 0
                z = {k: v[keep] for k, v in z.items()}
                z["X"] = np.stack([z[k] * W[k] for k in NUM], 1).astype(np.float32)
                self._by[oc] = z
        return self._by[oc]


def _qcat(q, k):
    if k == "o_phase": return PHASES.index(q[k])
    if k == "o_jumps": return -1 if q[k] is None else int(q[k])
    return int(q[k])


def neighbours(lib, q, k=60):
    """The k nearest library samples to state q, one per edgeguard (its closest sample): (columns, rows, distances)."""
    import numpy as np
    z = lib.opp(q["opp"])
    if z is None: return z, [], []
    d2 = ((z["X"] - np.array([q[c] * W[c] for c in NUM], dtype=np.float32)) ** 2).sum(1)
    for c, w in CAT.items():
        d2 += (w ** 2) * (z[c] != _qcat(q, c))
    m = min(len(d2) - 1, k * 40)
    cand = np.argpartition(d2, m)[:m + 1]
    cand = cand[np.argsort(d2[cand])]
    seen, rows = set(), []
    for j in cand:
        e = (int(z["game"][j]), int(z["port"][j]), int(z["t0"][j]))
        if e in seen: continue
        seen.add(e); rows.append(int(j))
        if len(rows) >= k: break
    return z, rows, [float(math.sqrt(d2[j])) for j in rows]


def summarize(lib, z, rows):
    """Per option among the neighbours: count, hit rate, KO rate (the edgeguard ended in a KO), hit back, delay."""
    by = collections.defaultdict(list)
    for j in rows: by[lib.meta["opts"][z["opt"][j]]].append(j)
    out = []
    for o, js in by.items():
        dl = sorted(int(z["dly"][j]) for j in js if z["dly"][j] >= 0)
        out.append(dict(opt=o, n=len(js), hit=sum(int(z["hit"][j]) for j in js) / len(js),
                        ko=sum(int(z["end"][j] == 0) for j in js) / len(js), back=sum(int(z["back"][j]) for j in js) / len(js),
                        kohit=sum(int(z["end"][j] == 0 and z["hit"][j] == 1) for j in js) / len(js),
                        dly=dl[len(dl) // 2] if dl else None))
    # credited KO (kohit): the option hit within OPT_HIT frames and the stock fell. Plain KO also counts recoveries that
    # fail on their own (a Marth up-B short of the ledge dies whatever Sheik throws), which credited needles and waiting
    # for doomed recoveries (seen in the first demo clips, 2026-11-16). Shrunk toward the neighbourhood's own rate.
    base = sum(r["kohit"] * r["n"] for r in out) / max(1, sum(r["n"] for r in out))
    for r in out:
        r["score"] = (r["kohit"] * r["n"] + base * PRIOR) / (r["n"] + PRIOR)
    out.sort(key=lambda r: (r["n"] < MIN_BEST, -r["score"]))
    return out


def state_from_slp(path, frame, port=None, att_code="Sk"):
    """The query state of a replay frame, measured like a library sample. `port`: the edgeguarder's; default the
    port playing the attacker character."""
    from ..replay import slp
    r = slp.parse(str(path))
    ext = {p["port"]: p["ext_character"] for p in r.players if p["type"] == 0}
    me = port if port is not None else next(p for p in ext if ext[p] == CODE_EXT[att_code])
    op = next(p for p in ext if p != me)
    oc = EXT_CODE[ext[op]]
    m, o = r.frames[frame].post[me], r.frames[frame].post[op]
    edge = EDGE[r.stage]; s = 1 if o["x"] >= 0 else -1
    nm = _names(oc)
    on = nm.get(o["action_state"], str(o["action_state"]))
    last = max((i for i in range(max(0, frame - 600), frame + 1) if i in r.frames and i - 1 in r.frames
                and r.frames[i].post[op]["percent"] > r.frames[i - 1].post[op]["percent"] + 0.5), default=frame - 600)
    upb = any(opp_phase(nm.get(r.frames[i].post[op]["action_state"], "")) in ("up-B startup", "up-B", "helpless")
              for i in range(last, frame + 1) if i in r.frames)
    return dict(opp=oc, stage=r.stage, since=min(frame - last, 600), o_ex=o["x"] * s - edge, o_y=o["y"],
                o_vx=((o.get("self_air_vx") or 0) + (o.get("kb_vx") or 0)) * s, o_vy=(o.get("self_vy") or 0) + (o.get("kb_vy") or 0),
                o_pct=o["percent"], o_jumps=o.get("jumps_remaining"), o_phase=opp_phase(on), o_state=on, o_upb=upb,
                m_ex=m["x"] * s - edge, m_y=m["y"], m_air=bool(m["airborne"]), m_pct=m["percent"], m_jumps=m.get("jumps_remaining"))


def describe(q):
    where = "under the stage" if q["o_ex"] < 0 else f"{q['o_ex']:.0f} out"
    me = "on stage" if q["m_ex"] < 0 and not q["m_air"] else ("offstage" if q["m_ex"] > 0 else "in the air over the stage")
    return (f"{NAME.get(q['opp'], q['opp'])} at {q['o_pct']:.0f}% on {STAGE.get(q['stage'], q['stage'])}, {where} and "
            f"{q['o_y']:.0f} high, {q['o_phase']} ({q.get('o_state', '?')}), jumps {q['o_jumps']}, up-B used {q['o_upb']}; "
            f"you {me} ({q['m_ex']:.0f}, {q['m_y']:.0f}), {q['since']} frames since the hit")


def query(q, lib, k=60):
    z, rows, ds = neighbours(lib, q, k)
    if not rows: return dict(state=q, n=0, options=[], best=None, examples=[], dist=None)
    opts = summarize(lib, z, rows)
    best = opts[0]["opt"]
    ex = [(d, j) for d, j in zip(ds, rows) if lib.meta["opts"][z["opt"][j]] == best and z["end"][j] == 0 and z["hit"][j] == 1][:3]
    return dict(state=q, n=len(rows), dist=[round(ds[0], 2), round(ds[-1], 2)], options=opts, best=best,
                examples=[dict(game=lib.meta["games"][z["game"][j]], port=int(z["port"][j]), f=int(z["f"][j]), t0=int(z["t0"][j]),
                               src=lib.meta["sources"][z["src"][j]], d=round(d, 2), opt=best, dly=int(z["dly"][j]),
                               pct=float(z["o_pct"][j])) for d, j in ex])


def print_query(res):
    print(describe(res["state"]))
    print(f"{res['n']} nearest edgeguards (distance {res['dist']}):")
    print(f"  {'option':12s} {'n':>4s} {'hit':>5s} {'hit+KO':>6s} {'KO':>5s} {'hit back':>8s} {'delay':>6s}")
    for r in res["options"]:
        print(f"  {r['opt']:12s} {r['n']:4d} {r['hit']:5.0%} {r['kohit']:6.0%} {r['ko']:5.0%} {r['back']:8.0%} {str(r['dly']):>6s}")
    for e in res["examples"]:
        print(f"  watch: {Path(e['game']).name} frame {e['f']} (port {e['port'] + 1}, {e['src']}): {e['opt']} {e['dly']}f later, KO")


def report(att_code, vs=None, phase=None):
    import numpy as np
    lib = Lib(att_code)
    L = [f"# {NAME[att_code]} edgeguard library", "",
         "Associations, not causes: KO = the edgeguard ended in a KO after a sample where the next option was this one. "
         "Edgeguards whose KO came from the launch alone are left out.", ""]
    for f in sorted(lib.dir.glob("*.npz"), key=lambda f: -f.stat().st_size):
        oc = f.stem
        if vs and oc != vs: continue
        z = lib.opp(oc)
        ep = {}
        for g, p, t, e in zip(z["game"].tolist(), z["port"].tolist(), z["t0"].tolist(), z["end"].tolist()): ep[(g, p, t)] = e
        if len(ep) < 200: continue
        c = collections.Counter(ep.values()); ne = len(ep)
        L += [f"## vs {NAME.get(oc, oc)}: {ne} edgeguards, KO {c[0] / ne:.0%}, ledge {c[1] / ne:.0%}, stage {c[2] / ne:.0%}", "",
              "| Their phase | Option | Samples | Hit | KO | Hit back | Median delay |", "|---|---|---|---|---|---|---|"]
        for pi, ph in enumerate(PHASES):
            if phase and ph != phase: continue
            sel = z["o_phase"] == pi
            if sel.sum() < 300: continue
            for o, n in collections.Counter(z["opt"][sel].tolist()).most_common(6):
                m = sel & (z["opt"] == o)
                dl = z["dly"][m]; dl = dl[dl >= 0]
                L.append(f"| {ph} | {lib.meta['opts'][o]} | {n} | {z['hit'][m].mean():.0%} | {(z['end'][m] == 0).mean():.0%} | "
                         f"{z['back'][m].mean():.0%} | {int(np.median(dl)) if len(dl) else '-'} |")
        L.append("")
    out = OUT / att_code / "report.md"
    write_atomic(out, "\n".join(L))
    print("\n".join(L[:70]))
    print(f"-> {out}")


def mine(att_code, vs=None, k=60, every=30):
    """The user's own edgeguard samples (samples_mine.jsonl, built with --source mine) against the library: per state
    the library's best option and theirs, both with the neighbours' KO rates; summarized by opponent and phase."""
    lib = Lib(att_code)
    rows = [json.loads(l) for l in open(OUT / att_code / "samples_mine.jsonl")]
    rows = [s for s in rows if not s["launch_ko"] and (not vs or s["opp"] == vs) and (s["f"] - s["t0"]) % every == 0]
    agg = collections.defaultdict(lambda: [0, 0.0, 0.0, 0, collections.Counter(), collections.Counter()])
    detail = []
    for s in rows:
        # held out: the best option is chosen on half of 2k neighbours and scored on the other half, so the best of
        # several noisy rates is not reported as its own proof (winner's curse); the user's option is scored on that half too
        z, nb, _ = neighbours(lib, s, 2 * k)
        if len(nb) < 20: continue
        pick, judge = summarize(lib, z, nb[0::2]), {r["opt"]: r for r in summarize(lib, z, nb[1::2])}
        o = opt_label(s)
        cand = next((r["opt"] for r in pick if r["opt"] in judge), None)
        if cand is None: continue
        best = dict(judge[cand]); sm = judge
        exs = [j for j in nb if lib.meta["opts"][z["opt"][j]] == cand and z["end"][j] == 0 and z["hit"][j] == 1][:3]
        res = dict(examples=[dict(game=lib.meta["games"][z["game"][j]], port=int(z["port"][j]), f=int(z["f"][j]),
                                  t0=int(z["t0"][j]), src=lib.meta["sources"][z["src"][j]], opt=cand, dly=int(z["dly"][j]),
                                  pct=float(z["o_pct"][j])) for j in exs])
        a = agg[(s["opp"], s["o_phase"])]
        a[0] += 1; a[1] += best["kohit"]; a[2] += sm[o]["kohit"] if o in sm else 0.0
        a[3] += s["end"] == "ko" and s["hit"]; a[4][o] += 1; a[5][best["opt"]] += 1
        detail.append(dict(game=s["game"], f=s["f"], t0=s["t0"], port=s["port"], opp=s["opp"], phase=s["o_phase"], yours=o,
                           end=s["end"], your_ko=sm[o]["kohit"] if o in sm else None, best=best["opt"], best_ko=best["kohit"],
                           best_n=best["n"], examples=res["examples"]))
    L = [f"# Your {NAME[att_code]} edgeguards vs the library", "",
         f"Per state (one every {every} frames of each of your edgeguards): the {k} nearest real edgeguards; the KO rate of "
         "the option you took and of the best option, both scored on held-out neighbours (the best is chosen on the other half of "
         "2k neighbours, KO rate shrunk toward the neighbourhood's rate, 3+ cases), so the best column is not inflated by picking.", "",
         "KO here is credited: the option hit and the stock fell. Your KO = your own option hit and you took the stock.", "",
         "| Opponent, their phase | States | Your KO | Library KO, your option | Library KO, best option | Your options | Library best |",
         "|---|---|---|---|---|---|---|"]
    for (oc, ph), a in sorted(agg.items(), key=lambda t: -(t[1][1] - t[1][2])):
        if a[0] < 5: continue
        top = lambda c: ", ".join(f"{o} {n / a[0]:.0%}" for o, n in c.most_common(3))
        L.append(f"| {NAME.get(oc, oc)}, {ph} | {a[0]} | {a[3] / a[0]:.0%} | {a[2] / a[0]:.0%} | {a[1] / a[0]:.0%} | {top(a[4])} | {top(a[5])} |")
    out = OUT / att_code / "mine.md"
    write_atomic(out, "\n".join(L))
    write_atomic((OUT / att_code / "mine.json"), json.dumps(detail))
    print("\n".join(L)); print(f"-> {out}")


def _main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.add_argument("--source", default="ranked,public,summit"); b.add_argument("--attacker", default="Sk")
    b.add_argument("--limit", type=int); b.add_argument("--workers", type=int, default=6)
    r = sub.add_parser("report"); r.add_argument("--attacker", default="Sk"); r.add_argument("--vs"); r.add_argument("--phase")
    q = sub.add_parser("query"); q.add_argument("--attacker", default="Sk"); q.add_argument("--slp"); q.add_argument("--frame", type=int)
    q.add_argument("--port", type=int); q.add_argument("--state"); q.add_argument("--k", type=int, default=60)
    i = sub.add_parser("index"); i.add_argument("--attacker", default="Sk")
    i.add_argument("--sources", default=None, help="samples_<name>.jsonl names to index (default ranked,public,summit)")
    m = sub.add_parser("mine"); m.add_argument("--attacker", default="Sk"); m.add_argument("--vs"); m.add_argument("--k", type=int, default=60)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        build(a.source.split(","), a.attacker, a.limit, a.workers)
    elif a.cmd == "index":
        index(a.attacker, tuple(a.sources.split(",")) if a.sources else SOURCES)
    elif a.cmd == "report":
        report(a.attacker, a.vs, a.phase)
    elif a.cmd == "query":
        st = state_from_slp(a.slp, a.frame, a.port, a.attacker) if a.slp else json.loads(a.state)
        print_query(query(st, Lib(a.attacker), a.k))
    elif a.cmd == "mine":
        mine(a.attacker, a.vs, a.k)
    return 0


if __name__ == "__main__":
    sys.exit(_main())
