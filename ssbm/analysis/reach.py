"""Hitbox envelopes and closest approaches: how near a move's hitboxes come to a fighter's hurt capsules.

Each move's hitboxes are measured once per attacker from a standing Wait on Final Destination (HitCapsule x58 -> x4C
swept centre and scale, fp+0x914, four slots; grabs are among them), both with the stick toward the facing direction
and away, as offsets from where it started (envelope, cached in ENV_DIR). A victim's hurt
capsules are Fighter.hurt_capsules (fp+0x11A0, HurtCapsule a_pos/b_pos/scale). min_gaps gives each sample's closest
approach to them on the same frame (+-1), minus both radii: what the edgeguard tools time their presses with, and what
an option search can use to skip moves that cannot come near (the engine still decides every hit).

Ground truth (2026-10-10, Falcon, 300 throw nodes regenerated exactly and compared with stored follow-up trees, plus
complete first passes on sample nodes): no move that hit had a gap above 0.63 units; airborne nodes (432 nodes of the
twelve two-deep Falcon stomp trees regenerated exactly, 32 with complete first passes): 1.43 units.
"""
from __future__ import annotations

import hashlib
import json

from ..config import DATA, write_atomic
from ..engine import layout as L

ENV_DIR = DATA / "analysis" / "combo" / "envelopes"
HB_OFF, HB_SIZE, HURT_OFF, HURT_SIZE, HURT_LEN = 0x914, 0x138, 0x11A0, 0x4C, 0x119E


def _key(follow_ups) -> str:
    """Identifies the follow-up programs an envelope was measured for."""
    return hashlib.sha1(json.dumps([follow_ups(1.0, True), follow_ups(-1.0, True)], sort_keys=True).encode()).hexdigest()[:12]


def envelope(character: str, follow_ups, workers: int = 8) -> dict:
    """{"<name>|<rel>": [[frame, [[px, py, cx, cy, r], ...]], ...]} for every grounded follow-up of `character`
    (rel +1: stick toward the facing direction, -1: away), measured once and cached under data/."""
    from .. import scenario as scn
    from ..engine.pool import EnginePool, Program
    from ..engine.setups import grab_scenario
    key = _key(follow_ups)
    path = ENV_DIR / f"{character}-{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["programs"]

    def setup(ax: float) -> dict:
        sc = grab_scenario(character, "Fx", "GrNLa.dat", 0.0)
        sc["players"][0]["x"] = ax
        sc["players"][0]["state"] = {"preset": "standing", "action_state": "ftCo_MS_Wait", "frame": 0}
        sc["players"][1]["x"] = 80.0                   # far in front: never reached (checked below)
        return scn.normalize(sc)
    from ..engine.followups import ALWAYS_RUN, HORIZON
    out = {}
    with EnginePool(setup(-50.0), workers) as pool:
        pool.add_scenario_root("away", setup(45.0))
        eng = pool.engines[0]
        fp, vp = pool.fps[id(eng)][0], pool.fps[id(eng)][1]
        ops = [("f32", fp + L.fighter_offset("cur_pos")), ("f32", vp + L.fighter_offset("x1830_percent"))]
        for i in range(4):
            h = fp + HB_OFF + i * HB_SIZE
            ops += [("u32", h), ("f32", h + 0x58), ("f32", h + 0x5C), ("f32", h + 0x4C), ("f32", h + 0x50), ("f32", h + 0x1C)]
        nothing = Program("nothing", "escape", {}, steps=[{"pad": {}, "frames": 1}])
        for rel, root, x0 in ((1.0, "root", -50.0), (-1.0, "away", 45.0)):
            rows = pool.run([(n, {0: Program(n, "reach", {}, steps=st), 1: nothing}) for n, st in follow_ups(rel, True)
                             if not n.startswith(ALWAYS_RUN)],   # projectiles, edge moves: never prefiltered
                            HORIZON, ops, root=root)
            for n, tr in rows:
                if tr[-1][2] != tr[0][2]:
                    raise RuntimeError(f"reach envelope: {character} {n} hit the far victim")
                frames = []
                for row in tr:
                    hbs = [[row[4 + 6 * i] - x0, row[5 + 6 * i], row[6 + 6 * i] - x0, row[7 + 6 * i], row[8 + 6 * i]]
                           for i in range(4) if row[3 + 6 * i]]
                    if hbs:
                        frames.append([row[0], hbs])
                out[f"{n}|{int(rel)}"] = frames
    ENV_DIR.mkdir(parents=True, exist_ok=True)
    write_atomic(path, json.dumps({"character": character, "key": key, "programs": out}))
    return out


