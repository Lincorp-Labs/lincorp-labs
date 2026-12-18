"""Ledgedash search on the engine: the most GALINT (ledge intangibility left on the first actionable frame on stage) a
fighter can get from a plain ledgedash, per stage, per way of grabbing the ledge, or with a chosen carried ECB bottom.

    python -m ssbm.engine.ledgedash Pr                       # all six legal stages, fall grab, left ledge
    python -m ssbm.engine.ledgedash Sk --stages BF,YS --grab quick,fall,upb
    python -m ssbm.engine.ledgedash Pr --stages BF --bottom 0,1,2.35     # what a carried bottom would be worth

Also the melee MCP tool `ledgedash`. Why: the grid on Dolphin takes one engine per stage and many minutes; on
melee-sim-light it runs a stage in about a minute (checked: sim equal to Dolphin on BF, DL and YS for Jigglypuff,
same best inputs).

The program: one neutral frame on CliffWait, drop with the c-stick on its second frame, jump t1
frames later (fastfall variant: tap down the frame after the drop, t1 >= 2), drift toward the stage, airdodge t2 frames
after the jump at an angle (positive = down toward the stage, negative = up), then nothing. GALINT is the ledge
intangibility timer (Fighter.x1990) on the first grounded frame in an actionable state (pool.GROUND_ACTIONABLE or the
allow-interrupt bit), counted only while the hurtbox state is intangible (x198C == 2), else 0. Jump-ons (jump, drift
fully in, no airdodge) are tried too.

Search: every drift (0, .25, .5, .75, 1) x fastfall x t1 (1-3) x t2 (1-20) at 10 degree angle steps from -30 to 80, then
5 degree steps around every coarse cell that came within one frame of the best (about half the runs of the full 5
degree grid, same best on the Puff study's six stages). The ledge grab comes from ssbm.engine.apply ("fall": falling
onto the ledge, the hang carries the fall pose's ECB bottom; "quick": straight off the stage, bottom 0; "upb": the
up-B catch with the highest bottom); `bottom` writes the carried bottom at the hang instead.
Grabs that need another route (a regrab, a bonk) are outside this tool.
"""
from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor

from . import layout as L
from .pool import ALLOW_INTERRUPT, GROUND_ACTIONABLE
from .quick import STAGES, Scene, hold, seq

LEGAL = ["BF", "FD", "YS", "DL", "FOD", "PS"]
FIELDS = ["motion", "x", "y", "airborne", "intang", "hurt", "iasa", "ecb_bot_rel", "ecb_lock"]
DRIFTS = (0.0, 0.25, 0.5, 0.75, 1.0)
COARSE = tuple(range(-30, 81, 10))


def galint(rows: list[dict], who: str = "p1") -> tuple[int | None, int | None]:
    """(GALINT, frame) on the first grounded actionable frame of a run; (None, None) if she never gets there."""
    for j, r in enumerate(rows[1:], 1):
        d = r[who]
        if d["airborne"] == 0 and (d["motion"] in GROUND_ACTIONABLE or d["iasa"] & ALLOW_INTERRUPT):
            return (d["intang"] if d["hurt"] == 2 else 0), j
    return None, None


def program(toward: float, drift: float, ff: int, t1: int, t2: int | None, angle: float | None) -> list[dict]:
    """The ledgedash step program from CliffWait's first frame (t2 None: a jump-on, drift held, no airdodge)."""
    h = {"StickX": toward * drift} if drift else {}
    if ff:
        pre = [hold({"StickY": -1.0}, 1)] + ([hold({}, t1 - 2)] if t1 > 2 else [])
    else:
        pre = [hold({}, t1 - 1)] if t1 > 1 else []
    p = [hold({}, 1), hold({"CStickY": -1.0}, 1)] + pre
    if t2 is None:
        return p + [hold({"X": True, **h}, 1), hold(h, 50)]
    a = math.radians(angle)
    return p + [hold({"X": True, **h}, 1)] + ([hold(h, t2 - 1)] if t2 > 1 else []) \
        + [hold({"R": True, "StickX": toward * math.cos(a), "StickY": -math.sin(a)}, 1), hold({}, 40)]


