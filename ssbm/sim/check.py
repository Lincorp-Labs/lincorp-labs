"""The sim engine against Dolphin: the same cases through the same Engine API on both backends, compared frame by
frame. `python -m ssbm.sim check` runs it; the sim is the default backend only while every case passes.

Level 1, gameplay (every case): EnginePool on each backend (the scenario applied by the game's own logic, the
match-start root, the RNG seed write), one branch with the case's step programs and hit reactions, a wide trace of
both fighters (motion, animation frame, position, velocities, percent, hitlag, hitstun, intangibility, jumps,
shield, stocks, flag bytes) compared value for value, floats bit for bit.

Level 2, layout (--layout): the same branch replayed one frame at a time, the whole Fighter struct of each fighter
read as GameCube bytes from both engines every frame, compared member by member over the paired leaves of the
layout map (pointers skipped: their values are addresses). A member that differs on any frame is a mapping error or
a sim divergence; either way it is reported with its path.

Cases cover what the searches use: throws, a dash attack and an L-cancelled aerial with DI on the hit, SDI, a tech
and a tumble (the motion service), shield and the UCF shield drop, the UCF dashback, Sheik's stored needles (a
Fighter.u write), a ledge hang, a platform on Battlefield.
"""
from __future__ import annotations

import json
import struct
import time
from dataclasses import dataclass, field

from ..engine import setups
from ..engine.pool import EnginePool, Program
from ..engine import layout as L
from ..engine.pad import stick
from .. import scenario as scn

FIELDS = [("motion_id", "s32"), ("cur_anim_frame", "f32"), ("facing_dir", "f32"), ("x1830_percent", "f32"),
          ("x195c_hitlag_frames", "f32"), ("x1968_jumpsUsed", "u8"), ("shield_health", "f32"),
          ("ground_or_air", "s32"), ("x198C", "s32"), ("x1990", "s32"), ("x2064_ledgeCooldown", "s32")]
VECS = ["cur_pos", "self_vel", "x8c_kb_vel", "coll_cur_pos"]
BYTES = [0x2218, 0x2219, 0x221A, 0x221B, 0x221C, 0x221D, 0x221E, 0x221F, 0x2220, 0x2221, 0x2222, 0x2223]
# the four hitboxes (Fighter x914, 0x138 each: state, position x/y as ssbm.analysis.reach reads them) and the hurt
# capsules' world positions (x11A0, 0x4C each: a.x, a.y, b.x, b.y), which the sim computes on demand
HB_OFF, HB_SIZE, HURT_OFF, HURT_SIZE = 0x914, 0x138, 0x11A0, 0x4C


def wide_ops(eng, slots=(0, 1)) -> list[tuple[str, int]]:
    fps = eng.fighter_ptrs()
    ops = []
    for s in slots:
        fp = fps[s]
        ops += [(t, fp + L.fighter_offset(f)) for f, t in FIELDS]
        for v in VECS:
            a = fp + L.fighter_offset(v)
            ops += [("f32", a), ("f32", a + 4)]
        ops += [("u8", fp + b) for b in BYTES]
        ops += [("s8", L.player_slot(s) + L.STATIC_PLAYER["stocks"][0])]
        for i in range(4):
            h = fp + HB_OFF + i * HB_SIZE
            ops += [("u32", h), ("f32", h + 0x58), ("f32", h + 0x5C)]
    return ops


def hurt_ops(eng, slots=(0, 1), n=15) -> list[tuple[str, int]]:
    fps = eng.fighter_ptrs()
    return [("f32", fps[s] + HURT_OFF + i * HURT_SIZE + o) for s in slots for i in range(n) for o in (0x28, 0x2C, 0x34, 0x38)]


def op_names(slots=(0, 1)) -> list[str]:
    names = []
    for s in slots:
        names += [f"P{s + 1}.{f}" for f, _ in FIELDS]
        for v in VECS:
            names += [f"P{s + 1}.{v}.x", f"P{s + 1}.{v}.y"]
        names += [f"P{s + 1}.byte{b:X}" for b in BYTES] + [f"P{s + 1}.stocks"]
        names += [f"P{s + 1}.hitbox{i}.{f}" for i in range(4) for f in ("state", "x", "y")]
    return names


