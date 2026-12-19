"""MCP tool `edgeguard`: edgeguard / recovery questions in a minute or two, on the modules that already answer them.

One call instead of driving ssbm.analysis.edgeguard / eglib by hand, so the answers are consistent. It covers
Jigglypuff and all six legal stages: the replay-built Puff library (recovery_replays), attacker starts on the ledge
and in the air (eg_moves), per-stage libraries and a Puff edgeguard index (eglib corpus sources).

  mode "test"     ssbm.analysis.edgeguard.test on a stage (FD default, BF YS DL FoD PS): the victim's recovery
                  library on that stage (Fox / Falco: recovery_lib's Firefox families; Jigglypuff: recovery_replays,
                  her real recoveries from public replays, her own inputs replayed), simulated per stage and cached.
                  The attacker starts standing dx inside the ledge (a combo.follow_ups move, timed by reach.envelope;
                  a bair turned around: the "fair" program facing away, the envelope's away-run mirrored), on the
                  ledge, or in the air (a move phrase: eg_moves.program, timed by eg_moves.envelope measured per
                  wait). Each press on the sim, each hit through recovery.after_hit for 9 DIs plus the victim's
                  recovery plans (Puff: midair jumps one after another). `inputs` (stage start): a probe says what
                  they come out as and that move's reach times them.
  mode "similar"  ssbm.analysis.eglib for Sheik or Jigglypuff: a game state -> the nearest real edgeguards, what
                  they did and which option won on held-out neighbours (eglib.mine's rule against the winner's
                  curse), with replay file and clock of the nearest KOs; an opponent with under MIN_EDGEGUARDS real
                  edgeguards in the library is refused with the count.

KO, two senses, both reported: "kills" = no DI and no recovery plan gets the victim back (an edgeguard is about the
recovery); "ko_in_hitstun" = the hit itself carried it into a blast zone before hitstun ended (the repo's
KO rule, conservative).

Not covered: the attacker's own way back; victims with no library (Fox / Falco: Firefox families; anyone else: real
recoveries mined from the replay sets on the PC, recovery_replays); Peach's platform push-off (a
tech chase on a platform, not an offstage recovery); Pokemon Stadium
transformations and Fountain platform heights (each stage as placed at the match start).
"""
from __future__ import annotations

import hashlib
import json
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from ..mcp.tools import SL, B, I, N, S, _obj, _steps as _scene_steps, code, default_backend, tool

WORKERS = 4                     # engines at most (the machine is shared)
ALIASES = {"dtilt": "down tilt", "ftilt": "forward tilt", "utilt": "up tilt", "fsmash": "forward smash",
           "dsmash": "down smash", "usmash": "up smash", "dash": "dash attack", "da": "dash attack",
           "nair": "sh nair", "fair": "sh fair", "bair": "sh bair", "uair": "sh uair", "dair": "sh dair"}
ATTACK = [("AttackS4", "forward smash"), ("AttackLw4", "down smash"), ("AttackHi4", "up smash"),
          ("AttackLw3", "down tilt"), ("AttackS3", "forward tilt"), ("AttackHi3", "up tilt"),
          ("AttackDash", "dash attack +4"), ("Catch", "grab"), ("AttackAirN", "sh nair"), ("AttackAirF", "sh fair"),
          ("AttackAirB", "sh bair"), ("AttackAirHi", "sh uair"), ("AttackAirLw", "sh dair")]
DI_ORDER = ["none", "in", "out", "up", "down", "up-in", "up-out", "down-in", "down-out"]


def _move_name(move: str) -> tuple[str, str | None]:
    from .edgeguard import parse_move
    name, item = parse_move(move)
    name = ALIASES.get(name.lower(), name)
    return name, item


def _swap_fb(name: str) -> str:
    """Facing away from the victim, the program that comes out as a bair is follow_ups' 'fair' (c-stick toward the
    victim, behind her) and the other way round."""
    return name.replace("bair", "\0").replace("fair", "bair").replace("\0", "fair")


def _workers() -> int:
    """WORKERS less the engine_scene engines this process keeps up (the MCP server holds them between calls)."""
    from ..mcp import tools as T
    return max(2, WORKERS - len(T._SCENES))


def _env(attacker: str) -> tuple[dict, float | None]:
    """The attacker's reach envelope (built on the sim with WORKERS engines when missing: seconds)."""
    from . import reach
    from ..engine import followups as FU
    path = reach.ENV_DIR / f"{attacker}-{reach._key(FU.follow_ups)}.json"
    t0 = time.time()
    built = None if path.exists() else 0.0
    env = reach.envelope(attacker, FU.follow_ups, workers=_workers())
    return env, (round(time.time() - t0, 1) if built is not None else None)


def _windows(entry: dict, frames: list, attacker_dx: float, margin: float, mirror: bool) -> list:
    """edgeguard.windows with the envelope frames given: mirror = the attacker faces away from the ledge (the
    envelope's away-run, x flipped)."""
    from .reach import min_gaps
    hurt = {int(j): [((a, b), (c, d), r) for a, b, c, d, r in caps] for j, caps in entry["hurt"].items()}
    if not hurt or not frames:
        return []
    sx = -1.0 if mirror else 1.0
    x0, last, samples = -attacker_dx, max(hurt), []
    for t in range(0, last + 1):
        for j, hbs in frames:
            if t + j > last + 1:
                break
            for px, py, cx, cy, r in hbs:
                samples.append((t, t + j, x0 + sx * px, py, x0 + sx * cx, cy, r))
    got = min_gaps(samples, hurt, 1)
    return sorted((t, round(g, 2)) for t, g in got.items() if g is not None and g <= margin)


