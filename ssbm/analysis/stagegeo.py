"""Stage geometry against a traced flight: a flight whose trajectory, launch speed and start are known from one run
is mapped through its ECB against a layout's collision lines, to tell whether it lands on a platform and the like.

A follow-up's flight is traced once on FD; whether the same flight happens on another layout
(a legal stage, or a frozen condition: ssbm.analysis.stagecond) is decided from the layouts' collision lines,
read live from the engine (msl_hook_coll_lines; data/gt/stage_geometry.json): the victim's ECB (Fighter
coll_data.ecb, offsets from its position: top, bottom, right, left; parsed from the decomp) is followed frame by
frame up to the frame that decides the verdict, and every contact it makes with each layout is listed (landing on a
floor while descending, a ceiling while rising, crossing a wall; and while the trace is grounded, the floor under
it). Where both layouts give the same contacts at the same frames and heights, the flight is the same on both, so
FD's verdict transfers exactly; anything else needs that layout's own run.
Not covered by geometry: Dream Land's wind pushes fighters in flight, so its wind conditions always need their own
run (calm Dream Land is geometry only).

    python -m ssbm.analysis.stagegeo build     # boot every legal stage and FoD condition in the sim (WSL), store lines
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from functools import lru_cache

from ..config import DATA, DECOMP, REPO

GEO_FILE = DATA / "gt" / "stage_geometry.json"
FLOOR, CEILING, RIGHT_WALL, LEFT_WALL = 1, 2, 4, 8
EPS = 0.05


@lru_cache(maxsize=1)
def ecb_offsets() -> dict:
    """Fighter offsets of coll_data.ecb's top.y, bottom.y, right.x, left.x, from lb/types.h's fp+ annotation and
    ftECB's member order (Vec2 top, bottom, right, left)."""
    src = (DECOMP / "src" / "melee" / "lb" / "types.h").read_text(encoding="utf-8")
    m = re.search(r"/\*\s*fp\+([0-9A-Fa-f]+)\s*\*/\s*ftECB\s+ecb\s*;", src)
    body = re.search(r"typedef struct _ftECB \{(.*?)\} ftECB;", src, re.S)
    if not m or not body:
        raise RuntimeError("stagegeo: coll_data.ecb / ftECB not found in lb/types.h")
    members = re.findall(r"Vec2\s+(\w+)\s*;", body.group(1))
    if members != ["top", "bottom", "right", "left"]:
        raise RuntimeError(f"stagegeo: ftECB members {members}")
    base = int(m.group(1), 16)
    return {"top_y": base + 4, "bottom_y": base + 8 + 4, "right_x": base + 16, "left_x": base + 24}


def ecb_ops(fp: int) -> list:
    o = ecb_offsets()
    return [("f32", fp + o["top_y"]), ("f32", fp + o["bottom_y"]), ("f32", fp + o["right_x"]), ("f32", fp + o["left_x"])]


_BUILD = r'''
import sys, json
sys.path.insert(0, %r)
from ssbm.analysis.stagegeo import collect
print(json.dumps(collect(%r)))
'''
# the six legal stages as (key, stage file)
LEGAL = (("FD", "GrNLa.dat"), ("BF", "GrNBa.dat"), ("DL", "GrOp.dat"), ("PS", "GrPs.dat"), ("YS", "GrSt.dat"),
         ("FoD", "GrIz.dat"))


def collect(targets: list) -> dict:
    """The world collision lines of each target layout (key, stage file, hold), read from a sim booted on it
    (msl_hook_coll_lines). Runs wherever the sim library loads: in WSL, or in this process with the native build."""
    import ctypes as C
    from ..sim.ffi import Sim
    out = {}
    for key, stage_file, hold in targets:
        s = Sim(); s.reset(["Pe", "Fx"], stage_file)
        if hold:
            s.stage_hold(hold.get("streams", 0), hold.get("fod"), hold.get("fod_mask", 0), hold.get("whispy", -1))
        for _ in range(4):
            s.step()
        fn = s.lib.msl_hook_coll_lines
        fn.argtypes = [C.c_void_p, C.c_uint32, C.POINTER(C.c_float), C.c_int]
        buf = (C.c_float * (8 * 1024))()
        n = fn(s.h, 0, buf, 1024)
        out[key] = [[buf[8 * i + k] for k in range(8)] for i in range(n) if buf[8 * i + 2]]
        s.close()
    return out


def targets() -> list:
    """(key, stage file, hold) for every layout judged: the six legal stages as they start, and FoD's conditions."""
    from . import stagecond
    out = [(name, f, None) for name, f in LEGAL]
    out += [(f"FoD:{k}", "GrIz.dat", h) for k, h in stagecond.PRESETS["FoD"].items()]
    return out


