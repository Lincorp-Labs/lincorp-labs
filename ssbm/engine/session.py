"""One visible engine session for the studio: boot, apply a scenario, freeze, step, play.

The session reuses its Dolphin while the stage and characters stay the same: it keeps a
"base" savestate taken when the match started and reloads it before every apply, so a new
scenario always starts from a clean match. After applying it saves "scenario", which Reset
returns to. load_state() instead loads a parked savestate of an exact replay moment
(ssbm.replay.resim); the game is released before it runs again. All calls are serialized with a
lock (the studio server is threaded).
"""
from __future__ import annotations

import os
import threading

from .. import decomp
from ..gt.fighters import roster
from . import layout as L
from .apply import Applier
from .felk import Engine
from .gecko import MatchSpec, Slot

_lock = threading.RLock()
_state: dict = {"eng": None, "key": None, "paused": True, "report": None, "holds": {}, "parked": False}


def _key(sc: dict) -> tuple:
    return (sc["stage"], tuple((p["port"], p["character"]) for p in sc["players"]))


def _spec(sc: dict) -> MatchSpec:
    slots: list[Slot | None] = [None, None, None, None]
    for p in sc["players"]:
        slots[p["port"] - 1] = Slot(p["character"], color=p.get("costume", 0) or 0)
    while slots and slots[-1] is None:
        slots.pop()
    return MatchSpec(sc["stage"], slots)


def alive() -> bool:
    eng = _state["eng"]
    return eng is not None and eng.proc.poll() is None


def _boot(sc: dict) -> tuple[Engine, bool]:
    """The session engine for this stage and cast (booted if needed), paused."""
    eng: Engine | None = _state["eng"]
    key = _key(sc)
    if alive() and key == _state["key"]:
        eng.pause()
        return eng, False
    if eng is not None:
        eng.close()
    # SSBM_ENGINE_VISIBLE=0 keeps the window minimized (automated tests)
    visible = os.environ.get("SSBM_ENGINE_VISIBLE", "1") != "0"
    eng = Engine.launch(_spec(sc), name="studio", speed=1.0, video="D3D11", visible=visible, batch=False,
                        services=True)
    eng.wait_for_match()
    eng.save("base")
    _state.update(eng=eng, key=key)
    return eng, True


def load_state(sc: dict, state_file: str) -> dict:
    """Show an exact replay moment: load its parked savestate (frozen at the frame boundary)."""
    from ..replay.resim import is_parked
    with _lock:
        eng, fresh = _boot(sc)
        eng.load_file(state_file)
        if not is_parked(eng):
            raise RuntimeError(f"{state_file} is not a parked replay state")
        eng.save("scenario")
        eng.call("pads", pads={str(k): None for k in range(4)})
        report = {"state_file": state_file, "exact": True, "fresh_boot": fresh, "players": [], "warnings": []}
        _state.update(paused=True, report=report, holds={}, parked=True)
        return report


def _unpark(eng: Engine) -> None:
    if _state["parked"]:
        from ..replay.resim import release
        release(eng)
        _state["parked"] = False


def apply(sc: dict) -> dict:
    with _lock:
        _state["parked"] = False
        eng, fresh = _boot(sc)
        if not fresh:
            eng.load("base")
        report = Applier(eng, sc).apply()
        eng.save("scenario")
        holds = report.get("holds", {})
        eng.call("pads", pads={str(k): None for k in range(4)})
        if holds:  # e.g. keep the shield up during play
            eng.call("pads", pads=holds)
        _state.update(paused=True, report=report, holds=holds)
        report["fresh_boot"] = fresh
        return report


def _require() -> Engine:
    if not alive():
        raise RuntimeError("no engine session: send a scenario to the engine first")
    return _state["eng"]


