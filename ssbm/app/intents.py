"""The prewritten logic: every kind of question the app answers, as an intent with typed slots that expands into one
exact call of a melee tool (ssbm.mcp.tools). The router (ssbm.app.nlu) only chooses an intent and fills its
slots; the tool call itself, including every engine scene, is written here by hand and checked in the engine.

    expand("frame_data", {"char": "Ms", "move": "forward air"})  ->  ("frame_data", {"char": "Ms", "move": "forward air"})
    expand("scene_cc", {"attacker": "Fx", "move": "jab", "defender": "Sk", "punish": "grab"})  ->  ("engine_scene", {...})

Slot kinds: CHAR (a ssbm.scenario.CAST code), MOVE (the frame data's move names), TOPIC (a fragment of a state
name), PCT, DIST, POSTURE, SET (a replay set), STAGE, PLAT (a platform: left / right / top), START (where an edgeguarder
starts: stage / ledge / air), TEXT. Engine scenes put
the attacker (p1) on the left facing right and the defender (p2) on the right facing left, on Final Destination; a
back air is done with the back turned to the opponent (facing()).

Most intents are one tool call (expand). An intent in RUNNERS is a short prepared search made of several engine_scene
calls (scene_kill: the spacing of the strong hit, then the lowest percent that KOs without DI and with survival DI).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import lexicon as L

POSTURES = ("standing", "crouch", "shield")
PLATFORMS = ("left", "right", "top")
STARTS = ("stage", "ledge", "air")
# an edgeguard move from the stage: the follow-up names of ssbm.engine.followups (aerials short-hopped at the edge)
EG_STAGE = {"neutral air": "sh nair", "forward air": "sh fair", "back air": "sh bair", "up air": "sh uair",
            "down air": "sh dair", "down tilt": "down tilt", "forward tilt": "forward tilt", "up tilt": "up tilt",
            "forward smash": "forward smash", "down smash": "down smash", "up smash": "up smash", "grab": "grab",
            "dash attack": "dash attack +4", "side special": "side B"}
# from the ledge (a ledge hop: drop and midair jump) or in the air: the move phrases of ssbm.analysis.eg_moves
EG_PHRASE = {"neutral air": "nair", "forward air": "fair", "back air": "bair", "up air": "uair", "down air": "dair"}
EG_PUFF = {"down special": "rest", "side special": "pound"}
STAGE_NAMES = {"FD": "Final Destination", "BF": "Battlefield", "YS": "Yoshi's Story", "DL": "Dream Land",
               "FoD": "Fountain of Dreams", "PS": "Pokemon Stadium"}
SCENE_MOVES = ("jab", "forward tilt", "up tilt", "down tilt", "forward smash", "up smash", "down smash", "grab",
               "dash attack", "neutral special", "side special", "up special", "down special", "neutral air",
               "forward air", "back air", "up air", "down air")
AERIALS = ("neutral air", "forward air", "back air", "up air", "down air")


@dataclass
class Slot:
    name: str
    kind: str
    required: bool = True
    default: object = None
    ask: str = ""                 # the question the menu asks for it


@dataclass
class Intent:
    name: str
    tool: str                     # the melee tool it calls ("app" = answered by the app itself)
    about: str                    # one line, shown in the menu and the intents list
    slots: list[Slot] = field(default_factory=list)
    needs: str = ""               # the doctor stage it needs: gt, engine, replays, shield, notes; "tool:NAME" = a
    #                               tool that only some copies have (the app says so when it is absent)


C = lambda n, ask, **kw: Slot(n, "CHAR", ask=ask, **kw)       # noqa: E731
M = lambda n, ask, **kw: Slot(n, "MOVE", ask=ask, **kw)       # noqa: E731

INTENTS = {i.name: i for i in [
    Intent("frame_data", "frame_data", "frame data of one move: startup, active frames, damage, lag, throw or ledge "
           "option data", [C("char", "Which character?"), M("move", "Which move?")], "frame_data"),
    Intent("move_list", "frame_data", "a character's move list and attributes: weight, jumpsquat, fall speed, jumps",
           [C("char", "Which character?")], "frame_data"),
    Intent("states", "states", "action state ids and names of a character, filtered by a topic",
           [C("char", "Which character? Enter for Fox (the common states are the same for everyone)",
              required=False, default="Fx"),
            Slot("query", "TOPIC", False, "", "Which kind of state (shield, grab, ledge ...)? Enter for all")], "gt"),
    Intent("lookup", "lookup", "what the notes say about a topic (general knowledge questions, how something works)",
           [Slot("query", "TEXT", ask="What topic?")], "notes"),
    Intent("shield", "shield", "is a move safe on shield: frame advantage on shield, and with a defender the "
           "out-of-shield punishes from the measured tables",
           [C("attacker", "Who attacks the shield?"), M("move", "Which move? Enter for all", required=False),
            C("defender", "Who is shielding? Enter for none", required=False)], "shield"),
    Intent("replay_sets", "replay_sets", "which replay sets are loaded and how many games"),
    Intent("replay_oos", "shield_episodes", "from real games: what a character does after their shield is hit",
           [C("char", "Whose shield?"), C("vs", "Against which character? Enter for any", required=False),
            Slot("set", "SET", False, None, "Which replay set?")], "replays"),
    Intent("replay_tech", "replay_query", "from real games: which tech option a character picks (in place, away, in, "
           "missed)", [C("char", "Who is teching?"), C("vs", "Against which character? Enter for any", required=False),
                       Slot("set", "SET", False, None, "Which replay set?")], "replays"),
    Intent("replay_ledge", "replay_query", "from real games: what a character does from the ledge",
           [C("char", "Who is on the ledge?"), C("vs", "Against which character? Enter for any", required=False),
            Slot("set", "SET", False, None, "Which replay set?")], "replays"),
    Intent("replay_move", "replay_query", "from real games: how often a move is used and who gets hit first after it",
           [C("char", "Who uses the move?"), M("move", "Which move?"),
            C("vs", "Against which character? Enter for any", required=False),
            Slot("set", "SET", False, None, "Which replay set?")], "replays"),
    Intent("scene_hit", "engine_scene", "run it in the engine: does a move hit an opponent at a given distance, when "
           "and for how much", [C("attacker", "Who attacks?"), M("move", "Which move?"),
                                C("defender", "Who is the target?"),
                                Slot("distance", "DIST", False, 10, "How far apart (units)? Enter for 10 (crouching or shielding "
                                                                     "target: every distance is tried)"),
                                Slot("percent", "PCT", False, 0, "The target's percent? Enter for 0"),
                                Slot("posture", "POSTURE", False, "standing", "Target standing, crouch or shield?")],
           "engine"),
    Intent("scene_range", "engine_scene", "run it in the engine: how far a move reaches (the distances it hits from)",
           [C("attacker", "Who attacks?"), M("move", "Which move?"), C("defender", "Who is the target?")], "engine"),
    Intent("scene_trade", "engine_scene", "run it in the engine: both press a move on the same frame, which one wins",
           [C("attacker", "First character?"), M("move", "Their move?"), C("defender", "Second character?"),
            M("move2", "Their move?"), Slot("distance", "DIST", False, 12, "How far apart (units)? Enter for 12")],
           "engine"),
    Intent("scene_cc", "engine_scene", "run it in the engine: the defender crouch cancels a move and punishes; does "
           "the punish land before the attacker can escape",
           [C("attacker", "Who attacks?"), M("move", "With which move?"), C("defender", "Who crouch cancels?"),
            M("punish", "Their punish?"), Slot("percent", "PCT", False, 0, "The defender's percent? Enter for 0")],
           "engine"),
    Intent("scene_oos", "engine_scene", "run it in the engine: a ground move hits a shield, the defender punishes "
           "out of shield; does it land before the attacker can escape",
           [C("attacker", "Who attacks the shield?"), M("move", "With which move?"), C("defender", "Who shields?"),
            M("punish", "Their out-of-shield option?")], "engine"),
    Intent("scene_kill", "engine_scene", "run it in the engine: at what percent a move KOs the defender (without DI "
           "and with survival DI), or whether it KOs at a given percent; also 'when do I die to this move'",
           [C("attacker", "Whose move?"), M("move", "Which move?"), C("defender", "Who gets hit?"),
            Slot("percent", "PCT", False, None, "At which percent? Enter to find the lowest percent that KOs")],
           "engine"),
    Intent("plat_drop", "exchange", "the defender shields a move on a platform, shield drops through it and punishes "
           "(shield drop back air / neutral air / Rest)",
           [C("attacker", "Who hits the shield?"), M("move", "With which move?"), C("defender", "Who is on the platform?"),
            M("punish", "The move after the shield drop?"),
            Slot("stage", "STAGE", False, "BF", "Which stage (BF, YS, DL, PS)? Enter for Battlefield"),
            Slot("platform", "PLAT", False, "left", "Which platform (left, right, top)? Enter for a side platform")],
           "tool:exchange"),
    Intent("ledgedash", "ledgedash", "how many intangible frames (GALINT) a character's best ledgedash has on each "
           "legal stage", [C("char", "Which character?")], "tool:ledgedash"),
    Intent("replay_ledgedash", "ledgedash_review", "from real games: how players of a character ledgedash: how often "
           "it works, the GALINT they get, their timing, and what the failed ones did wrong",
           [C("char", "Whose ledgedashes?"), Slot("set", "SET", False, None, "Which replay set?")], "replays"),
    Intent("edgeguard", "edgeguard", "run it in the engine: edgeguard an opponent's recovery with a move (which of "
           "their recoveries it reaches, at what percent it kills, when to press), on a legal stage, from the stage, "
           "the ledge or the air",
           [C("attacker", "Who edgeguards?"), M("move", "With which move?"), C("victim", "Whose recovery?"),
            Slot("stage", "STAGE", False, "FD", "Which stage? Enter for Final Destination"),
            Slot("start", "START", False, "stage", "From the stage, the ledge or the air? Enter for the stage")],
           "tool:edgeguard"),
    Intent("doctor", "app", "what is installed and set up on this PC, and what is missing"),
    Intent("help", "app", "what this app can do and example questions"),
]}

_STOP = set("""a an and are about anything as at be been by can could do does did for from had has have how i if in is
it its know known me my notes note of on or our say says said tell that the their there these this to us was we what
whats when where which who why with would you your any some please explain explained info information got give""".split())


def lookup_query(question: str) -> str:
    """The notes search takes the question's own content words (it scores sections by the terms they contain)."""
    return " ".join(w for w in L.words(question) if w not in _STOP and len(w) > 1)