def _hang(scene: Scene, side: str, grab: str, bottom: float | None) -> tuple[str, dict, float]:
    k = scene.place(p1={"state": "ledge_hang", "x": -50.0 if side == "left" else 50.0,
                        "ledge": {"side": side, "grab": grab}}, p2={"x": 0.0})
    if bottom is not None:
        scene.eng.load(k)
        fp = scene.fps[0]
        scene.eng.mem(writes=[("f32", fp + L.fighter_offset(f) + 0xC, float(bottom))
                              for f in ("coll_desired_ecb", "coll_ecb")])
        k = f"{k}_b{bottom}"
        scene.eng.save(k)
    r0 = scene.run(k, p1=[hold({}, 2)], n=2, fields=FIELDS)
    d = r0[0]["p1"]
    hx = d["x"]
    info = {"x": round(hx, 2), "y": round(d["y"], 2), "states": seq(r0, "p1"), "carried_ecb_bottom": round(d["ecb_bot_rel"], 3),
            "ecb_lock": d["ecb_lock"]}
    return k, info, (1.0 if hx < 0 else -1.0)


def search(scene: Scene, side: str = "left", grab: str = "fall", bottom: float | None = None) -> dict:
    """Best plain ledgedash from one hang (see the module doc); scene is a quick.Scene with the fighter as p1."""
    t0 = time.time()
    key, hang, toward = _hang(scene, side, grab, bottom)
    runs = 0
    res: dict[tuple, tuple] = {}            # (drift, ff, t1, t2, angle) -> (galint, frame)

    def run(drift, ff, t1, t2, ang):
        nonlocal runs
        k = (drift, ff, t1, t2, ang)
        if k not in res:
            res[k] = galint(scene.run(key, p1=program(toward, drift, ff, t1, t2, ang), n=70, fields=FIELDS))
            runs += 1
        return res[k]

    cells = [(d, ff, t1, t2) for d in DRIFTS for ff in (0, 1) for t1 in (1, 2, 3) if not (ff and t1 < 2)
             for t2 in range(1, 21)]
    for c in cells:
        for ang in COARSE:
            run(*c, ang)
    for d in DRIFTS:                         # jump-ons
        for t1 in range(1, 6):
            run(d or 1.0, 0, t1, None, None)
    top = max((g for g, _ in res.values() if g is not None), default=None)
    if top is not None:
        for c in cells:
            # a GALINT of 0 is a value, not a miss: `or -1` dropped those cells when the best was 1 (until 2026-12-18)
            near = [a for a in COARSE if res[(*c, a)][0] is not None and res[(*c, a)][0] >= top - 1]
            for a in near:
                for f in (a - 5, a + 5):
                    if -30 <= f <= 80:
                        run(*c, f)
    scored = [(g, -(at or 99), k) for k, (g, at) in res.items() if g is not None]
    if not scored:
        return {"hang": hang, "best": None, "runs": runs, "seconds": round(time.time() - t0, 1),
                "note": "no run reached an actionable state on stage"}
    best_g = max(s[0] for s in scored)
    ties = [k for g, _, k in scored if g == best_g]
    g, nat, (drift, ff, t1, t2, ang) = max(scored, key=lambda s: (s[0], s[1]))
    ad = [k for k in ties if k[3] is not None]
    out = {
        "hang": hang, "grab": grab if bottom is None else f"{grab}, bottom written {bottom}",
        "galint": best_g,
        "best": {"drift": drift, "fastfall": bool(ff), "jump_after_drop": t1,
                 "airdodge_after_jump": t2, "angle_deg_down": ang, "actionable_frame": -nat,
                 "kind": "jump-on" if t2 is None else "airdodge"},
        "ties": len(ties),
        "forgiving": ({"angle_deg_down": [min(k[4] for k in ad), max(k[4] for k in ad)],
                       "airdodge_after_jump": sorted({k[3] for k in ad}), "jump_after_drop": sorted({k[2] for k in ad}),
                       "drift": sorted({k[0] for k in ad}), "fastfall": sorted({bool(k[1]) for k in ad})} if ad else None),
        "jump_on_best": max((res[(d or 1.0, 0, t1_, None, None)][0] or 0) for d in DRIFTS for t1_ in range(1, 6)),
        "runs": runs, "seconds": round(time.time() - t0, 1),
    }
    out["steps"] = program(toward, drift, ff, t1, t2, ang)
    return out