def step(frames: int = 1, inputs: dict | None = None) -> dict:
    with _lock:
        eng = _require()
        if not _state["paused"]:
            eng.pause()
            _state["paused"] = True
        frame = {int(k): v for k, v in _state["holds"].items()}
        for k, v in (inputs or {}).items():
            frame[int(k)] = v
        parked = _state["parked"]
        _unpark(eng)
        if not parked:
            eng.run([frame] * max(1, int(frames)))
            return status()
        # the first logic frame after a parked replay state is released is not tagged by the pad hook and reads
        # Dolphin's own pads: set them to that frame's inputs, and accept the one untagged frame
        eng.call("pads", pads={str(k): v for k, v in frame.items()} or {str(k): None for k in range(4)})
        eng.padhook_strict = False
        try:
            eng.run([frame] * max(1, int(frames)))
        finally:
            eng.padhook_strict = True
            eng.call("pads", pads={str(k): None for k in range(4)})
        return status()


def play() -> dict:
    with _lock:
        _unpark(_require())
        _require().resume()
        _state["paused"] = False
        return status()


def pause() -> dict:
    with _lock:
        _require().pause()
        _state["paused"] = True
        return status()


def reset() -> dict:
    with _lock:
        eng = _require()
        eng.pause()
        eng.load("scenario")
        _state["paused"] = True
        _state["parked"] = bool(_state["report"] and _state["report"].get("exact"))
        return status()


def play_program(programs: dict, frames: int = 90) -> dict:
    """From the applied scenario, feed per-slot input programs in the visible engine at its own
    speed, then stay frozen at the end. A program is a list of pads (one per frame) or a step
    program (ssbm.engine.pool: dicts with "pad" and "frames" or "until")."""
    with _lock:
        eng = _require()
        eng.pause()
        eng.load("scenario")
        _state["parked"] = bool(_state["report"] and _state["report"].get("exact"))
        _unpark(eng)
        stepped = {int(k): v for k, v in programs.items() if v and isinstance(v[0], dict) and "pad" in v[0]}
        plain = {int(k): v for k, v in programs.items() if int(k) not in stepped}
        n = max(frames, max((len(v) for v in plain.values()), default=0))
        inputs = []
        for j in range(n):
            frame = {}
            for slot, seq in plain.items():
                if j < len(seq) and seq[j]:
                    frame[slot] = seq[j]
            inputs.append(frame)
        steps = None
        if stepped:
            from .pool import resolve_steps
            fps = eng.fighter_ptrs()
            slots = [p - 1 for p, *_ in (_state["key"][1] if _state["key"] else [])] or [0, 1]
            steps = {s: resolve_steps(fps, prog, s, next((o for o in slots if o != s), 1 - s))
                     for s, prog in stepped.items()}
        eng.run(inputs, steps=steps, n=n)
        _state["paused"] = True
        return status()


def close() -> dict:
    with _lock:
        if _state["eng"] is not None:
            _state["eng"].close()
        _state.update(eng=None, key=None, paused=True)
        return {"closed": True}


_KIND_DIR = None


def _motion_name(kind: int, motion: int) -> str | None:
    global _KIND_DIR
    if _KIND_DIR is None:
        _KIND_DIR = {r.kind: r.kind_dir for r in roster()}
    names = decomp.invert(decomp.common_motion_states())
    if kind in _KIND_DIR:
        names.update(decomp.invert(decomp.fighter_motion_states(_KIND_DIR[kind])))
    return names.get(motion)


# lb/types.h: FighterHurtCapsule (0x4C: HurtCapsule state +0, scale +0x1C, a_pos +0x28,
# b_pos +0x34) x hurt_capsules_len at fp+0x11A0; HitCapsule (0x138: state +0, damage +0xC,
# scale +0x1C, kb_angle +0x20, pos x4C +0x4C, previous pos x58 +0x58) x4 at fp+0x914.
# A hitbox sweeps from its previous to its current position each frame.
HURT_SIZE, HIT_SIZE = 0x4C, 0x138


