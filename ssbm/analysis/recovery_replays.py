"""Recovery libraries from real replays: how players of a character actually get back, each way simulated once per stage.

Why: recovery_lib builds Fox / Falco Firefox families from a
grid of starts and aims, which fits a one-press up-B. Jigglypuff has no up-B recovery (Sing is not one): she gets back
with several midair jumps and drift, Pound, aerials on the way and air dodges, and how she spaces them is a habit,
not a grid. So her families come from public replays of Puffs recovering:

  episode   the Puff knocked offstage (beyond the ledge, or under the stage) by a hit; it starts on the first frame she
            is out of hitstun there with her knockback mostly spent (|kb| < 0.6), and ends when she holds the ledge,
            lands on the stage, dies, or 240 frames pass. One per knock-off; an episode in which she is hit again is
            dropped (contested: her inputs react to the hit, not a recovery).
  family    by what she did: "multi-jump" (jumps and drift only), "jumps + aerials", "pound" (side-B used),
            "airdodge" (an air dodge used), "drift" (no jump: she drifted or fell in); any other character recovering
            (the same detection works for everyone): "side-B" and "up-B" (that special used) come first; the replay's own outcome and the
            start region (low / level / high) are in the detail.
  entry     the start (dx past the ledge, y from the ledge's height, velocity, jumps used, facing, mirrored onto the
            right side) and her frame-by-frame pads from the replay ("seq"), simulated once on the sim on the chosen
            stage from that start with those inputs. The sim's result is the entry's outcome (the replay's is kept as
            "replay_end": a placed start is not her exact state, so the two can differ; the build reports how often).

The library has recovery_lib's format (a Library: id, family, start, outcome, detail, t, track, hurt) plus "seq", so
ssbm.analysis.edgeguard.test runs it unchanged; hurt capsules are kept on every frame within 130 units of the ledge
(attackers off the stage reach further out than the Firefox library's 45-unit zone).

    python -m ssbm.analysis.recovery_replays build --victim Pr --stage FD [--sets a,b] [--per-family 30] [--workers 4]
    python -m ssbm.analysis.recovery_replays mine --victim Pr      # the episodes only: counts per set and family

Sets: the replay frame caches (ssbm.replay.corpus) with the character, reference sets only (not "mine"). Stored in
data/scenarios/recovery/<victim>[-<stage file>].json (game data derived: never committed); the mined episodes in
data/scenarios/recovery/<victim>-episodes.json (shared by the stages).
"""
from __future__ import annotations

import argparse
import json
import math
import queue
import threading
import time
from collections import Counter, defaultdict

import numpy as np

from ..config import write_atomic
from ..engine import layout as L
from . import recovery as RV
from . import recovery_lib as RL

STAGE_ID_FILE = {2: "GrIz.dat", 3: "GrPs.dat", 8: "GrSt.dat", 28: "GrOp.dat", 31: "GrNBa.dat", 32: "GrNLa.dat"}
SETS = ("ranked/SHEIK_master-master", "dumps", "public", "ranked/JIGGLYPUFF_master-master")
MAX_EP, KB_MAX, HIT_LOOKBACK = 240, 0.6, 120
HORIZON = 260
WIDE = (130.0, 130.0)                    # hurt capsules kept within this |dx| / |y| of the ledge
BUTTONS = {0x0010: "Z", 0x0020: "R", 0x0040: "L", 0x0100: "A", 0x0200: "B", 0x0400: "X", 0x0800: "Y"}


def _pad(jx, jy, cx, cy, trig, buttons, s) -> dict:
    p = {}
    for k, v in (("StickX", jx * s), ("StickY", jy), ("CStickX", cx * s), ("CStickY", cy)):
        if abs(v) > 1e-4:
            p[k] = round(float(v), 4)
    b = int(buttons)
    for bit, name in BUTTONS.items():
        if b & bit:
            p[name] = True
    if trig > 0.01:
        p["TriggerRight"] = round(float(trig), 3)
    return p