# ---- engine scenes --------------------------------------------------------------------------------------------------
def _h(pad: dict, frames: int = 1) -> dict:
    return {"hold": pad, "frames": frames}


def move_steps(move: str, facing: int = 1, delay=0) -> list[dict]:
    """The exact inputs for a move from standing, as the frame data measures them (ssbm.gt.live.MOVES): tilts at
    in-game 0.5, smashes on the C-stick, an aerial as a short hop with the aerial on the first airborne frame
    (delay = that many frames later: a falling aerial; it may be a sweep variable such as "$k")."""
    from ..engine.pad import stick
    f = float(facing)
    table = {
        "jab": [_h({"A": True})],
        "forward tilt": [_h({**stick(0.5 * f, 0.0), "A": True})],
        "up tilt": [_h({**stick(0.0, 0.5), "A": True})],
        "down tilt": [_h({**stick(0.0, -0.5), "A": True})],
        "forward smash": [_h({"CStickX": f})],
        "up smash": [_h({"CStickY": 1.0})],
        "down smash": [_h({"CStickY": -1.0})],
        "grab": [_h({"Z": True})],
        "dash attack": [_h({"StickX": f}, 4), _h({"StickX": f, "A": True})],
        "neutral special": [_h({"B": True})],
        "side special": [_h({"B": True, "StickX": f})],
        "up special": [_h({"B": True, "StickY": 1.0})],
        "down special": [_h({"B": True, "StickY": -1.0})],
    }
    if move in table:
        return table[move]
    if move in AERIALS:
        return ([_h({"X": True}), {"hold": {}, "until": [["self", "airborne", "==", 1]], "max": 15}]
                + ([_h({}, delay)] if delay else []) + [_h(_aerial_pad(move, f))])
    raise ValueError(f"the engine scenes cannot press {move!r} (they know: {', '.join(SCENE_MOVES)})")