def capsules(eng: Engine, fp: int) -> dict:
    n = eng.mem([("u8", fp + L.fighter_offset("hurt_capsules_len"))])[0]
    base_h = fp + L.fighter_offset("hurt_capsules")
    base_x = fp + L.fighter_offset("x914")
    reads = []
    for i in range(min(n, 15)):
        b = base_h + i * HURT_SIZE
        reads += [("s32", b), ("f32", b + 0x1C), ("f32", b + 0x28), ("f32", b + 0x2C), ("f32", b + 0x34), ("f32", b + 0x38)]
    for i in range(4):
        b = base_x + i * HIT_SIZE
        reads += [("s32", b), ("f32", b + 0xC), ("f32", b + 0x1C), ("s32", b + 0x20),
                  ("f32", b + 0x4C), ("f32", b + 0x50), ("f32", b + 0x58), ("f32", b + 0x5C)]
    v = eng.mem(reads)
    hurt, hit = [], []
    k = 0
    for _ in range(min(n, 15)):
        state, r, ax, ay, bx, by = v[k:k + 6]
        hurt.append([round(ax, 3), round(ay, 3), round(bx, 3), round(by, 3), round(r, 3), state])
        k += 6
    for _ in range(4):
        state, dmg, r, ang, x, y, px, py = v[k:k + 8]
        if state:
            hit.append([round(x, 3), round(y, 3), round(px, 3), round(py, 3), round(r, 3), round(dmg, 2), ang])
        k += 8
    return {"hurt": hurt, "hit": hit}


def players(with_capsules: bool = False) -> list[dict]:
    """Live fighters in the same shape as ssbm.engine.state.read_players."""
    eng = _require()
    fps = eng.fighter_ptrs()
    out = []
    for slot, fp in enumerate(fps):
        if fp is None:
            continue
        fields = [("kind", "kind", "s32"), ("motion_id", "motion_id", "s32"), ("facing", "facing_dir", "f32"),
                  ("anim_frame", "cur_anim_frame", "f32"), ("percent", "x1830_percent", "f32"),
                  ("hitlag", "x195c_hitlag_frames", "f32"), ("jumps_used", "x1968_jumpsUsed", "u8"),
                  ("shield", "shield_health", "f32"), ("airborne", "ground_or_air", "s32"),
                  # fighter-level hurt state: x1988 set by scripts, x198C by game code (ledge,
                  # respawn); 0 normal, 1 invincible, 2 intangible; x1990 = intangibility timer
                  ("hurt_script", "x1988", "s32"), ("hurt_game", "x198C", "s32"), ("intang_timer", "x1990", "s32")]
        reads = [(t, fp + L.fighter_offset(f)) for _, f, t in fields]
        pos, sv, kv = fp + L.fighter_offset("cur_pos"), fp + L.fighter_offset("self_vel"), fp + L.fighter_offset("x8c_kb_vel")
        reads += [("f32", pos), ("f32", pos + 4), ("f32", sv), ("f32", sv + 4), ("f32", kv), ("f32", kv + 4),
                  ("s8", L.player_slot(slot) + L.STATIC_PLAYER["stocks"][0])]
        v = eng.mem(reads)
        f = {k: v[i] for i, (k, _, _) in enumerate(fields)}
        f.update(pos=[v[-7], v[-6], 0.0], self_vel=[v[-5], v[-4], 0.0], kb_vel=[v[-3], v[-2], 0.0],
                 airborne=bool(f["airborne"]), motion=_motion_name(f["kind"], f["motion_id"]))
        if with_capsules:
            f["capsules"] = capsules(eng, fp)
        out.append({"port": slot + 1, "stocks": v[-1], "fighter": f})
    return out


def status(with_capsules: bool = True) -> dict:
    if not alive():
        return {"connected": False, "managed": True, "reason": "no engine session"}
    with _lock:
        eng = _state["eng"]
        return {"connected": True, "managed": True, "game_id": "GALE01", "pid": eng.proc.pid,
                "exe": "Felk scripting Dolphin (managed)", "paused": _state["paused"],
                "players": players(with_capsules), "last_apply": _state["report"]}