def _probe(attacker: str, victim: str, steps: list, facing: int, backend: str) -> dict:
    """What the inputs come out as: the attacker standing, nobody near (one engine, closed after)."""
    from ..engine.quick import Scene
    from ..mcp.tools import _names
    with Scene(attacker, victim, stage="FD", backend=backend, name="mcp-eg-probe") as sc:
        key = sc.place(p1={"x": 0.0, "y": 0.0, "facing": facing, "state": "standing"},
                       p2={"x": 80.0 if facing == 1 else -80.0, "y": 0.0, "state": "standing"})
        rows = sc.run(key, p1=steps, n=60)
    nm = _names(attacker)
    seq, prev = [], None
    for r in rows:
        m = nm.get(r["p1"]["motion"], str(r["p1"]["motion"]))
        if m != prev:
            seq.append((m, r["j"]))
            prev = m
    like = start = None
    for m, j in seq:
        hit = next((n for p, n in ATTACK if m.startswith(p)), None)
        if hit:
            like, start = hit, j
            break
    jumped = any(m.startswith(("KneeBend", "Jump")) for m, _ in seq)
    return {"came_out": " ".join(f"{m}@{j}" for m, j in seq), "like": like, "attack_starts": start, "jumped": jumped}


def _scene_steps_out(steps: list) -> list:
    """Follow-up steps -> engine_scene's step format (pad -> hold; conditions stay symbolic). The leading "ready" step
    (until the attacker is actionable) is dropped: the attacker stands in Wait, so it ends at once (an `until` that
    already holds takes no frame, worker_core.advance) and its iasa 'band' test is not an engine_scene operator."""
    from ..engine.followups import attacker_ready
    if steps and steps[0].get("until_any") == attacker_ready():
        steps = steps[1:]
    out = []
    for s in steps:
        s = dict(s)
        if "pad" in s:
            s["hold"] = s.pop("pad")
        out.append(s)
    return out


def _cell_rows(store: dict, ids: set, percents: list) -> list:
    rows = []
    for key, c in store["cells"].items():
        sid, _, p = key.rpartition("@")
        if sid in ids and float(p) in percents:
            rows.append((sid, float(p), c))
    return rows


def _ko_hitstun(press: dict) -> bool:
    """Every DI died before hitstun ended (after_hit returned before any plan ran)."""
    bd = press.get("by_di") or {}
    return bool(bd) and all(v.get("end") == "dead" and v.get("plans_tried") is None and v.get("plan") is None
                            for v in bd.values())


def _run(presses: list, ok) -> list | None:
    """The longest stretch of consecutive tested presses that all succeed: [first, last] press frame."""
    best = cur = None
    for x in sorted(presses, key=lambda x: x["t"]):
        if ok(x):
            cur = [cur[0], x["t"]] if cur else [x["t"], x["t"]]
            if best is None or cur[1] - cur[0] > best[1] - best[0]:
                best = list(cur)
        else:
            cur = None
    return best


def _cue(lib, s: dict) -> tuple[int, str]:
    """What a press frame is counted from: the Firefox's launch (Fox library), the up-B press (no launch frame
    recorded: Falco's library), or the replay library's start (her first free frame offstage)."""
    if lib.data.get("source") == "replays":
        return 0, lib.data.get("cue", "the start")
    if s["t"].get("launch") is not None:
        return s["t"]["launch"], "the Firefox launch"
    return 0, "the up-B press"


def _summary(lib, rows: list, percents: list) -> tuple[dict, dict | None]:
    """Coach view per family: what the move reaches, what it kills, when to press, which DI saves the victim."""
    by_fam = defaultdict(list)
    for sid, p, c in rows:
        by_fam[c["family"]].append((sid, p, c))
    fams, best = {}, None
    for fam, cs in sorted(by_fam.items()):
        recs = sorted({sid for sid, _, _ in cs})
        reach = sorted({sid for sid, _, c in cs if c["hit"]})
        out = {"recoveries": len(recs), "note": lib.data["families"].get(fam, {}).get("note")}
        if not reach:
            out["verdict"] = "out of reach: no tested press meets these recoveries"
            fams[fam] = out
            continue
        kills, hstun, lives, nhit = {}, {}, Counter(), 0
        press_t, wins = [], {}
        for p in percents:
            ks = sorted({sid for sid, pp, c in cs if pp == p and c["ko"]})
            kills[f"{p:g}%"] = len(ks)
            hstun[f"{p:g}%"] = len({sid for sid, pp, c in cs if pp == p and any(_ko_hitstun(x) for x in c["presses"])})
        for sid, p, c in cs:
            s = lib.get(sid)
            if p == max(percents):
                r = _run(c["presses"], lambda x: x.get("result") in ("hit", "trade"))
                if r:
                    off = _cue(lib, s)[0]
                    wins[sid] = [r[0] - off, r[1] - off]
            for x in c["presses"]:
                if x.get("result") in ("hit", "trade"):
                    press_t.append(x["t"])
                    if p == max(percents) and x.get("by_di"):
                        nhit += 1
                        lives.update(x.get("survives_with") or [])
        top = max(percents)
        n_hit = len(reach)
        if not any(kills.values()):
            verdict = f"reaches {n_hit} of {len(recs)}, but the victim gets back from every hit up to {top:g}%"
        else:
            verdict = (f"reaches {n_hit} of {len(recs)}; kills " + ", ".join(f"{kills[f'{p:g}%']} at {p:g}%"
                                                                          for p in sorted(percents, reverse=True)))
        if nhit and all(lives[d] == nhit for d in DI_ORDER):
            di = "every DI lives"
        elif nhit:
            di = {"lives_with": [d for d in DI_ORDER if lives[d] >= nhit / 2],
                  "dies_with": [d for d in DI_ORDER if lives[d] < nhit / 2]}
        else:
            di = None
        out.update({"verdict": verdict, "reached": n_hit, "kills": kills, "ko_in_hitstun": hstun,
                    "press_after_upb": [min(press_t), int(statistics.median(press_t)), max(press_t)],
                    "windows": sorted(wins.values()), "windows_from": _cue(lib, lib.get(cs[0][0]))[1],
                    "di_at_top": di})
        fams[fam] = out
        # the demo: a killing cell whose hit presses are the most (the forgiving one), the median hit press
        for sid, p, c in cs:
            hp = [x for x in c["presses"] if x.get("result") in ("hit", "trade")]
            if not hp:
                continue
            score = (c["ko"], len([x for x in hp if x.get("ko")]), len(hp), -p)
            if best is None or score > best[0]:
                best = (score, sid, p, c)
    return fams, best


