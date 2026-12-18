"""The recovery library: named families of real up-B recoveries, each start simulated once and kept with its inputs,
its outcome and a tagged timeline, so an edgeguard question loads ready scenarios instead of computing paths.

Purpose: testing a move against recovering Fox Firefox angles with every coordinate and frame input determined in
advance and clear timing tags; the families are the ones Foxes use: sweetspot from low
(riding the stage wall up when close to the ledge's x), from slightly above, from 45 degrees above (Firefox down onto
the ledge), straight horizontal at about ledge height, and the imperfect ones (onto the stage, short, a late grab).

A family is a start region (dx = units past the ledge, y = height; the victim off the RIGHT side of the stage, jumps
spent, falling) and the up-B aims tried there (degrees from horizontal toward the stage; negative = downward). Each
candidate is run on the sim with nobody in the way: up-B on frame 0 (stick up), the aim held from frame 1 (the aim
is read at launch). Kept: every candidate whose path comes near the ledge (dx < 45 and |y| < 60 on some frame).
The aim snaps: a stick component under the deadzone (~0.29) counts as 0, so 75-85 degrees is straight up and +-15 is
flat (measured 2026-11-09, Fox at dx 10 aimed 75 went straight up); a candidate whose path equals an earlier one from
the same start is dropped and listed in that one's "aliases".
Fox can grab the ledge during the Firefox's travel (ftFx_SpecialAirHi_Coll runs the ledge catch,
ftCliffCommon_80081298, every travel frame; a first reading was corrected, 2026-11-09), when moving down or level:
88 of the first library's grabs interrupted the travel (slight-above, horizontal, 45-above). Rising (low, wall) he
catches it only after the travel, falling (along the wall: ends just under the ledge, catches ~13 frames later).

Each scenario carries
  id         "Fx/low-wall/x6_y-60_a85"
  start      {"dx", "y"}; "angle"; "pads": {"first", "hold"} (frame 0, then held)
  outcome    "ledge" | "stage" | "short" (dead / neither within the horizon); "detail": "sweetspot" (caught during the
             travel, or the travel ended within ledge-grab range, SWEET box, and he caught it from there), "late ledge"
             (drifted to it in helpless fall from further away), "landing" (onto the stage), "bounce" (hit the stage
             wall), "dead", "falls"; "grab": "in travel" | "after travel" for a ledge outcome
  t          timeline tags, frames from the up-B press: "launch" (travel starts), "travel_end" (helpless fall starts),
             "arrive" (the end state), "zone_in" / "zone_out" (first / last frame within 45 units of the ledge and 60 of
             its height: where an attacker on the stage can meet it)
  track      [[j, dx, y, motion, airborne], ...] every frame
  hurt       {j: [[ax, ay, bx, by, r], ...]} the hurt capsules (dx coordinates) on the zone frames: what a move's
             hitbox timing is measured against (ssbm.analysis.edgeguard.windows)

    python -m ssbm.analysis.recovery_lib build --victim Fx [--stage FD|BF|YS|DL|FoD|PS] [--workers 6] [--families ...]
    python -m ssbm.analysis.recovery_lib show --victim Fx [--family 45-above] [--outcome ledge]
    from ssbm.analysis import recovery_lib as RL
    lib = RL.load("Fx"); lib.select(family="low-wall", outcome="ledge")
Stored in data/scenarios/recovery/<victim>.json on Final Destination, <victim>-<stage file>.json on the other stages
(each stage simulated on its own: ledge x and height differ; heights here are from the ledge's, st.ledge_y). Game data
derived: never committed. Jigglypuff (no up-B recovery) has a library built from real replays instead, in the same
format: ssbm.analysis.recovery_replays.
"""
from __future__ import annotations

import argparse
import json
import math
import queue
import threading
import time
from dataclasses import dataclass, field

from ..config import DATA
from ..engine import layout as L
from ..engine.pad import stick
from . import recovery as RV

OUT = DATA / "scenarios" / "recovery"
ZONE = (45.0, 60.0)              # dx below this and |y| below this: near the ledge, where a stage attacker can meet it
HORIZON = 150
TRAVEL = {"Fx": 30, "Fc": 30}    # frames of up-B travel (Fox SpecialAirHi: 30, data/gt; Falco assumed the same, checked by
                                 # the build: a grab at the full length counts as after travel)
SWEET = (12.0, -25.0, 8.0)       # travel ending within dx <= 12 and -25 <= y <= 8 of the ledge: a sweetspot when caught
VERSION = 3                      # bumped when a family, the inputs or the record change (a stale library is rebuilt)


@dataclass
class Family:
    name: str
    xs: list[float]
    ys: list[float]
    angles: list[int]
    note: str
    pairs: list[tuple[float, float]] = field(default_factory=list)     # explicit (dx, y) starts instead of xs x ys

    def starts(self) -> list[tuple[float, float]]:
        return self.pairs or [(x, y) for x in self.xs for y in self.ys]


