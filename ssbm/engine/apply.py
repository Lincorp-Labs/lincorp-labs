"""Instantiate a studio scenario inside the running game (Felk engine).

Strategy (docs/research/engine-control.md G.4-G.5): plain values are written directly
(percent, HUD percent, shield, stocks, facing, jumps, velocities, timers); states are
reached through the game's own logic, driven with inputs:
  - grounded presets: teleport onto the floor line under the target x (position written to
    Fighter.cur_pos/prev_pos and every CollData position copy, CollData.floor.index set to
    that line), then inputs for crouch/shield;
  - airborne presets: jump, then pin position and zero velocity until the target air state;
  - ledge hang: get airborne and let the engine perform CliffCatch -> CliffWait itself, so the
    hang position, hang timer and ledge intangibility are the game's own (percent is written
    first because the hang timer depends on it). How the ledge is grabbed matters: the grab
    and the double jump each lock the ECB bottom for 10 frames (ftCommon_8007D5D4, ecb_lock),
    so a ledgedash from a fresh grab rises with the ECB bottom the fighter had before the
    grab. scenario player "ledge": {"grab": ...}:
      "fall"  (default) fall onto the ledge from above in Fall, as when recovering: the hang
              carries the falling pose's ECB bottom
      "quick" placed beside the ledge right after a jump from the ground, so the catch comes
              while the bottom is still locked at the grounded 0, as when running or
              wavedashing off the stage straight onto the ledge (the slowest ledgedash)
      "upb"   from that hang: drop, fall, up-B back onto the ledge, keeping the catch whose up-B
              pose carries the highest bottom (Peach's parasol dash: 7.2, then 9 GALINT with an
              upward airdodge right after the double jump)
The result is a frozen engine state plus a report comparing requested and actual values.
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field

from .. import decomp
from ..config import DATA
from . import layout as L
from .felk import Engine, EngineError

MS = decomp.common_motion_states()
WAIT, FALL = MS["ftCo_MS_Wait"], MS["ftCo_MS_Fall"]
KNEEBEND = MS["ftCo_MS_KneeBend"]
CLIFF_CATCH, CLIFF_WAIT = MS["ftCo_MS_CliffCatch"], MS["ftCo_MS_CliffWait"]
SQUAT_WAIT, GUARD = MS["ftCo_MS_SquatWait"], MS["ftCo_MS_Guard"]
# Yoshi's egg shield has its own states: his held shield is ftYs_MS_GuardHold, never Guard (waiting for
# Guard held R until the shield broke and placed him dizzy, Furafura: found 2026-12-04)
YOSHI_GUARD = decomp.fighter_motion_states("ftYoshi")["ftYs_MS_GuardHold"]
AIR_PRESETS = {"airborne": FALL, "jump": MS["ftCo_MS_JumpF"], "double_jump": MS["ftCo_MS_JumpAerialF"]}
SUPPORTED = {"standing", "crouch", "shield", "grabbing", "airborne", "jump", "ledge_hang"}
CATCH, CATCH_WAIT = MS["ftCo_MS_Catch"], MS["ftCo_MS_CatchWait"]
# reached through the game's own Fighter_ChangeMotionState (ssbm.engine.services), so they need an
# engine launched with services=True: tumble from a pinned airborne fighter; lying through the
# knockdown bounce (DownBoundU), whose exit initialises DownWait's getup timer
SERVICE_PRESETS = {"tumble": MS["ftCo_MS_DamageFall"], "lying": MS["ftCo_MS_DownBoundU"]}
DOWN_WAIT_U = MS["ftCo_MS_DownWaitU"]


def stage_geometry(stage_file: str) -> dict:
    name = stage_file.removesuffix(".dat")
    return json.loads((DATA / "gt" / "stages" / f"{name}.json").read_text(encoding="utf-8"))


EDGE_MARGIN = 0.05  # keep TopN inside a floor end that has no continuing floor


def floor_under(geo: dict, x: float, y_hint: float, slack: float = 0.6) -> tuple[int, float, float] | None:
    """(line id, surface y, x clamped onto the line) of the floor line within `slack` of x
    whose surface is nearest y_hint. Ends without a continuing floor line are pulled in by
    EDGE_MARGIN: a fighter whose TopN sits a hair past the vertex is airborne."""
    V = geo["collision"]["vertices"]
    lines = geo["collision"]["lines"]
    best = None
    for ln in lines:
        if ln["group"] != "floor" or ln["empty"]:
            continue
        (ax, ay), (bx, by) = V[ln["v"][0]], V[ln["v"][1]]
        if bx == ax:
            continue
        lo, hi = min(ax, bx), max(ax, bx)
        if not (lo - slack <= x <= hi + slack):
            continue
        # which neighbour continues the floor at each end (prev is at v0, next at v1)
        def cont(nb: int) -> bool:
            return nb >= 0 and lines[nb]["group"] == "floor" and not lines[nb]["empty"]
        lo_cont = cont(ln["prev"]) if ax < bx else cont(ln["next"])
        hi_cont = cont(ln["next"]) if ax < bx else cont(ln["prev"])
        cx = min(max(x, lo + (0 if lo_cont else EDGE_MARGIN)), hi - (0 if hi_cont else EDGE_MARGIN))
        y = ay + (cx - ax) * (by - ay) / (bx - ax)
        if best is None or abs(y - y_hint) < abs(best[1] - y_hint):
            best = (ln["id"], y, cx)
    return best


def main_ledge(geo: dict, side: str) -> dict:
    L_ = [l for l in geo["derived"]["ledges"] if l["side"] == side]
    return (min if side == "left" else max)(L_, key=lambda l: l["x"])


class FighterRef:
    def __init__(self, eng: Engine, fp: int, slot: int):
        self.eng, self.fp, self.slot = eng, fp, slot

    def a(self, field: str) -> int:
        return self.fp + L.fighter_offset(field)

    def state_ops(self) -> list[tuple[str, int]]:
        p = self.a("cur_pos")
        return [("s32", self.a("motion_id")), ("f32", self.a("cur_anim_frame")), ("f32", p), ("f32", p + 4),
                ("s32", self.a("ground_or_air")), ("f32", self.a("facing_dir"))]

    def teleport_writes(self, x: float, y: float, floor_line: int | None = None) -> list:
        w = []
        for f in ("cur_pos", "prev_pos", "coll_cur_pos", "coll_prev_pos", "coll_last_pos", "coll_x28_vec"):
            base = self.a(f)
            w += [("f32", base, x), ("f32", base + 4, y), ("f32", base + 8, 0.0)]
        if floor_line is not None:
            w.append(("s32", self.a("coll_floor"), floor_line))
        return w

    def zero_velocity_writes(self, vx: float = 0.0, vy: float = 0.0) -> list:
        sv, kv = self.a("self_vel"), self.a("x8c_kb_vel")
        return [("f32", sv, vx), ("f32", sv + 4, vy), ("f32", kv, 0.0), ("f32", kv + 4, 0.0),
                ("f32", self.a("gr_vel"), 0.0)]


@dataclass
class Job:
    player: dict
    ref: FighterRef
    phase: str = "start"
    frames: int = 0
    tries: int = 0
    placed_at: int = -999
    placed_x: float | None = None
    rewind: bool = False
    hold: dict = field(default_factory=dict)
    requested: bool = False
    done: bool = False
    log: list = field(default_factory=list)
    error: str | None = None
    pinned: int = 0


LEDGE_CANDIDATES = [(7.0, 6.0), (10.0, 10.0), (4.0, 3.0), (12.0, 16.0), (6.0, 20.0), (15.0, 2.0)]
# "fall" grab: released this far outside the ledge and this high above it, in Fall
FALL_GRAB_DX = (6.0, 8.0, 4.0, 10.0, 3.0, 12.0)
FALL_GRAB_HEIGHT = 25.0
LEDGE_GRABS = ("fall", "quick", "upb")
UPB_FALLS = tuple(range(0, 31, 3))       # frames fallen after the drop before the up-B
DEFAULT_LEDGE_GRAB = "fall"


GROUNDED_PRESETS = {"standing", "crouch", "shield", "grabbing", "lying"}


def jumps_used(p: dict) -> int:
    """Fighter.x1968_jumpsUsed for the scenario. In the air the game never has 0: leaving the
    ground and grabbing the ledge set 1 (ftCommon_8007D5D4: the ground jump is spent), so a hang
    is always 1 and any other airborne state at least 1. A 0 there is not harmless: Kirby's and
    Jigglypuff's midair jump picks its motion state as jumpsUsed + base - 1 (ftCo_800D74A4), and
    from 0 that lands one state below the jump table (ftCo_MS_Barrel: a constant rise, no
    airdodge)."""
    preset = p["state"]["preset"]
    n = int(p.get("jumps_used") or 0)
    if preset == "ledge_hang":
        return 1
    return n if preset in GROUNDED_PRESETS else max(1, n)


def ledge_grab(p: dict) -> str:
    g = (p.get("ledge") or {}).get("grab") or DEFAULT_LEDGE_GRAB
    if g not in LEDGE_GRABS:
        raise ValueError(f"ledge grab {g!r}: one of {LEDGE_GRABS}")
    return g


class Applier:
    def __init__(self, eng: Engine, scenario: dict):
        self.eng = eng
        self.sc = scenario
        self.geo = stage_geometry(scenario["stage"])

    # ---- one job step: returns inputs for this frame (and queues writes) ------------
    def _step(self, job: Job, st: dict, writes: list) -> dict:
        p, ref, preset = job.player, job.ref, job.player["state"]["preset"]
        motion, airborne = st["motion"], bool(st["airborne"])
        job.frames += 1
        if job.phase == "start":
            if preset in ("standing", "crouch", "shield", "lying", "grabbing"):
                fl = floor_under(self.geo, p["x"], p["y"])
                if fl is None:
                    job.error = f"no floor under x={p['x']}"
                    job.done = True
                    return {}
                if airborne or motion != WAIT:
                    return {}  # wait until grounded and idle (e.g. still landing)
                line, y, cx = fl
                job.placed_x = cx
                writes += ref.teleport_writes(cx, y, line) + ref.zero_velocity_writes()
                writes.append(("f32", ref.a("facing_dir"), float(p["facing"])))
                job.phase = {"standing": "settle", "crouch": "crouch", "shield": "shield", "lying": "motion",
                             "grabbing": "grab"}[preset]
                return {}
            # airborne-based presets: jump first
            job.phase = "jumping"
            return {"X": True}
        if job.phase == "jumping":
            if airborne:
                job.phase = "pin" if preset != "ledge_hang" else ("ledge_pin" if ledge_grab(p) == "fall" else "ledge")
            return {}
        if job.phase == "grab":
            # a standing grab of whoever stands in front (the opponent's job places it); retried
            # while the grab whiffs, e.g. because the opponent was still being placed
            if motion == CATCH_WAIT:
                job.done = True
                return {}
            if job.frames > 240:
                job.error = "the grab never connected (is the opponent standing in front, within grab range?)"
                job.done = True
                return {}
            return {"Z": True} if motion == WAIT and job.frames % 2 == 0 else {}
        if job.phase == "settle":
            if motion == WAIT and not airborne:
                job.done = True
            return {}
        if job.phase == "crouch":
            job.hold = {"StickY": -1.0}
            if motion == SQUAT_WAIT:
                job.done = True
            return job.hold
        if job.phase == "shield":
            job.hold = {"R": True, "TriggerRight": 1.0}
            if motion == GUARD or (job.player.get("character") == "Ys" and motion == YOSHI_GUARD):
                job.done = True
            return job.hold
        if job.phase == "motion":
            from .services import request_motion
            if not job.requested:
                request_motion(self.eng, ref.slot, SERVICE_PRESETS[preset])
                job.requested = True
                return {}
            want = DOWN_WAIT_U if preset == "lying" else SERVICE_PRESETS[preset]
            if motion == want:
                if preset == "tumble":
                    vx, vy = p["velocity"]["self"]
                    writes += ref.zero_velocity_writes(vx, vy)
                job.done = True
            elif job.frames > 240:
                job.error = f"{preset}: state {motion} never became {want}"
                job.done = True
            return {}
        if job.phase == "pin":
            target = AIR_PRESETS.get(preset, FALL)
            writes += ref.teleport_writes(p["x"], p["y"]) + ref.zero_velocity_writes()
            writes.append(("f32", ref.a("facing_dir"), float(p["facing"])))
            if motion == target:
                if preset in SERVICE_PRESETS:
                    job.phase = "motion"
                    return {}
                vx, vy = p["velocity"]["self"]
                writes += ref.zero_velocity_writes(vx, vy)
                job.done = True
            elif job.frames > 240:
                job.error = f"air state {motion} never became {target}"
                job.done = True
            return {}
        if job.phase == "ledge":
            side = (p.get("ledge") or {}).get("side") or ("left" if p["x"] < 0 else "right")
            led = main_ledge(self.geo, side)
            s = -1.0 if side == "left" else 1.0
            if motion in (CLIFF_CATCH, CLIFF_WAIT):
                job.phase = "ledge_settle"
                return {}
            if job.tries >= len(LEDGE_CANDIDATES) * 2:
                job.error = "could not get the engine to grab the ledge"
                job.done = True
                return {}
            if job.frames - job.placed_at >= 25:  # (re)place for a new attempt
                dx, dy = LEDGE_CANDIDATES[job.tries % len(LEDGE_CANDIDATES)]
                job.tries += 1
                job.placed_at = job.frames
                writes += ref.teleport_writes(led["x"] + s * dx, led["y"] - dy) + ref.zero_velocity_writes(0.0, -0.5)
                writes.append(("f32", ref.a("facing_dir"), -s))  # face the stage
                writes.append(("s32", ref.a("x2064_ledgeCooldown"), 0))
                job.log.append({"attempt": job.tries, "dx": dx, "dy": dy})
            return {}
        if job.phase in ("ledge_pin", "ledge_fall"):
            side = (p.get("ledge") or {}).get("side") or ("left" if p["x"] < 0 else "right")
            led = main_ledge(self.geo, side)
            s = -1.0 if side == "left" else 1.0
            if job.phase == "ledge_pin":
                # held above the ledge, just outside it, until in Fall (by then the ECB lock from
                # leaving the ground has long run out), then released onto the ledge
                if not airborne:
                    job.phase = "jumping"
                    return {"X": True}
                dx = FALL_GRAB_DX[job.tries % len(FALL_GRAB_DX)]
                writes += ref.teleport_writes(led["x"] + s * dx, led["y"] + FALL_GRAB_HEIGHT) + ref.zero_velocity_writes()
                writes.append(("f32", ref.a("facing_dir"), -s))  # face the stage
                writes.append(("s32", ref.a("x2064_ledgeCooldown"), 0))
                job.pinned += 1
                if motion == FALL and job.pinned >= 12:
                    job.phase = "ledge_fall"
                    job.placed_at = job.frames
                    job.log.append({"attempt": job.tries + 1, "grab": "fall", "dx": dx})
                elif job.frames > 480:
                    job.error = f"never reached Fall above the ledge (state {motion})"
                    job.done = True
                return {}
            if motion in (CLIFF_CATCH, CLIFF_WAIT):
                job.phase = "ledge_settle"
                return {}
            if not airborne or st["y"] < led["y"] - 40 or job.frames - job.placed_at > 90:
                job.tries += 1
                if job.tries >= len(FALL_GRAB_DX) * 2:
                    job.error = "could not get the engine to grab the ledge from a fall"
                    job.done = True
                    return {}
                job.pinned = 0
                job.phase = "ledge_pin"
            return {}
        if job.phase == "ledge_settle":
            if motion == CLIFF_WAIT:
                job.done = True
                job.rewind = True  # freeze before CliffWait's first frame (see apply())
            return {}
        job.error = f"unknown phase {job.phase}"
        job.done = True
        return {}

    def _upb_regrab(self, job: "Job", jobs: list) -> dict:
        """From the hang just reached (frozen before CliffWait's first frame): drop, fall n frames,
        up-B (stick up and toward the stage) back onto the ledge, for each n in UPB_FALLS; keep the
        catch that carries the highest ECB bottom and freeze before its first CliffWait frame."""
        eng, ref, p = self.eng, job.ref, job.player
        side = (p.get("ledge") or {}).get("side") or ("left" if p["x"] < 0 else "right")
        t = 1.0 if side == "left" else -1.0
        others = {o.ref.slot: o.hold for o in jobs if o is not job and o.hold}
        eng.save("_upb_base")
        best = None
        # up-B toward the stage and straight up (Falcon catches the ledge only from the latter)
        for n, sx in [(n, sx) for n in UPB_FALLS for sx in (0.5, 0.0)]:
            hold = {"StickX": sx * t, "StickY": 0.85}
            eng.load("_upb_base")
            left = False
            for pad in [{}, {"CStickY": -1.0}] + [{}] * n + [{"B": True, **hold}] + [hold] * 70:
                eng.save("_upb_prev")
                m = eng.run([{**others, ref.slot: pad}], trace=[("s32", ref.a("motion_id"))])[-1][1]
                if m not in (CLIFF_CATCH, CLIFF_WAIT):
                    left = True
                elif m == CLIFF_WAIT and left:
                    eng.load("_upb_prev")
                    bottom = eng.mem([("f32", ref.a("coll_desired_ecb") + 0xC)])[0]
                    if best is None or bottom > best[1]:
                        eng.save("_upb_best")
                        best = (n, bottom)
                    break
        if best is None:
            eng.load("_upb_base")
            return {"error": "the up-B never caught the ledge (falls tried: " + ", ".join(map(str, UPB_FALLS)) + ")"}
        eng.load("_upb_best")
        return {"fall_before_upb": best[0], "ecb_bottom": round(best[1], 3)}

    def apply(self, max_frames: int = 600) -> dict:
        eng = self.eng
        fps = eng.fighter_ptrs()
        jobs: list[Job] = []
        report: dict = {"players": [], "frames": 0, "warnings": []}
        pre: list = []
        from .services import available
        services_ok = available(eng)
        for p in self.sc["players"]:
            slot = p["port"] - 1
            fp = fps[slot] if slot < len(fps) else None
            if fp is None:
                report["warnings"].append(f"P{p['port']}: no fighter in the running match")
                continue
            preset = p["state"]["preset"]
            if preset in SERVICE_PRESETS and not services_ok:
                report["warnings"].append(f"P{p['port']}: {preset!r} needs an engine launched with services=True; "
                                          "placed as airborne")
                p = dict(p, state=dict(p["state"], preset="airborne"))
            elif preset not in SUPPORTED and preset not in SERVICE_PRESETS:
                report["warnings"].append(f"P{p['port']}: preset {preset!r} not supported yet; placed as airborne")
                p = dict(p, state=dict(p["state"], preset="airborne"))
            ref = FighterRef(eng, fp, slot)
            sp = L.player_slot(slot)
            pre += [("f32", ref.a("x1830_percent"), float(p["percent"])),
                    ("s16", sp + L.STATIC_PLAYER["damage_percent"][0], int(p["percent"])),
                    ("f32", ref.a("shield_health"), float(p["shield"])),
                    ("s8", sp + L.STATIC_PLAYER["stocks"][0], int(p["stocks"]))]
            jobs.append(Job(p, ref))
        if pre:
            eng.mem(writes=pre)
        ops = [op for j in jobs for op in j.ref.state_ops()]
        k = 6
        for frame in range(max_frames):
            if all(j.done for j in jobs):
                break
            row = eng.run([], trace=ops)[-1][1:]
            writes: list = []
            inputs: dict = {}
            for i, j in enumerate(jobs):
                if j.done:
                    if j.hold:  # keep sustaining inputs (shield, crouch) while others finish
                        inputs[j.ref.slot] = j.hold
                    if j.phase == "pin" and not j.error:
                        # an airborne fighter stays pinned at its spot, with its velocity, while another job finishes:
                        # a ledge hang takes dozens of frames, and a released airborne victim fell ~135 units
                        # meanwhile (found 2026-12-04 placing an edgeguarder on the ledge against a Firefox)
                        p_ = j.player
                        writes += j.ref.teleport_writes(p_["x"], p_["y"]) + j.ref.zero_velocity_writes(*p_["velocity"]["self"])
                        writes.append(("f32", j.ref.a("facing_dir"), float(p_["facing"])))
                    continue
                vals = row[i * k:(i + 1) * k]
                st = {"motion": vals[0], "frame": vals[1], "x": vals[2], "y": vals[3], "airborne": vals[4], "facing": vals[5]}
                inp = self._step(j, st, writes)
                if inp:
                    inputs[j.ref.slot] = inp
            if writes:
                eng.mem(writes=writes)
            if any(j.rewind for j in jobs):
                # CliffWait began during the previous frame and its first input check ran with
                # neutral input. Go back to the point before that frame so the scenario starts
                # exactly when the first ledge action is possible (CliffCatch_IASA is empty).
                eng.load("_prev_point")
                for j in jobs:
                    j.rewind = False
                report["rewound_to_first_cliffwait_frame"] = True
                continue
            if not all(j.done for j in jobs):
                if any(j.phase in ("ledge", "ledge_settle") and not j.done for j in jobs):
                    eng.save("_prev_point")
                eng.run([inputs])
                report["frames"] += 1
        for j in jobs:
            if not j.done and not j.error:       # the frame budget ran out: the report said nothing before
                j.error = (f"{j.player['state']['preset']}: not reached within {max_frames} frames "
                           f"(stopped in phase {j.phase!r})")
        for j in jobs:
            if j.player["state"]["preset"] == "ledge_hang" and ledge_grab(j.player) == "upb" and not j.error:
                info = self._upb_regrab(j, jobs)
                j.log.append({"upb": info})
                if "error" in info:
                    j.error = info["error"]
        # final scalar writes that states would otherwise reset
        fin = []
        for j in jobs:
            p, ref = j.player, j.ref
            fin.append(("u8", ref.a("x1968_jumpsUsed"), jumps_used(p)))
            t = p["timers"]
            if t.get("hitlag"):
                fin.append(("f32", ref.a("x195c_hitlag_frames"), float(t["hitlag"])))
            if t.get("ledge_intangible") or t.get("intangible"):
                fin += [("s32", ref.a("x1990"), int(t.get("ledge_intangible") or t.get("intangible"))),
                        ("s32", ref.a("x198C"), 2)]
            if p.get("needles") and p["character"] == "Sk":
                # Sheik's stored needle charge (1-6; ftSeak_FighterVars.x0, combo.needle_charge_offset): a needle
                # throw from the start, as players carry a full charge (the projectile situation)
                fin.append(("s32", ref.fp + L.fighter_var_offset("ftSeak", "x0"), int(p["needles"])))
        if fin:
            eng.mem(writes=fin)
        report["holds"] = {str(j.ref.slot): j.hold for j in jobs if j.hold}
        # read back
        row = eng.run([], trace=ops)[-1][1:]
        names = decomp.invert(MS)
        for i, j in enumerate(jobs):
            vals = row[i * k:(i + 1) * k]
            extra = {}
            if j.player["state"]["preset"] == "ledge_hang":
                bottom = eng.mem([("f32", j.ref.a("coll_desired_ecb") + 0xC)])[0]
                extra["ledge_grab"] = {"method": ledge_grab(j.player), "ecb_bottom": round(bottom, 3)}
            report["players"].append({
                **extra,
                "port": j.player["port"], "preset": j.player["state"]["preset"],
                "requested": {"x": j.player["x"], "y": j.player["y"], "facing": j.player["facing"], "percent": j.player["percent"]},
                "placed_x": j.placed_x,
                "actual": {"motion": names.get(vals[0], vals[0]), "anim_frame": vals[1], "x": round(vals[2], 4),
                           "y": round(vals[3], 4), "airborne": bool(vals[4]), "facing": vals[5]},
                "frames": j.frames, "error": j.error, "log": j.log[-3:],
            })
        return report