def _game(g):
    """The episodes of the focus player (g.me) in one game."""
    from ..replay.corpus import state_names
    g.require()          # pre-2.0 games have no jumps-left field: counted as skipped by mine()
    code = g.char(g.me)
    file = STAGE_ID_FILE.get(g.stage)
    if file is None:
        return []
    st = RV.stage(file)
    edge = st.right
    nm = state_names(code)
    me = g.me
    act = g.post(me, "action_state").astype(int)
    x, y = g.post(me, "x"), g.post(me, "y")
    air = g.post(me, "airborne")
    jr = g.post(me, "jumps_remaining")
    vx, vy = g.post(me, "self_air_vx"), g.post(me, "self_vy")
    kx, ky = g.post(me, "kb_vx"), g.post(me, "kb_vy")
    pct = g.post(me, "percent")
    fac = g.post(me, "facing")
    pre = {k: g.pre(me, k) for k in ("joy_x", "joy_y", "cstick_x", "cstick_y", "trigger", "buttons")}
    names = [nm.get(int(a), str(a)) for a in act]
    n = len(act)
    out = []
    last_hit = -10 ** 6
    i = 1
    while i < n:
        a = names[i]
        if a.startswith("Damage") and not a.startswith("DamageFall"):
            last_hit = i
        off = (abs(x[i]) > edge + 2 or y[i] < st.ledge_y - 8) and not a.startswith(("Cliff", "Dead", "Rebirth", "Entry"))
        free = not (a.startswith("Damage") and not a.startswith("DamageFall"))
        # replays before Slippi 3.5 have no velocities (NaN): the knockback is taken as spent when she moves less than
        # 2.5 units a frame, and her velocity is the position change
        old = math.isnan(kx[i]) or math.isnan(vx[i])
        spent = (math.hypot(x[i] - x[i - 1], y[i] - y[i - 1]) < 2.5) if old else math.hypot(kx[i], ky[i]) < KB_MAX
        if off and free and i - last_hit <= HIT_LOOKBACK and spent and not math.isnan(x[i]):
            s = 1.0 if x[i] >= 0 else -1.0
            end, j = None, i + 1
            while j < n and j - i <= MAX_EP:
                b = names[j]
                if pct[j] > pct[j - 1] + 0.5:
                    end = "hit"
                elif b.startswith(("Dead", "Rebirth")):
                    end = "dead"
                elif b.startswith("Cliff"):
                    end = "ledge"
                elif air[j] == 0 and abs(x[j]) <= edge + 0.5:
                    end = "stage"
                if end:
                    break
                j += 1
            if end in ("ledge", "stage", "dead"):
                seg = names[i:j + 1]
                # Jigglypuff's side-B is Pound; any other character's family is named by the button
                fam = (("pound" if code == "Pr" else "side-B") if any(t.startswith(("SpecialS", "SpecialAirS")) for t in seg) else
                       "up-B" if code != "Pr" and any(t.startswith(("SpecialHi", "SpecialAirHi")) for t in seg) else
                       "airdodge" if "EscapeAir" in seg else
                       "jumps + aerials" if any(t.startswith("AttackAir") for t in seg) else
                       "multi-jump" if any(t.startswith("JumpAerial") for t in seg) else "drift")
                seq = [_pad(pre["joy_x"][k], pre["joy_y"][k], pre["cstick_x"][k], pre["cstick_y"][k], pre["trigger"][k],
                            pre["buttons"][k], s) for k in range(i + 1, j + 1)]
                mx = RV.MAX_JUMPS.get(code, 2)
                out.append({"game": g.path, "set": g.set, "frame": int(i + g.f0), "stage": int(g.stage), "family": fam,
                            "replay_end": end, "frames": int(j - i),
                            "start": {"dx": round(float(abs(x[i]) - edge), 2), "y": round(float(y[i] - st.ledge_y), 2),
                                      "velocity": ([round(float((x[i] - x[i - 1]) * s), 3), round(float(y[i] - y[i - 1]), 3)]
                                                   if old else [round(float(vx[i] * s), 3), round(float(vy[i]), 3)]),
                                      "jumps_used": int(max(1, mx - int(jr[i]))), "facing": int(round(fac[i] * s)) or -1},
                            "seq": seq})
            last_hit = -10 ** 6                      # one episode per knock-off
            i = max(j, i + 1)
            continue
        i += 1
    return out