@dataclass
class Case:
    name: str
    sc: dict
    progs: dict                       # slot -> step list
    frames: int = 120
    react: dict = field(default_factory=dict)    # slot -> setups.di_specs entry
    writes: list = field(default_factory=list)   # (slot, field offset, type, value) written into the root first
    stale: dict = field(default_factory=dict)    # slot -> move ids put in that player's stale-move queue (StaticPlayer)


def _hit(attacker, victim, pct, gap):
    return setups.hit_scenario(attacker, victim, "GrNLa.dat", pct, gap)


def cases() -> list[Case]:
    nothing = [{"pad": {}, "frames": 1}]
    da = setups.starter_steps("dash attack", 4, 0)
    out = [
        Case("ca-upthrow-fx", setups.grab_scenario("Ca", "Fx", "GrNLa.dat", 60.0),
             {0: [{"pad": {"StickY": 1.0}, "frames": 1}], 1: [{"pad": {"StickX": 1.0}, "frames": 90}]}, 120),
        Case("sk-downthrow-fx", setups.grab_scenario("Sk", "Fx", "GrNLa.dat", 30.0),
             {0: [{"pad": {"StickY": -1.0}, "frames": 1}], 1: [{"pad": {"StickY": 1.0}, "frames": 90}]}, 120),
        Case("sk-dashattack-fx-di", _hit("Sk", "Fx", 80.0, 27.0), {0: da, 1: nothing}, 100,
             react={1: setups.di_specs(1.0)["DI up and out"]}),
        Case("sk-dashattack-crossup", _hit("Sk", "Fx", 40.0, 18.0), {0: da, 1: nothing}, 90,
             react={1: setups.di_specs(1.0)["DI in"]}),
        Case("ca-sh-nair-lcancel", _hit("Ca", "Fx", 20.0, 24.0), {0: setups.starter_steps("nair", 6, 4), 1: nothing},
             90, react={1: setups.di_specs(1.0)["DI down"]}),
        Case("sk-fair-sdi", _hit("Sk", "Fx", 50.0, 24.0), {0: setups.starter_steps("fair", 6, 2), 1: nothing}, 90,
             react={1: {"pads": [{"StickX": 1.0}, {}], "tail": 3}}),
        Case("fx-tumble-tech", setups.tumble_scenario("Fx", 67.0), {0: nothing, 1: setups.tumble_victim_steps("inplace")}, 120),
        Case("fx-tumble-missed", setups.tumble_scenario("Fx", 30.0), {0: nothing, 1: setups.tumble_victim_steps("missed")}, 150),
        Case("fx-shield-drop", _shield("Fx", "Sk"), {0: [{"pad": {"R": True, "TriggerRight": 1.0}, "frames": 3},
                                                         {"pad": {"R": True, "TriggerRight": 1.0, "StickY": -0.8}, "frames": 2},
                                                         {"pad": {}, "frames": 40}], 1: nothing}, 60),
        # an analog-only shield pressed past the game's trigger clamp (raw 140): Dolphin clamps it to 1.0, the sim
        # took it as given (stored light shield 2.17, less shieldstun) until 2026-11-13 (ssbm.sim.ffi._trigger);
        # Sheik's stored needles land on it, so the shieldstun shows in Fox's GuardSetOff rows
        Case("fx-analog-shield-needles", _shield("Fx", "Sk"),
             {0: [{"pad": {"TriggerRight": 0.8}, "frames": 80}],
              1: [{"pad": {"B": True}, "frames": 1}, {"pad": {}, "frames": 70}]}, 80, writes=[(1, 0x222C, "s32", 6)]),
        Case("fx-dashback", _hit("Fx", "Sk", 0.0, 40.0), {0: [{"pad": {"StickX": 1.0}, "frames": 2},
                                                             {"pad": {"StickX": -1.0}, "frames": 6}, {"pad": {}, "frames": 30}],
                                                         1: nothing}, 50),
        Case("sk-needles", _hit("Sk", "Fx", 10.0, 50.0), {0: [{"pad": {"B": True}, "frames": 1}, {"pad": {}, "frames": 70}],
                                                          1: nothing}, 80, writes=[(0, 0x222C, "s32", 6)]),
        Case("fx-ledge-hang", _ledge("Fx", "Sk"), {0: [{"pad": {}, "frames": 3}, {"pad": {"StickY": -1.0}, "frames": 1},
                                                       {"pad": {}, "frames": 20}, {"pad": {"X": True}, "frames": 1},
                                                       {"pad": {}, "frames": 40}], 1: nothing}, 70),
        # the stale-move queue lives in StaticPlayer (its entries were unmapped on the sim until 2026-11-09: an
        # anonymous struct's type read as a function pointer); four forward tilts staled, one more landed
        Case("fx-ftilt-stale4", _hit("Fx", "Ca", 0.0, 10.0),
             {0: [{"pad": {**stick(0.5), "A": True}, "frames": 1}, {"pad": {}, "frames": 40}], 1: nothing}, 45,
             stale={0: [7] * 4}),
        Case("sk-bf-platform", _platform("Sk", "Fx"), {0: [{"pad": {"StickY": -1.0}, "frames": 3}, {"pad": {}, "frames": 50}],
                                                       1: nothing}, 60),
    ]
    return out