def min_gaps(samples: list, hurt: dict, slack: int, cap: float | None = None) -> dict:
    """With cap: for callers that only ask "gap <= cap?" (the follow-up search's prefilter and planner). Per frame one box
    around all the victim's capsules, widened by the largest radius; a sample whose segment's box is farther than cap
    from it on every frame it is compared with (less its own radius) is not computed: its lower bound stands in, which
    is above cap. So every key's "<= cap" answer and its presence (absent: no capsule on its frames) are exactly
    min_gaps_full's; a value above cap may be a lower bound instead of the exact gap. Without cap: min_gaps_exact."""
    if cap is None:
        return min_gaps_exact(samples, hurt, slack)
    import os
    if os.environ.get("SSBM_GAPS_FULL") == "1":
        return min_gaps_full(samples, hurt, slack)
    import numpy as np
    if not samples or not hurt:
        return {}
    frames = sorted(hurt)
    f0, nf = frames[0], frames[-1] - frames[0] + 1
    caps = np.full((nf, 15, 5), np.nan)
    for t, lst in hurt.items():
        for i, (qa, qb, rr) in enumerate(lst[:15]):
            caps[t - f0, i] = (qa[0], qa[1], qb[0], qb[1], rr)
    with np.errstate(invalid="ignore"), __import__("warnings").catch_warnings():
        __import__("warnings").simplefilter("ignore", RuntimeWarning)       # all-NaN frames: no capsule
        blo = np.stack([np.nanmin(np.minimum(caps[..., 0], caps[..., 2]), 1),
                        np.nanmin(np.minimum(caps[..., 1], caps[..., 3]), 1)], 1)     # (nf, 2)
        bhi = np.stack([np.nanmax(np.maximum(caps[..., 0], caps[..., 2]), 1),
                        np.nanmax(np.maximum(caps[..., 1], caps[..., 3]), 1)], 1)
        brad = np.nanmax(caps[..., 4], 1)                                           # (nf,)
    keys = [x[0] for x in samples]
    arr = np.array([x[1:] for x in samples], dtype=np.float64)
    t = arr[:, 0].astype(np.int64)
    p1, p2, r = arr[:, 1:3], arr[:, 3:5], arr[:, 5]
    plo, phi = np.minimum(p1, p2), np.maximum(p1, p2)
    lbu = np.full(len(arr), np.inf)
    for dt in range(-slack, slack + 1):
        tt = t + dt
        ok = (tt >= f0) & (tt <= frames[-1])
        ix = np.clip(tt - f0, 0, nf - 1)
        lo, hi, br = blo[ix], bhi[ix], brad[ix]
        gap = np.maximum(0.0, np.maximum(lo - phi, plo - hi))
        with np.errstate(invalid="ignore"):
            lb = np.sqrt((gap * gap).sum(-1)) - r - br
        lbu = np.minimum(lbu, np.where(ok & ~np.isnan(lb), lb, np.inf))
    near = lbu <= cap + 1e-6
    best = lbu.copy()                                  # far samples: their lower bound (> cap), or inf (no capsule)
    sel = np.nonzero(near)[0]
    if len(sel):
        a = arr[sel]
        bsel = np.full(len(sel), np.inf)
        for dt in range(-slack, slack + 1):
            tt = a[:, 0].astype(np.int64) + dt
            ok = (tt >= f0) & (tt <= frames[-1])
            q = caps[np.clip(tt - f0, 0, nf - 1)]
            d = _seg_dist(a[:, None, 1:3], a[:, None, 3:5], q[..., 0:2], q[..., 2:4]) - a[:, 5:6] - q[..., 4]
            d = np.where(np.isnan(d), np.inf, d).min(1)
            bsel = np.minimum(bsel, np.where(ok, d, np.inf))
        best[sel] = bsel
    out: dict = {}
    for k, g in zip(keys, best.tolist()):
        if g != float("inf") and (k not in out or g < out[k]):
            out[k] = g
    return out