def _aerial_pad(move: str, f: float) -> dict:
    """f = the direction of the opponent. A back air is pressed toward the opponent by a fighter whose back is turned
    (facing()), so every aerial here is aimed at the opponent."""
    return {"neutral air": {"A": True}, "forward air": {"CStickX": f}, "back air": {"CStickX": f},
            "up air": {"CStickY": 1.0}, "down air": {"CStickY": -1.0}}[move]


def facing(move: str | None, toward: int) -> int:
    """The way a fighter is placed for its move: toward the opponent, or with its back turned for a back air."""
    return -toward if move == "back air" else toward


def _oos_steps(punish: str, f: float) -> list[dict]:
    """A punish out of a held shield (ssbm.engine.quick.oos): grab = R + A; up-B = up to jump, then B + up; up smash
    = jump cancelled; anything else = jump with R still held, then the move on the first airborne frame (aerials,
    Fox's shine) or the ground move after letting go."""
    if punish == "grab":
        return [_h({"R": True, "A": True})]
    if punish == "up special":
        return [_h({"R": True, "StickY": 1.0}), _h({"B": True, "StickY": 1.0})]
    if punish == "up smash":
        return [_h({"R": True, "X": True}), _h({"CStickY": 1.0})]
    if punish in AERIALS or punish == "down special":     # scene_oos plays a down special its own way
        pad = _aerial_pad(punish, f) if punish in AERIALS else {"B": True, "StickY": -1.0}
        return [_h({"R": True, "X": True}), {"hold": {}, "until": [["self", "airborne", "==", 1]], "max": 15}, _h(pad)]
    raise ValueError(f"no out-of-shield input is prepared for {punish!r} (prepared: grab, up special, up smash, "
                     "down special, the five aerials)")


def _escape(punish: str) -> tuple[dict, list, str]:
    """What the attacker does on its first free frame to avoid the punish: jump away from a grab, shield a hit."""
    if punish == "grab":
        return {"X": True}, ["p1", "motion", "in", ["KneeBend"]], "jump"
    return {"R": True}, ["p1", "motion", "in", ["GuardOn", "Guard"]], "shield"


def _first_escape(move: str) -> int:
    """The first frame after the move's press on which the attacker's escape input may start: a shield or jump
    pressed in a dash attack's first frames turns it into a dash grab (boost grab), which is another move."""
    return 3 if move == "dash attack" else 0


def _punished(punish: str, percent: float = 0) -> list:
    return ["p1", "motion", "in", ["Capture*"]] if punish == "grab" else ["p1", "percent", ">", 0]


def scene_hit(attacker, move, defender, distance=10, percent=0, posture="standing") -> dict:
    hold = {"standing": [], "crouch": [_h({"StickY": -1.0}, 120)], "shield": [_h({"R": True}, 120)]}[posture]
    return {"chars": [attacker, defender], "stage": "FD",
            "place": [{"x": 0, "facing": facing(move, 1)},
                      {"x": distance, "facing": -1, "percent": percent, "state": posture}],
            "inputs": [move_steps(move), hold], "frames": 100,
            "watch": {"hit": ["p2", "percent", ">", percent], "grabbed": ["p2", "motion", "in", ["Capture*"]],
                      "shield_hit": ["p2", "motion", "in", ["GuardSetOff"]]}}


SWEEP = [4, 6, 8, 10, 12, 14, 16, 18, 20, 24, 28, 32, 40, 50, 60]


def run_posture(call, a: dict, raw: dict) -> dict | None:
    """"Can I crouch under it" / "does it poke my shield" with no distance given: the move at every spacing of
    SWEEP against the defender standing and against the defender crouching or shielding. None = not this kind of
    question (a distance was given, or the target just stands): the single scene answers it."""
    if a.get("posture", "standing") == "standing" or raw.get("distance") is not None:
        return None
    out = {"sweep": True, "distances": SWEEP}
    for posture in ("standing", a["posture"]):
        spec = scene_hit(a["attacker"], a["move"], a["defender"], "$d", a.get("percent") or 0, posture)
        spec.update(vary={"d": SWEEP}, compact=True)
        r = call("engine_scene", spec)
        out["backend"] = r.get("backend")
        rows = {}
        for run in r.get("runs") or []:
            w = run.get("watch") or {}
            rows[run["vars"]["d"]] = ("grabbed" if w.get("grabbed") is not None else "hit" if w.get("hit") is not None
                                      else "shield" if w.get("shield_hit") is not None else None)
        out[posture] = rows
    return out


def scene_range(attacker, move, defender) -> dict:
    return {"chars": [attacker, defender], "stage": "FD",
            "place": [{"x": -30, "facing": facing(move, 1)}, {"x": "$d-30", "facing": -1}],
            "vary": {"d": list(range(4, 82, 2))}, "inputs": [move_steps(move), []], "frames": 100, "compact": True,
            "watch": {"hit": ["p2", "percent", ">", 0], "grabbed": ["p2", "motion", "in", ["Capture*"]]}}


def scene_trade(attacker, move, defender, move2, distance=12) -> dict:
    return {"chars": [attacker, defender], "stage": "FD",
            "place": [{"x": 0, "facing": facing(move, 1)}, {"x": distance, "facing": facing(move2, -1)}],
            "inputs": [move_steps(move), move_steps(move2, -1)], "frames": 100,
            "watch": {"p1_hit": ["p1", "percent", ">", 0], "p2_hit": ["p2", "percent", ">", 0],
                      "p1_grabbed": ["p1", "motion", "in", ["Capture*"]],
                      "p2_grabbed": ["p2", "motion", "in", ["Capture*"]]}}