def _shield(a, b):
    sc = setups.hit_scenario(a, b, "GrNLa.dat", 0.0, 40.0)
    sc["players"][0]["state"] = {"preset": "shield", "action_state": "ftCo_MS_Guard", "frame": 0}
    return scn.normalize(sc)


def _ledge(a, b):
    sc = setups.hit_scenario(a, b, "GrNLa.dat", 0.0, 40.0)
    sc["players"][0].update({"x": -86.0, "y": -10.0, "facing": 1})
    sc["players"][0]["state"] = {"preset": "ledge_hang", "action_state": "ftCo_MS_CliffWait", "frame": 0}
    sc["players"][0]["ledge"] = {"side": "left"}
    return scn.normalize(sc)


def _platform(a, b):
    sc = setups.hit_scenario(a, b, "GrNBa.dat", 0.0, 40.0)
    sc["stage"] = "GrNBa.dat"
    sc["players"][0].update({"x": -38.0, "y": 27.2})
    sc["players"][1].update({"x": 30.0, "y": 0.0})
    return scn.normalize(sc)


def run_case(c: Case, backend: str, layout_check: bool = False, seeds: list | None = None) -> dict:
    """seeds: the RNG seed per frame to give the sim (sync_rng: Dolphin's, recorded by its own run in "seeds")."""
    t0 = time.time()
    with EnginePool(c.sc, 1, backend=backend) as pool:
        eng = pool.engines[0]
        fps = pool.fps[id(eng)]
        if c.writes or c.stale:
            eng.load("root")
            w = [(t, fps[s] + off, v) for s, off, t, v in c.writes]
            for s, moves in c.stale.items():
                w += setups.stale_writes(s, moves)
            eng.mem(writes=w)
            eng.save("root")
        ops = wide_ops(eng)
        n_main = len(ops)
        ops = ops + hurt_ops(eng)
        n_hurt = len(ops)
        ops = ops + [("u32", L.symbols()["seed"].address)]          # the RNG seed, last
        if seeds is not None:
            eng.next_seeds = seeds
        if layout_check:                           # the whole Fighter of both, as GC bytes, every frame
            from .layout import build
            size = build()["roots"]["Fighter"]["gc_size"]
            ops = ops + [(f"raw:{size}", fps[s]) for s in (0, 1)]
        progs = {s: Program(c.name, "check", {}, steps=st) for s, st in c.progs.items()}
        branch = (c.name, progs) + ((c.react,) if c.react else ())
        rows = pool.run([branch], c.frames, ops)[0][1]
    images = None
    if layout_check:
        images = [[r[-2], r[-1]] for r in rows]
        rows = [r[:-2] for r in rows]
    seed_col = [r[1 + n_hurt] for r in rows]
    hurt = [r[1 + n_main:1 + n_hurt] for r in rows]
    rows = [r[:1 + n_main] for r in rows]
    return {"backend": backend, "rows": rows, "images": images, "hurt": hurt, "seeds": seed_col, "seconds": round(time.time() - t0, 1),
            "apply": pool.apply_reports[0]}


def _bits(v):
    return struct.pack(">f", v) if isinstance(v, float) else v