def _r(a, b, s):
    return [float(v) for v in range(a, b + 1, s)]


# Fox's Firefox and Falco's Fire Bird: the same input (B up, the aim at launch); the families built
FIREFOX = [
    Family("low-wall", [2.0, 4.0, 6.0, 8.0, 10.0, 12.0], _r(-100, -30, 10), [60, 65, 70, 90],
           "close to the ledge's x and low: up along the stage wall to the ledge"),
    Family("low", _r(15, 75, 10), _r(-80, -25, 11), [20, 30, 40, 50, 60, 70],
           "out and below: angled up to the ledge"),
    Family("horizontal", _r(20, 110, 10), _r(-10, 15, 5), [-18, 0, 18],
           "about ledge height: straight in"),
    Family("slight-above", _r(20, 90, 10), _r(15, 40, 5), [-18, -22, -26, -30],
           "a little above the ledge: angled slightly down to it"),
    Family("45-above", [], [], [-35, -40, -45, -50, -55],
           "about 45 degrees above: Firefox down onto the ledge",
           pairs=[(d, d + o) for d in _r(30, 100, 10) for o in (-10.0, 0.0, 10.0)]),
]
FAMILIES = {"Fx": FIREFOX, "Fc": FIREFOX}


def pads(angle: int, toward: float) -> dict:
    a = math.radians(angle)
    return {"first": {"B": True, **stick(0, 1)}, "hold": stick(toward * math.cos(a), math.sin(a))}


def _scenario(victim: str, st: RV.Stage, dx: float, y: float, attacker: str = "Pe", jumps_used: int = 2,
              velocity: tuple[float, float] | None = None, facing: int = -1) -> dict:
    """y is measured from the ledge's height (st.ledge_y: Yoshi's ledges sit 3.5 below 0)."""
    from .. import scenario as scn
    v = {"port": 2, "character": victim, "x": st.right + dx, "y": st.ledge_y + y, "facing": facing, "percent": 0.0,
         "jumps_used": jumps_used, "state": {"preset": "airborne"}}
    if velocity:
        v["velocity"] = {"self": [float(velocity[0]), float(velocity[1])], "kb": [0.0, 0.0]}
    return scn.normalize({"name": "recovery lib", "stage": st.file, "players": [
        {"port": 1, "character": attacker, "x": st.left + 25.0, "y": 0.0, "facing": 1, "state": {"preset": "standing"}},
        v]})


def _hurt_ops(vp: int) -> list:
    from .reach import HURT_LEN, HURT_OFF, HURT_SIZE
    ops = [("u8", vp + HURT_LEN)]
    for i in range(15):
        h = vp + HURT_OFF + i * HURT_SIZE
        ops += [("f32", h + 0x28), ("f32", h + 0x2C), ("f32", h + 0x34), ("f32", h + 0x38), ("f32", h + 0x1C)]
    return ops


