"""Standard scenario and input setups: the starting positions and input programs that engine checks reuse.

A grab (the attacker holding the victim), both standing a gap apart, a victim tumbling onto the stage beside Captain
Falcon; dash / short hop / aerial / L-cancel starters; the victim's DI on a hit; a filled stale-move queue. `python -m
ssbm.sim check` builds its Dolphin-vs-sim cases from these.

Kept in the engine package so the engine core stands on its own; higher-level search modules build on them.
"""
from __future__ import annotations

from .. import scenario as scn
from .pad import stick
from .pool import cond

START_GAP = 24.0           # hit_scenario's default gap: a short-hop knee never meets a standing Fox from 24 units
TUMBLE_GAP = 15.0          # tumble_scenario: Falcon's distance (measured 2026-10-06: from 15 units the punch lands on Fox's tech)
TUMBLE_NEAR = [cond("self", "vy_total", "lt", 0.0), cond("self", "y", "le", 3.0)]

# standing tilts and jab, pressed from standing at a set distance
TILT_PADS = {"jab": [{"pad": {"A": True}, "frames": 1}],
             "up tilt": [{"pad": {"StickY": 0.5, "A": True}, "frames": 1}],
             "forward tilt": [{"pad": {"StickX": 0.5, "A": True}, "frames": 1}],
             # down tilt from a crouch: stick held down 4 frames first (down + A from standing in one frame is a smash)
             "down tilt": [{"pad": {"StickY": -1.0}, "frames": 4}, {"pad": {"StickY": -1.0, "A": True}, "frames": 1}]}


def aerial_pad(name: str, toward: float) -> dict:
    """C-stick aerials (the control stick keeps drifting); nair is A with the stick let go (A with
    the stick held forward is a forward air)."""
    return {"nair": {"A": True}, "fair": {"CStickX": toward, "StickX": toward}, "uair": {"CStickY": 1.0, "StickX": toward},
            "bair": {"CStickX": -toward, "StickX": toward}, "dair": {"CStickY": -1.0, "StickX": toward},
            "shine": {"B": True, "StickY": -1.0}}[name]


def grab_scenario(attacker: str, victim: str, stage: str, percent: float, at: tuple[float, float] = (0.0, 0.0)) -> dict:
    """The attacker standing at -5 facing right grabs the victim standing at +4 (the engine
    performs the grab: ssbm.engine.apply, preset "grabbing"); at = (dx, y) moves both, e.g. toward a ledge or onto a
    platform (y its height)."""
    sc = scn.new(f"payoff {attacker} grab {victim}", stage)
    sc["players"] = []
    dx, y = at
    for port, (ch, x, face, preset, motion) in enumerate(((attacker, -5.0, 1, "grabbing", "ftCo_MS_CatchWait"),
                                                          (victim, 4.0, -1, "standing", "ftCo_MS_Wait")), 1):
        sc["players"].append({"port": port, "character": ch, "costume": 0, "x": x + dx, "y": y, "facing": face,
                              "percent": percent if port == 2 else 0.0, "stocks": 4, "shield": 60.0, "jumps_used": 0,
                              "state": {"preset": preset, "action_state": motion, "frame": 0},
                              "velocity": {"self": [0.0, 0.0], "kb": [0.0, 0.0]},
                              "timers": {"hitlag": 0, "hitstun": 0, "intangible": 0, "ledge_intangible": 0},
                              "ledge": None})
    sc["focus"] = 1
    return scn.normalize(sc)


def hit_scenario(attacker: str, victim: str, stage: str, percent: float, gap: float = START_GAP) -> dict:
    """Both standing, the attacker `gap` units left of the victim, facing it."""
    sc = grab_scenario(attacker, victim, stage, percent)
    sc["name"] = f"payoff {attacker} hits {victim}"
    sc["players"][0]["x"] = 4.0 - gap
    sc["players"][0]["state"] = {"preset": "standing", "action_state": "ftCo_MS_Wait", "frame": 0}
    return scn.normalize(sc)


