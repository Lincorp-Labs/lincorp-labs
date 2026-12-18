"""Replay frame -> studio scenario, and compact tracks for scrubbing in the studio.

The post-frame update is "collected at the end of collision detection", i.e. the state
after the frame's logic: exactly what a frozen scenario describes. Character ids in
post-frames are internal FighterKind ids; motion states are named with the decomp enums.
"""
from __future__ import annotations

import json
from functools import lru_cache

from .. import decomp
from .. import scenario as scn
from ..config import DATA
from ..engine.gecko import STAGE_EXT_ID
from ..gt.fighters import roster
from .slp import Replay

EXT_TO_STAGE = {v: k for k, v in STAGE_EXT_ID.items()}
HITSTUN_FLAG = 0x02  # post-frame state bit flags 4
_MS = decomp.common_motion_states()
CLIFF_HANG = {_MS["ftCo_MS_CliffCatch"], _MS["ftCo_MS_CliffWait"]}


@lru_cache(maxsize=None)
def _kind_to_code() -> dict[int, str]:
    return {r.kind: r.code for r in roster()}


@lru_cache(maxsize=None)
def motion_names(kind: int) -> dict[int, str]:
    names = decomp.invert(decomp.common_motion_states())
    r = next((x for x in roster() if x.kind == kind), None)
    if r:
        names.update(decomp.invert(decomp.fighter_motion_states(r.kind_dir)))
    return names


@lru_cache(maxsize=None)
def _max_jumps(code: str) -> int:
    a = json.loads((DATA / "gt" / "fighters" / f"{code}.json").read_text(encoding="utf-8"))["attributes"]
    return int(a["max_jumps"])


def classify(motion: str | None, airborne: bool) -> str:
    """Coarse studio preset for an exact motion state (the exact state is kept as well)."""
    m = (motion or "").split("_MS_")[-1]
    for preset, info in scn.PRESETS.items():
        if info["action_state"].split("_MS_")[-1] == m:
            return preset
    if m in ("Squat", "SquatRv"):
        return "crouch"
    if m.startswith("Guard"):
        return "shield"
    if m.startswith("Cliff"):
        return "ledge_hang"
    if m.startswith("DamageFly") or m == "DamageFall":
        return "tumble"
    return "airborne" if airborne else "standing"


def _ledge_grab(rep: Replay, frame: int, port: int) -> str:
    """How the hanging player reached the ledge, for the scenario applier: "quick" when they were
    on the ground within the 10 frames before the catch (the ECB bottom is then still locked at
    its grounded value, ftCommon_8007D5D4), else "fall". An approximation: a double jump in those
    frames also locks the bottom, at whatever it was before the jump."""
    f = frame
    while f - 1 in rep.frames and rep.frames[f - 1].post.get(port, {}).get("action_state") in CLIFF_HANG:
        f -= 1
    for g in range(f - 10, f):
        d = rep.frames.get(g, None)
        d = d.post.get(port) if d else None
        if d and not d.get("airborne"):
            return "quick"
    return "fall"