def min_gaps_exact(samples: list, hurt: dict, slack: int) -> dict:
    """min_gaps_full's result, computed exactly but only where it can matter (2026-11-10: 36 s of a 240 s cell, the
    search's biggest serial step). Per sample: an upper bound on its smallest gap (the distance between the two
    segments' first points, less both radii, over every capsule and frame), and per (sample, capsule, frame) a lower
    bound (the distance between the two segments' bounding boxes, less both radii); the exact distance (the same
    _seg_dist, element by element, so the same floats) only where the lower bound is within 1e-6 of the upper one.
    Only the capsule slots some frame uses are looked at. SSBM_GAPS_FULL=1 uses min_gaps_full."""
    import os
    if os.environ.get("SSBM_GAPS_FULL") == "1":
        return min_gaps_full(samples, hurt, slack)
    import numpy as np
    if not samples or not hurt:
        return {}
    frames = sorted(hurt)
    f0 = frames[0]
    k = max((min(len(v), 15) for v in hurt.values()), default=0)
    if k == 0:
        return {}
    caps = np.full((frames[-1] - f0 + 1, k, 5), np.nan)
    for t, lst in hurt.items():
        for i, (qa, qb, rr) in enumerate(lst[:15]):
            caps[t - f0, i] = (qa[0], qa[1], qb[0], qb[1], rr)
    keys = [x[0] for x in samples]
    arr = np.array([x[1:] for x in samples], dtype=np.float64)
    n = len(arr)
    t = arr[:, 0].astype(np.int64)
    p1, p2, r = arr[:, 1:3], arr[:, 3:5], arr[:, 5]
    plo, phi = np.minimum(p1, p2), np.maximum(p1, p2)
    shifts = list(range(-slack, slack + 1))
    qs, oks = [], []
    for dt in shifts:
        tt = t + dt
        oks.append((tt >= f0) & (tt <= frames[-1]))
        qs.append(caps[np.clip(tt - f0, 0, len(caps) - 1)])          # (n, k, 5)
    q = np.stack(qs, 1)                                                # (n, S, k, 5)
    valid = np.stack(oks, 1)[:, :, None] & ~np.isnan(q[..., 4])       # (n, S, k)
    qa, qb, qr = q[..., 0:2], q[..., 2:4], q[..., 4]
    rad = r[:, None, None] + qr
    with np.errstate(invalid="ignore"):
        d0 = p1[:, None, None, :] - qa
        ub = np.sqrt((d0 * d0).sum(-1)) - rad
        ub = np.where(valid, ub, np.inf).min((1, 2))                   # (n,)
        qlo, qhi = np.minimum(qa, qb), np.maximum(qa, qb)
        gap = np.maximum(0.0, np.maximum(qlo - phi[:, None, None, :], plo[:, None, None, :] - qhi))
        lb = np.sqrt((gap * gap).sum(-1)) - rad
        need = valid & (lb <= ub[:, None, None] + 1e-6)
    si, di, ci = np.nonzero(need)
    best = np.full(n, np.inf)
    if len(si):
        d = _seg_dist(p1[si], p2[si], qa[si, di, ci], qb[si, di, ci]) - r[si] - qr[si, di, ci]
        np.minimum.at(best, si, d)
    out: dict = {}
    for kk, g in zip(keys, best.tolist()):
        if g != float("inf") and (kk not in out or g < out[kk]):
            out[kk] = g
    return out


def min_gaps_full(samples: list, hurt: dict, slack: int) -> dict:
    """{key: the smallest gap} over samples (key, frame t, p1x, p1y, p2x, p2y, radius): the distance from the swept
    hitbox segment p1p2 to every hurt capsule on frames t-slack .. t+slack, less both radii (numpy; the pure-Python
    loop it replaced took 1.4 s a node). A key with no capsule on its frames is absent."""
    import numpy as np
    if not samples or not hurt:
        return {}
    frames = sorted(hurt)
    f0 = frames[0]
    caps = np.full((frames[-1] - f0 + 1, 15, 5), np.nan)
    for t, lst in hurt.items():
        for i, (qa, qb, rr) in enumerate(lst[:15]):
            caps[t - f0, i] = (qa[0], qa[1], qb[0], qb[1], rr)
    keys = [x[0] for x in samples]
    arr = np.array([x[1:] for x in samples], dtype=np.float64)
    t = arr[:, 0].astype(np.int64)
    best = np.full(len(arr), np.inf)
    for dt in range(-slack, slack + 1):
        tt = t + dt
        ok = (tt >= f0) & (tt <= frames[-1])
        q = caps[np.clip(tt - f0, 0, len(caps) - 1)]                      # (n, 15, 5)
        d = _seg_dist(arr[:, None, 1:3], arr[:, None, 3:5], q[..., 0:2], q[..., 2:4]) - arr[:, 5:6] - q[..., 4]
        d = np.where(np.isnan(d), np.inf, d).min(1)
        best = np.minimum(best, np.where(ok, d, np.inf))
    out: dict = {}
    for k, g in zip(keys, best.tolist()):
        if g != float("inf") and (k not in out or g < out[k]):
            out[k] = g
    return out



def _seg_dist(p1, p2, q1, q2):
    """Vectorised distance between segments p1p2 and q1q2 (arrays of shape (..., 2))."""
    d1, d2, r = p2 - p1, q2 - q1, p1 - q1
    a = (d1 * d1).sum(-1)
    e = (d2 * d2).sum(-1)
    f = (d2 * r).sum(-1)
    c = (d1 * r).sum(-1)
    b = (d1 * d2).sum(-1)
    den = a * e - b * b
    import numpy as np
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.where(den > 1e-9, np.clip((b * f - c * e) / den, 0.0, 1.0), 0.0)
        t = np.where(e > 1e-9, (b * s + f) / e, 0.0)
        s = np.where(t < 0, np.where(a > 1e-9, np.clip(-c / a, 0.0, 1.0), 0.0), s)
        s = np.where(t > 1, np.where(a > 1e-9, np.clip((b - c) / a, 0.0, 1.0), 0.0), s)
    t = np.clip(t, 0.0, 1.0)
    diff = p1 + d1 * s[..., None] - q1 - d2 * t[..., None]
    return np.sqrt((diff * diff).sum(-1))