def starter_steps(aerial: str, dash: int, k: int) -> list[dict]:
    """Dash `dash` frames toward the victim, short hop, `k` frames later the aerial (drifting in), then
    L-cancel: R pressed every other frame once falling within 6 units of the floor. A dash attack: dash `dash`
    frames, then A with the stick still forward (k unused). A shine: dash `dash` frames (0: standing), then down-B."""
    if aerial == "dash attack":
        return [{"pad": {"StickX": 1.0}, "frames": max(dash, 4)}, {"pad": {"StickX": 1.0, "A": True}, "frames": 1}]
    if aerial in TILT_PADS:
        return [dict(x) for x in TILT_PADS[aerial]]
    if aerial == "shine":
        return ([{"pad": {"StickX": 1.0}, "frames": dash}] if dash else []) + [{"pad": aerial_pad("shine", 1.0), "frames": 1}]
    air, ground = [cond("self", "airborne", "eq", 1)], [cond("self", "airborne", "eq", 0)]
    low = [cond("self", "vy_total", "lt", 0.0), cond("self", "y", "le", 6.0)]
    st = [{"pad": {"StickX": 1.0}, "frames": dash}] if dash else []
    st += [{"pad": {"X": True}, "frames": 1}, {"pad": {"StickX": 1.0}, "until": air, "max": 15}]
    st += [{"pad": {"StickX": 1.0}, "frames": k}] if k else []
    st += [{"pad": aerial_pad(aerial, 1.0), "frames": 1}, {"pad": {"StickX": 1.0}, "until": low, "max": 60},
           {"pads": [{"R": True, "TriggerRight": 1.0}, {}], "until": ground, "max": 12}]
    return st


def tumble_scenario(victim: str, pct: float, stage: str = "GrNLa.dat", x: float = 0.0, side: int = -1) -> dict:
    """The victim tumbles from (x, 12) onto `stage`; Falcon stands TUMBLE_GAP units to its left (side -1) or right (+1),
    facing it."""
    return scn.normalize({"name": f"raptor {victim}", "stage": stage, "players": [
        {"port": 1, "character": "Ca", "x": x + side * TUMBLE_GAP, "y": 0.0, "facing": -side, "percent": 0, "state": {"preset": "standing"}},
        {"port": 2, "character": victim, "x": x, "y": 12.0, "facing": -1, "percent": pct, "state": {"preset": "tumble"}}]})


def tumble_victim_steps(sit: str) -> list[dict]:
    """The tumbling victim of tumble_scenario: "inplace" techs in place on landing, anything else misses the tech."""
    if sit == "inplace":
        return [{"pad": {}, "until": TUMBLE_NEAR, "max": 120}, {"pad": {"L": True, "TriggerLeft": 1.0}, "frames": 1}, {"pad": {}, "frames": 200}]
    return [{"pad": {}, "frames": 300}]


def di_specs(away: float, full: bool = False) -> dict[str, dict | None]:
    """The victim's DI on a hit, relative to the attacker (felk_worker react): no DI, in, out, up, down, up and out;
    full: also up and in, down and in, down and out."""
    rel = {"in": (-away, 0.0), "out": (away, 0.0), "up": (0.0, 1.0), "down": (0.0, -1.0),
           "up and out": (0.7071 * away, 0.7071)}
    if full:
        rel.update({"up and in": (-0.7071 * away, 0.7071), "down and in": (-0.7071 * away, -0.7071),
                    "down and out": (0.7071 * away, -0.7071)})
    return {"no DI": None, **{f"DI {n}": {"pads": [stick(x, y)], "tail": 3} for n, (x, y) in rel.items()}}


def stale_writes(slot: int, moves: list[int]) -> list[tuple]:
    """Memory writes that fill a player's stale-move queue (StaticPlayer +0xBC, pl/types.h StaleMoveTable: current
    index, then 10 x (u16 move id, u16 attack instance)) with `moves`, oldest first; unique instances, so each counts."""
    from . import layout as L
    t = L.player_slot(slot) + 0xBC
    moves = moves[-10:]
    w = [("s32", t, len(moves) % 10)]
    for i in range(10):
        mid = moves[i] if i < len(moves) else 0
        w.append(("u32", t + 4 + 4 * i, (mid << 16) | ((0x7000 + i) if mid else 0)))
    return w
