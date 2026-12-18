"""Engine-measured special moves (roadmap M2): every character's neutral, side, up and down special,
on the ground and in the air, run frame by frame until it is over, with the projectiles it fires.

ssbm.gt.live records a move through a fixed per-frame read of the fighter, which cannot follow
items: lasers, arrows, needles, missiles, fireballs, PK moves, turnips, Fox's and Falco's side-B
afterimage and the rest are items on their own GObj list (ssbm.engine.items), and some specials
outlast its 150 frames (Rest, landing from an up special, transforms). Here the engine is stepped
one frame at a time. Each frame the fighter's state, position, its four hitboxes (Fighter x914,
HitCapsules) and its hurt state are read, and the item list is walked for items the fighter owns
(Item +0x518 = the fighter's GObj), reading each item's four hitboxes (ItemHitbox at +0x5D4,
+0x710, +0x84C, +0x988: HitCapsules laid out like the fighter's).

A special runs until the fighter is in Wait or Fall and its items are gone (TAIL frames more, so
a tested press has room), or AFTER_FREE frames after that (a held turnip or bomb never goes), at
most MAX_FRAMES; a run that dies off the stage stops there (Yoshi's tapped egg roll leaves Final
Destination). A transform (Zelda, Sheik) is followed to the character it becomes: the port's
StaticPlayer sub_entity plays on while player_entity sleeps. The script's interrupt flag does not
end a run: a state whose interrupt callback is empty ignores it (ftCa_SpecialN_IASA is empty, so
Falcon Punch sets the flag on frame 65 and nothing acts before Wait on 100).

Actionability is tested as in ssbm.gt.live_extra: "actionable" is the first frame on which an A
press starts a common-state action (an attack, on the ground or in the air; or the fighter's own
Attack state: Game & Watch's normals are its own) instead of what the run without the press does; "jump_cancel_from" the first earlier frame on which a jump press
(KneeBend, JumpAerial*) gets out (shine), null when there is none. A press that only drives the
special itself (firing a charge, the next Dancing Blade swing) leads to a fighter-specific state
and does not count. "free_state" is the first frame free by the state alone (Wait, Fall or the
interrupt flag: what ssbm.gt.live calls actionable), kept to compare: landing states become
interruptible after their lag without the flag, and a flag no callback reads frees nothing.
"landing" is the first touchdown (airborne -> grounded, whatever the state): its state, frame,
the state's length and lag = actionable - landing frame. A special's helpless fall entered with
allow_interrupt (ftCo_80096900) lands in LandingFallSpecial that a press interrupts once its
sped-up animation passes normal_landing_lag (ftCo_Landing_IASA): Fox's Firefox lands with 3
frames of lag though the state lasts 18.

Opponent: Jigglypuff standing 50 units behind, out of the way of the projectiles. The ground
start stands at x=-30 on Final Destination facing right (115 units to the ledge); the air start
is 70 units up, and the aerial specials run again from 4 units up ("... from just above the
floor"), landing during the move itself. "path" has the fighter's displacement (an up special's
rise and drift).

VARIANTS adds charged and stored neutral specials, aimed up specials, held, timed and multi-press
specials (Dancing Blade's follow-up windows, Kirby's earliest Stone release, Samus's homing
missile); a variant's setup inputs run before the measurement starts (a charge stored first).

data/gt/live/<code>.json gains a "specials" section (ssbm.gt.live.merge_write); frame 1 is the
first frame of the move, as in ssbm.gt.live. Not covered: hitboxes created on contact (Peach
Bomber's capsule is 0% element 11 until it touches someone), Nana's half of the Ice Climbers'
specials, and random outcomes beyond the one the run rolled (Judge, Luigi's misfire, turnips).

CLI: python -m ssbm.gt.live_specials [--only Fx,Ss] [--workers 5] [--match REGEX]
     --match measures only the matching moves and merges them into the existing section.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time

from .. import scenario as scn
from ..engine import layout as L
from ..engine.apply import Applier
from ..engine.felk import Engine  # noqa: F401  (types)
from ..engine.sim import launch_engine          # SSBM_ENGINE, default the sim (2026-11-13)
from ..engine.gecko import MatchSpec, Slot
from ..engine.items import GOBJ_NEXT, GOBJ_USER_DATA, PLINK_HEAD, PLINK_ITEM, item_kinds
from ..engine.pad import stick
from .live import FALL, MS, OUT, WAIT, _decode, _ops, _spans, merge_write, motion_names

MAX_FRAMES = 480
AFTER_FREE = 150
TAIL = 8              # frames recorded after the fighter is free, so the tested press has room
ITEM_HITBOXES = (0x5D4, 0x710, 0x84C, 0x988)
SLEEP = MS["ftCo_MS_Sleep"]
COMMON = MS["ftCo_MS_Count"]          # ids below this are common states (attacks, jumps, Wait, ...)
DEAD = {v for k, v in MS.items() if k.startswith("ftCo_MS_Dead")}
A_PROBE, JUMP_PROBE = {"A": True}, {"X": True}
B = {"B": True}
SIDE_B, UP_B, DOWN_B = {**B, **stick(1.0, 0.0)}, {**B, **stick(0.0, 1.0)}, {**B, **stick(0.0, -1.0)}
SPECIALS = [("neutral special", "ground", B), ("side special", "ground", SIDE_B), ("up special", "ground", UP_B),
            ("down special", "ground", DOWN_B), ("neutral special (air)", "air", B),
            ("side special (air)", "air", SIDE_B), ("up special (air)", "air", UP_B),
            ("down special (air)", "air", DOWN_B)]
# the aerial specials again from 4 units above the floor: they land during the move itself, whose landing
# often passes allow_interrupt false (the full special landing), where the runs from 70 up land after it
LOW = " from just above the floor"
SPECIALS += [(n + LOW, "low", pad) for n, start, pad in SPECIALS if start == "air"]


def _store(n: int) -> list[dict]:
    """Start a charge and leave it alone for n frames: it charges fully and is stored."""
    return [B] + [{}] * n


def _held(n: int) -> list[dict]:
    return [B] * n


def _aimed(x: float, y: float) -> list[dict]:
    """Up special with the stick held toward (x, y) from its second frame on."""
    return [UP_B] + [stick(x, y)] * 60


def _blade(direction: dict, swings: int = 4):
    """Dancing Blade: side special, then B (with `direction`) pressed once per swing, on the first
    frame after the swing's script opens its follow-up window (cmd_vars[0] != 0). A press before the
    window sets cmd_vars[1], which locks the follow-up out (ftMs_SpecialS1_IASA), so mashing fails.
    Returns a builder: the windows are found by stepping the engine, the program is then fixed."""
    def build(eng: Engine, slot: str) -> list[dict]:
        eng.load(slot)
        fp = eng.fighter_ptrs()[0]
        mo, cv = fp + L.fighter_offset("motion_id"), fp + L.fighter_offset("cmd_vars")
        prog, pressed_in, done = [SIDE_B], set(), 1
        eng.run([{0: SIDE_B}])
        for _ in range(150):
            if done >= swings:
                break
            m, c0 = eng.mem([("s32", mo), ("s32", cv)])
            pad: dict = {}
            if c0 != 0 and m >= COMMON and m not in pressed_in:
                pad = {**B, **direction}
                pressed_in.add(m)
                done += 1
            prog.append(pad)
            eng.run([{0: pad}] if pad else [{}])
        return prog
    return build


def _release(first: dict, tap: dict = B):
    """Start a held special with `first`, then tap `tap` every other frame once it reaches its second
    state (the charge, the stone) and stop when the state changes again: the earliest release, with
    no press left over to start another special. Kirby's Stone leaves with B once
    speciallw_min_time_in_stone has passed (ftKb_SpecialLw_IASA); DK's punch, Samus's shot and
    Mewtwo's Shadow Ball fire with the least charge."""
    def build(eng: Engine, slot: str) -> list[dict]:
        eng.load(slot)
        mo = eng.fighter_ptrs()[0] + L.fighter_offset("motion_id")
        prog = [first]
        eng.run([{0: first}])
        seen = [eng.mem([("s32", mo)])[0]]
        for i in range(400):
            m = eng.mem([("s32", mo)])[0]
            if m != seen[-1]:
                seen.append(m)
            if len(seen) >= 3:
                break
            pad = tap if len(seen) == 2 and i % 2 else {}
            prog.append(pad)
            eng.run([{0: pad}] if pad else [{}])
        return prog
    return build


