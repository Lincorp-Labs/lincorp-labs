"""Engine-measured frame data: execute every move in the real game and record what is live.

Static extraction (ssbm.gt.fighters) reads move scripts, but some hitboxes and timings come
from character C code (e.g. Link/Young Link down-thrust hitboxes that only exist at runtime).
This module runs each move once from a clean state in Felk's Dolphin and records, per frame:
motion state, animation frame, the interrupt flag (Fighter+0x2218 bit 0x80), fighter-level
hurt state (x1988/x198C) and every live HitCapsule (state, damage, angle, KBG, WKB, BKB,
radius, element; lb/types.h). From that it derives hitbox windows by parameter set, the first
actionable frame and intangibility windows. Frame 1 = the first frame of the move (the frame
whose input started it).

data/gt/live/<code>.json holds one section per measurement family; a run replaces only the
sections it measures and keeps the others:
  moves                    this module (MOVES below); aerials start 70 units up and can land
                           before their last hit: landing.aerials.*.reference has the whole
                           aerial (position pinned in the air)
  landing, throws, ledge   ssbm.gt.live_extra (landing lag and auto-cancel windows, throws
                           on a Marth dummy, ledge getups and ledge intangibility)

CLI: python -m ssbm.gt.live [--only Fx,Sk] [--workers 6] [--sections moves,landing,throws,ledge]
                            [--engine-prefix live]          -> data/gt/live/<code>.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from pathlib import Path

from .. import decomp
from .. import scenario as scn
from ..config import DATA
from ..engine import layout as L
from ..engine.apply import Applier
from ..engine.felk import Engine  # noqa: F401  (types)
from ..engine.sim import backend_label, launch_engine          # SSBM_ENGINE, default the sim (2026-11-13)
from ..engine.gecko import MatchSpec, Slot
from ..engine.pad import stick

OUT = DATA / "gt" / "live"
SECTIONS = ("moves", "landing", "throws", "ledge")
MS = decomp.common_motion_states()
WAIT, FALL = MS["ftCo_MS_Wait"], MS["ftCo_MS_Fall"]
HIT_SIZE = 0x138
PREP = {MS[n] for n in ("ftCo_MS_Dash", "ftCo_MS_Run", "ftCo_MS_RunBrake", "ftCo_MS_Turn", "ftCo_MS_TurnRun",
                        "ftCo_MS_Squat", "ftCo_MS_SquatWait", "ftCo_MS_KneeBend", "ftCo_MS_GuardOn", "ftCo_MS_Guard",
                        "ftCo_MS_WalkSlow", "ftCo_MS_WalkMiddle", "ftCo_MS_WalkFast")}

# (name, start "ground"|"air", per-frame input program); facing right, opponent far away
MOVES = [
    ("jab", "ground", [{"A": True}]),
    # tilts: in-game 0.5 (raw 40); a Felk 0.5 would reach the game as 0.8 (smash territory)
    ("forward tilt", "ground", [{**stick(0.5, 0.0), "A": True}]),
    ("up tilt", "ground", [{**stick(0.0, 0.5), "A": True}]),
    ("down tilt", "ground", [{**stick(0.0, -0.5), "A": True}]),
    ("forward smash", "ground", [{"CStickX": 1.0}]),
    ("up smash", "ground", [{"CStickY": 1.0}]),
    ("down smash", "ground", [{"CStickY": -1.0}]),
    ("grab", "ground", [{"Z": True}]),
    ("dash attack", "ground", [{"StickX": 1.0}] * 4 + [{"StickX": 1.0, "A": True}]),
    ("neutral special", "ground", [{"B": True}]),
    ("side special", "ground", [{"B": True, "StickX": 1.0}]),
    ("up special", "ground", [{"B": True, "StickY": 1.0}]),
    ("down special", "ground", [{"B": True, "StickY": -1.0}]),
    ("spot dodge", "ground", [{"R": True, "TriggerRight": 1.0}] * 3 + [{"R": True, "TriggerRight": 1.0, "StickY": -1.0}]),
    ("neutral air", "air", [{"A": True}]),
    ("forward air", "air", [{"CStickX": 1.0}]),
    ("back air", "air", [{"CStickX": -1.0}]),
    ("up air", "air", [{"CStickY": 1.0}]),
    ("down air", "air", [{"CStickY": -1.0}]),
    ("air dodge", "air", [{"R": True, "TriggerRight": 1.0}]),
    ("neutral special (air)", "air", [{"B": True}]),
    ("side special (air)", "air", [{"B": True, "StickX": 1.0}]),
    ("up special (air)", "air", [{"B": True, "StickY": 1.0}]),
    ("down special (air)", "air", [{"B": True, "StickY": -1.0}]),
]


def _ops(fp: int) -> list:
    ops = [("s32", fp + L.fighter_offset("motion_id")), ("f32", fp + L.fighter_offset("cur_anim_frame")),
           ("u8", fp + 0x2218), ("s32", fp + L.fighter_offset("x1988")), ("s32", fp + L.fighter_offset("x198C")),
           ("s32", fp + L.fighter_offset("ground_or_air"))]
    base = fp + L.fighter_offset("x914")
    for i in range(4):
        b = base + i * HIT_SIZE
        ops += [("s32", b), ("f32", b + 0xC), ("s32", b + 0x20), ("u32", b + 0x24), ("u32", b + 0x28),
                ("u32", b + 0x2C), ("f32", b + 0x1C), ("u32", b + 0x30)]
    return ops


def _decode(row: list) -> dict:
    v = row[1:]
    d = {"motion": v[0], "frame": v[1], "iasa": bool(v[2] & 0x80), "hurt": max(v[3], v[4]), "airborne": bool(v[5]), "hits": []}
    for i in range(4):
        st, dmg, ang, kbg, wkb, bkb, r, el = v[6 + i * 8: 14 + i * 8]
        if st:
            d["hits"].append((i, round(dmg, 2), ang, kbg, wkb, bkb, round(r, 3), el))
    return d


def motion_names(code: str) -> dict[int, str]:
    """Motion state id -> short decomp name: the common states, then the fighter's own. Only
    ids from ftCo_MS_Count up are taken from the fighter's enum and *Count aliases are skipped
    (ftFx_MS_SelfCount = 35 would otherwise rename FallSpecial, ftCo_MS_Count the first special
    state). Clones have no enum of their own: their state table is sized by the original's
    (ftCl_Init_MotionStateTable[ftLk_MS_SelfCount]), so that enum names their states."""
    from .fighters import roster
    kind_dir = next(r.kind_dir for r in roster() if r.code == code)
    count = MS["ftCo_MS_Count"]
    names = decomp.invert({k: v for k, v in MS.items() if not k.endswith("Count")})
    own = {k: v for k, v in decomp.fighter_motion_states(kind_dir).items() if v >= count and not k.endswith("Count")}
    if not own:
        prefix = None
        for p in sorted((decomp.FT / "kinds" / kind_dir).glob("*.c")):
            m = re.search(r"MotionState\s+\w+_Init_MotionStateTable\[(ft\w+?)_MS_SelfCount\]", p.read_text(encoding="utf-8"))
            if m:
                prefix = m[1] + "_MS_"
                break
        if prefix:
            for r in roster():
                own.update({k: v for k, v in decomp.fighter_motion_states(r.kind_dir).items()
                            if k.startswith(prefix) and v >= count and not k.endswith("Count")})
    names.update(decomp.invert(own))
    return {k: v.split("_MS_")[-1] for k, v in names.items()}


def _spans(xs: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for x in xs:
        if out and out[-1][1] == x - 1:
            out[-1][1] = x
        else:
            out.append([x, x])
    return out


def measure_move(eng: Engine, fp: int, program: list[dict], start_motion: int, max_frames: int = 150,
                 names: dict | None = None, start_name: str | None = None) -> dict:
    """start_name: measure from the first frame in that motion (e.g. "Attack12" for jab 2, which
    the program reaches through jab 1) instead of the first frame that left start_motion."""
    names = names or decomp.invert(MS)
    ops = _ops(fp)
    inputs = [{0: p} for p in program] + [{}] * max_frames
    rows = eng.run(inputs[: len(program) + max_frames], trace=ops)
    frames = [_decode(r) for r in rows]
    # the move starts on the first frame whose state is neither the start state nor a
    # preparatory state the input program passes through (dash before a dash attack, ...)
    if start_name:
        start = next((i for i, d in enumerate(frames) if i > 0 and names.get(d["motion"]) == start_name), None)
    else:
        start = next((i for i, d in enumerate(frames) if i > 0 and d["motion"] != start_motion and d["motion"] not in PREP), None)
    if start is None:
        return {"error": f"the input never reached {start_name}" if start_name else "the input did not change the state"}
    seq = frames[start:]  # seq[0] = state after the move's first frame -> "frame 1"
    motions = []
    for k, d in enumerate(seq):
        name = names.get(d["motion"], d["motion"])
        if not motions or motions[-1][0] != name:
            motions.append([name, k + 1])
    # one entry per distinct parameter set; capsules on different bones with the same
    # parameters share the entry and their frames are unioned
    frames_by_key: dict = {}
    for k, d in enumerate(seq):
        for (i, dmg, ang, kbg, wkb, bkb, r, el) in d["hits"]:
            frames_by_key.setdefault((dmg, ang, kbg, wkb, bkb, r, el), set()).add(k + 1)
    windows = {key: _spans(sorted(fr)) for key, fr in frames_by_key.items()}
    hitboxes = [{"damage": k[0], "angle": k[1], "kbg": k[2], "wkb": k[3], "bkb": k[4], "size": k[5], "element": k[6],
                 "frames": v} for k, v in sorted(windows.items(), key=lambda kv: kv[1][0][0])]
    actionable = next((k + 1 for k, d in enumerate(seq) if k > 0 and (d["iasa"] or d["motion"] in (WAIT, FALL))), None)
    intang = [k + 1 for k, d in enumerate(seq) if d["hurt"] == 2]
    invinc = [k + 1 for k, d in enumerate(seq) if d["hurt"] == 1]

    return {"motions": motions, "hitboxes": hitboxes,
            "first_active": min((w[0][0] for w in windows.values()), default=None),
            "actionable": actionable, "intangible": _spans(intang), "invincible": _spans(invinc),
            "frames_recorded": len(seq)}


def measure_character(code: str, name: str = "live") -> dict:
    out: dict = {"code": code, "character": scn.CAST.get(code, code), "measured": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "engine": backend_label(), "moves": {}}
    ground = scn.normalize({"name": "live", "stage": "GrNLa.dat", "players": [
        {"port": 1, "character": code, "x": -40, "y": 0, "facing": 1, "percent": 0, "state": {"preset": "standing"}},
        {"port": 2, "character": "Pr", "x": 75, "y": 0, "facing": -1, "percent": 0, "state": {"preset": "standing"}}]})
    air = scn.normalize({"name": "live", "stage": "GrNLa.dat", "players": [
        {"port": 1, "character": code, "x": -40, "y": 70, "facing": 1, "percent": 0, "state": {"preset": "airborne"}},
        {"port": 2, "character": "Pr", "x": 75, "y": 0, "facing": -1, "percent": 0, "state": {"preset": "standing"}}]})
    names = motion_names(code)
    with launch_engine(MatchSpec("GrNLa.dat", [Slot(code), Slot("Pr", color=1)]), name=name, speed=0.0, video="Null") as eng:
        eng.wait_for_match()
        eng.save("base")
        fp = eng.fighter_ptrs()[0]
        for start, sc in (("ground", ground), ("air", air)):
            eng.load("base")
            Applier(eng, sc).apply()
            eng.save(start)
        for mname, start, program in MOVES:
            eng.load(start)
            start_motion = eng.mem([("s32", fp + L.fighter_offset("motion_id"))])[0]
            try:
                out["moves"][mname] = {"start": start, "input": program,
                                       **measure_move(eng, fp, program, start_motion, names=names)}
            except Exception as e:  # keep going: one odd move must not lose the character
                out["moves"][mname] = {"error": f"{type(e).__name__}: {e}"}
        out["moves"].update(measure_jab_combo(eng, fp, names))
    return out


def measure_jab_combo(eng: Engine, fp: int, names: dict, max_gap: int = 30) -> dict:
    """Jab 2 and jab 3, each measured from its own first frame: A is held between presses and
    released for one frame before the next, which is pressed and then held, at the earliest gap
    that enters Attack12, then Attack13. Tapping would count a press and a release per jab toward
    the rapid jab (ftCo_Attack_800D6A50: x1A54 counts both edges against co_attrs
    rapid_jab_window) and can turn jab 3 into Attack100. No Attack12/13: an error entry."""
    out: dict = {}
    hold = {"A": True}
    program = [hold]
    for mname, target in (("jab 2", "Attack12"), ("jab 3", "Attack13")):
        found = None
        for gap in range(2, max_gap + 1):
            prog = program + [hold] * (gap - 2) + [{}] + [hold]
            eng.load("ground")
            rows = eng.run([{0: p} for p in prog + [hold] * 10], trace=[("s32", fp + L.fighter_offset("motion_id"))])
            if any(names.get(r[1]) == target for r in rows):
                found = prog
                break
        if found is None:
            out[mname] = {"error": f"no {target} within {max_gap} frames of the previous press"}
            break
        eng.load("ground")
        try:
            out[mname] = {"start": "ground", "input": "A held, released one frame before each press; held after the last",
                          "presses": [i for i, p in enumerate(found) if p and (i == 0 or not found[i - 1])], "state": target,
                          **measure_move(eng, fp, found + [hold] * 150, WAIT, max_frames=0, names=names, start_name=target)}
        except Exception as e:  # noqa: BLE001
            out[mname] = {"error": f"{type(e).__name__}: {e}"}
        program = found
    return out


def merge_write(code: str, data: dict, sections: list[str]) -> dict:
    """Replace `sections` of data/gt/live/<code>.json with those in `data`, keep the rest."""
    path = OUT / f"{code}.json"
    try:
        out = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:                           # cut off by a run that was stopped mid-write: measured again
        out = {}
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    for k in ("code", "character", "engine"):
        if k in data:
            out[k] = data[k]
    for sec in sections:
        if sec in data:
            out[sec] = data[sec]
            out.setdefault("section_measured", {})[sec] = data.get("measured", stamp)
    out["measured"] = stamp
    tmp = path.with_name(path.name + ".part")    # whole or not at all: a measuring run may be stopped at any moment
    tmp.write_text(json.dumps(out, indent=1), encoding="utf-8")
    tmp.replace(path)
    return out


def _errors(v) -> list[str]:
    """Every "error" value nested anywhere in a measured section."""
    if isinstance(v, dict):
        return ([str(v["error"])] if "error" in v else []) + [e for k, x in v.items() if k != "error" for e in _errors(x)]
    if isinstance(v, list):
        return [e for x in v for e in _errors(x)]
    return []


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.gt.live")
    ap.add_argument("--only")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--sections", default="moves", help=f"comma list of {','.join(SECTIONS)}")
    ap.add_argument("--engine-prefix", default="live", help="engine user-dir name prefix (data/engine/users/<prefix><i>)")
    args = ap.parse_args(argv)
    codes = args.only.split(",") if args.only else list(scn.CAST)
    sections = [s for s in args.sections.split(",") if s]
    bad = [s for s in sections if s not in SECTIONS]
    if bad:
        ap.error(f"unknown section(s) {bad}; choose from {SECTIONS}")
    extra = [s for s in sections if s != "moves"]
    OUT.mkdir(parents=True, exist_ok=True)
    todo = list(codes)
    lock = threading.Lock()
    failed: list[str] = []                       # characters that did not measure: the exit code says so

    def work(i: int) -> None:
        while True:
            with lock:
                if not todo:
                    return
                code = todo.pop(0)
            t0 = time.time()
            try:
                data: dict = {}
                if "moves" in sections:
                    data.update(measure_character(code, name=f"{args.engine_prefix}{i}"))
                if extra:
                    from .live_extra import measure_extra
                    data.update(measure_extra(code, extra, name=f"{args.engine_prefix}{i}"))
                out = merge_write(code, data, sections)
                parts = []
                if "moves" in data:
                    mv = data["moves"]           # a two-hit jab has no jab 3: that is the character, not a failure
                    absent = [k for k, m in mv.items() if str(m.get("error", "")).startswith(("no Attack12", "no Attack13"))]
                    parts.append(f"{sum('error' not in m for m in mv.values())}/{len(mv) - len(absent)} moves"
                                 + (f" (no {', '.join(absent)})" if absent else ""))
                for sec in extra:
                    sd = data.get(sec) or {}
                    errs = _errors(sd)               # an aerial / option that failed inside an otherwise good section
                    parts.append(f"{sec} " + ("ERROR " + sd["error"] if "error" in sd else
                                              f"{len(errs)} errors (first: {errs[0][:160]})" if errs else "ok"))
                print(f"ok   {code} {out.get('character', code):<16} {', '.join(parts)} ({time.time() - t0:.0f}s)", flush=True)
            except Exception as e:
                failed.append(code)
                print(f"FAIL {code}: {type(e).__name__}: {e}", flush=True)

    ths = [threading.Thread(target=work, args=(i,)) for i in range(max(1, args.workers))]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