def build() -> dict:
    """Boot every layout in the sim and store its lines (data/gt/stage_geometry.json): natively when the sim is built
    on Windows itself (ssbm.sim.native), else in WSL."""
    from ..sim import native
    if native.enabled():
        import os
        for k, v in native.worker_env().items():
            os.environ.setdefault(k, v)
        data = collect(targets())
    else:
        root = "/mnt/" + str(REPO).replace("\\", "/").replace(":", "", 1)
        root = root[:5] + root[5].lower() + root[6:]
        from ..engine.sim import DISTRO
        r = subprocess.run(["wsl.exe", "-d", DISTRO, "--", "python3", "-c", _BUILD % (root, targets())],
                           capture_output=True, text=True, timeout=600)
        if r.returncode or not r.stdout.strip():     # no WSL, no sim built there: said, not an IndexError on no output
            raise RuntimeError("stage geometry: the sim did not run in WSL (" + ((r.stderr or "").strip()[-400:] or
                               f"exit {r.returncode}, no output") + "); with the Windows build, set SSBM_SIM_NATIVE=1")
        data = json.loads(r.stdout.strip().splitlines()[-1])
    GEO_FILE.parent.mkdir(parents=True, exist_ok=True)
    GEO_FILE.write_text(json.dumps(data), encoding="utf-8")
    geometry.cache_clear()
    return data


@lru_cache(maxsize=1)
def geometry() -> dict:
    if not GEO_FILE.exists():
        build()
    return json.loads(GEO_FILE.read_text(encoding="utf-8"))


def _floor_y(lines: list, x: float):
    """Heights of the floor lines spanning x (several: platforms over the main floor)."""
    out = []
    for kind, _p, _l, x0, y0, x1, y1, _j in lines:
        if int(kind) != FLOOR:
            continue
        lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
        if lo - EPS <= x <= hi + EPS and hi > lo:
            out.append(y0 + (y1 - y0) * (x - x0) / (x1 - x0))
    return out


def contacts(path: list, lines: list, upto: int) -> list:
    """The ECB path's contacts with a layout, frame by frame to `upto`: path rows {x, y, airborne, top, bottom, right,
    left} (ECB offsets). Returns [(frame index, kind, height)]: a floor landed on (descending through it), a ceiling
    hit (rising), a wall crossed, or, on a grounded frame, the floor under the victim (or "no floor")."""
    out = []
    for i in range(1, min(upto, len(path) - 1) + 1):
        a, b = path[i - 1], path[i]
        if not b["airborne"]:
            ys = [y for y in _floor_y(lines, b["x"]) if abs(y - (b["y"] + b["bottom"])) < 1.0]
            out.append((i, "ground", round(ys[0], 2) if ys else None))
            continue
        b0, b1 = a["y"] + a["bottom"], b["y"] + b["bottom"]
        if b1 < b0:
            for y in _floor_y(lines, b["x"]):
                if b0 >= y - EPS and b1 <= y + EPS:
                    out.append((i, "land", round(y, 2)))
        t0, t1 = a["y"] + a["top"], b["y"] + b["top"]
        for kind, _p, _l, x0, y0, x1, y1, _j in lines:
            k = int(kind)
            lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
            if k == CEILING and t1 > t0 and lo <= b["x"] <= hi and hi > lo:
                y = y0 + (y1 - y0) * (b["x"] - x0) / (x1 - x0)
                if t0 <= y + EPS and t1 >= y - EPS:
                    out.append((i, "ceiling", round(y, 2)))
            elif k in (RIGHT_WALL, LEFT_WALL):
                ylo, yhi = (y0, y1) if y0 <= y1 else (y1, y0)
                yb, yt = b["y"] + b["bottom"], b["y"] + b["top"]
                if yt < ylo or yb > yhi:
                    continue
                xw = (x0 + x1) / 2.0
                s0 = (a["x"] + (a["right"] if k == LEFT_WALL else a["left"])) - xw
                s1 = (b["x"] + (b["right"] if k == LEFT_WALL else b["left"])) - xw
                if s0 * s1 < 0:
                    out.append((i, "wall", round(xw, 2)))
    return out


STATS = {"calls": 0, "seconds": 0.0}           # time spent in transfers (the method's own cost)


def transfers(path: list, upto: int, target: str, own: str = "FD") -> tuple[bool, str]:
    import time
    t0 = time.perf_counter()
    try:
        return _transfers(path, upto, target, own)
    finally:
        STATS["calls"] += 1
        STATS["seconds"] += time.perf_counter() - t0


def _intervals_minus(a: list, b: list) -> list:
    """Parts of intervals a not covered by intervals b."""
    out = []
    for lo, hi in a:
        cur = [(lo, hi)]
        for blo, bhi in b:
            nxt = []
            for clo, chi in cur:
                if bhi <= clo or blo >= chi:
                    nxt.append((clo, chi))
                    continue
                if blo > clo:
                    nxt.append((clo, blo))
                if bhi < chi:
                    nxt.append((bhi, chi))
            cur = nxt
        out += [(x0, x1) for x0, x1 in cur if x1 - x0 > EPS]
    return out