def mine(victim: str, sets=None, workers: int = 4) -> dict:
    """Episodes from every set with the character (a set still being fetched is left out). Cached."""
    from ..replay import corpus as C
    named = [s for s in (sets or SETS) if s != "mine" and C.load_index(s)]
    if not named and not sets and C.CACHE.exists():
        # none of the sets named above is on this PC: every reference set that is (until 2026-12-18 nothing was
        # read then, and the build died on an empty list)
        named = [n for n in (d.name.replace("__", "/") for d in sorted(C.CACHE.iterdir())) if n != "mine" and C.load_index(n)]
    sets = named
    path = RL.OUT / f"{victim}-episodes.json"
    if path.exists():
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:                       # cut off while it was written: mined again
            d = {}
        if d.get("sets") == sets:
            return d
    eps, per_set = [], {}
    for s in sets:
        recs = C.scan(s, _game, workers=workers, char=victim)
        got = [e for e in recs if "error" not in e]
        games = len({e["game"] for e in got})
        per_set[s] = {"games_with_char": sum(1 for _ in C.games(s, char=victim, update=False)),
                      "games_with_episodes": games, "episodes": len(got),
                      "games_skipped_pre_2_0": sum(1 for e in recs if "skipped" in e)}
        eps += got
    d = {"victim": victim, "sets": sets, "per_set": per_set, "families": dict(Counter(e["family"] for e in eps)),
         "episodes": eps}
    if sets:                 # no set read is no result: kept, it said "too few knock-offs" of this character for good
        RL.OUT.mkdir(parents=True, exist_ok=True)
        write_atomic(path, json.dumps(d))
    return d


def select(eps: list, per_family: int) -> list:
    """Per family at most per_family episodes spread over the start positions (sorted by height, then distance)."""
    by = defaultdict(list)
    for e in eps:
        if e["start"]["dx"] < 140 and -100 < e["start"]["y"] < 120:
            by[e["family"]].append(e)
    out = []
    for fam, v in by.items():
        v.sort(key=lambda e: (round(e["start"]["y"] / 15), e["start"]["dx"]))
        k = min(per_family, len(v))
        out += [v[round(i * (len(v) - 1) / max(1, k - 1))] for i in range(k)]
    return list({(e["game"], e["frame"]): e for e in out}.values())


def _region(y: float) -> str:
    return "low" if y < -25 else "high" if y > 25 else "level"


def build(victim: str, stage_file: str = "GrNLa.dat", per_family: int = 30, workers: int = 4, sets=None,
          progress=print) -> dict:
    from ..replay.corpus import state_names
    from ..engine.pool import EnginePool
    t0 = time.time()
    ep = mine(victim, sets, workers)
    sel = select(ep["episodes"], per_family)
    if not sel:
        raise ValueError(f"no recoveries of {victim} found in the replay sets read ({', '.join(ep['sets']) or 'none'}): "
                         "the library is built from real games with that character, so fetch or build a set that has "
                         "some (python -m ssbm.replay.ranked), or name the sets with --sets")
    st = RV.stage(stage_file)
    nm = state_names(victim)
    jobs = queue.Queue()
    for e in sel:
        jobs.put(e)
    out, lock = [], threading.Lock()
    errs: list = []
    first = sel[0]["start"]
    with EnginePool(RL._scenario(victim, st, first["dx"], first["y"], "Fx"), workers, backend="sim") as pool:
        def work(eng):
            while True:
                try:
                    e = jobs.get_nowait()
                except queue.Empty:
                    return
                try:
                    one(eng, e)
                except Exception as ex:  # noqa: BLE001 - counted below: an engine's failure used to end its thread
                    errs.append(ex)      # unseen, and whatever the others finished was stored as the whole library

        def one(eng, e):
                sd = e["start"]
                eng.load("boot")
                pool._apply(eng, RL._scenario(victim, st, sd["dx"], sd["y"], "Fx", sd["jumps_used"], sd["velocity"],
                                              sd["facing"]))
                vp = eng.fighter_ptrs()[1]
                ops = [("s32", vp + L.fighter_offset("motion_id")), ("s32", vp + L.fighter_offset("ground_or_air")),
                       ("f32", vp + L.fighter_offset("cur_pos")), ("f32", vp + L.fighter_offset("cur_pos") + 4)]
                ops += RL._hurt_ops(vp)
                seq = e["seq"]
                rows = eng.run([{1: seq[0] if seq else {}}], trace=ops, n=HORIZON,
                               steps={1: [{"pads": seq + [{}] * HORIZON, "frames": HORIZON}]},
                               stop=st.end_conditions(vp, RV.motion_ids(victim)))
                rec = _record(victim, e, rows, nm, st)
                with lock:
                    out.append(rec)
        ths = [threading.Thread(target=work, args=(eng,)) for eng in pool.engines]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
    if len(errs) > len(sel) // 10:       # more than an odd episode: not a library to keep
        raise errs[0]
    if errs:
        progress(f"{victim}: {len(errs)} of {len(sel)} recoveries could not be simulated and are left out "
                 f"(first: {type(errs[0]).__name__}: {errs[0]})")
    out.sort(key=lambda r: r["id"])
    agree = sum(r["outcome"] == ("short" if r["replay_end"] == "dead" else r["replay_end"]) for r in out)
    lib = {"version": RL.VERSION, "victim": victim, "stage": stage_file, "side": "right", "ledge": st.right,
           "ledge_y": st.ledge_y, "source": "replays", "cue": "her first free frame offstage",
           "sets": ep["per_set"], "sim_agrees_with_replay": [agree, len(out)],
           "families": {f: {"note": NOTES.get(f, ""), "episodes": n} for f, n in ep["families"].items()},
           "scenarios": out}
    path = RL.lib_path(victim, stage_file)
    write_atomic(path, json.dumps(lib))
    progress(f"{victim} on {stage_file}: {len(out)} recoveries ({agree} end as in the replay) from "
             f"{len(ep['episodes'])} episodes in {time.time() - t0:.0f}s -> {path}")
    return lib