# code -> [(name, start, setup inputs run before the measurement, measured inputs or a builder of them)]
VARIANTS: dict[str, list[tuple]] = {
    "Ss": [("neutral special, stored full charge fired", "ground", _store(150), [B]),
           ("neutral special, fired at once", "ground", [], _release(B)),
           # the missile is a smash missile when the stick crossed 0.25 (PlCo +8) fewer than Samus x28 = 3
           # frames before the press (ftSs_SpecialS_Enter: active_sticky.lstick.x): held out first, homing
           ("side special, homing missile (stick held 4 frames first)", "ground", [stick(0.35, 0.0)] * 4,
            [{**B, **stick(0.7, 0.0)}]),
           ("side special (air), homing missile (stick held 4 frames first)", "air", [stick(0.7, 0.0)] * 4,
            [{**B, **stick(0.7, 0.0)}])],
    "Dk": [("neutral special, stored full charge fired", "ground", _store(200), [B]),
           ("neutral special, fired at once", "ground", [], _release(B))],
    "Mt": [("neutral special, stored full charge fired", "ground", _store(200), [B]),
           ("neutral special, fired at once", "ground", [], _release(B))],
    "Sk": [("neutral special, B held 80 frames", "ground", [], _held(80))],
    "Ms": [("neutral special, held to full charge", "ground", [], _held(80)),
           ("side special, four swings", "ground", [], _blade({})),
           ("side special, four swings up", "ground", [], _blade(stick(0.0, 1.0))),
           ("side special, four swings down", "ground", [], _blade(stick(0.0, -1.0)))],
    "Fe": [("neutral special, held to full charge", "ground", [], _held(160)),
           ("side special, four swings", "ground", [], _blade({})),
           ("side special, four swings up", "ground", [], _blade(stick(0.0, 1.0))),
           ("side special, four swings down", "ground", [], _blade(stick(0.0, -1.0)))],
    "Lk": [("neutral special, held to full charge", "ground", [], _held(80))],
    "Cl": [("neutral special, held to full charge", "ground", [], _held(80))],
    "Ns": [("neutral special, B held 100 frames", "ground", [], _held(100))],
    "Fx": [("up special (air), aimed forward", "air", [], _aimed(1.0, 0.0)),
           ("up special (air), aimed up-forward", "air", [], _aimed(0.7071, 0.7071)),
           ("up special (air), aimed down-forward into the floor", "air", [], _aimed(0.7071, -0.7071))],
    "Fc": [("up special (air), aimed forward", "air", [], _aimed(1.0, 0.0)),
           ("up special (air), aimed up-forward", "air", [], _aimed(0.7071, 0.7071)),
           ("up special (air), aimed down-forward into the floor", "air", [], _aimed(0.7071, -0.7071))],
    "Kb": [("down special, released as early as allowed", "ground", [], _release(DOWN_B))],
}