@lru_cache(maxsize=None)
def diffs(target: str, own: str = "FD") -> tuple:
    """Where two layouts differ: (flat floor pieces [(y, x0, x1)] in one and not the other, other lines (sloped floors,
    ceilings, walls) [(kind, x0, y0, x1, y1)] not in both). A flight touching none of them is the same on both."""
    geo = geometry()

    def flat(lines):
        by = {}
        for kind, _p, _l, x0, y0, x1, y1, _j in lines:
            if int(kind) == FLOOR and abs(y1 - y0) < 1e-3:
                by.setdefault(round(y0, 2), []).append((min(x0, x1), max(x0, x1)))
        return by

    def other(lines):
        return {(int(k), round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2))
                for k, _p, _l, x0, y0, x1, y1, _j in lines if not (int(k) == FLOOR and abs(y1 - y0) < 1e-3)}
    fa, fb = flat(geo[own]), flat(geo[target])
    floors = []
    for y in set(fa) | set(fb):
        floors += [(y, x0, x1) for x0, x1 in _intervals_minus(fa.get(y, []), fb.get(y, []))]
        floors += [(y, x0, x1) for x0, x1 in _intervals_minus(fb.get(y, []), fa.get(y, []))]
    others = sorted(other(geo[own]) ^ other(geo[target]))
    return tuple(floors), tuple(others)


def _transfers(path: list, upto: int, target: str, own: str = "FD") -> tuple[bool, str]:
    """Same flight on both layouts unless the ECB path touches a place where they differ (diffs), up to `upto`."""
    if target == own:
        return True, "own layout"
    floors, others = diffs(target, own)
    if not floors and not others:
        return True, "same geometry"
    # only the differences the flight's box can reach (most flights never come near the walls under the stage)
    n = min(upto, len(path) - 1) + 1
    seg = path[:n]
    xs = [p["x"] + p["left"] for p in seg] + [p["x"] + p["right"] for p in seg]
    ys = [p["y"] + p["bottom"] for p in seg] + [p["y"] + p["top"] for p in seg]
    bx0, bx1, by0, by1 = min(xs) - 2.0, max(xs) + 2.0, min(ys) - 2.0, max(ys) + 2.0
    floors = [f for f in floors if f[2] >= bx0 and f[1] <= bx1 and by0 <= f[0] <= by1]
    others = [o for o in others if max(o[1], o[3]) >= bx0 and min(o[1], o[3]) <= bx1
              and max(o[2], o[4]) >= by0 and min(o[2], o[4]) <= by1]
    if not floors and not others:
        return True, "no differing geometry within reach"
    for i in range(1, min(upto, len(path) - 1) + 1):
        a, b = path[i - 1], path[i]
        x = b["x"]
        b0, b1 = a["y"] + a["bottom"], b["y"] + b["bottom"]
        for y, x0, x1 in floors:
            if x0 - EPS <= x <= x1 + EPS:
                if not b["airborne"] and abs(b1 - y) < 1.0:
                    return False, f"grounded on a differing floor (y {y}, x {x:.1f}) at {i}"
                if b1 < b0 and b0 >= y - EPS and b1 <= y + EPS:
                    return False, f"falls through a differing floor (y {y}) at {i}"
        if not others:
            continue
        t0, t1 = a["y"] + a["top"], b["y"] + b["top"]
        for k, x0, y0, x1, y1 in others:
            lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
            if k in (FLOOR, CEILING):
                if not (lo - EPS <= x <= hi + EPS) or hi - lo < EPS:
                    continue
                y = y0 + (y1 - y0) * (x - x0) / (x1 - x0)
                if k == FLOOR and ((not b["airborne"] and abs(b1 - y) < 1.0) or (b1 < b0 and b0 >= y - EPS and b1 <= y + EPS)):
                    return False, f"meets a differing floor at {i}"
                if k == CEILING and t1 > t0 and t0 <= y + EPS and t1 >= y - EPS:
                    return False, f"meets a differing ceiling at {i}"
            else:
                ylo, yhi = (y0, y1) if y0 <= y1 else (y1, y0)
                if b["y"] + b["top"] < ylo or b1 > yhi:
                    continue
                xw = (x0 + x1) / 2.0
                s0 = a["x"] + (a["right"] if k == LEFT_WALL else a["left"]) - xw
                s1 = b["x"] + (b["right"] if k == LEFT_WALL else b["left"]) - xw
                if s0 * s1 < 0:
                    return False, f"meets a differing wall at {i}"
    return True, "no differing contact"


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["build"]:
        d = build()
        for k, lines in d.items():
            floors = [l for l in lines if int(l[0]) == FLOOR]
            print(f"{k:24} {len(lines):3} lines, floors at y {sorted({round(l[4], 1) for l in floors})}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
