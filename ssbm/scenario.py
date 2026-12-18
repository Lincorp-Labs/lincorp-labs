"""Scenario: a frozen game moment, written by hand or by a tool and consumed by the engine
(ssbm.engine.apply) and the analysis tools. Plain JSON on disk under <repo>/scenarios/.

Positions are world units with y up (the engine's frame); facing is +1 right / -1 left.
`state.action_state` is a decomp motion-state enum name (e.g. ftCo_MS_CliffWait), which
the engine resolves to an id; `state.preset` is a coarse choice (PRESETS below).
"""
from __future__ import annotations

import json
import re
import time
from copy import deepcopy
from pathlib import Path

from .config import REPO

SCENARIOS = REPO / "scenarios"
VERSION = 1

# display names for the playable cast, by fighter code (FighterKind order in the decomp)
CAST = {
    "Mr": "Mario", "Fx": "Fox", "Ca": "Captain Falcon", "Dk": "Donkey Kong", "Kb": "Kirby",
    "Kp": "Bowser", "Lk": "Link", "Sk": "Sheik", "Ns": "Ness", "Pe": "Peach", "Pp": "Ice Climbers",
    "Pk": "Pikachu", "Ss": "Samus", "Ys": "Yoshi", "Pr": "Jigglypuff", "Mt": "Mewtwo", "Lg": "Luigi",
    "Ms": "Marth", "Zd": "Zelda", "Cl": "Young Link", "Dr": "Dr. Mario", "Fc": "Falco", "Pc": "Pichu",
    "Gw": "Mr. Game & Watch", "Gn": "Ganondorf", "Fe": "Roy",
}
# non-playable fighters a spec may still load (VS mode takes them): reference renders only, not offered in the studio
REF_CAST = {"Bo": "Male Wireframe", "Gl": "Female Wireframe"}
LEGAL_STAGES = ["GrNBa.dat", "GrNLa.dat", "GrOp.dat", "GrSt.dat", "GrIz.dat", "GrPs.dat"]

# studio presets -> the motion state the engine bridge should drive the fighter into
PRESETS = {
    "standing":    {"label": "Standing",          "action_state": "ftCo_MS_Wait",        "grounded": True},
    "crouch":      {"label": "Crouching",         "action_state": "ftCo_MS_SquatWait",   "grounded": True},
    "shield":      {"label": "Shielding",         "action_state": "ftCo_MS_Guard",       "grounded": True},
    "grabbing":    {"label": "Holding (grab)",    "action_state": "ftCo_MS_CatchWait",   "grounded": True},
    "dash":        {"label": "Dashing",           "action_state": "ftCo_MS_Dash",        "grounded": True},
    "run":         {"label": "Running",           "action_state": "ftCo_MS_Run",         "grounded": True},
    "landing":     {"label": "Landing lag",       "action_state": "ftCo_MS_Landing",     "grounded": True},
    "lying":       {"label": "Lying (face up)",   "action_state": "ftCo_MS_DownWaitU",   "grounded": True},
    "teeter":      {"label": "Teetering",         "action_state": "ftCo_MS_OttottoWait", "grounded": True},
    "airborne":    {"label": "Airborne (fall)",   "action_state": "ftCo_MS_Fall",        "grounded": False},
    "jump":        {"label": "Jump (rising)",     "action_state": "ftCo_MS_JumpF",       "grounded": False},
    "double_jump": {"label": "Double jump",       "action_state": "ftCo_MS_JumpAerialF", "grounded": False},
    "tumble":      {"label": "Tumble",            "action_state": "ftCo_MS_DamageFall",  "grounded": False},
    "helpless":    {"label": "Helpless fall",     "action_state": "ftCo_MS_FallSpecial", "grounded": False},
    "ledge_hang":  {"label": "Hanging on ledge",  "action_state": "ftCo_MS_CliffWait",   "grounded": False},
}

PLAYER_DEFAULT = {
    "port": 1, "character": "Fx", "costume": 0,
    "x": 0.0, "y": 0.0, "facing": 1,
    "percent": 0.0, "stocks": 4, "shield": 60.0, "jumps_used": 0,
    "state": {"preset": "standing", "action_state": "ftCo_MS_Wait", "frame": 0},
    "velocity": {"self": [0.0, 0.0], "kb": [0.0, 0.0]},
    "timers": {"hitlag": 0, "hitstun": 0, "intangible": 0, "ledge_intangible": 0},
    "ledge": None,  # {"side": "left"|"right", "x": .., "y": ..} when hanging
}


def new(name: str = "untitled", stage: str = "GrNBa.dat") -> dict:
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    return {"version": VERSION, "name": name, "stage": stage, "players": [], "focus": None,
            "notes": "", "created": now, "updated": now}


def normalize(sc: dict) -> dict:
    """Fill defaults and check types/ranges. Raises ValueError with a readable message."""
    out = new(sc.get("name") or "untitled", sc.get("stage") or "GrNBa.dat")
    for k in ("notes", "created", "focus", "source"):
        if k in sc:
            out[k] = sc[k]
    if not isinstance(out["name"], str) or not out["name"].strip():
        raise ValueError("scenario name must be a non-empty string")
    ports = set()
    for p in sc.get("players", []):
        q = deepcopy(PLAYER_DEFAULT)
        for k, v in p.items():
            if isinstance(v, dict) and isinstance(q.get(k), dict):
                q[k].update(v)
            else:
                q[k] = v
        if q["character"] not in CAST and q["character"] not in REF_CAST:
            raise ValueError(f"unknown character code {q['character']!r}")
        if q["port"] not in (1, 2, 3, 4) or q["port"] in ports:
            raise ValueError(f"port {q['port']} invalid or duplicated")
        ports.add(q["port"])
        if q["facing"] not in (1, -1):
            raise ValueError("facing must be 1 or -1")
        for k in ("x", "y", "percent", "shield"):
            q[k] = float(q[k])
        if not 0 <= q["percent"] <= 999:
            raise ValueError("percent must be 0-999")
        if not 0 <= q["shield"] <= 60:
            raise ValueError("shield must be 0-60")
        pr = q["state"].get("preset")
        if pr and pr in PRESETS and not q["state"].get("action_state"):
            q["state"]["action_state"] = PRESETS[pr]["action_state"]
        out["players"].append(q)
    out["players"].sort(key=lambda p: p["port"])
    out["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    return out


def slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-").lower()
    return s or "untitled"


def save(sc: dict) -> Path:
    sc = normalize(sc)
    SCENARIOS.mkdir(parents=True, exist_ok=True)
    path = SCENARIOS / f"{slug(sc['name'])}.json"
    path.write_text(json.dumps(sc, indent=2), encoding="utf-8")
    return path


def load(name: str) -> dict:
    path = SCENARIOS / f"{slug(name)}.json"
    return normalize(json.loads(path.read_text(encoding="utf-8")))


def list_all() -> list[dict]:
    if not SCENARIOS.exists():
        return []
    out = []
    for p in sorted(SCENARIOS.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({"file": p.name, "name": d.get("name"), "stage": d.get("stage"),
                        "players": [(q.get("character"), q.get("percent")) for q in d.get("players", [])],
                        "updated": d.get("updated")})
        except (OSError, json.JSONDecodeError) as e:
            out.append({"file": p.name, "error": str(e)})
    return out