def _headline(move: str, a: str, v: str, where: str, fams: dict, percents: list) -> str:
    from ..scenario import CAST
    a, v = CAST.get(a, a), CAST.get(v, v)                  # names, not codes, in the sentence
    top = f"{max(percents):g}%"
    reach = [f for f, x in fams.items() if x.get("reached")]
    kill = sorted(((x["kills"][top], f) for f, x in fams.items() if x.get("reached") and x["kills"].get(top)),
                  reverse=True)
    if not reach:
        return f"{a} {move} {where} does not reach any tested {v} recovery"
    s = f"{a} {move} {where} reaches {', '.join(reach)}"
    ks = ", ".join(f"{f} ({n} of {fams[f]['reached']})" for n, f in kill)
    s += f"; it kills at {top} on {ks}" if kill else f"; nothing it hits dies by {top}: {v} gets back"
    w =max(reach, key=lambda f: fams[f]["reached"])
    ws = fams[w].get("windows") or []
    cue = fams[w].get("windows_from")
    if ws:
        big = max(ws, key=lambda c: c[1] - c[0])
        s += (f". Widest timing ({w}): press {big[0]} to {big[1]} frames after {cue}"
              if big[0] != big[1] else f". Timing ({w}): press {big[0]} frames after {cue}")
    return s + "."


def _rle(seq: list) -> list:
    """Per-frame pads -> engine_scene steps (runs of one pad held)."""
    out = []
    for p in seq:
        if out and out[-1]["hold"] == p:
            out[-1]["frames"] += 1
        else:
            out.append({"hold": p, "frames": 1})
    return out