def _item_ops(ip: int) -> list:
    ops = [("s32", ip + 0x10), ("u32", ip + 0x518), ("f32", ip + 0x4C), ("f32", ip + 0x50), ("f32", ip + 0x40),
           ("f32", ip + 0x44)]
    for base in ITEM_HITBOXES:
        b = ip + base
        ops += [("s32", b), ("f32", b + 0xC), ("s32", b + 0x20), ("u32", b + 0x24), ("u32", b + 0x28),
                ("u32", b + 0x2C), ("f32", b + 0x1C), ("u32", b + 0x30)]
    return ops


def _own_items(eng: Engine, owner_gobj: int) -> list[dict]:
    """The items `owner_gobj` owns, each with its kind, position, velocity and live hitboxes."""
    head = eng.mem([("u32", PLINK_HEAD)])[0]
    if not 0x80000000 <= head < 0x81800000:
        return []
    g = eng.mem([("u32", head + 4 * PLINK_ITEM)])[0]
    out, n = [], 0
    while 0x80000000 <= g < 0x81800000 and n < 64:
        n += 1
        nxt, ip = eng.mem([("u32", g + GOBJ_NEXT), ("u32", g + GOBJ_USER_DATA)])
        if 0x80000000 <= ip < 0x81800000:
            v = eng.mem(_item_ops(ip))
            if v[1] == owner_gobj:
                hits = set()
                for i in range(4):
                    st, dmg, ang, kbg, wkb, bkb, r, el = v[6 + i * 8: 14 + i * 8]
                    if st:
                        hits.add((round(dmg, 2), ang, kbg, wkb, bkb, round(r, 3), el))
                out.append({"gobj": g, "kind": v[0], "x": v[2], "y": v[3], "vx": v[4], "vy": v[5], "hits": hits})
        g = nxt
    return out