def build(victim: str, stage_file: str = "GrNLa.dat", workers: int = 6, families: list[str] | None = None,
          progress=print) -> dict:
    """Simulate every family's candidates (sim) and store the library. Returns it."""
    from ..engine.pool import EnginePool
    st = RV.stage(stage_file)
    fams = [f for f in FAMILIES[victim] if not families or f.name in families]
    names = RV._names(victim)
    jobs = queue.Queue()
    for f in fams:
        for dx, y in f.starts():
            for a in f.angles:
                jobs.put((f.name, dx, y, a))
    n_jobs = jobs.qsize()
    out: list = []
    lock = threading.Lock()
    t0 = time.time()
    errs: list = []
    with EnginePool(_scenario(victim, st, 30.0, 0.0), workers, backend="sim") as pool:
        def work(eng) -> None:
            try:
                _work(eng)
            except BaseException as e:  # noqa: BLE001 - raised below: a library missing what this engine held is not kept
                errs.append(e)

        def _work(eng) -> None:
            vp = None
            while True:
                try:
                    fam, dx, y, a = jobs.get_nowait()
                except queue.Empty:
                    return
                eng.load("boot")
                pool._apply(eng, _scenario(victim, st, dx, y))
                vp = eng.fighter_ptrs()[1]
                p = pads(a, st.toward("right"))
                ops = [("s32", vp + L.fighter_offset("motion_id")), ("s32", vp + L.fighter_offset("ground_or_air")),
                       ("f32", vp + L.fighter_offset("cur_pos")), ("f32", vp + L.fighter_offset("cur_pos") + 4)]
                ops += _hurt_ops(vp)
                rows = eng.run([{1: p["first"]}], trace=ops, n=HORIZON,
                               steps={1: [{"pad": p["first"], "frames": 1}, {"pad": p["hold"], "frames": HORIZON}]},
                               stop=st.end_conditions(vp, RV.motion_ids(victim)))
                rec = _record(victim, fam, dx, y, a, p, rows, names, st)
                if rec:
                    with lock:
                        out.append(rec)
        ths = [threading.Thread(target=work, args=(e,)) for e in pool.engines]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
    if errs:        # until 2026-12-18 an engine's failure ended its thread alone and the rest was stored as the library
        raise errs[0]
    out.sort(key=lambda r: (r["family"], r["start"]["dx"], r["start"]["y"], r["angle"]))
    # aim aliases: the same path from the same start (the stick deadzone) is one scenario
    seen, uniq = {}, []
    for r in out:
        k = (r["family"], r["start"]["dx"], r["start"]["y"], json.dumps([t[1:3] for t in r["track"]]))
        if k in seen:
            seen[k].setdefault("aliases", []).append(r["angle"])
            continue
        seen[k] = r
        uniq.append(r)
    out = sorted(uniq, key=lambda r: r["id"])
    lib = {"version": VERSION, "victim": victim, "stage": stage_file, "side": "right", "ledge": st.right,
           "families": {f.name: {"note": f.note, "angles": f.angles} for f in fams}, "scenarios": out}
    path = lib_path(victim, stage_file)
    if families and path.exists():                     # a partial build replaces only those families
        old = json.loads(path.read_text(encoding="utf-8"))
        if old.get("version") == VERSION:
            keep = [s for s in old["scenarios"] if s["family"] not in families]
            lib["scenarios"] = sorted(keep + out, key=lambda r: r["id"])
            lib["families"] = {**old["families"], **lib["families"]}
    OUT.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(lib), encoding="utf-8")
    progress(f"{victim}: {len(out)} distinct scenarios kept of {n_jobs} candidates ({time.time() - t0:.0f}s) -> {path}")
    return lib


def _record(victim, fam, dx, y, a, p, rows, names, st) -> dict | None:
    track, hurt = [], {}
    launch = travel_end = zone_in = zone_out = None
    bounce = False
    for r in rows:
        j, m, air, x, yy = r[0], r[1], r[2], r[3], r[4]
        mn = names.get(m, str(m))
        d = round(x - st.right, 2)
        yy = yy - st.ledge_y
        track.append([j, d, round(yy, 2), mn, air])
        if launch is None and mn in ("SpecialAirHi", "SpecialHi"):
            launch = j
        if launch is not None and travel_end is None and mn not in ("SpecialAirHi", "SpecialHi"):
            travel_end = j
        bounce |= mn == "SpecialHiBound"
        if d < ZONE[0] and abs(yy) < ZONE[1]:
            zone_in = j if zone_in is None else zone_in
            zone_out = j
            k = r[5]
            hurt[j] = [[round(r[6 + 5 * i] - st.right, 2), round(r[7 + 5 * i] - st.ledge_y, 2),
                        round(r[8 + 5 * i] - st.right, 2), round(r[9 + 5 * i] - st.ledge_y, 2), round(r[10 + 5 * i], 2)]
                       for i in range(k)]
    if zone_in is None:
        return None
    j, m, air, x = rows[-1][0], rows[-1][1], rows[-1][2], rows[-1][3]
    end = st.classify(names.get(m, str(m)), air, x)
    grab = None
    if end == "ledge":
        # caught in travel: the catch frame is the first one out of the up-B's travel, before its full length
        in_travel = launch is not None and travel_end == j and (j - launch) < TRAVEL.get(victim, 30)
        grab = "in travel" if in_travel else "after travel"
        te = next((r for r in track if r[0] == travel_end), track[-1]) if travel_end is not None else track[-1]
        near = te[1] <= SWEET[0] and SWEET[1] <= te[2] <= SWEET[2]
        detail = "sweetspot" if in_travel or near else "late ledge"
    elif end == "stage":
        detail = "landing"
    else:
        end, detail = "short", ("dead" if end == "dead" else ("bounce" if bounce else "falls"))
    if bounce and end != "short":
        detail += ", bounce"
    return {"id": f"{victim}/{fam}/x{dx:g}_y{y:g}_a{a}", "family": fam, "start": {"dx": dx, "y": y}, "angle": a,
            "pads": p, "outcome": end, "detail": detail, **({"grab": grab} if grab else {}),
            "t": {"launch": launch, "travel_end": travel_end, "arrive": j, "zone_in": zone_in, "zone_out": zone_out},
            "track": track, "hurt": hurt}