def scene_cc(attacker, move, defender, punish, percent=0) -> dict:
    pad, escaped, _ = _escape(punish)
    escaped = {"after": "move_hit", "when": escaped}      # not the jump that starts an aerial
    return {"chars": [attacker, defender], "stage": "FD",
            "place": [{"x": -6, "facing": facing(move, 1)},
                      {"x": 6, "facing": facing(punish, -1), "percent": percent, "state": "crouch"}],
            "inputs": [move_steps(move) + [_h({}, "$e"), _h(pad, 60)],
                       [{"hold": {"StickY": -1.0}, "until": [["self", "hitlag", ">", 0]], "max": 60},
                        _h({"StickY": -1.0}, "$k")] + move_steps(punish, -1) + [_h({}, 60)]],
            "frames": 120,
            "race": {"defender": {"param": "k", "range": [0, 40], "ok": _punished(punish)},
                     "attacker": {"param": "e", "range": [_first_escape(move), 60], "ok": escaped}},
            "watch": {"move_hit": ["p2", "percent", ">", percent], "punished": _punished(punish), "escaped": escaped}}


def scene_oos(attacker, move, defender, punish) -> dict:
    """The race param k is the defender's wait after the shield hit, before the punish's first input; for a down
    special (Rest, a jump shine) it is instead the drift toward the attacker between leaving the ground and B + down,
    the jump coming on the first frame out of shieldstun: Rest pressed on the first airborne frame misses anyone the
    shield hit pushed out of its tiny reach (Fox shine on Puff's shield, 2026-12-17: lands only after 5+ frames of
    drift), and a jump pressed in shieldstun is ignored."""
    pad, escaped, _ = _escape(punish)
    escaped = {"after": "shield_hit", "when": escaped}    # not the jump that starts an aerial
    shield = [{"hold": {"R": True}, "until": [["self", "motion", "in", ["GuardSetOff"]]], "max": 60}]
    if punish == "down special":
        f = -1.0
        dfn = shield + [{"hold": {"R": True}, "until": [["self", "motion", "notin", ["GuardSetOff"]]], "max": 40},
                        _h({"R": True, "X": True}),
                        {"hold": {"StickX": f}, "until": [["self", "airborne", "==", 1]], "max": 15},
                        _h({"StickX": f}, "$k"), _h({"B": True, "StickY": -1.0})]
    else:
        dfn = shield + [_h({"R": True}, "$k")] + _oos_steps(punish, -1.0)
    return {"chars": [attacker, defender], "stage": "FD",
            "place": [{"x": -6, "facing": facing(move, 1)}, {"x": 6, "facing": facing(punish, -1), "state": "shield"}],
            "inputs": [move_steps(move) + [_h({}, "$e"), _h(pad, 60)], dfn + [_h({}, 60)]],
            "frames": 120,
            "race": {"defender": {"param": "k", "range": [0, 40], "ok": _punished(punish)},
                     "attacker": {"param": "e", "range": [_first_escape(move), 60], "ok": escaped}},
            "watch": {"shield_hit": ["p2", "motion", "in", ["GuardSetOff"]], "punished": _punished(punish),
                      "escaped": escaped}}


def scene_free(p1, p2, distance, pct1, pct2, act1, act2) -> dict:
    """The menu's free scene. act = (posture "standing" | "crouch" | "shield", move or None, the frame it is pressed)."""
    def prog(act, facing):
        posture, move, delay = act
        if move:
            return ([_h({}, int(delay))] if delay else []) + move_steps(move, facing)
        return {"crouch": [_h({"StickY": -1.0}, 150)], "shield": [_h({"R": True}, 150)]}.get(posture, [])

    def state(act):
        return act[0] if act[0] in POSTURES and not act[1] else "standing"
    return {"chars": [p1, p2], "stage": "FD",
            "place": [{"x": 0, "facing": facing(act1[1], 1), "percent": pct1, "state": state(act1)},
                      {"x": distance, "facing": facing(act2[1], -1), "percent": pct2, "state": state(act2)}],
            "inputs": [prog(act1, 1), prog(act2, -1)], "frames": 120,
            "watch": {"p1_hit": ["p1", "percent", ">", pct1], "p2_hit": ["p2", "percent", ">", pct2],
                      "p1_grabbed": ["p1", "motion", "in", ["Capture*"]],
                      "p2_grabbed": ["p2", "motion", "in", ["Capture*"]],
                      "p1_shield_hit": ["p1", "motion", "in", ["GuardSetOff"]],
                      "p2_shield_hit": ["p2", "motion", "in", ["GuardSetOff"]]}}


# ---- the KO search (scene_kill) ----------------------------------------------------------------------------------------
KO_STATES = ("DeadUp", "DeadLeft", "DeadRight")       # carried into a blast zone by the hit; DeadDown = fell with no
#                                                       recovery input, which is not a KO by the move
KO_MAX = 300


def kill_scene(attacker, move, defender, distance, percent, di=None, delay=0, frames: int = 300) -> dict:
    """One hit on a standing defender, who holds a DI direction through the hit's freeze frames (di = (x, y) of the
    stick, None = no stick) and from then on holds the stick back toward the middle of the stage until it is there
    (drifting in once the hitstun ends; no jump and no up-B: recoveries are not played out). distance / percent / delay may be "$d" / "$p" / "$k"
    for a sweep; delay = an aerial's frames after leaving the ground."""
    from ..engine.pad import stick
    p2 = [{"hold": {}, "until": [["self", "hitlag", ">", 0]], "max": 110},
          {"hold": stick(float(di[0]), float(di[1])) if di else {}, "until": [["self", "hitlag", "==", 0]], "max": 40},
          {"hold": {"StickX": -1.0}, "frames": 12},
          {"hold": {"StickX": -1.0}, "until": [["self", "x", "<", 8]], "max": frames}]
    return {"chars": [attacker, defender], "stage": "FD",
            "place": [{"x": 0, "facing": facing(move, 1)}, {"x": distance, "facing": -1, "percent": percent}],
            "inputs": [move_steps(move, 1, delay), p2], "frames": frames, "compact": True,
            "watch": {"hit": ["p2", "hitlag", ">", 0], "dead": ["p2", "motion", "in", ["Dead*"]],
                      "launched": {"after": "hit", "when": ["p2", "hitlag", "==", 0]}},
            "values": {"how": ["p2", "motion", "dead", 0], "percent": ["p2", "percent", "hit", 0],
                       "x0": ["p2", "x", "launched", 0], "y0": ["p2", "y", "launched", 0],
                       "x1": ["p2", "x", "launched", 3], "y1": ["p2", "y", "launched", 3]}}