def _prober(eng: Engine, slot: str, program: list[dict], base: list[int], fp: int, probe: dict,
            own_attacks: set[int] = frozenset()):
    """ok(j): does `probe` pressed on engine frame j put the fighter into a common state other than
    base[j + 1] (the state after frame j without the press), or into one of its own Attack states
    (Game & Watch's normals are its own)? Each call replays from `slot`, which costs about a quarter
    second plus 7 ms a frame, so the callers below probe sparingly."""
    op = [("s32", fp + L.fighter_offset("motion_id"))]
    seen: dict[int, bool] = {}

    def ok(j: int) -> bool:
        if j not in seen:
            seq = [{0: program[i]} if i < len(program) and program[i] else {} for i in range(j + 1)]
            seq[j] = {0: {**(program[j] if j < len(program) else {}), **probe}}
            eng.load(slot)
            m = eng.run(seq, trace=op)[j + 1][1]
            seen[j] = m != base[j + 1] and (m < COMMON or m in own_attacks)
        return seen[j]
    return ok


def _first(ok, lo: int, hi: int) -> int | None:
    """The first j in [lo, hi] with ok(j), assuming ok holds from some frame on; None if not ok(hi)."""
    if hi < lo or not ok(hi):
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if ok(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo


def _actionable(ok, lo: int, hi: int, est: int | None, landed: int | None) -> int | None:
    """First engine frame an A press acts. The state-based estimate (Wait, Fall or the interrupt
    flag) is right unless a landing (engine frame `landed`) comes first: Landing and
    LandingFallSpecial become interruptible after the landing lag without the flag, and a special's
    own landing state may, so then the frames from the landing on are searched. An estimate that
    does not check out falls back to a search of the whole run."""
    if landed is not None and lo <= landed and (est is None or landed < est):
        return _first(ok, landed, hi)       # to the end: the estimate may be a flag nothing reads
    if est is not None and lo < est <= hi and ok(est) and not ok(est - 1):
        return est
    return _first(ok, lo, hi)


def _jump_cancel(ok, base: list[int], lo: int, hi: int) -> int | None:
    """First engine frame before `hi` (the move's first actionable frame) on which a jump press
    jumps out of the special: one probe on the second frame of each fighter-specific state, then
    a search back to the start of the state before it."""
    segs: list[list[int]] = []
    for j in range(lo, hi):
        m = base[j + 1]
        if segs and segs[-1][2] == m:
            segs[-1][1] = j
        else:
            segs.append([j, j, m])
    prev = lo
    for a, b, m in segs:
        if m >= COMMON and ok(min(a + 1, b)):
            return _first(ok, prev, min(a + 1, b))
        prev = a
    return None


TRANSFORMS = {"Zd": "Sk", "Sk": "Zd"}


def _awake_fighter(eng: Engine, port: int = 0) -> int | None:
    """The port's fighter that is not asleep: after a transform the StaticPlayer's sub_entity
    (Sheik for Zelda, Zelda for Sheik) plays on while player_entity sits in Sleep."""
    base = L.player_slot(port)
    for key in ("player_entity", "sub_entity"):
        e = eng.mem([("u32", base + L.STATIC_PLAYER[key][0])])[0]
        if 0x80000000 <= e < 0x81800000:
            f = eng.mem([("u32", e + L.GOBJ_USER_DATA)])[0]
            if 0x80000000 <= f < 0x81800000 and eng.mem([("s32", f + L.fighter_offset("motion_id"))])[0] != SLEEP:
                return f
    return None


def run_special(eng: Engine, slot: str, program: list[dict], names: dict, max_frames: int = MAX_FRAMES,
                names_after: dict | None = None) -> dict:
    """Load `slot` and step `program` (then neutral) one frame at a time: per frame the fighter on
    port 1 and the items it owns. Frame numbers count from the first frame that left the start
    state (the frame of the press). names_after: motion names of the character a transform
    turns into."""
    eng.load(slot)
    fp = eng.fighter_ptrs()[0]
    fp0 = fp
    pos = L.fighter_offset("cur_pos")

    def ops_for(f: int) -> list:
        return _ops(f) + [("f32", f + pos), ("f32", f + pos + 4)]

    ops = ops_for(fp)
    gobj = eng.mem([("u32", fp)])[0]
    start_motion, x0, y0 = eng.mem([("s32", fp + L.fighter_offset("motion_id")), ("f32", fp + pos),
                                    ("f32", fp + pos + 4)])
    kinds = item_kinds()
    frames, items_seen = [], {}
    started, free_at, became, died = None, None, None, None
    for j in range(max_frames):
        pad = program[j] if j < len(program) else {}
        row = eng.run([{0: pad}], trace=ops)[-1]
        d = _decode(row)
        d["x"], d["y"] = row[-2], row[-1]
        if d["motion"] == SLEEP and became is None:
            new = _awake_fighter(eng)
            if new and new != fp:      # a transform: the port's other fighter plays on
                fp, became = new, j
                ops = ops_for(fp)
                gobj = eng.mem([("u32", fp)])[0]
        if started is None and d["motion"] != start_motion:
            started = j
        if started is None and j >= 2:
            break                      # the press did nothing (Peach's aerial down-B without a turnip)
        own = _own_items(eng, gobj)
        for it in own:
            e = items_seen.setdefault(it["gobj"], {
                "kind": kinds.get(it["kind"], str(it["kind"])).replace("It_Kind_", ""), "first": j, "last": j,
                "spawn_xy": [round(it["x"] - x0, 1), round(it["y"] - y0, 1)],
                "spawn_v": [round(it["vx"], 2), round(it["vy"], 2)], "hit_frames": {}})
            e["last"] = j
            for h in it["hits"]:
                e["hit_frames"].setdefault(h, set()).add(j)
        frames.append((j, d))
        if d["motion"] in DEAD:
            died = j                   # off the stage (Yoshi's tapped egg roll leaves Final Destination)
            break
        # over in Wait or Fall: the script's interrupt flag is not enough, a state whose interrupt
        # callback is empty ignores it (Falcon Punch sets it on 65 and acts on 100)
        free = started is not None and j > started and j >= len(program) - 1 and d["motion"] in (WAIT, FALL)
        if free and free_at is None:
            free_at = j
        if free_at is not None and j - free_at >= TAIL and (not own or j - free_at >= AFTER_FREE):
            break
    if started is None:
        return {"no_effect": True, "note": "the press left the state unchanged for 3 frames: the special does nothing here"}

    def k(j: int) -> int:                    # engine frame -> move frame (1 = the press)
        return j - started + 1

    seq = [(k(j), d) for j, d in frames if j >= started]
    motions = []
    for n, d in seq:
        table = names_after if (became is not None and names_after and n > k(became)) else names
        nm = table.get(d["motion"], d["motion"])
        if not motions or motions[-1][0] != nm:
            motions.append([nm, n])
    by_key: dict = {}
    for n, d in seq:
        for (_i, dmg, ang, kbg, wkb, bkb, r, el) in d["hits"]:
            by_key.setdefault((dmg, ang, kbg, wkb, bkb, r, el), set()).add(n)
    hitboxes = [{"damage": key[0], "angle": key[1], "kbg": key[2], "wkb": key[3], "bkb": key[4], "size": key[5],
                 "element": key[6], "frames": _spans(sorted(fr))}
                for key, fr in sorted(by_key.items(), key=lambda kv: min(kv[1]))]
    projectiles = []
    for e in items_seen.values():
        hb = [{"damage": h[0], "angle": h[1], "kbg": h[2], "wkb": h[3], "bkb": h[4], "size": h[5], "element": h[6],
               "frames": _spans(sorted(k(j) for j in js))}
              for h, js in sorted(e["hit_frames"].items(), key=lambda kv: min(kv[1]))]
        projectiles.append({"item": e["kind"], "spawned": k(e["first"]), "last_seen": k(e["last"]),
                            "alive_at_end": e["last"] == frames[-1][0], "spawn_offset": e["spawn_xy"],
                            "spawn_velocity": e["spawn_v"], "hitboxes": hb})
    starts = [h["frames"][0][0] for h in hitboxes] + [h["frames"][0][0] for p in projectiles for h in p["hitboxes"]]

    # tested actionability, on the fighter that is playing (after a transform: the new one, from then on)
    base = [start_motion] + [d["motion"] for _j, d in frames]
    probe_hi = frames[-1][0]
    fpp, lo = (fp0, started + 1) if became is None else (fp, became + 1)
    est = next((j for j, d in frames if j > started and (d["iasa"] or d["motion"] in (WAIT, FALL))), None)
    # the first touchdown after the move started: airborne -> grounded (any state: Landing,
    # LandingFallSpecial, SpecialHiLanding, Falcon Kick's SpecialAirLwEnd, ...)
    landed = next((j for (j0, d0), (j, d) in zip(frames, frames[1:]) if j > started and d0["airborne"]
                   and not d["airborne"]), None)
    own = {i for t in (names, names_after or {}) for i, nm in t.items()
           if i >= COMMON and isinstance(nm, str) and nm.startswith("Attack")}
    act = _actionable(_prober(eng, slot, program, base, fpp, A_PROBE, own), lo, probe_hi, est, landed)
    jump = _jump_cancel(_prober(eng, slot, program, base, fpp, JUMP_PROBE), base, lo,
                        act if act is not None else probe_hi)
    landing = None
    if landed is not None:
        n = k(landed)
        st = next((m for m in reversed(motions) if m[1] <= n), motions[-1])
        nxt = next((m for m in motions if m[1] > n), [None, seq[-1][0] + 1])
        landing = {"state": st[0], "frame": n, "state_frames": nxt[1] - st[1] if st[1] == n else nxt[1] - n}
        if act is not None and k(act) >= n:
            landing["lag"] = k(act) - n
    xs = [d["x"] for _n, d in seq]
    ys = [d["y"] for _n, d in seq]
    free_state = next((n for n, d in seq if n > 1 and (d["iasa"] or d["motion"] in (WAIT, FALL))), None)
    out = {"motions": motions, "hitboxes": hitboxes, "projectiles": projectiles, "first_active": min(starts, default=None),
           "actionable": k(act) if act is not None else None,
           "jump_cancel_from": k(jump) if jump is not None else None,
           "free_state": free_state, "landing": landing,
           "intangible": _spans([n for n, d in seq if d["hurt"] == 2]),
           "invincible": _spans([n for n, d in seq if d["hurt"] == 1]),
           "path": {"dx_end": round(xs[-1] - x0, 2), "dy_end": round(ys[-1] - y0, 2), "rise": round(max(ys) - y0, 2),
                    "drop": round(min(ys) - y0, 2), "dx_max": round(max(xs) - x0, 2), "dx_min": round(min(xs) - x0, 2)},
           "transformed_on": k(became) if became is not None else None,
           **({"died_on": k(died)} if died is not None else {}),
           "ended": free_at is not None and not (projectiles and any(p["alive_at_end"] for p in projectiles)),
           "frames_recorded": len(seq)}
    return out


def _scenarios(code: str) -> dict[str, dict]:
    def sc(y: float, preset: str) -> dict:
        return scn.normalize({"name": "specials", "stage": "GrNLa.dat", "players": [
            {"port": 1, "character": code, "x": -30, "y": y, "facing": 1, "percent": 0, "state": {"preset": preset}},
            {"port": 2, "character": "Pr", "x": -80, "y": 0, "facing": 1, "percent": 0, "state": {"preset": "standing"}}]})
    return {"ground": sc(0, "standing"), "air": sc(70, "airborne"), "low": sc(4, "airborne")}


def measure_character(code: str, name: str = "spec", only: set[str] | None = None) -> dict:
    names = motion_names(code)
    names_after = motion_names(TRANSFORMS[code]) if code in TRANSFORMS else None
    out = {"measured": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "measure": "frame 1 = the press; actionable: first frame an A press starts an attack (tested); "
                      "jump_cancel_from: an earlier frame from which a jump press jumps out; free_state: first frame whose state is free by the state alone; "
                      "projectiles: items the fighter owns, frames counted from the press; opponent 50 units behind",
           "moves": {}}
    with launch_engine(MatchSpec("GrNLa.dat", [Slot(code), Slot("Pr", color=1)]), name=name, speed=0.0, video="Null") as eng:
        eng.wait_for_match()
        eng.save("base")
        for start, sc in _scenarios(code).items():
            eng.load("base")
            Applier(eng, sc).apply()
            eng.save(start)
        progs = [(n, s, [], [pad]) for n, s, pad in SPECIALS] + VARIANTS.get(code, [])
        for mname, start, setup, program in progs:
            if only and mname not in only:
                continue
            slot = start
            try:
                if setup:
                    eng.load(start)
                    eng.run([{0: p} if p else {} for p in setup])
                    eng.save("setup")
                    slot = "setup"
                if callable(program):
                    program = program(eng, slot)
                out["moves"][mname] = {"start": start, **({"setup_frames": len(setup)} if setup else {}),
                                       "input": _describe(program),
                                       **run_special(eng, slot, program, names, names_after=names_after)}
            except Exception as e:  # noqa: BLE001 - one odd special must not lose the character
                out["moves"][mname] = {"error": f"{type(e).__name__}: {e}"}
    return out


def _describe(program: list[dict]) -> list:
    """The input program run-length encoded: [[pad, frames], ...]."""
    out: list = []
    for p in program:
        if out and out[-1][0] == p:
            out[-1][1] += 1
        else:
            out.append([p, 1])
    return out


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.gt.live_specials")
    ap.add_argument("--only", default="")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--engine-prefix", default="spec")
    ap.add_argument("--match", default="", help="measure only the moves whose name matches this regex and merge them "
                                                "into the section (its other moves are kept)")
    args = ap.parse_args(argv)
    pick = re.compile(args.match) if args.match else None
    codes = [c for c in args.only.split(",") if c] or list(scn.CAST)
    q = list(codes)
    lock = threading.Lock()
    failed: list[str] = []                       # characters that did not measure: the exit code says so

    def work(i: int) -> None:
        while True:
            with lock:
                if not q:
                    return
                code = q.pop(0)
            t0 = time.time()
            try:
                if pick:
                    names = {n for n, *_ in SPECIALS} | {n for n, *_ in VARIANTS.get(code, [])}
                    res = measure_character(code, name=f"{args.engine_prefix}{i}", only={n for n in names if pick.search(n)})
                    path = OUT / f"{code}.json"
                    old = (json.loads(path.read_text(encoding="utf-8")).get("specials") or {}) if path.exists() else {}
                    res = {**old, "moves": {**(old.get("moves") or {}), **res["moves"]}, "measured": res["measured"]}
                else:
                    res = measure_character(code, name=f"{args.engine_prefix}{i}")
                bad = [m for m, r in res["moves"].items() if "error" in r or not (r.get("ended") or r.get("no_effect"))]
                if res["moves"] and len(bad) == len(res["moves"]):
                    from ..engine.sim import backend_default
                    print(f"FAIL {code}: none of {len(bad)} specials finished on the {backend_default()} engine, nothing "
                          f"written" + ("; they are measured on Dolphin: run with SSBM_ENGINE=dolphin"
                                        if backend_default() == "sim" else ""), flush=True)
                    failed.append(code)
                    continue
                merge_write(code, {"specials": res, "measured": res["measured"]}, ["specials"])
                print(f"ok   {code}: {len(res['moves'])} specials in {time.time() - t0:.0f}s"
                      + (f"; not finished: {', '.join(bad)}" if bad else ""), flush=True)
            except Exception as e:  # noqa: BLE001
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