def place_attacker(sc: dict, st: RV.Stage, attacker_dx: float, start: dict | None) -> dict:
    """Put the scenario's port-1 fighter at an attacker start (Library.scenario's doc); returns sc."""
    k = (start or {}).get("kind", "stage")
    if k == "stage":
        sc["players"][0].update({"x": st.right - attacker_dx, "facing": int((start or {}).get("facing", 1))})
    elif k == "ledge":
        sc["players"][0].update({"x": st.right, "y": st.ledge_y, "facing": -1, "state": {"preset": "ledge_hang"},
                                 "ledge": {"side": "right"}})
    elif k == "air":
        sc["players"][0].update({"x": st.right + float(start.get("dx", 15.0)), "y": st.ledge_y + float(start.get("y", 10.0)),
                                 "facing": int(start.get("facing", -1)), "state": {"preset": "airborne"},
                                 "jumps_used": int(start.get("jumps_used", 1))})
    else:
        raise ValueError(f"attacker start {k!r}: stage, ledge or air")
    return sc


def lib_path(victim: str, stage_file: str = "GrNLa.dat"):
    """data/scenarios/recovery/<victim>.json on Final Destination (the first library's name), <victim>-<stage>.json
    elsewhere: a library is simulated per stage (ledge positions and heights differ), never reused across stages."""
    st = stage_file.removesuffix(".dat")
    return OUT / (f"{victim}.json" if st == "GrNLa" else f"{victim}-{st}.json")


class Library:
    def __init__(self, data: dict):
        self.data = data
        self.scenarios = data["scenarios"]

    def select(self, family: str | list[str] | None = None, outcome: str | list[str] | None = None,
               detail: str | None = None, ids: list[str] | None = None) -> list[dict]:
        fam = [family] if isinstance(family, str) else family
        out = [outcome] if isinstance(outcome, str) else outcome
        return [s for s in self.scenarios if (not fam or s["family"] in fam) and (not out or s["outcome"] in out)
                and (not detail or detail in s["detail"]) and (not ids or s["id"] in ids)]

    def get(self, sid: str) -> dict:
        return next(s for s in self.scenarios if s["id"] == sid)

    def scenario(self, s: dict, attacker: str, attacker_dx: float, percent: float = 0.0, start: dict | None = None
                 ) -> dict:
        """The engine scenario for library entry s: the victim at its start (its jumps used and velocity when the
        entry has them: replay-built libraries), and the attacker at `start`:
          None / {"kind": "stage", "facing": 1}   standing attacker_dx units inside the ledge (facing 1 = the ledge)
          {"kind": "ledge"}                       hanging on the ledge (facing the stage)
          {"kind": "air", "dx", "y", "facing", "jumps_used"}   airborne at dx past the ledge, y above its height"""
        from .. import scenario as scn
        st = RV.stage(self.data["stage"])
        sd = s["start"]
        sc = _scenario(self.data["victim"], st, sd["dx"], sd["y"], attacker, sd.get("jumps_used", 2), sd.get("velocity"),
                       sd.get("facing", -1))
        place_attacker(sc, st, attacker_dx, start)
        sc["players"][1]["percent"] = percent
        return scn.normalize(sc)


def build_command(victim: str, stage_file: str = "GrNLa.dat") -> str:
    st = next((k for k, f in RV.STAGE_FILES.items() if f == stage_file), stage_file.removesuffix(".dat"))
    if victim in FAMILIES:
        return f"python -m ssbm.analysis.recovery_lib build --victim {victim} --stage {st} --workers 4"
    return f"python -m ssbm.analysis.recovery_replays build --victim {victim} --stage {st} --workers 4"


def load(victim: str, build_if_missing: bool = True, workers: int = 6, stage_file: str = "GrNLa.dat") -> Library:
    path = lib_path(victim, stage_file)
    if path.exists():
        d = json.loads(path.read_text(encoding="utf-8"))
        if d.get("version") == VERSION:
            return Library(d)
    if not build_if_missing or victim not in FAMILIES:
        raise FileNotFoundError(f"{path}: run {build_command(victim, stage_file)}")
    return Library(build(victim, stage_file, workers=workers))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["build", "show"])
    ap.add_argument("--victim", default="Fx")
    ap.add_argument("--stage", default="FD", help="FD BF YS DL FoD PS (or a stage file); each stage has its own library")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--families", default=None)
    ap.add_argument("--family", default=None)
    ap.add_argument("--outcome", default=None)
    a = ap.parse_args()
    if a.cmd == "build":
        build(a.victim, RV.stage_file(a.stage), workers=a.workers, families=a.families.split(",") if a.families else None)
        return
    lib = load(a.victim, build_if_missing=False, stage_file=RV.stage_file(a.stage))
    sel = lib.select(family=a.family, outcome=a.outcome)
    from collections import Counter
    print(Counter((s["family"], s["outcome"], s["detail"]) for s in sel).most_common())
    for s in sel[:40]:
        print(f"  {s['id']:34} {s['outcome']:6} {s['detail']:18} t={s['t']}")


if __name__ == "__main__":
    main()