def kill_spacing(attacker, move, defender, percent, quick: bool = False) -> dict:
    """The search's first call: every spacing (and, for an aerial, every timing) at one percent, to find where the
    move's strongest hit lands. quick = a coarser grid (the matchup sheet runs many of these)."""
    spec = kill_scene(attacker, move, defender, "$d", percent, None, "$k" if move in AERIALS else 0, frames=120)
    if quick:
        spec["vary"] = {"d": list(range(2, 38, 3)), **({"k": [0, 6, 12, 18]} if move in AERIALS else {})}
    else:
        spec["vary"] = {"d": list(range(2, 38, 2)), **({"k": [0, 3, 6, 9, 12, 15, 18, 21]} if move in AERIALS else {})}
    return spec


def _ko(run: dict) -> bool:
    how = (run.get("values") or {}).get("how") or ""
    return (run.get("watch") or {}).get("dead") is not None and how.startswith(KO_STATES)


def _di_pair(dx: float, dy: float) -> list:
    """The two stick directions square to a launch (survival DI is one of them); none for a hit that barely moves."""
    import math
    n = math.hypot(dx, dy) or 1.0
    return [(-dy / n, dx / n), (dy / n, -dx / n)] if n > 0.5 else []


def run_kill_direct(tools, a: dict, quick: bool = False) -> dict:
    """run_kill on one placed scene (ssbm.app.direct): the same inputs and the same result, with a placement per
    spacing instead of one per run, the percent written per run, and a bracket-and-halve search per DI instead of
    a full sweep (KO is taken to be monotone in percent)."""
    import math
    from .direct import Direct
    at, mv, de = a["attacker"], a["move"], a["defender"]
    given = a.get("percent")
    base = float(given) if given is not None else 60.0
    res = 4 if quick else 2
    with Direct(tools, [at, de]) as dx:
        # in Dolphin every spacing is a placement of a second or more: the coarser spacing grid there
        grid = kill_spacing(at, mv, de, base, quick or dx.backend != "sim")["vary"]
        hitlag, free = dx.pred(["p2", "hitlag", ">", 0]), dx.pred(["p2", "hitlag", "==", 0])
        dead_p = dx.pred(["p2", "motion", "in", ["Dead*"]])
        out = {"backend": dx.backend}
        hits = []
        keys = {}
        for d in grid["d"]:
            spec = kill_scene(at, mv, de, d, 0)
            keys[d] = dx.place(*[{k: v for k, v in pl.items() if k != "percent"} for pl in spec["place"]])
            for k in grid.get("k", [0]):
                rows = dx.run(keys[d], kill_scene(at, mv, de, d, 0, None, k, frames=120)["inputs"], 120, base)
                hit = next((j for j, r in enumerate(rows) if hitlag(r)), None)
                go = next((j for j in range(hit + 1, len(rows)) if free(rows[j])), None) if hit is not None else None
                if go is None or go + 3 >= len(rows) or rows[hit]["p2"]["percent"] - base <= 0:
                    continue
                hits.append({"d": d, "k": k, "damage": rows[hit]["p2"]["percent"] - base,
                             "dx": rows[go + 3]["p2"]["x"] - rows[go]["p2"]["x"],
                             "dy": rows[go + 3]["p2"]["y"] - rows[go]["p2"]["y"]})
        if not hits:
            return {**out, "no_hit": True}
        best = max(hits, key=lambda h: (round(h["damage"], 2), -h["k"], -h["d"]))
        d, k = best["d"], best["k"]
        out.update(distance=d, delay=k, damage=round(best["damage"], 1),
                   angle=round(math.degrees(math.atan2(best["dy"], abs(best["dx"])))),
                   spots=sorted({round(h["damage"], 1) for h in hits}))
        seen: dict = {}

        def ko(p: int, di) -> tuple:
            if (p, di) not in seen:
                rows = dx.run(keys[d], kill_scene(at, mv, de, d, 0, di, k)["inputs"], 240, float(p))
                j = next((j for j, r in enumerate(rows) if dead_p(r)), None)
                how = dx.motion_name(1, rows[j]["p2"]["motion"]) if j is not None else None
                seen[(p, di)] = (j is not None and how.startswith(KO_STATES), how, j)
            return seen[(p, di)]

        def threshold(di, guess: int) -> int | None:
            g = int(guess) // 20 * 20
            if ko(g, di)[0]:
                hi = g
                while hi > 0 and ko(hi - 20, di)[0]:
                    hi -= 20
                if hi == 0:
                    return 0
                lo = hi - 20
            else:
                lo = g
                while lo < KO_MAX and not ko(lo + 20, di)[0]:
                    lo += 20
                if lo >= KO_MAX:
                    return None
                hi = lo + 20
            while hi - lo > res:
                mid = (lo + hi) // 2 // res * res
                mid = mid if lo < mid < hi else lo + res
                lo, hi = (lo, mid) if ko(mid, di)[0] else (mid, hi)
            return hi

        rows_out, guess = [], 80
        for di in [None] + _di_pair(best["dx"], best["dy"]):
            t = threshold(di, guess)
            if di is None and t is not None:
                guess = t
            row = {"di": di, "label": di_words(di), "ko_from": t, "how": ko(t, di)[1] if t is not None else None}
            if given is not None:
                g = ko(int(given) if float(given).is_integer() else given, di)
                row["at"] = {"percent": given, "ko": g[0], "how": g[1], "dead": g[2]}
            rows_out.append(row)
        out["rows"] = rows_out
        out["runs"] = dx.runs
    return out