NOTES = {"multi-jump": "midair jumps and drift only, back to the ledge or the stage",
         "jumps + aerials": "aerials on the way back (a fair / bair / nair between jumps)",
         "pound": "Pound (side-B) used on the way back",
         "airdodge": "an air dodge on the way back",
         "drift": "no jump used: drifted or fell back in"}


def _record(victim, e, rows, nm, st) -> dict:
    track, hurt = [], {}
    zone_in = zone_out = first_jump = None
    for r in rows:
        j, m, air, x, yy = r[0], r[1], r[2], r[3], r[4]
        mn = nm.get(m, str(m))
        d, h = round(x - st.right, 2), round(yy - st.ledge_y, 2)
        track.append([j, d, h, mn, air])
        if first_jump is None and mn.startswith("JumpAerial"):
            first_jump = j
        if abs(d) < WIDE[0] and abs(h) < WIDE[1]:
            zone_in = j if zone_in is None else zone_in
            zone_out = j
            k = r[5]
            hurt[j] = [[round(r[6 + 5 * i] - st.right, 2), round(r[7 + 5 * i] - st.ledge_y, 2),
                        round(r[8 + 5 * i] - st.right, 2), round(r[9 + 5 * i] - st.ledge_y, 2), round(r[10 + 5 * i], 2)]
                       for i in range(k)]
    j, m, air, x = rows[-1][0], rows[-1][1], rows[-1][2], rows[-1][3]
    end = st.classify(nm.get(m, str(m)), air, x)
    detail = {"ledge": "ledge", "stage": "landing"}.get(end, "dead" if end == "dead" else "falls")
    if end not in ("ledge", "stage"):
        end = "short"
    sd = e["start"]
    return {"id": f"{victim}/{e['family']}/x{sd['dx']:g}_y{sd['y']:g}_f{e['frame']}", "family": e["family"],
            "start": sd, "pads": None, "seq": e["seq"], "outcome": end,
            "detail": f"{detail}, {_region(sd['y'])} start", "replay_end": e["replay_end"],
            "replay": {"game": e["game"], "frame": e["frame"], "set": e["set"]},
            "t": {"launch": None, "first_jump": first_jump, "arrive": j, "zone_in": zone_in, "zone_out": zone_out},
            "track": track, "hurt": hurt}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["build", "mine"])
    ap.add_argument("--victim", default="Pr")
    ap.add_argument("--stage", default="FD")
    ap.add_argument("--sets", default=None)
    ap.add_argument("--per-family", type=int, default=30)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    sets = a.sets.split(",") if a.sets else None
    if a.cmd == "mine":
        d = mine(a.victim, sets, a.workers)
        print(json.dumps({"sets": d["per_set"], "families": d["families"]}, indent=1))
        return
    build(a.victim, RV.stage_file(a.stage), a.per_family, a.workers, sets)


if __name__ == "__main__":
    main()