def compare(a: list, b: list, names: list[str]) -> tuple[list[str], list[str]]:
    """(differences, signed-zero differences): values compared bit for bit, floats as float32; a 0.0 against a -0.0
    is listed apart (equal in arithmetic, different bits)."""
    diffs, zeros = [], []
    for ra, rb in zip(a, b):
        for k, (x, y) in enumerate(zip(ra[1:], rb[1:])):
            if _bits(x) != _bits(y):
                line = f"frame {ra[0]}: {names[k]} dolphin={x!r} sim={y!r}"
                (zeros if x == y == 0 else diffs).append(line)
    if len(a) != len(b):
        diffs.append(f"row counts differ: dolphin {len(a)}, sim {len(b)}")
    return diffs, zeros


def compare_layout(da: list, sa: list) -> dict[str, str]:
    """Paired, non-pointer leaves that differ on some frame: {path: first difference}."""
    from .layout import build
    leaves = build()["roots"]["Fighter"]["leaves"]
    bad: dict[str, str] = {}
    for j, (di, si) in enumerate(zip(da, sa)):
        for s in (0, 1):
            d, m = bytes.fromhex(di[s]), bytes.fromhex(si[s])
            if d == m:
                continue
            for g_off, g_size, g_kind, g_bits, *_r, path, _u in leaves:
                if g_kind == "p":
                    continue
                key = f"P{s + 1}.{path}"
                if key in bad:
                    continue
                if d[g_off:g_off + g_size] != m[g_off:g_off + g_size]:
                    bad[key] = f"frame {j}: dolphin {d[g_off:g_off + g_size].hex()} sim {m[g_off:g_off + g_size].hex()}"
    return bad


def main(names: list[str] | None = None, layout_check: bool = False, out=None, sync_rng: bool = False) -> int:
    """sync_rng: the sim is given Dolphin's RNG seed before every frame (Dolphin's stage background draws from the
    game's one generator, the sim's has none: with the seeds shared, a difference left is not the random stream's,
    e.g. the idle animation a fighter picks, ftwaitanim getAnimID's HSD_Randi)."""
    results = {}
    failed = 0
    every = cases()
    unknown = [n for n in names or [] if n not in {c.name for c in every}]
    if unknown:      # a mistyped name ran nothing, wrote an empty record and read as "all cases match"
        raise SystemExit(f"check: no case named {', '.join(unknown)}; cases: {', '.join(c.name for c in every)}")
    for c in every:
        if names and c.name not in names:
            continue
        d = run_case(c, "dolphin", layout_check)
        s = run_case(c, "sim", layout_check, d["seeds"] if sync_rng else None)
        diffs, zeros = compare(d["rows"], s["rows"], op_names())
        res = {"frames": len(d["rows"]), "diffs": diffs[:20], "n_diffs": len(diffs), "signed_zero": zeros[:20],
               "dolphin_s": d["seconds"], "sim_s": s["seconds"]}
        if layout_check:
            res["layout"] = compare_layout(d["images"], s["images"])
        # hurt capsule world positions: largest difference per capsule (the sim computes them on demand from the
        # bone, the GameCube caches them; Fox's tail capsule moves with dynamic bones the sim leaves out)
        dev: dict = {}
        for rd, rs in zip(d["hurt"], s["hurt"]):
            for k, (x, y) in enumerate(zip(rd, rs)):
                key = f"P{k // 60 + 1}.hurt{(k % 60) // 4}"
                dev[key] = max(dev.get(key, 0.0), abs(x - y))
        res["hurt_max_dev"] = {k: round(v, 4) for k, v in dev.items() if v > 0}
        results[c.name] = res
        ok = not diffs                    # the struct level (--layout) is a diagnostic: see the module docstring
        failed += not ok
        print(f"{'OK  ' if ok else 'FAIL'} {c.name:24s} {len(d['rows'])} rows  dolphin {d['seconds']}s  sim {s['seconds']}s"
              + (f"  first: {diffs[0]}" if diffs else "") + (f"  ({len(zeros)} signed-zero)" if zeros else "")
              + (f"  hurtboxes off: {res['hurt_max_dev']}" if res["hurt_max_dev"] else "")
              + (f"  layout: {len(res['layout'])} members differ, e.g. {list(res['layout'].items())[:3]}" if res.get("layout") else ""),
              flush=True)
    if out:
        if names and out.exists():   # some cases only: the record of the others stays (it is what says the sim is proven)
            try:
                results = {**json.loads(out.read_text(encoding="utf-8")), **results}
            except ValueError:
                pass
        out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return failed