def run_kill(call, a: dict, quick: bool = False, tools=None) -> dict:
    """call = ssbm.mcp.tools.call. Returns {"backend", "distance", "damage", "angle", "rows": [{"di", "ko_from",
    "how", "at": {percent, ko, how}}], ...} or {"no_hit": True}. quick = coarser grids: KO percents to the nearest
    4% instead of 2%. tools = the ssbm.mcp.tools module: the search then runs on one placed scene (run_kill_direct),
    which is what makes it usable in Dolphin; without it, or with a tools module that lacks the scene helpers, it is
    a series of engine_scene sweeps."""
    import math
    if tools is not None and all(hasattr(tools, n) for n in ("_scene", "_steps", "_pred", "_names", "default_backend")):
        return run_kill_direct(tools, a, quick)
    at, mv, de = a["attacker"], a["move"], a["defender"]
    given = a.get("percent")
    base = float(given) if given is not None else 60.0
    r = call("engine_scene", kill_spacing(at, mv, de, base, quick))
    out = {"backend": r.get("backend")}
    hits = [x for x in r.get("runs") or [] if (x.get("watch") or {}).get("launched") is not None
            and (x.get("values") or {}).get("x1") is not None and x["values"]["percent"] - base > 0]
    if not hits:
        return {**out, "no_hit": True}
    best = max(hits, key=lambda x: (round(x["values"]["percent"] - base, 2), -x["vars"].get("k", 0), -x["vars"]["d"]))
    d, k, v = best["vars"]["d"], best["vars"].get("k", 0), best["values"]
    dx, dy = v["x1"] - v["x0"], v["y1"] - v["y0"]
    n = math.hypot(dx, dy) or 1.0
    out.update(distance=d, delay=k, damage=round(v["percent"] - base, 1), angle=round(math.degrees(math.atan2(dy, abs(dx)))),
               spots=sorted({round(x["values"]["percent"] - base, 1) for x in hits}))
    dis = [(None, "no DI")] + [(di, "") for di in _di_pair(dx, dy)]
    rows = []
    for di, label in dis:
        coarse = kill_scene(at, mv, de, d, "$p", di, k)
        coarse["vary"] = {"p": list(range(0, KO_MAX + 1, 20))}
        runs = call("engine_scene", coarse).get("runs") or []
        first = next((x for x in runs if _ko(x)), None)
        row = {"di": di, "label": label or di_words(di), "ko_from": None, "how": None}
        if first is not None:
            p = first["vars"]["p"]
            if p > 0:
                fine = kill_scene(at, mv, de, d, "$p", di, k)
                fine["vary"] = {"p": list(range(p - 16, p + 1, 4) if quick else range(p - 18, p + 1, 2))}
                first = next((x for x in call("engine_scene", fine).get("runs") or [] if _ko(x)), first)
            row.update(ko_from=first["vars"]["p"], how=first["values"]["how"])
        if given is not None:
            one = (call("engine_scene", kill_scene(at, mv, de, d, given, di, k)).get("runs") or [{}])[0]
            row["at"] = {"percent": given, "ko": _ko(one), "how": (one.get("values") or {}).get("how"),
                         "dead": (one.get("watch") or {}).get("dead")}
        rows.append(row)
    out["rows"] = rows
    return out


def di_words(di) -> str:
    """A stick direction in words; +x is away from the attacker."""
    if not di:
        return "no DI"
    x, y = di
    h = "away from the attacker" if x > 0.38 else "toward the attacker" if x < -0.38 else ""
    v = "up" if y > 0.38 else "down" if y < -0.38 else ""
    return "stick " + (f"{v} and {h}" if v and h else v or h)


# ---- the matchup sheet ----------------------------------------------------------------------------------------------
SHEET_KILLS = ("forward smash", "up smash", "down smash", "forward air", "back air", "up air")
SHEET_EXTRA = {"Pr": ("down special",)}                       # a special that is a KO move
SHEET_DUCK = ("grab", "jab", "forward tilt", "dash attack")


def matchup_tasks(me: str, opp: str) -> list[tuple[str, str, dict]]:
    """What the sheet measures, as (section, key, slots): my KO moves on them, theirs on me (run_kill, quick), and
    which of their ground moves I can crouch under (run_posture)."""
    out = []
    for sec, a, d in (("mine", me, opp), ("theirs", opp, me)):
        for mv in SHEET_EXTRA.get(a, ()) + SHEET_KILLS:
            out.append((sec, mv, {"attacker": a, "move": mv, "defender": d, "percent": None}))
    for mv in SHEET_DUCK:
        out.append(("duck", mv, {"attacker": opp, "move": mv, "defender": me, "posture": "crouch", "percent": 0}))
    return out


def run_task(call, section: str, a: dict, tools=None) -> dict:
    return run_posture(call, a, {}) if section == "duck" else run_kill(call, a, quick=True, tools=tools)


RUNNERS = {"scene_kill": lambda call, a, raw, tools=None: run_kill(call, a, tools=tools),
           "scene_hit": lambda call, a, raw, tools=None: run_posture(call, a, raw)}


# ---- replay questions -----------------------------------------------------------------------------------------------
def _replay(set_, char, vs, event, measure, group_by, **kw) -> dict:
    spec = {"set": set_, "char": char, "event": event, "measure": measure, "group_by": group_by, "examples": 0, **kw}
    if vs:
        spec["vs"] = vs
    if set_ == "mine":
        spec["me"] = True
    return spec