def stage_code(s: str) -> str:
    u = s.upper()
    if u in STAGES:
        return u
    rev = {v.upper(): k for k, v in STAGES.items()}
    full = {"BATTLEFIELD": "BF", "FINALDESTINATION": "FD", "YOSHIS": "YS", "YOSHISSTORY": "YS", "DREAMLAND": "DL",
            "FOUNTAIN": "FOD", "FOUNTAINOFDREAMS": "FOD", "STADIUM": "PS", "POKEMONSTADIUM": "PS"}
    k = u.replace(" ", "").replace("'", "").replace(".", "")
    if k in full:
        return full[k]
    if u in rev or u + ".DAT" in rev:
        return rev.get(u) or rev[u + ".DAT"]
    raise ValueError(f"unknown stage {s!r}; one of {', '.join(LEGAL)}")


def run_all(char: str, stages=None, grabs=("fall",), bottoms=(None,), side: str = "left", backend: str | None = None,
            scene_for=None, workers: int = 6) -> dict:
    """Every (stage, grab, bottom) combination, stages in parallel engines (one per stage, at most `workers`).
    scene_for(stage) -> Scene reuses a caller's engines (the MCP server's); otherwise each stage opens and closes its own."""
    stages = [stage_code(s) for s in (stages or LEGAL)]

    def one(st):
        own = scene_for is None
        sc = Scene(char, "Fx", stage=st, backend=backend, name=f"ledgedash-{char}-{st}") if own else scene_for(st)
        try:
            return st, {f"{g}" + ("" if b is None else f" bottom={b}"): search(sc, side, g, b)
                        for g in grabs for b in bottoms}
        finally:
            if own:
                sc.close()

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(stages)))) as ex:
        per = dict(ex.map(one, stages))
    best = max((r["galint"], st, k) for st, rs in per.items() for k, r in rs.items() if r.get("galint") is not None) \
        if any(r.get("galint") is not None for rs in per.values() for r in rs.values()) else None
    return {"char": char, "side": side, "max": ({"galint": best[0], "stage": best[1], "setup": best[2]} if best else None),
            "by_stage": {st: {k: r.get("galint") for k, r in rs.items()} for st, rs in per.items()},
            "detail": per, "seconds": round(time.time() - t0, 1)}


def main(argv=None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("char")
    ap.add_argument("--stages", default=",".join(LEGAL))
    ap.add_argument("--grab", default="fall", help="comma list of fall, quick, upb")
    ap.add_argument("--bottom", default="", help="comma list of carried ECB bottoms to write at the hang")
    ap.add_argument("--side", default="left", choices=("left", "right"))
    ap.add_argument("--backend", default=None)
    ap.add_argument("--json", action="store_true", help="print the whole result as JSON")
    a = ap.parse_args(argv)
    bottoms = [float(b) for b in a.bottom.split(",") if b] or [None]
    r = run_all(a.char, a.stages.split(","), a.grab.split(","), bottoms, a.side, a.backend)
    if a.json:
        print(json.dumps(r, indent=1))
        return 0
    for st, rs in r["detail"].items():
        for k, x in rs.items():
            b = x.get("best") or {}
            print(f"{st:4s} {k:18s} GALINT {x.get('galint')}  carried bottom {x['hang']['carried_ecb_bottom']}  {b}  "
                  f"ties {x.get('ties')}  {x['runs']} runs {x['seconds']}s")
    print("max:", r["max"], f"({r['seconds']}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
