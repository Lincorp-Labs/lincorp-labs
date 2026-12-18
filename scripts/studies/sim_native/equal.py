"""The native Windows build of the sim against the WSL build, frame for frame (2026-12-03).

`python -m ssbm.sim check` proves a sim build equal to Dolphin on 15 short cases. This is the wider net between the
two sim builds themselves (gcc-13 on Linux, clang 19 on Windows): a long match of seeded random inputs on both, every
frame compared bit for bit: the trace ssbm.sim.check uses (motion, animation frame, positions, velocities, percent,
hitlag, flag bytes, stocks, hitboxes), the hurt capsules, the RNG seed, and the whole Fighter struct of both fighters
as GameCube bytes (pointers excluded, as in check --layout: their values are addresses).

    python scripts/studies/sim_native/equal.py [--frames 3000] [--seeds 2] [--pairs Fx:Fc:GrNLa.dat,...]
        [--segment 200 | --segment 0] [--no-images] [--wsl-lib WSL_PATH/libmelee_core.so]

Each engine is a worker of its own; SSBM_SIM_NATIVE is switched between the two launches. From Git Bash, a --wsl-lib
path needs MSYS_NO_PATHCONV=1 (the shell rewrites Unix-style paths).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from ssbm.engine import layout as L  # noqa: E402
from ssbm.engine import setups  # noqa: E402
from ssbm.engine.pool import EnginePool  # noqa: E402
from ssbm.engine.gecko import MatchSpec, Slot  # noqa: E402
from ssbm.engine.sim import SimEngine  # noqa: E402
from ssbm.sim import check, native  # noqa: E402
from ssbm.sim import layout as SL  # noqa: E402

# every legal stage, and the fighters with the most machinery of their own (items, projectiles, tethers, a partner
# is excluded: the sim has no Nana), next to the ones the searches use
PAIRS = [("Fx", "Fc", "GrNLa.dat"), ("Sk", "Fx", "GrNBa.dat"), ("Pe", "Ca", "GrSt.dat"), ("Ms", "Sk", "GrOp.dat"),
         ("Pr", "Ss", "GrIz.dat"), ("Fc", "Pe", "GrPs.dat"), ("Lk", "Zd", "GrNLa.dat"), ("Ys", "Lg", "GrNBa.dat"),
         ("Gn", "Dr", "GrSt.dat"), ("Pk", "Mt", "GrNLa.dat"), ("Dk", "Kp", "GrNBa.dat"), ("Ns", "Cl", "GrOp.dat"),
         ("Mr", "Fe", "GrIz.dat"), ("Gw", "Pc", "GrPs.dat"), ("Kb", "Fx", "GrNLa.dat")]
DIRS = [(0.0, 0.0), (1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0), (0.7, 0.7), (-0.7, 0.7), (0.7, -0.7), (-0.7, -0.7)]


def inputs(rng: random.Random, frames: int) -> list[dict]:
    """Per frame {port: pad}: each port holds a random pad for 1 to 14 frames (sticks on the 9 directions or anywhere,
    a button or two, the C-stick, an analog trigger now and then)."""
    out = [dict() for _ in range(frames)]
    for port in (0, 1):
        j = 0
        while j < frames:
            pad: dict = {}
            r = rng.random()
            if r < 0.75:
                x, y = rng.choice(DIRS)
            else:
                x, y = round(rng.uniform(-1, 1), 2), round(rng.uniform(-1, 1), 2)
            if x:
                pad["StickX"] = x
            if y:
                pad["StickY"] = y
            for b, p in (("A", 0.22), ("B", 0.18), ("X", 0.14), ("Z", 0.06), ("R", 0.08), ("L", 0.05)):
                if rng.random() < p:
                    pad[b] = True
                    if b in ("R", "L"):
                        pad["TriggerRight" if b == "R" else "TriggerLeft"] = 1.0
            if rng.random() < 0.12:
                cx, cy = rng.choice(DIRS[1:5])
                pad["CStickX" if cx else "CStickY"] = cx or cy
            if rng.random() < 0.04:
                pad["TriggerRight"] = round(rng.uniform(0.2, 0.9), 2)
            for _ in range(rng.randint(1, 14)):
                if j < frames:
                    out[j][port] = pad
                    j += 1
    return out


WSL_LIB = ""        # --wsl-lib: another WSL build of the library (a path inside WSL) in place of the main one


def run(chars, stage, frames, seed, use_native: bool, size: int, segment: int) -> tuple[list, float]:
    """One build's rows. segment 0: one match from its start, `frames` long (the fighters begin far apart and random
    pads seldom bring them together: movement, specials, ledges, deaths). segment N: the fighters stood 9 units apart,
    the second at 40%, and that moment replayed every N frames with new pads, so every stretch opens with hits, grabs,
    shields and what follows them."""
    os.environ["SSBM_SIM_NATIVE"] = "1" if use_native else "0"
    os.environ.pop("SSBM_SIM_LIB", None)
    if WSL_LIB and not use_native:
        os.environ["SSBM_SIM_LIB"] = WSL_LIB       # SimEngine forwards it through WSLENV
    t0 = time.time()
    rng = random.Random(seed)

    def ops_of(eng, fps):
        ops = check.wide_ops(eng) + check.hurt_ops(eng) + [("u32", L.symbols()["seed"].address)]
        return ops + ([(f"raw:{size}", fps[s]) for s in (0, 1)] if size else [])

    if not segment:
        eng = SimEngine.launch(MatchSpec(stage, [Slot(chars[0]), Slot(chars[1], color=1)]),
                               name=f"equal-{'native' if use_native else 'wsl'}")
        try:
            fps = eng.wait_for_match()
            rows = eng.run(inputs(rng, frames), ops_of(eng, fps))
        finally:
            eng.close()
        return rows, time.time() - t0
    rows = []
    with EnginePool(setups.hit_scenario(chars[0], chars[1], stage, 40.0, 9.0), 1, backend="sim") as pool:
        eng = pool.engines[0]
        ops = ops_of(eng, pool.fps[id(eng)])
        for k in range(0, frames, segment):
            eng.load("root")
            rows += [[k + r[0]] + list(r[1:]) for r in eng.run(inputs(rng, min(segment, frames - k)), ops)]
    return rows, time.time() - t0


def compare(a: list, b: list, leaves: list, chars=("", ""), images: bool = True) -> tuple[list[str], list[str], list[str]]:
    """(gameplay differences, hurt capsule differences, pointer-only differences), each capped at 2000 lines. The
    trace columns bit for bit (hurt capsule coordinates listed apart: the bones' poses, which ssbm.sim.check holds
    to Dolphin only loosely, against the state the game plays on); the struct images over the layout's
    leaves, pointers excluded. Fighter.u is a union of every character's variables: only the fighter's own member is
    read (as ssbm.sim.memory does), and a leaf of another union that lies over a pointer of a sibling member (a
    word that holds an item's address in Peach, a counter in someone else) is listed apart: its value is an address,
    which differs between two builds by where their heaps put things, not by what the game did."""
    diffs, hurt, ptrs = [], [], []
    if len(a) != len(b):
        return [f"row counts differ: {len(a)} / {len(b)}"], hurt, ptrs
    names = check.op_names() + [f"P{s + 1}.hurt{i}.{c}" for s in (0, 1) for i in range(15) for c in ("ax", "ay", "bx", "by")]
    names.append("rng seed")
    pointer_bytes = set()
    for g_off, g_size, g_kind, *_r in leaves:
        if g_kind == "p":
            pointer_bytes.update(range(g_off, g_off + g_size))
    tail = 2 if images else 0
    for ra, rb in zip(a, b):
        if ra == rb:
            continue
        for k, (x, y) in enumerate(zip(ra[1:len(ra) - tail], rb[1:len(rb) - tail])):
            xb = struct.pack(">d", x) if isinstance(x, float) else x
            yb = struct.pack(">d", y) if isinstance(y, float) else y
            if xb != yb:
                name = names[k] if k < len(names) else f"op{k}"
                (hurt if ".hurt" in name else diffs).append(f"frame {ra[0]}: {name} wsl={x!r} native={y!r} "
                                                            f"(motions {ra[1]} / {ra[1 + len(check.op_names()) // 2]})")
        for s in (0, 1) if images else ():
            d, m = bytes.fromhex(ra[-2 + s]), bytes.fromhex(rb[-2 + s])
            if d == m:
                continue
            for g_off, g_size, g_kind, *_r, path, union in leaves:
                if g_kind == "p" or d[g_off:g_off + g_size] == m[g_off:g_off + g_size]:
                    continue
                if (union or "").startswith("u|") and union[2:] != chars[s].lower():
                    continue
                line = (f"frame {ra[0]}: P{s + 1}.{path} wsl={d[g_off:g_off + g_size].hex()} "
                        f"native={m[g_off:g_off + g_size].hex()}")
                (ptrs if union and not pointer_bytes.isdisjoint(range(g_off, g_off + g_size))
                 else hurt if path.startswith("hurt_capsules") else diffs).append(line)
        if len(diffs) > 2000 or len(hurt) > 2000:
            break
    return diffs, hurt, ptrs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--frames", type=int, default=3000)
    ap.add_argument("--seeds", type=int, default=2)
    ap.add_argument("--seed", type=int, default=None, help="this seed only")
    ap.add_argument("--pairs", default="")
    ap.add_argument("--out", default=str(Path(__file__).with_name("equal.json")))
    ap.add_argument("--wsl-lib", default="", help="another WSL build's libmelee_core.so (a path inside WSL)")
    ap.add_argument("--no-images", action="store_true",
                    help="the trace, hurt capsules and RNG seed only (several times faster; the whole Fighter structs "
                         "are what costs)")
    ap.add_argument("--segment", type=int, default=200,
                    help="restart from a close-range standing moment every N frames (0: one match from its start)")
    a = ap.parse_args()
    global WSL_LIB
    WSL_LIB = a.wsl_lib
    pairs = [tuple(p.split(":")) for p in a.pairs.split(",")] if a.pairs else PAIRS
    wsl_map = SL.build(SL.LAYOUT_DIR)["roots"]["Fighter"]
    nat_map = SL.build(native.layout_dir())["roots"]["Fighter"]
    if wsl_map["leaves"] != nat_map["leaves"]:
        print("note: the two builds' layout maps differ; struct images are compared over the WSL map's leaves")
    size = 0 if a.no_images else wsl_map["gc_size"]
    results, failed, gameplay_failed, frames_total, hits_total = [], 0, 0, 0, 0
    for c1, c2, stage in pairs:
        for seed in ([a.seed] if a.seed is not None else range(a.seeds)):
            w, tw = run((c1, c2), stage, a.frames, seed, False, size, a.segment)
            n, tn = run((c1, c2), stage, a.frames, seed, True, size, a.segment)
            diffs, hurt, ptrs = compare(w, n, wsl_map["leaves"], (c1, c2), bool(size))
            per = len(check.op_names()) // 2          # columns per fighter; motion_id first, percent fourth
            motions = len({r[1] for r in w} | {r[1 + per] for r in w})
            dmg = [max(r[4] for r in w), max(r[4 + per] for r in w)]
            hits = sum(y[c] > x[c] for x, y in zip(w, w[1:]) for c in (4, 4 + per))      # frames a percent went up
            hits_total += hits
            st = [1 + check.op_names().index(f"P{k}.stocks") for k in (1, 2)]
            deaths = sum(y[c] < x[c] for x, y in zip(w, w[1:]) for c in st)             # stocks lost
            frames_total += len(w)
            failed += bool(diffs or hurt)
            gameplay_failed += bool(diffs)
            results.append({"pair": [c1, c2, stage], "seed": seed, "rows": len(w), "n_diffs": len(diffs), "diffs": diffs[:10],
                            "n_hurt_diffs": len(hurt), "hurt_diffs": hurt[:10],
                            "pointer_only": len(ptrs), "pointer_examples": ptrs[:3],
                            "wsl_s": round(tw, 1), "native_s": round(tn, 1), "motion_states": motions, "max_percent": dmg,
                            "hits": hits, "stocks_lost": deaths})
            print(f"{'OK  ' if not (diffs or hurt) else 'FAIL' if diffs else 'hurt'} {c1} {c2} {stage:10s} seed {seed}  {len(w)} rows  "
                  f"{motions} motion states, {hits} hits, {deaths} stocks lost, percent up to {dmg[0]:.0f} / {dmg[1]:.0f}  wsl {tw:.1f}s native {tn:.1f}s"
                  + (f"  ({len(ptrs)} address-valued union words differ)" if ptrs else "")
                  + (f"  {len(hurt)} hurt capsule values differ, first: {hurt[0]}" if hurt else "")
                  + (f"  {len(diffs)} GAMEPLAY values differ, first: {diffs[0]}" if diffs else ""), flush=True)
    Path(a.out).write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"{len(results) - failed}/{len(results)} runs equal in everything, {len(results) - gameplay_failed}/{len(results)} "
          f"in the gameplay state, over {frames_total} frames with {hits_total} hits; details in {a.out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