def replay_spec(name: str, a: dict) -> dict:
    s, c, v = a["set"], a["char"], a.get("vs")
    if name == "replay_oos":
        return _replay(s, c, v, {"who": "me", "enters": ["GuardSetOff"]},
                       {"act": {"who": "me", "next_state": True, "skip": ["Guard*"], "with_delay": True},
                        "out": {"race": True, "within": 60}}, ["act"])
    if name == "replay_tech":
        return _replay(s, c, v, {"who": "me", "enters": ["Passive", "PassiveStandF", "PassiveStandB", "DownBoundU",
                                                         "DownBoundD"]},
                       {"choice": {"who": "me", "state_at": 0}, "out": {"first_hit": "me", "within": 90}}, ["choice"])
    if name == "replay_ledge":
        return _replay(s, c, v, {"who": "me", "enters": ["CliffWait"]},
                       {"act": {"who": "me", "next_state": True, "skip": ["CliffWait"], "with_delay": True,
                                "within": 300}}, ["act"])
    if name == "replay_move":
        frag = L.MOVE_STATE.get(a["move"])
        if not frag:
            raise ValueError(f"no state is known for {a['move']!r}")
        enters = [frag + "*"] + ([frag.replace("Special", "SpecialAir") + "*"] if frag.startswith("Special") else [])
        # anchor: a hit on the move's first frame (Rest) shares the frame with entering the state
        return _replay(s, c, v, {"who": "me", "enters": enters}, {"out": {"race": True, "within": 45, "anchor": True}},
                       [])
    raise KeyError(name)


def reference_set(char: str | None, sets: list[str] | None) -> str | None:
    """The master ranked set of a character when it is loaded: what the user's own games ('mine') are compared with."""
    try:
        from ..replay.ranked import FOLDER, set_name
    except ImportError:
        return None
    name = set_name(FOLDER.get(char or "", ""), "master-master")
    return name if name in (sets or []) else None


def shield_spec(a: dict, sets: list[str] | None = None) -> dict:
    """replay_oos as a shield_episodes call: every hit on the character's shield, how they left it, who was hit first
    (the user's own games: their port, compared with the master set of the character when it is loaded)."""
    spec = {"set": a["set"], "char": a["char"]}
    if a.get("vs"):
        spec["vs"] = a["vs"]
    if a["set"] == "mine":
        spec["me"] = True
        ref = reference_set(a["char"], sets)
        if ref:
            spec["compare"] = ref
    return spec


# ---- expand ---------------------------------------------------------------------------------------------------------
def default_set(sets: list[str] | None) -> str:
    sets = sets or []
    return "public" if "public" in sets or not sets else next((s for s in sets if s != "mine"), sets[0])


def fill(name: str, args: dict, question: str = "", sets: list[str] | None = None) -> dict:
    """args with defaults applied and unknown keys dropped; raises ValueError naming the first missing slot."""
    it = INTENTS[name]
    out = {}
    for s in it.slots:
        v = args.get(s.name)
        if v in (None, ""):
            if s.kind == "TEXT":
                v = lookup_query(question)
            elif s.kind == "SET":
                v = default_set(sets)
            elif s.kind in ("STAGE", "PLAT", "START"):
                v = s.default
            elif s.required:
                raise ValueError(f"missing {s.name}")
            else:
                v = s.default
        out[s.name] = v
    return out


def expand(name: str, args: dict, question: str = "", sets: list[str] | None = None) -> tuple[str, dict]:
    """(tool, tool arguments) for an intent. tool "app" = an action of the app itself (doctor, help)."""
    it = INTENTS[name]
    a = fill(name, args, question, sets)
    if it.tool == "app" or name == "replay_sets":
        return it.tool if it.tool == "app" else "replay_sets", ({"action": name} if it.tool == "app" else {})
    if name == "frame_data":
        return "frame_data", {"char": a["char"], "move": a["move"]}
    if name == "move_list":
        return "frame_data", {"char": a["char"]}
    if name == "states":
        return "states", {"char": a["char"], "query": L.state_fragment(a["query"] or "")}
    if name == "lookup":
        return "lookup", {"query": a["query"]}
    if name == "shield":
        return "shield", {k: a[k] for k in ("attacker", "defender", "move") if a.get(k)}
    if name == "replay_ledgedash":
        return "ledgedash_review", {"source": a["set"], "char": a["char"], **({"me": True} if a["set"] == "mine" else {})}
    if name == "replay_oos":
        return "shield_episodes", shield_spec(a, sets)
    if name.startswith("replay_"):
        spec = replay_spec(name, a)
        ref = reference_set(a["char"], sets) if a["set"] == "mine" else None
        if ref:
            spec["compare"] = ref                      # their own games next to master players of the character
        return "replay_query", spec
    if name == "scene_hit":
        return "engine_scene", scene_hit(**a)
    if name == "scene_range":
        return "engine_scene", scene_range(**a)
    if name == "scene_trade":
        return "engine_scene", scene_trade(**a)
    if name == "scene_cc":
        return "engine_scene", scene_cc(**a)
    if name == "scene_oos":
        if a["move"] in AERIALS:      # a real aerial on shield is short-hopped, fast-fallen and L-cancelled at the
            # best spacing: that search is the on-shield tables' job, not a one-run scene
            return "shield", {"attacker": a["attacker"], "defender": a["defender"], "move": a["move"]}
        return "engine_scene", scene_oos(**a)
    if name == "scene_kill":          # the first call of the search (RUNNERS runs the rest)
        return "engine_scene", kill_spacing(a["attacker"], a["move"], a["defender"],
                                            a["percent"] if a["percent"] is not None else 60)
    if name == "plat_drop":
        short = {"neutral air": "nair", "forward air": "fair", "back air": "bair", "up air": "uair", "down air": "dair",
                 "down special": "rest" if a["defender"] == "Pr" else "shine"}.get(a["punish"])
        if not short:
            raise ValueError(f"no shield drop punish is prepared for {a['punish']!r} (prepared: the five aerials, "
                             "Jigglypuff's Rest, Fox's and Falco's shine)")
        return "exchange", {"attacker": a["attacker"], "defender": a["defender"], "move": a["move"],
                            "responses": ["shield"], "stage": a["stage"], "platform": a["platform"],
                            "options": [f"shield drop, {short}"]}
    if name == "ledgedash":
        return "ledgedash", {"char": a["char"]}
    if name == "edgeguard":
        return "edgeguard", edgeguard_call(a)
    raise KeyError(name)