def frame_to_scenario(rep: Replay, frame: int, name: str | None = None) -> dict:
    fr = rep.frames.get(frame)
    if fr is None:
        raise ValueError(f"frame {frame} not in replay ({rep.first_frame}..{rep.last_frame})")
    stage = EXT_TO_STAGE.get(rep.stage)
    warnings = []
    if stage is None:
        warnings.append(f"stage id {rep.stage} has no extracted geometry mapping; using Battlefield")
        stage = "GrNBa.dat"
    players = []
    for port, d in sorted(fr.post.items()):
        code = _kind_to_code().get(d.get("character"))
        if code not in scn.CAST:
            warnings.append(f"P{port + 1}: character {d.get('character')} not playable/known; skipped")
            continue
        motion = motion_names(d["character"]).get(d.get("action_state"))
        airborne = bool(d.get("airborne"))
        preset = classify(motion, airborne)
        facing = 1 if d.get("facing", 1) >= 0 else -1
        p = {
            "port": port + 1, "character": code, "x": d["x"], "y": d["y"], "facing": facing,
            "percent": max(0.0, min(999.0, d.get("percent", 0.0))), "stocks": max(1, min(4, d.get("stocks", 4) or 1)),
            "shield": max(0.0, min(60.0, d.get("shield", 60.0))),
            "jumps_used": max(0, _max_jumps(code) - d["jumps_remaining"]) if "jumps_remaining" in d else 0,
            "state": {"preset": preset, "action_state": motion, "frame": int(d.get("state_frame", 0) or 0)},
            "velocity": {"self": [d.get("self_air_vx" if airborne else "self_ground_vx", 0.0), d.get("self_vy", 0.0)],
                         "kb": [d.get("kb_vx", 0.0), d.get("kb_vy", 0.0)]},
            "timers": {"hitlag": int(d.get("hitlag", 0) or 0),
                       "hitstun": int(d.get("misc_as", 0)) if d.get("flags4", 0) & HITSTUN_FLAG else 0,
                       "intangible": 0, "ledge_intangible": 0},
        }
        if preset == "ledge_hang":
            p["ledge"] = {"side": "left" if facing > 0 else "right", "grab": _ledge_grab(rep, frame, port)}
        players.append(p)
    names = [p.get("connect_code") or p.get("display_name") or "" for p in rep.players]
    sc = scn.normalize({
        "name": name or f"replay f{frame}",
        "stage": stage,
        "players": players,
        "notes": "From replay " + (rep.path or "(upload)") + f", frame {frame} (Slippi v{'.'.join(map(str, rep.version))})."
                 + (" Players: " + ", ".join(f"P{i + 1} {n}" for i, n in enumerate(names) if n) if any(names) else ""),
        "source": {"replay": rep.path, "frame": frame, "version": list(rep.version), "frame_seed": fr.seed,
                   "warnings": warnings},
    })
    return sc


def summary(rep: Replay) -> dict:
    k2c = _kind_to_code()
    ports = []
    for p in rep.players:
        if p["type"] == 3:
            continue
        chars = {}
        for f in (rep.first_frame, rep.last_frame):
            d = rep.frames.get(f, None)
            if d and p["port"] in d.post:
                chars[k2c.get(d.post[p["port"]]["character"], "?")] = True
        ports.append({"port": p["port"] + 1, "type": ["human", "cpu", "demo", "empty"][p["type"]],
                      "characters": list(chars), "name": p.get("display_name") or "",
                      "code": p.get("connect_code") or ""})
    return {"path": rep.path, "version": ".".join(map(str, rep.version)), "stage_id": rep.stage,
            "stage": EXT_TO_STAGE.get(rep.stage), "first_frame": rep.first_frame, "last_frame": rep.last_frame,
            "ports": ports, "start_at": rep.metadata.get("startAt"), "played_on": rep.metadata.get("playedOn"),
            "pal": rep.pal, "frozen_ps": rep.frozen_ps, "game_end": rep.game_end,
            "has_gecko_list": bool(rep.gecko_codes)}


def tracks(rep: Replay) -> dict:
    """Compact per-port arrays for scrubbing: x, y, facing, percent, motion id, state frame."""
    k2c = _kind_to_code()
    first, last = rep.first_frame, rep.last_frame
    out: dict = {"first": first, "last": last, "ports": {}}
    for port in sorted({p for f in rep.frames.values() for p in f.post}):
        cols = {"x": [], "y": [], "facing": [], "percent": [], "motion": [], "frame": [], "char": []}
        for i in range(first, last + 1):
            d = rep.frames.get(i)
            d = d.post.get(port) if d else None
            if d is None:
                for c in cols.values():
                    c.append(None)
                continue
            cols["x"].append(round(d["x"], 3))
            cols["y"].append(round(d["y"], 3))
            cols["facing"].append(1 if d.get("facing", 1) >= 0 else -1)
            cols["percent"].append(round(d.get("percent", 0.0), 1))
            cols["motion"].append(d.get("action_state"))
            cols["frame"].append(round(d.get("state_frame", 0.0) or 0.0, 1))
            cols["char"].append(k2c.get(d.get("character")))
        out["ports"][str(port + 1)] = cols
    out["motion_names"] = {}
    for port, cols in out["ports"].items():
        kinds = {c for c in cols["char"] if c}
        for code in kinds:
            kind = next(r.kind for r in roster() if r.code == code)
            names = motion_names(kind)
            out["motion_names"][code] = {str(m): names.get(m, str(m)).split("_MS_")[-1]
                                         for m in set(x for x in cols["motion"] if x is not None)}
    return out