def _demo(lib, best, attacker: str, victim: str, dx: float, start: dict, steps_scene: list, item: str | None,
          stage: str) -> dict:
    """The forgiving demo of the best cell, with an engine_scene spec that replays it (placement as Library.scenario)."""
    from . import recovery as RV
    _, sid, p, c = best
    s = lib.get(sid)
    st = RV.stage(lib.data["stage"])
    presses = sorted(c["presses"], key=lambda x: x["t"])

    def ok(x):
        return bool(x.get("ko")) if c["ko"] else x.get("result") in ("hit", "trade")
    good = [x for x in presses if ok(x)]
    pick = good[len(good) // 2]
    tried = [x["t"] for x in presses]
    i = tried.index(pick["t"])
    tip = None
    for j in sorted(range(len(presses)), key=lambda j: abs(j - i)):
        x = presses[j]
        if not ok(x):
            tip = {"press": x["t"], "result": x.get("result") + (", gets back" if x.get("result") in ("hit", "trade")
                                                                  and not x.get("ko") else ""),
                   "victim_end": x.get("victim_end")}
            break
    by_di = {d: (v["end"] + (f" ({v['plan']})" if v.get("plan") else "")) for d, v in (pick.get("by_di") or {}).items()}
    k = start.get("kind", "stage")
    if k == "stage":
        a_pl = {"x": round(st.right - dx, 3), "y": st.ledge_y, "facing": int(start.get("facing", 1)), "state": "standing"}
    elif k == "ledge":
        a_pl = {"x": st.right, "y": st.ledge_y, "state": "ledge_hang", "ledge": {"side": "right"}}
    else:
        a_pl = {"x": round(st.right + float(start.get("dx", 15)), 3), "y": round(st.ledge_y + float(start.get("y", 10)), 3),
                "facing": int(start.get("facing", -1)), "state": "airborne", "jumps_used": int(start.get("jumps_used", 1))}
    sd = s["start"]
    v_pl = {"x": round(st.right + sd["dx"], 3), "y": round(st.ledge_y + sd["y"], 3), "facing": sd.get("facing", -1),
            "state": "airborne", "jumps_used": sd.get("jumps_used", 2), "percent": p}
    if sd.get("velocity"):
        v_pl["velocity"] = {"self": sd["velocity"], "kb": [0.0, 0.0]}
    v_in = _rle(s["seq"]) if s.get("seq") else [{"hold": s["pads"]["first"], "frames": 1},
                                                 {"hold": s["pads"]["hold"], "frames": 300}]
    spec = {"chars": [attacker, victim], "stage": stage, "place": [a_pl, v_pl],
            "inputs": [([{"hold": {}, "frames": pick["t"]}] if pick["t"] else []) + steps_scene, v_in],
            "frames": max(150, pick["t"] + 90), "watch": {"hit": [["p2", "hitlag", ">", 0], ["p2", "percent", ">", p]]},
            "compact": True}
    off, cue = _cue(lib, s)
    if s.get("seq"):
        desc = (f"{sd['dx']:g} out, {sd['y']:g} high, {sd.get('jumps_used', 1)} jumps used; her own inputs from "
                f"{Path(s['replay']['game']).name} frame {s['replay']['frame']} ({s['replay']['set']})")
    else:
        desc = f"{sd['dx']:g} out, {sd['y']:g} high, Firefox aimed {s.get('angle')} deg"
    return {"recovery": sid, "family": s["family"], "detail": s["detail"], "percent": p, "start": desc,
            "press": pick["t"], "press_from_cue": pick["t"] - off, "cue": cue,
            "hit_presses_tested": [x["t"] for x in good], "presses_tested": tried,
            "by_di": by_di, "tipper": tip, "engine_scene": spec,
            **({"note": f"the test forced the {item}; engine_scene cannot, so its item is random"} if item else {})}


def _start(start) -> dict:
    if start in (None, "", "stage"):
        return {"kind": "stage"}
    if isinstance(start, str):
        if start not in ("ledge", "air"):
            raise ValueError("start: 'stage', 'ledge', 'air' or {kind, dx, y, facing, jumps_used}")
        return {"kind": start}
    st = dict(start)
    st.setdefault("kind", "air")
    return st


def _phrase(move: str, kind: str) -> str:
    """A move phrase for a ledge / air start (eg_moves): 'rising bair' -> 'hop bair' from the ledge, 'jump bair' in
    the air; from the ledge a bare action is dropped into ('bair' -> 'drop bair')."""
    w = move.lower().split()
    if w and w[0] == "rising":
        w[0] = "hop" if kind == "ledge" else "jump"
    if w and w[0] == "falling":
        w = (["drop"] if kind == "ledge" else ["fall"]) + w[1:]
    if kind == "ledge" and w and w[0] not in ("drop", "hop"):
        w = ["drop"] + w
    return " ".join(w)


def _test(attacker, victim, move, inputs, families, outcome, percents, dx, per_family, presses, recovery, facing,
          like, backend, detail, stage, start) -> dict:
    from . import eg_moves
    from ..engine import followups as FU
    from . import edgeguard as EG
    from . import recovery as RV
    from . import recovery_lib as RL
    t0 = time.time()
    a, v = code(attacker), code(victim)
    sf = RV.stage_file(stage)
    stage_name = next((k for k, f in RV.STAGE_FILES.items() if f == sf), sf)
    stage_name = {"FOD": "FoD"}.get(stage_name, stage_name)
    try:
        lib = RL.load(v, build_if_missing=False, stage_file=sf)
    except FileNotFoundError:
        return {"error": f"no {v} recovery library on {stage_name} yet", "build": RL.build_command(v, sf),
                "note": ("Fox / Falco: Firefox families, ~4-5 min on 4 engines; Jigglypuff: her real recoveries from "
                         "replays, ~1 min (mined once, then simulated per stage)")}
    sp = _start(start)
    kind = sp["kind"]
    fams = None if families in (None, "all", ["all"]) else ([families] if isinstance(families, str) else families)
    outs = None if outcome in (None, "all") else ([outcome] if isinstance(outcome, str) else outcome)
    percents = [float(p) for p in (percents or [70, 100])]
    out: dict = {"mode": "test", "attacker": a, "victim": v, "stage": stage_name, "backend": backend,
                 "library": "real replays of Puffs recovering" if lib.data.get("source") == "replays" else "Firefox families"}
    item, windows_fn, steps_scene, pass_steps = None, None, None, True
    fu = dict(FU.follow_ups(1.0, True))
    fname = _move_name(move)[0] if move else None
    if inputs:
        if kind != "stage":
            raise ValueError("inputs: from the stage only; from the ledge / air give a move phrase (e.g. 'hop bair')")
        env, built = _env(a)
        fc = facing if facing in (1, -1) else 1
        steps = _scene_steps(inputs, [a, v], 0)
        steps_scene = list(inputs)
        probe = _probe(a, v, steps, fc, backend)
        out["inputs_came_out_as"] = probe["came_out"]
        if a == "Pe" and probe["like"] == "forward smash":
            out["item_note"] = ("Peach's item here is whatever the RNG draws (not forced); move 'forward smash:racket' "
                                "forces one")
        fname = _move_name(like)[0] if like else probe["like"]
        if fname is None and not presses:
            return {**out, "coach": f"these inputs come out as {probe['came_out']}: no attack starts within 60 "
                    "frames, so there is nothing to edgeguard with (give `presses` to run them against the recoveries "
                    "anyway)"}
        name = f"inputs-{hashlib.sha1(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:8]}"
        if fname and not presses:
            key = f"{_swap_fb(fname) if fc == -1 else fname}|{-1 if fc == -1 else 1}"
            frames = env.get(key)
            windows_fn = (lambda e, fr=frames, m=fc == -1: _windows(e, fr, dx, EG.MARGIN, m)) if frames else None
        sp = {"kind": "stage", "facing": fc}
        out["move"] = f"inputs -> {fname}"
    elif kind == "stage" and move and (_swap_fb(fname) if (facing == -1 or (facing not in (1, -1) and "bair" in fname))
                                       else fname) in fu:
        fname, item = _move_name(move)
        fc = facing if facing in (1, -1) else (-1 if "bair" in fname else 1)
        under = _swap_fb(fname) if fc == -1 else fname
        steps = fu[under]
        steps_scene = _scene_steps_out(steps)
        env, built = _env(a)
        if built is not None:
            out["envelope_built_s"] = built
        if fc == -1 and not presses:
            frames = env.get(f"{under}|-1")
            if not frames:
                return {**out, "error": f"{a} {fname}: no hitbox envelope: a projectile or edge move; give `presses`"}
            windows_fn = lambda e, fr=frames: _windows(e, fr, dx, EG.MARGIN, True)
        elif not presses and not env.get(f"{fname}|1"):
            return {**out, "error": f"{a} {fname}: no hitbox envelope: a projectile or edge move; give `presses`"}
        name = (f"turned {fname}" if fc == -1 else fname) + (f":{item}" if item else "")
        sp = {"kind": "stage", "facing": fc} if fc == -1 else {"kind": "stage"}
        pass_steps = fc == -1                # a plain follow-up runs as edgeguard.test always ran it (stored cells)
        out["move"] = name
    else:
        if not move:
            raise ValueError("test: give `move` or `inputs`")
        phrase = _phrase(move, kind)
        fc = eg_moves.start_facing({**sp, **({"facing": facing} if facing in (1, -1) else {})}, phrase)
        if kind == "stage":
            sp = {"kind": "stage", "facing": fc}
        elif kind == "air":
            sp = {"kind": "air", "dx": float(sp.get("dx", 15.0)), "y": float(sp.get("y", 10.0)), "facing": fc,
                  "jumps_used": int(sp.get("jumps_used", 1))}
        named = eg_moves.program(phrase, fc, kind)
        steps = _scene_steps(named, [a, v], 0)
        steps_scene = named
        t_env = time.time()
        env = eg_moves.envelope(a, v, sf, sp, named, workers=_workers())
        if time.time() - t_env > 2:
            out["envelope_built_s"] = round(time.time() - t_env, 1)
        if not presses:
            windows_fn = lambda e, en=env: eg_moves.windows(e, en)
        name = phrase
        out["move"] = phrase
    where = {"stage": f"from {dx:g} units inside the ledge", "ledge": "from the ledge",
             "air": f"from the air ({sp.get('dx', 15):g} out, {sp.get('y', 10):g} up)"}[sp["kind"]]
    out["start"] = sp
    out["facing"] = "toward the ledge" if fc == 1 else "away from the ledge (toward the stage)"
    ids = [recovery] if isinstance(recovery, str) else recovery
    pf = None
    if presses:
        pf = list(range(int(presses[0]), int(presses[1]) + 1)) if len(presses) == 2 and presses[1] - presses[0] > 1 \
            else [int(x) for x in presses]
        if len(pf) > 16:
            raise ValueError("presses: at most 16 frames per call")
    sel = lib.select(family=fams, outcome=outs, ids=ids)
    if not sel:
        return {**out, "error": "no library recovery matches", "families": sorted(lib.data["families"])}
    store = EG.test(a, name, v, family=fams, outcome=outs, percents=percents, attacker_dx=dx, workers=_workers(),
                    per_family=None if ids else per_family, ids=ids, progress=lambda *x: None, press_frames=pf,
                    stage_file=sf, start=sp if sp != {"kind": "stage"} else None,
                    steps=steps if pass_steps else None,
                    windows_fn=windows_fn)
    if ids:
        chosen = {s["id"] for s in sel}
    else:
        by = defaultdict(list)
        for s in sel:
            by[s["family"]].append(s)
        chosen = {vv[round(i * (len(vv) - 1) / max(1, per_family - 1))]["id"] for vv in by.values()
                  for i in range(min(per_family, len(vv)))}
    rows = _cell_rows(store, chosen, percents)
    fam_out, best = _summary(lib, rows, percents)
    out["coach"] = _headline(out["move"], a, v, where, fam_out, percents)
    out["families"] = fam_out
    out["demo"] = _demo(lib, best, a, v, dx, sp, steps_scene, item, stage_name) if best else None
    if not best:
        out["note"] = "no tested press hits any of these recoveries from here: try another start, spacing or move"
    if detail:
        out["cells"] = [{"id": sid, "pct": p, "detail": c["detail"], "hit": c["hit"], "kills": c["ko"],
                         "presses": [{k: x.get(k) for k in ("t", "result", "survives_with")} for x in c["presses"]]}
                        for sid, p, c in sorted(rows)]
    out["read"] = ("press = frames from the run's start (the victim's up-B press for the Firefox library, her first "
                   "free frame offstage for a replay library); windows = per recovery the longest stretch of tested "
                   "presses that hit, counted from windows_from (tested presses are spread over the reach window: a few "
                   "frames approximate); kills = no DI and no recovery plan gets back; ko_in_hitstun = dead before "
                   "hitstun ends; di_at_top = which DIs live / die at the top percent (majority); the attacker's own way "
                   "back is not simulated; demo.engine_scene replays the demo")
    out["seconds"] = round(time.time() - t0, 1)
    return out


# ---------------------------------------------------------------- similar (eglib)
_EGLIB: dict = {}
STAGE_IDS = {"FOD": 2, "PS": 3, "YS": 8, "DL": 28, "BF": 31, "FD": 32}


BUILD = {"Sk": "python -m ssbm.analysis.eglib build --source ranked,public,summit --attacker Sk --workers 4 && "
                "python -m ssbm.analysis.eglib index --attacker Sk",
         "Pr": "python -m ssbm.analysis.eglib build --attacker Pr --source corpus:ranked/JIGGLYPUFF_master-master,"
               "corpus:ranked/SHEIK_master-master,corpus:dumps,corpus:public --workers 4 && python -m ssbm.analysis.eglib "
               "index --attacker Pr --sources corpus_ranked_JIGGLYPUFF_master-master,corpus_ranked_SHEIK_master-master,"
               "corpus_dumps,corpus_public"}
# eglib names specials by Sheik's moves; Jigglypuff's are these
OPT_NAMES = {"Pr": {"needles": "rollout", "chain": "pound", "vanish": "sing", "transform": "rest"}}
MIN_EDGEGUARDS = 200          # fewer real edgeguards of an attacker against this opponent: no answer, not noise


def _similar(state: dict | None, slp: str | None, frame: int | None, port: int | None, k: int, att: str = "Sk") -> dict:
    from . import eglib as E
    t0 = time.time()
    if att not in BUILD:
        raise ValueError(f"similar: edgeguard libraries for {sorted(BUILD)} (Sheik, Jigglypuff)")
    idx = E.OUT / att / "index" / "meta.json"
    if not idx.exists():
        return {"error": "eglib index missing", "build": BUILD[att],
                "or": f"python -m ssbm.app packs build similar --char {att}   (from the replay sets on this PC)"}
    if att not in _EGLIB:
        _EGLIB[att] = E.Lib(att)
    lib = _EGLIB[att]
    who = E.NAME[att] + ("s" if not E.NAME[att].endswith("s") else "")
    ren = OPT_NAMES.get(att, {})
    if slp:
        p = Path(slp).resolve()
        low = str(p).lower()
        if "slippi" in low and "replays" not in low or "\\replays\\mine" in low or "/replays/mine" in low:
            return {"error": "this tool reads reference replays only (public, ranked, tournament sets): give one of those "
                             "or a state"}
        q = E.state_from_slp(p, int(frame), port, att)
    else:
        st = dict(state or {})
        if "opp" not in st or "o_ex" not in st or "o_y" not in st:
            raise ValueError("similar: state needs opp, o_ex (units past the ledge, <0 under the stage), o_y")
        stg = st.get("stage", "BF")
        q = {"opp": code(st["opp"]), "stage": STAGE_IDS.get(str(stg).upper(), stg) if isinstance(stg, str) else int(stg),
             "o_ex": float(st["o_ex"]), "o_y": float(st["o_y"]), "o_vx": float(st.get("o_vx", 0.0)),
             "o_vy": float(st.get("o_vy", 0.0)), "o_pct": float(st.get("o_pct", 60.0)),
             "o_jumps": st.get("o_jumps", 0), "o_phase": st.get("o_phase", "drift"),
             "o_upb": bool(st.get("o_upb", st.get("o_phase") in ("up-B startup", "up-B", "helpless"))),
             "m_ex": float(st.get("m_ex", -10.0)), "m_y": float(st.get("m_y", 0.0)), "m_air": bool(st.get("m_air", False)),
             "m_pct": float(st.get("m_pct", 50.0)), "m_jumps": st.get("m_jumps", 2), "since": int(st.get("since", 60)),
             "o_state": "as given"}
        if q["o_phase"] not in E.PHASES:
            raise ValueError(f"o_phase one of {E.PHASES}")
    z = lib.opp(q["opp"])
    n_ep = 0 if z is None else len(set(zip(z["game"].tolist(), z["port"].tolist(), z["t0"].tolist())))
    if n_ep < MIN_EDGEGUARDS:
        have = {f.stem: None for f in lib.dir.glob("*.npz")}
        return {"mode": "similar", "attacker": att, "state": E.describe(q), "edgeguards_vs_opp": n_ep,
                "error": f"only {n_ep} real {E.NAME[att]} edgeguards against {E.NAME.get(q['opp'], q['opp'])} in the "
                         f"library (under {MIN_EDGEGUARDS}): too few to answer from", "opponents_in_library": sorted(have)}
    z, nb, ds = E.neighbours(lib, q, 2 * k)
    pick = E.summarize(lib, z, nb[0::2])
    judge = {r["opt"]: r for r in E.summarize(lib, z, nb[1::2])}
    every = E.summarize(lib, z, nb)
    # picked on one half, scored on the other; both halves need MIN_BEST cases of it
    best = next((r["opt"] for r in pick if r["n"] >= E.MIN_BEST and judge.get(r["opt"], {}).get("n", 0) >= E.MIN_BEST),
                None)
    tot = sum(r["n"] for r in every)
    opts = [{"option": ren.get(r["opt"], r["opt"]), "share": round(r["n"] / tot, 2), "n": r["n"], "hit": round(r["hit"], 2),
             "takes_stock": round(r["kohit"], 2), "hit_back": round(r["back"], 2), "delay": r["dly"]}
            for r in sorted(every, key=lambda r: -r["n"])[:7]]

    def ex(j, d):
        g = lib.meta["games"][z["game"][j]]
        f = int(z["f"][j])
        return {"replay": g, "frame": f, "clock": f"{f // 3600}:{f // 60 % 60:02d} in (timer {(28800 - f) // 3600}:"
                f"{(28800 - f) // 60 % 60:02d})", "port": int(z["port"][j]) + 1, "set": lib.meta["sources"][z["src"][j]],
                "did": ren.get(lib.meta["opts"][z["opt"][j]], lib.meta["opts"][z["opt"][j]]), "delay": int(z["dly"][j]), "opp_pct": round(float(z["o_pct"][j])),
                "ended": E.ENDS[int(z["end"][j])], "distance": round(d, 2)}
    exs = [ex(j, d) for j, d in zip(nb, ds) if best and lib.meta["opts"][z["opt"][j]] == best
           and z["end"][j] == 0 and z["hit"][j] == 1][:3]
    jb = judge.get(best) if best else None
    most = opts[0]["option"]
    best = ren.get(best, best)
    base = sum(r["kohit"] * r["n"] for r in every) / tot
    say = f"Most {who} here {('wait' if most == 'wait' else 'go ' + most)} ({opts[0]['share']:.0%}). "
    if jb and jb["kohit"] > base:
        say += (f"What wins: {best}, hits {jb['hit']:.0%} and takes the stock {jb['kohit']:.0%} on held-out cases "
                f"(median {jb['dly']} frames after this moment) against {base:.0%} for the neighbourhood"
                + (f" (thin: {jb['n']} held-out cases)." if jb["n"] < 8 else "."))
    elif jb:
        say += (f"Nothing clearly wins here: the best-looking option ({best}) takes the stock {jb['kohit']:.0%} on "
                f"held-out cases, no better than the neighbourhood's {base:.0%}.")
    else:
        say += f"No option has enough cases to call a winner; the neighbourhood takes the stock {base:.0%} of the time."
    return {"mode": "similar", "attacker": att, "state": E.describe(q).replace("you ", "the edgeguarder "),
            "edgeguards_vs_opp": n_ep, "neighbours": len(nb),
            "distance": [round(ds[0], 2), round(ds[-1], 2)], "coach": say, "best": best,
            "best_heldout": None if not jb else {"n": jb["n"], "hit": round(jb["hit"], 2), "takes_stock": round(jb["kohit"], 2),
                                                 "hit_back": round(jb["back"], 2), "delay": jb["dly"]},
            "what_they_do": opts, "watch": exs,
            "read": ("takes_stock = the option hit within 40 frames and the stock fell (credited KO); best is picked on "
                     "half the neighbours and its rates come from the other half; delay = frames from this state to the "
                     "option's first frame; replays are reference sets (public / ranked / tournament)"),
            "seconds": round(time.time() - t0, 1)}


@tool(_obj({"mode": S, "attacker": S, "victim": S, "move": S, "inputs": {"type": "array"}, "like": S,
            "families": SL, "outcome": SL, "percents": {"type": "array", "items": N},
            "dx": N, "per_family": I, "presses": {"type": "array", "items": I},
            "recovery": SL, "facing": S, "detail": B, "backend": S, "stage": S,
            "start": {"anyOf": [S, {"type": "object"}]},
            "state": {"type": "object"}, "slp": S, "frame": I, "port": I, "k": I}, ["mode"]),
      """Edgeguards and recoveries in a minute or two (instead of driving ssbm.analysis.edgeguard / eglib by hand).
stage: FD (default) BF YS DL FoD PS, in both modes.
mode 'test': an attacker against a victim's recovery library on that stage. victim Fx / Fc: prebuilt Firefox families
(low-wall, low, horizontal, slight-above, 45-above); any other victim (Pr, Ms, ...): real recoveries from the
replay sets on this PC, families multi-jump, jumps + aerials, airdodge, drift, pound (Puff) / side-B / up-B (others),
each the player's own frame-by-frame inputs simulated on the
stage. A library is simulated per stage; a missing one returns its build command (Firefox ~4-5 min, Puff ~1 min).
outcome 'ledge' / 'stage' / 'short' / 'all' (default ledge+stage); per_family recoveries spread over each family
(default 4); percents default [70,100]. start: where the attacker begins: 'stage' (default: standing dx units inside
the ledge, default 2), 'ledge' (hanging on it, facing the stage) or 'air' / {kind:'air', dx, y, facing, jumps_used}
(dx past the ledge, y above it). From the stage, move is a follow-up name ('down tilt', 'forward smash', 'down smash',
'forward tilt', 'up smash', 'grab', 'sh fair', 'fh bair late', 'dash attack +4'; aliases dtilt fsmash dsmash fair bair
nair ...; Peach 'forward smash:racket' forces the item; a bair is done turned around unless facing:'toward') or a move
phrase. From the ledge / air, move is a phrase: words drop, hop (ledge drop + midair jump), jump (a midair jump;
several = several jumps out), fall (wait for the fall), ff, then the action nair fair bair uair dair rest pound; e.g.
'hop bair', 'drop nair', 'jump jump bair', 'fall fair', 'jump rest', 'pound', 'rising bair', 'falling fair'; from the
ledge a bare 'bair' = 'drop bair'. Or inputs (stage start): the attacker's steps in engine_scene format (e.g.
[{hold:{CStickX:1,X:true},frames:1}] = c-stick forward and jump on one frame); a probe says what they come out as and
that move's reach gives the press timing (like: name it yourself). presses [lo,hi] or a list: these press frames
instead of the timing windows (<=16; not stored). recovery: one library id. Each press runs on the sim; each hit
through 9 DIs plus the victim's recovery plans (Puff: midair jumps one after another, air dodge); results stored and
reused. Returns per family a verdict (reaches n of the recoveries, kills at each percent), windows (per recovery the
hit stretch of presses, counted from windows_from: the Firefox launch, or Puff's first free frame offstage), the DIs
that save the victim at the top percent, and a demo: the forgiving killing case, press frame, result per DI, the tipper
(nearest tested press that fails) and an engine_scene spec that replays it; detail:true adds every cell. Seconds when
stored, 20-60 s for a fresh move.
mode 'similar': attacker Sk (default) or Pr; a game state -> the nearest real edgeguards by that character, from the
replay sets on this PC (an index built once: python -m ssbm.app packs build similar --char Sk; fetched ranked sets work)
and what won. state {opp, o_ex (units past the ledge; <0 = under the stage), o_y, o_vx, o_vy (+x = away from the
stage), o_pct, o_jumps (left), o_phase ('hitstun','tumble','drift','double jump','aerial','airdodge','up-B startup',
'up-B','side-B','special','helpless','other'), o_upb (used yet), m_ex, m_y (the edgeguarder; m_ex<0 = on the stage),
m_air, since (frames since the hit), stage} or slp + frame (+ port) of a public replay. Returns what they do there
(share per option, hit, takes_stock, hit_back, delay), the best option scored on held-out neighbours and replay file +
clock of the nearest KOs with it; an opponent with under 200 real edgeguards in the library gets a refusal with the
count, not an answer.""")
def edgeguard(mode: str, attacker: str | None = None, victim: str = "Fx", move: str | None = None, inputs=None,
              like: str | None = None, families=None, outcome=None, percents=None, dx: float = 2.0,
              per_family: int = 4, presses=None, recovery=None, facing: str = "auto", detail: bool = False,
              backend: str | None = None, state=None, slp: str | None = None, frame: int | None = None,
              port: int | None = None, k: int = 100, stage: str | None = None, start=None) -> dict:
    if mode == "similar":
        if stage and isinstance(state, dict):
            state = {**state, "stage": state.get("stage", stage)}
        return _similar(state, slp, frame, port, k, code(attacker) if attacker else "Sk")
    attacker = attacker or "Pe"
    if mode != "test":
        raise ValueError("mode: 'test' or 'similar'")
    be = backend or default_backend()
    if be != "sim":
        raise ValueError("edgeguard test runs on the sim (edgeguard.test is sim-only)")
    fc = {"toward": 1, "away": -1}.get(facing, 0)
    return _test(attacker, victim, move, inputs, families, outcome if outcome is not None else ["ledge", "stage"],
                 percents, float(dx), int(per_family), presses, recovery, fc, like, be, detail, stage, start)


def _demo_lands(T, d: dict) -> tuple[bool, str]:
    """Replay a demo's engine_scene spec; the hit must land within 40 frames of the press."""
    sp = dict(d["engine_scene"], compact=True)
    hit = T.call("engine_scene", sp)["runs"][0]["watch"]["hit"]
    T.close_engines()
    return hit is not None and d["press"] <= hit <= d["press"] + 40, f"press {d['press']}, hit {hit}"


SMOKE_NEEDS = ("sim",)          # scripts/mcp_smoke.py skips smoke() until the sim is built


def smoke(check) -> None:
    """Known facts, ~30 s once the cells are stored (the first run computes them, ~3 min): Peach's racket forward
    smash from 2 units kills low wall rides at 100%; demos replay through
    engine_scene and land the hit on the frame the test found, for Peach down tilt on Fox, Jigglypuff's ledge hop bair
    on Fox, Sheik's fair on Jigglypuff's real recoveries (FD and Yoshi's Story); Sheik and Puff real edgeguards with a
    held-out best, and a refusal where the Puff library is thin (eglib)."""
    from ..mcp import tools as T
    r = T.call("edgeguard", {"mode": "test", "attacker": "Pe", "move": "forward smash:racket", "victim": "Fx",
                             "families": ["low-wall"], "outcome": "ledge", "percents": [100], "per_family": 3})
    if r.get("error"):
        check("edgeguard test (recovery library missing: skipped)", True, r.get("build"))
        return
    fam = r["families"].get("low-wall", {})
    check("edgeguard test: racket kills a low-wall Firefox at 100%", (fam.get("kills") or {}).get("100%", 0) >= 1,
          fam.get("verdict"))
    cases = [("Pe down tilt on Fox", {"attacker": "Pe", "move": "dtilt", "victim": "Fx", "families": ["horizontal"]}),
             ("Puff ledge hop bair on Fox", {"attacker": "Pr", "move": "hop bair", "start": "ledge", "victim": "Fx",
                                             "families": ["horizontal"]}),
             ("Sheik fair on Puff's real recoveries", {"attacker": "Sk", "move": "fair", "victim": "Pr",
                                                       "families": ["pound"]}),
             ("Sheik fair on Puff, Yoshi's Story", {"attacker": "Sk", "move": "fair", "victim": "Pr", "stage": "YS",
                                                    "families": ["pound"]})]
    for label, args in cases:
        r = T.call("edgeguard", {"mode": "test", "percents": [70, 100], **args})
        if r.get("error"):
            check(f"edgeguard {label} (library missing: skipped)", True, r.get("build"))
            continue
        if not r.get("demo"):
            check(f"edgeguard {label}: a demo", False, r.get("coach"))
            continue
        ok, info = _demo_lands(T, r["demo"])
        check(f"edgeguard {label}: the demo's engine_scene spec lands the hit", ok, info)
    for label, args, want in (
            ("Sheik vs Fox", {"state": {"opp": "Fx", "o_ex": 40, "o_y": -50, "o_phase": "up-B startup", "o_pct": 80,
                                        "o_jumps": 0, "m_ex": -3}}, "best"),
            ("Puff vs Sheik", {"attacker": "Pr", "state": {"opp": "Sk", "o_ex": 40, "o_y": -30, "o_phase": "drift",
                                                           "o_pct": 80, "o_jumps": 0, "m_ex": -5}}, "best"),
            ("Puff vs Yoshi: refuses under 200 edgeguards, answers above", {"attacker": "Pr", "state": {
                "opp": "Ys", "o_ex": 40, "o_y": -30}}, "gate")):
        s = T.call("edgeguard", {"mode": "similar", **args})
        if s.get("error") == "eglib index missing":
            check(f"edgeguard similar {label} (eglib index missing: skipped)", True, s["build"])
            continue
        if want == "gate":
            n = s.get("edgeguards_vs_opp", 0)
            check(f"edgeguard similar {label}", ("too few" in str(s.get("error"))) == (n < MIN_EDGEGUARDS), n)
        else:
            check(f"edgeguard similar {label}: neighbours and a held-out best",
                  s.get("neighbours", 0) >= 100 and bool(s.get("what_they_do")) and s.get("best") is not None,
                  s.get("coach") or s.get("error"))