def edgeguard_call(a: dict) -> dict:
    """The edgeguard tool's test: a move from the stage is a follow-up name, from the ledge a ledge hop into the aerial
    (Jigglypuff: also Rest and Pound), in the air the aerial itself. Rest and Pound always start off the stage."""
    mv, start, att = a["move"], a.get("start") or "stage", a["attacker"]
    phrase = {**EG_PHRASE, **(EG_PUFF if att == "Pr" else {})}
    if start == "stage" and att == "Pr" and mv in EG_PUFF:
        start = "ledge"
    if start == "stage":
        if mv not in EG_STAGE:
            raise ValueError(f"no edgeguard from the stage is prepared for {mv!r} (prepared: aerials, tilts, smashes, "
                             "grab, dash attack, side special)")
        move = EG_STAGE[mv]
    else:
        if mv not in phrase:
            raise ValueError(f"from the {start} an edgeguard is an aerial" + (", Rest or Pound" if att == "Pr" else "")
                             + f"; {mv!r} is done from the stage")
        move = ("hop " if start == "ledge" else "") + phrase[mv]
    return {"mode": "test", "attacker": att, "victim": a["victim"], "move": move, "stage": a.get("stage") or "FD",
            "start": start}


def canon(name: str, args: dict, question: str = "", sets: list[str] | None = None) -> dict:
    """The form two routings are compared in: the intent and its filled slots (defaults applied, the lookup query
    left out because it is the question's own words by rule). Equal canon = the same tool call."""
    a = fill(name, args, question, sets)
    if name == "lookup":
        a = {}
    if name == "states":
        a["query"] = L.state_fragment(a["query"] or "")
    return {"intent": name, **{k: v for k, v in a.items() if v is not None}}


# ---- forms ----------------------------------------------------------------------------------------------------------
PLAT_STAGES = ("BF", "YS", "DL", "PS")        # plat_drop: the stages its tool has platforms measured on
ENGINE_MOVE_SLOTS = ("scene_", "plat_drop", "edgeguard")     # intents whose moves are pressed in the engine


def form_preset(intent: str, preset: dict | None = None, main: str | None = None) -> dict:
    """The slots a menu entry has decided before the form is shown: its own preset, and for a question about real
    games the user's character (what players of my character do), as the terminal's form does. An intent whose one
    character is the whole question (replay_ledgedash: whose ledgedashes) keeps it open, defaulting to the user's
    (form_fields / the terminal's form), so a set of another character's games can be read from the menu too."""
    args = dict(preset or {})
    if (main and main not in args.values() and intent.startswith("replay_") and intent != "replay_sets"
            and sum(s.kind == "CHAR" for s in INTENTS[intent].slots) > 1):
        args["char"] = main
    return args


def form_fields(intent: str, preset: dict | None = None, main: str | None = None, sets: list[str] | None = None) -> list[dict]:
    """The open slots of an intent as the fields of a form, for an interface that shows them all at once (the
    terminal asks the same slots one by one): [{name, kind, label, hint, required, default, choices, empty}].
    kind: "choice" (choices = [[value, words], ...]; empty = the words for "not given" on an optional one), "number"
    (default = what an empty field means) or "text". The words follow the terminal's: "Your move?" / "Their move?"
    when the entry is about the user's character (main)."""
    args = form_preset(intent, preset, main)
    it = INTENTS[intent]
    chars = [s for s in it.slots if s.kind == "CHAR"]
    mine = bool(main) and main in args.values()
    out = []
    for s in it.slots:
        if s.name in args:
            continue
        label, _, hint = (s.ask or s.name).partition("?")
        label = label.strip() + ("?" if s.ask else "")
        hint = hint.strip()
        f = {"name": s.name, "kind": "text", "label": label, "hint": "", "required": s.required, "default": s.default,
             "choices": None, "empty": None}
        low = hint.lower()
        if not s.required:
            f["empty"] = next((w.capitalize() for w in ("any", "all", "none") if low.startswith(f"enter for {w}")), None)
        if s.kind == "SET":
            if len(sets or []) < 2:
                continue                              # one set (or none): there is nothing to choose
            f.update(kind="choice", choices=[[x, x] for x in sets], default=default_set(sets), label="Which replay set?")
        elif s.kind == "CHAR":
            f.update(kind="choice", choices=[[c, v[0]] for c, v in L.CHARS.items()])
            if main and len(chars) == 1:
                f["default"] = main
            elif mine:
                f["label"] = "Against which character?"
        elif s.kind == "MOVE":
            engine = intent.startswith(ENGINE_MOVE_SLOTS[0]) or intent in ENGINE_MOVE_SLOTS[1:]
            f.update(kind="choice", choices=[[m, m] for m in (SCENE_MOVES if engine else L.MOVES)])
            if mine and len(chars) == 2:
                owner = args.get("attacker", args.get("char")) if s.name == "move" else args.get("defender")
                what = {"punish": "punish", "move2": "move"}.get(s.name, "move")
                f["label"] = f"{'Your' if owner == main else 'Their'} {what}?"
        elif s.kind in ("PCT", "DIST"):
            f.update(kind="number", hint=hint.replace("Enter for", "Empty:").replace("Enter to", "Empty: to"))
        elif s.kind == "POSTURE":
            f.update(kind="choice", choices=[[x, x] for x in POSTURES], label="The target is")
        elif s.kind == "STAGE":
            names = PLAT_STAGES if intent == "plat_drop" else STAGE_NAMES
            f.update(kind="choice", choices=[[k, STAGE_NAMES[k]] for k in names], label="Which stage?")
        elif s.kind == "PLAT":
            f.update(kind="choice", choices=[[x, x] for x in PLATFORMS], label="Which platform?")
        elif s.kind == "START":
            f.update(kind="choice", choices=[[x, x] for x in STARTS], label="From where?")
        elif not s.required:
            f["hint"] = hint.replace("Enter for", "Empty:")
        out.append(f)
    return out


def spec_text() -> str:
    """The intents as text (for whoever writes seeds or test questions)."""
    lines = []
    for it in INTENTS.values():
        slots = ", ".join(f"{s.name}{'' if s.required else '?'}:{s.kind}" for s in it.slots)
        lines.append(f"- {it.name}({slots}): {it.about}")
    return "\n".join(lines)
