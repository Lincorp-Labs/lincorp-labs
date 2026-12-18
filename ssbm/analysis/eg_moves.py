"""Edgeguard moves from any start: a short move phrase -> a step program, its hitboxes measured per waiting time, and
the press windows against a recovery library entry.

Why: ssbm.analysis.edgeguard presses its named moves from standing on the stage only, timed by reach.envelope (hitboxes measured once from a standing Wait: the same for any
wait, since standing does not move). Jigglypuff edgeguards from the ledge and from the air (ledge drop / ledge hop
into an aerial, several jumps out, Pound, Rest), and an attacker in the air falls while it waits, so its reach depends
on how long it waited. Here a program's hitboxes are measured on the sim for every wait t in a grid (the attacker
alone, the other fighter far away on the stage), in stage coordinates from the ledge, and cached per attacker, stage,
start and program.

Move phrase (tokens left to right, the last one the action; the stick drifts toward the victim between them):
  drop        let go of the ledge (stick down) and wait until out of the Cliff states (ledge start)
  hop         drop, then a midair jump (a "ledge hop")
  jump        a jump (from the ground: until airborne); a jump right after another waits for the fall first
  fall        wait until falling (vy <= 0): the next action is a falling one
  ff          fast fall (after the peak)
  nair fair bair uair dair   the aerial, by the c-stick relative to the fighter's facing (bair = toward her back)
  rest        down-B; pound: side-B toward the victim (Jigglypuff's Pound); any character's specials by these inputs
e.g. "hop bair", "drop nair", "jump jump bair", "fall fair", "jump rest", "pound". A jump is pressed with the stick
neutral (a multi-jumper's jump with the stick back turns her around, which would turn a bair into a fair).

Starts (recovery_lib.place_attacker): stage (standing dx inside the ledge), ledge (hanging, facing the stage), air
(dx past the ledge, y above its height, facing; falls while it waits).

    python -m ssbm.analysis.eg_moves show --attacker Pr --move "hop bair" --start ledge [--stage FD]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time

from ..config import DATA, write_atomic
from ..engine import layout as L
from . import recovery as RV
from . import recovery_lib as RL

ENV = DATA / "analysis" / "edgeguard" / "envelopes"
AERIALS = ("nair", "fair", "bair", "uair", "dair")
T_STEP, T_MAX, AFTER = 2, 120, 70      # waits measured: 0, 2, ..., 120 frames; frames measured after the wait
MARGIN = 6.0


def program(move: str, facing: int, start_kind: str, toward: float = 1.0) -> list[dict]:
    """The phrase as engine_scene steps (state names in conditions; ssbm.mcp.tools._steps resolves them)."""
    toks = move.lower().replace("-", " ").split()
    if not toks:
        raise ValueError("empty move")
    drift = {"StickX": toward}
    out: list[dict] = []
    jumped = False
    # stick down held until she is off the ledge (a press during CliffCatch is not read: only CliffWait drops)
    drop = [{"hold": {}, "until": [["self", "motion", "eq", ["CliffWait"]]], "max": 30},
            {"hold": {"StickY": -1.0}, "until": [["self", "motion", "notin", ["Cliff*"]]], "max": 40}]
    # a midair jump: X pulsed until she rises (a multi-jumper's next jump is only taken once the last one stops rising,
    # measured on Jigglypuff 2026-12-04: X 14 frames after a jump is ignored, 30 after is taken)
    # (pressed, released, pressed, ...: each step ends at once when she is already rising, so no second jump comes out;
    # plain steps, since the sim's fork probe does not take cycled "pads")
    rising = [["self", "vy", ">", 0.5]]
    air_jump = [{"hold": {"X": True} if k % 2 == 0 else {}, "until": rising, "max": 1} for k in range(30)] +         [{"hold": drift, "frames": 1}]
    for i, tk in enumerate(toks):
        last = i == len(toks) - 1
        if tk in ("drop", "hop"):
            if start_kind != "ledge":
                raise ValueError(f"'{tk}' needs the ledge start")
            out += drop
            if tk == "hop":
                out += air_jump
                jumped = True
        elif tk == "jump":
            if jumped:
                out.append({"hold": drift, "until": [["self", "vy", "<=", 0]], "max": 45})
            if start_kind == "stage" and not jumped and not any("drop" in t for t in toks[:i]):
                out += [{"hold": {"X": True}, "frames": 1},
                        {"hold": drift, "until": [["self", "airborne", "eq", 1]], "max": 15},
                        {"hold": drift, "frames": 1}]       # from the ground: a short hop
            else:
                out += air_jump
            jumped = True
        elif tk == "fall":
            out.append({"hold": drift, "until": [["self", "vy", "<=", 0]], "max": 40})
        elif tk == "ff":
            out += [{"hold": drift, "until": [["self", "vy", "<=", 0]], "max": 40}, {"hold": {"StickY": -1.0}, "frames": 1}]
        elif tk in AERIALS or tk in ("rest", "pound"):
            if not last:
                raise ValueError(f"'{tk}' must be the last word of the move")
            pad = {"nair": {"A": True}, "fair": {"CStickX": float(facing)}, "bair": {"CStickX": float(-facing)},
                   "uair": {"CStickY": 1.0}, "dair": {"CStickY": -1.0}, "rest": {"B": True, "StickY": -1.0},
                   "pound": {"B": True, "StickX": toward}}[tk]
            if tk in AERIALS and tk != "nair":           # A with the stick held sideways is a fair / bair
                pad = {**pad, **drift}
            out += [{"hold": pad, "frames": 1}, {"hold": drift if tk != "rest" else {}, "frames": 40}]
        else:
            raise ValueError(f"unknown word {tk!r} in {move!r}; words: drop hop jump fall ff {' '.join(AERIALS)} rest pound")
    if toks[-1] not in AERIALS + ("rest", "pound"):
        raise ValueError(f"{move!r}: end with an action ({', '.join(AERIALS)}, rest, pound)")
    return out


def start_facing(start: dict | None, move: str) -> int:
    k = (start or {}).get("kind", "stage")
    if k == "ledge":
        return -1
    if (start or {}).get("facing") in (1, -1):
        return int(start["facing"])
    # in the air with no facing given: the way a player faces for the move (a bair is done facing the stage)
    return -1 if "bair" in move else 1


def _key(attacker, stage_file, start, steps) -> str:
    h = hashlib.sha1(json.dumps([attacker, stage_file, start, steps, T_STEP, T_MAX, AFTER], sort_keys=True).encode())
    return h.hexdigest()[:12]


def envelope(attacker: str, victim: str, stage_file: str, start: dict | None, steps: list[dict], workers: int = 4,
             progress=lambda *a: None) -> dict:
    """{t: [[j, [[ax, ay, bx, by, r], ...]], ...]}: the program's active hitboxes on frame j (from the run's start,
    the wait included) after waiting t frames, in ledge coordinates (x - ledge x, y - ledge height). Cached."""
    from .. import scenario as scn
    from ..engine.pool import EnginePool, Program
    from ..mcp.tools import _steps as resolve_names
    from .reach import HB_OFF, HB_SIZE
    st = RV.stage(stage_file)
    path = ENV / f"{attacker}-{stage_file.removesuffix('.dat')}-{_key(attacker, stage_file, start, steps)}.json"
    if path.exists():
        return {int(k): v for k, v in json.loads(path.read_text(encoding="utf-8"))["by_wait"].items()}
    t0 = time.time()
    sc = RL._scenario(victim, st, 30.0, 0.0, attacker)
    sc["players"][1].update({"x": st.left + 20.0, "y": 0.0, "state": {"preset": "standing"}, "facing": 1})
    RL.place_attacker(sc, st, 2.0, start)
    sc = scn.normalize(sc)
    prog = resolve_names(steps, [attacker, victim], 0)
    nothing = Program("nothing", "escape", {}, steps=[{"pad": {}, "frames": 1}])
    out = {}
    with EnginePool(sc, workers, backend="sim") as pool:
        eng = pool.engines[0]
        fp = pool.fps[id(eng)][0]
        ops = [("s32", fp + L.fighter_offset("motion_id"))]
        for i in range(4):
            h = fp + HB_OFF + i * HB_SIZE
            ops += [("u32", h), ("f32", h + 0x58), ("f32", h + 0x5C), ("f32", h + 0x4C), ("f32", h + 0x50), ("f32", h + 0x1C)]
        ts = list(range(0, T_MAX + 1, T_STEP))
        rows = pool.run([(t, {0: Program(f"w{t}", "reach", {}, steps=([{"pad": {}, "frames": t}] if t else []) + prog),
                              1: nothing}) for t in ts], T_MAX + AFTER, ops)
        for t, tr in rows:
            frames = []
            for row in tr:
                # row: [j, motion, then per hitbox: state, x, y, previous x, previous y, radius]
                hbs = [[round(row[3 + 6 * i] - st.right, 2), round(row[4 + 6 * i] - st.ledge_y, 2),
                        round(row[5 + 6 * i] - st.right, 2), round(row[6 + 6 * i] - st.ledge_y, 2), round(row[7 + 6 * i], 2)]
                       for i in range(4) if row[2 + 6 * i]]
                if hbs and row[0] >= t:
                    frames.append([row[0], hbs])
            out[t] = frames
    ENV.mkdir(parents=True, exist_ok=True)
    write_atomic(path, json.dumps({"attacker": attacker, "stage": stage_file, "start": start, "steps": steps,
                                   "by_wait": out}))
    progress(f"envelope {attacker} {path.name}: {time.time() - t0:.0f}s")
    return out


def windows(entry: dict, env: dict, margin: float = MARGIN) -> list[tuple[int, float]]:
    """[(wait t, gap)] for every measured wait whose hitboxes come within `margin` of the entry's stored hurt capsules
    (frame for frame +-1), as edgeguard.windows does for standing moves."""
    from .reach import min_gaps
    hurt = {int(j): [((a, b), (c, d), r) for a, b, c, d, r in caps] for j, caps in entry["hurt"].items()}
    if not hurt:
        return []
    last = max(hurt)
    samples = [(t, j, *hb) for t, frames in env.items() if t <= last for j, hbs in frames if j <= last + 1 for hb in hbs]
    got = min_gaps(samples, hurt, 1)
    return sorted((t, round(g, 2)) for t, g in got.items() if g is not None and g <= margin)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["show"])
    ap.add_argument("--attacker", default="Pr")
    ap.add_argument("--victim", default="Fx")
    ap.add_argument("--move", required=True)
    ap.add_argument("--start", default="ledge")
    ap.add_argument("--stage", default="FD")
    a = ap.parse_args()
    start = {"kind": a.start}
    steps = program(a.move, start_facing(start, a.move), a.start)
    env = envelope(a.attacker, a.victim, RV.stage_file(a.stage), start, steps, progress=print)
    for t in (0, 10, 20):
        fr = env.get(t, [])
        print(t, fr[:1], f"... {len(fr)} active frames" if fr else "no hitbox")


if __name__ == "__main__":
    main()
