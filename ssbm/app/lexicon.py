"""Player language -> the names the tools use: characters, moves, action-state topics, stages, numbers.

find(text) returns the entities of a question in order; delex(text) the same sentence with characters, moves and
numbers replaced by type tags (C, M, P percent, D distance, N other number), which is what seeds are matched on.
Everything here is a plain table: add a nickname by adding a string.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

# character code (ssbm.scenario.CAST) -> the ways players write it; the first is the display name
CHARS = {
    "Fx": ["Fox", "foxes", "fox mccloud", "spacie fox"],
    "Fc": ["Falco", "falcos", "bird", "birdman", "falko"],
    "Ms": ["Marth", "marths", "marht", "mart"],
    "Sk": ["Sheik", "shiek", "sheiks", "shieks", "sheek", "shiekh"],
    "Ca": ["Captain Falcon", "falcon", "falcons", "cf", "capt falcon", "cpt falcon", "c falcon", "falcom"],
    "Pr": ["Jigglypuff", "puff", "puffs", "jiggs", "jigglypuf", "jiggly", "jigs", "purin", "jiggly puff", "jigglypuffs",
           "jigg", "pufff", "puffball", "jpuff"],
    "Pe": ["Peach", "peaches", "princess peach"],
    "Pp": ["Ice Climbers", "ics", "icies", "ic", "ice climber", "climbers", "popo", "icys"],
    "Pk": ["Pikachu", "pika", "pikachus", "pikas"],
    "Ss": ["Samus", "samuses", "samas"],
    "Dr": ["Dr. Mario", "dr mario", "doc", "docs", "doctor mario", "drmario"],
    "Ys": ["Yoshi", "yoshis", "yosh"],
    "Lg": ["Luigi", "luigis", "weegee"],
    "Gn": ["Ganondorf", "ganon", "ganons", "gannon", "gannondorf", "ganondork"],
    "Mr": ["Mario", "marios"],
    "Dk": ["Donkey Kong", "dk", "donkeykong", "dks", "donkey"],
    "Cl": ["Young Link", "ylink", "yl", "younglink", "y link", "yink"],
    "Lk": ["Link", "links"],
    "Zd": ["Zelda", "zeldas"],
    "Fe": ["Roy", "roys"],
    "Mt": ["Mewtwo", "mew2", "m2", "mew two", "mewtu"],
    "Gw": ["Mr. Game & Watch", "game and watch", "gnw", "gw", "g and w", "mr game and watch", "game n watch",
           "gameandwatch", "mr gnw"],
    "Ns": ["Ness", "nesses"],
    "Kp": ["Bowser", "bowsers", "koopa"],
    "Kb": ["Kirby", "kirbys"],
    "Pc": ["Pichu", "pichus"],
}

# canonical move name (the frame data's own names) -> slang
MOVES = {
    "jab": ["jab", "jabs", "jab1", "jab 1", "first jab", "neutral a", "neutral attack"],
    "jab 2": ["jab 2", "jab2", "second jab"],
    "jab 3": ["jab 3", "jab3", "third jab"],
    "forward tilt": ["forward tilt", "ftilt", "f tilt", "ftilts", "side tilt", "fwd tilt"],
    "up tilt": ["up tilt", "utilt", "u tilt", "uptilt", "uptilts", "utilts"],
    "down tilt": ["down tilt", "dtilt", "d tilt", "dtilts", "downtilt"],
    "forward smash": ["forward smash", "fsmash", "f smash", "fsmashes", "side smash", "fwd smash", "forwardsmash"],
    "up smash": ["up smash", "usmash", "u smash", "upsmash", "upsmashes", "usmashes"],
    "down smash": ["down smash", "dsmash", "d smash", "downsmash", "dsmashes"],
    "grab": ["grab", "grabs", "standing grab", "jc grab", "z grab"],
    "dash attack": ["dash attack", "da", "dashattack", "dash attacks", "running attack"],
    "neutral special": ["neutral special", "neutral b", "neutralb", "b move", "standing b"],
    "side special": ["side special", "side b", "sideb", "forward b", "over b", "fwd b"],
    "up special": ["up special", "up b", "upb", "upbs", "recovery move"],
    "down special": ["down special", "down b", "downb"],
    "spot dodge": ["spot dodge", "spotdodge", "sidestep", "side step", "spot dodges", "spotdodges"],
    "air dodge": ["air dodge", "airdodge", "airdodges"],
    "neutral air": ["neutral air", "nair", "nairs", "n air", "neutral aerial", "sex kick"],
    "forward air": ["forward air", "fair", "fairs", "f air", "forward aerial", "fwd air"],
    "back air": ["back air", "bair", "bairs", "b air", "back aerial", "backair"],
    "up air": ["up air", "uair", "uairs", "u air", "upair", "upairs", "up aerial"],
    "down air": ["down air", "dair", "dairs", "d air", "down aerial", "downair"],
    "forward throw": ["forward throw", "fthrow", "f throw", "fthrows", "fwd throw"],
    "back throw": ["back throw", "bthrow", "b throw", "bthrows", "backthrow"],
    "up throw": ["up throw", "uthrow", "u throw", "upthrow", "upthrows", "uthrows"],
    "down throw": ["down throw", "dthrow", "d throw", "downthrow", "dthrows"],
    "pummel": ["pummel", "pummels", "grab pummel"],
    "ledge climb": ["ledge climb", "ledge getup", "ledge get up", "ledge stand", "getup from ledge", "ledge standup",
                    "normal getup", "regular getup", "climb up"],
    "ledge attack": ["ledge attack", "ledgeattack", "getup attack from ledge", "ledge getup attack"],
    "ledge roll": ["ledge roll", "ledgeroll", "roll from ledge", "roll in from ledge"],
    "ledge jump": ["ledge jump", "ledgejump", "ledge hop", "tournament winner"],
}

# slang that belongs to certain characters: phrase -> (move, characters, implied character when none is named)
SPECIFIC = {
    "shine": ("down special", ["Fx", "Fc"], None), "shines": ("down special", ["Fx", "Fc"], None),
    "reflector": ("down special", ["Fx", "Fc"], None),
    "laser": ("neutral special", ["Fx", "Fc"], None), "lasers": ("neutral special", ["Fx", "Fc"], None),
    "blaster": ("neutral special", ["Fx", "Fc"], None),
    "firefox": ("up special", ["Fx"], "Fx"), "fire fox": ("up special", ["Fx"], "Fx"),
    "firebird": ("up special", ["Fc"], "Fc"), "fire bird": ("up special", ["Fc"], "Fc"),
    "illusion": ("side special", ["Fx"], None), "phantasm": ("side special", ["Fc"], None),
    "side b illusion": ("side special", ["Fx"], None),
    "needles": ("neutral special", ["Sk"], "Sk"), "needle": ("neutral special", ["Sk"], "Sk"),
    "chain": ("side special", ["Sk"], None), "vanish": ("up special", ["Sk"], "Sk"),
    "transform": ("down special", ["Sk", "Zd"], None),
    "knee": ("forward air", ["Ca"], "Ca"), "knees": ("forward air", ["Ca"], "Ca"),
    "stomp": ("down air", ["Ca", "Gn"], None), "stomps": ("down air", ["Ca", "Gn"], None),
    "falcon punch": ("neutral special", ["Ca"], "Ca"), "falcon kick": ("down special", ["Ca"], "Ca"),
    "raptor boost": ("side special", ["Ca"], "Ca"), "falcon dive": ("up special", ["Ca"], "Ca"),
    "gentleman": ("jab 3", ["Ca"], "Ca"),
    "warlock punch": ("neutral special", ["Gn"], "Gn"), "wizard foot": ("down special", ["Gn"], "Gn"),
    "wizard kick": ("down special", ["Gn"], "Gn"), "gerudo dragon": ("side special", ["Gn"], "Gn"),
    "rest": ("down special", ["Pr"], None), "rests": ("down special", ["Pr"], None),
    "pound": ("side special", ["Pr"], None), "pounds": ("side special", ["Pr"], None),
    "sing": ("up special", ["Pr"], None), "rollout": ("neutral special", ["Pr"], "Pr"),
    "tipper": ("forward smash", ["Ms", "Fe"], None), "tipper fsmash": ("forward smash", ["Ms", "Fe"], None),
    "dolphin slash": ("up special", ["Ms"], "Ms"), "dancing blade": ("side special", ["Ms"], "Ms"),
    "shield breaker": ("neutral special", ["Ms"], "Ms"), 
    "turnip": ("down special", ["Pe"], "Pe"), "turnips": ("down special", ["Pe"], "Pe"),
    "turnip pull": ("down special", ["Pe"], "Pe"),
    "parasol": ("up special", ["Pe"], "Pe"), "peach bomber": ("side special", ["Pe"], "Pe"),
    "bomber": ("side special", ["Pe"], None), "toad": ("neutral special", ["Pe"], None),
    "pill": ("neutral special", ["Dr"], "Dr"), "pills": ("neutral special", ["Dr"], "Dr"),
    "fireball": ("neutral special", ["Mr", "Lg"], None), "fireballs": ("neutral special", ["Mr", "Lg"], None),
    "cape": ("side special", ["Mr", "Dr"], None), "tornado": ("down special", ["Mr", "Dr", "Lg"], None),
    "missile": ("side special", ["Ss"], "Ss"), "missiles": ("side special", ["Ss"], "Ss"),
    "charge shot": ("neutral special", ["Ss"], "Ss"), "screw attack": ("up special", ["Ss"], "Ss"),
    "bomb": ("down special", ["Ss", "Lk", "Cl"], None), "bombs": ("down special", ["Ss", "Lk", "Cl"], None),
    "thunder": ("down special", ["Pk", "Pc"], None), "thunder jolt": ("neutral special", ["Pk", "Pc"], None),
    "jolt": ("neutral special", ["Pk", "Pc"], None), "skull bash": ("side special", ["Pk", "Pc"], None),
    "quick attack": ("up special", ["Pk", "Pc"], None),
    "blizzard": ("down special", ["Pp"], "Pp"), "ice block": ("neutral special", ["Pp"], "Pp"),
    "ice blocks": ("neutral special", ["Pp"], "Pp"), "squall": ("side special", ["Pp"], "Pp"),
    "belay": ("up special", ["Pp"], "Pp"),
    "boomerang": ("side special", ["Lk", "Cl"], None), "arrow": ("neutral special", ["Lk", "Cl"], None),
    "arrows": ("neutral special", ["Lk", "Cl"], None), "spin attack": ("up special", ["Lk", "Cl"], None),
    "egg": ("up special", ["Ys"], None), "eggs": ("up special", ["Ys"], None),
    "egg lay": ("neutral special", ["Ys"], "Ys"), "egg roll": ("side special", ["Ys"], "Ys"),
    "pk fire": ("side special", ["Ns"], "Ns"), "pk thunder": ("up special", ["Ns"], "Ns"),
    "pk flash": ("neutral special", ["Ns"], "Ns"), "psi magnet": ("down special", ["Ns"], "Ns"),
    "shadow ball": ("neutral special", ["Mt"], "Mt"), "confusion": ("side special", ["Mt"], None),
    "teleport": ("up special", ["Mt", "Zd"], None), "disable": ("down special", ["Mt"], None),
    "dins fire": ("side special", ["Zd"], "Zd"), "din fire": ("side special", ["Zd"], "Zd"),
    "nayrus love": ("neutral special", ["Zd"], "Zd"), "farores wind": ("up special", ["Zd"], "Zd"),
    "giant punch": ("neutral special", ["Dk"], "Dk"), "headbutt": ("side special", ["Dk"], None),
    "hand slap": ("down special", ["Dk"], "Dk"), "spinning kong": ("up special", ["Dk"], "Dk"),
    "fire breath": ("neutral special", ["Kp"], None), 
    "koopa klaw": ("side special", ["Kp"], "Kp"), "klaw": ("side special", ["Kp"], "Kp"),
    "fortress": ("up special", ["Kp"], "Kp"), "bowser bomb": ("down special", ["Kp"], "Kp"),
    "flare blade": ("neutral special", ["Fe"], "Fe"), "double edge dance": ("side special", ["Fe"], "Fe"),
    "blazer": ("up special", ["Fe"], "Fe"),
    "chef": ("neutral special", ["Gw"], "Gw"), "judgment": ("side special", ["Gw"], "Gw"),
    "judgement": ("side special", ["Gw"], "Gw"), "hammer": ("side special", ["Gw", "Kb"], None),
    "bucket": ("down special", ["Gw"], "Gw"), "bacon": ("neutral special", ["Gw"], "Gw"),
    "inhale": ("neutral special", ["Kb"], "Kb"), "swallow": ("neutral special", ["Kb"], "Kb"),
    "final cutter": ("up special", ["Kb"], "Kb"), 
    "super jump punch": ("up special", ["Mr", "Dr", "Lg"], None), "green missile": ("side special", ["Lg"], "Lg"),
    "misfire": ("side special", ["Lg"], "Lg"),
}

# action-state topics -> the fragment of the decomp state name the states tool filters on
STATES = {
    "GuardSetOff": ["shield stun", "shieldstun", "shield hit", "blockstun"],
    "Guard": ["shield", "shielding", "shields", "guard", "block", "blocking"],
    "GuardOff": ["shield release", "shield drop animation", "dropping shield", "letting go of shield"],
    "Catch": ["grabbing", "grab animation"],
    "Capture": ["grabbed", "being grabbed", "held in a grab", "in a grab", "captured"],
    "Throw": ["throw", "throws", "throwing"],
    "Thrown": ["being thrown", "getting thrown", "thrown"],
    "Passive": ["tech", "techs", "teching", "tech in place", "tech roll", "tech away", "tech options"],
    "PassiveWall": ["wall tech", "walltech", "wall techs"],
    "PassiveCeil": ["ceiling tech", "ceiling techs"],
    "Down": ["missed tech", "knockdown", "knocked down", "lying on the ground", "lying down", "on the ground",
             "getup", "get up", "floor", "downed"],
    "DownAttack": ["getup attack", "get up attack"],
    "Cliff": ["ledge", "edge", "ledge options", "cliff", "hanging", "on the ledge"],
    "KneeBend": ["jumpsquat", "jump squat", "jump startup", "prejump"],
    "Jump": ["jump", "jumps", "jumping", "double jump"],
    "Landing": ["landing", "landing lag", "land"],
    "EscapeAir": ["air dodging", "airdodging"],
    "Escape": ["roll", "rolls", "rolling", "dodge", "dodges", "dodging"],
    "Dash": ["dash", "dashing", "dash dance"],
    "Run": ["run", "running"],
    "Walk": ["walk", "walking"],
    "Squat": ["crouch", "crouching", "squat", "ducking"],
    "Turn": ["turn", "turning", "turnaround", "pivot"],
    "Damage": ["hitstun", "hit stun", "damage", "getting hit", "tumble", "flinch", "knockback", "being hit"],
    "FallSpecial": ["special fall", "helpless", "freefall", "free fall", "helpless fall"],
    "Fall": ["fall", "falling"],
    "AttackAir": ["aerial", "aerials", "air attack", "air attacks"],
    "Attack": ["attack", "attacks", "attacking", "normals", "ground attacks"],
    "Special": ["special", "specials", "special move", "special moves", "b moves"],
    "Wait": ["standing", "idle", "wait", "neutral stance", "stand still"],
    "Rebound": ["rebound", "clank", "clang"],
    "Dead": ["death", "dying", "dead", "ko", "blast zone", "star ko"],
    "Furafura": ["shield break", "dizzy", "shield broken", "stunned"],
    "Ottotto": ["teeter", "teetering", "teeter animation"],
    "Appeal": ["taunt", "taunting", "taunts"],
    "Entry": ["entry", "entrance", "spawn"],
    "Rebirth": ["respawn", "respawning", "revival platform", "angel platform"],
    "Item": ["item", "items", "item throw"],
    "Swing": ["beam sword", "bat swing", "item swing"],
    "Pass": ["platform drop", "drop through", "dropping through a platform", "fall through platform"],
    "MissFoot": ["slip off", "sliding off", "slideoff"],
    "StopWall": ["wall bump", "bonk"],
}

# move -> state fragment (for "what state is fox's nair" and for replay counts of a move)
MOVE_STATE = {
    "jab": "Attack11", "jab 2": "Attack12", "jab 3": "Attack13", "forward tilt": "AttackS3", "up tilt": "AttackHi3",
    "down tilt": "AttackLw3", "forward smash": "AttackS4", "up smash": "AttackHi4", "down smash": "AttackLw4",
    "grab": "Catch", "dash attack": "AttackDash", "neutral special": "SpecialN", "side special": "SpecialS",
    "up special": "SpecialHi", "down special": "SpecialLw", "spot dodge": "EscapeN", "air dodge": "EscapeAir",
    "neutral air": "AttackAirN", "forward air": "AttackAirF", "back air": "AttackAirB", "up air": "AttackAirHi",
    "down air": "AttackAirLw", "forward throw": "ThrowF", "back throw": "ThrowB", "up throw": "ThrowHi",
    "down throw": "ThrowLw", "pummel": "CatchAttack", "ledge climb": "CliffClimb", "ledge attack": "CliffAttack",
    "ledge roll": "CliffEscape", "ledge jump": "CliffJump",
}

STAGES = {
    "FD": ["final destination", "fd", "final d"],
    "BF": ["battlefield", "bf", "battle field"],
    "YS": ["yoshi story", "yoshis story", "ys", "yoshis", "story"],
    "DL": ["dreamland", "dream land", "dl", "dl64"],
    "FoD": ["fountain of dreams", "fountain", "fod"],
    "PS": ["pokemon stadium", "stadium", "ps"],
}

SETS = {"mine": ["my games", "my replays", "my own games", "my own replays", "my matches", "my play", "mine",
                 "my sets", "my slippi replays", "compared to master", "compare to master", "compared with master",
                 "compare with master", "next to master"]}

_WORD = re.compile(r"\d+(?:\.\d+)?|[a-z]+\d*|%")
_PATH = re.compile(r"(?<![\w/])[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+")
_CAMEL = re.compile(r"\b(?:[A-Z][a-z]+\d*){2,}[A-Z0-9]?\b|\b[A-Z][a-z]+(?:[A-Z][a-z0-9]*)+\b")
# words difflib must not turn into a character or a move
_NO_FUZZY = {"match", "reach", "beach", "peace", "linked", "links", "marsh", "false", "shield", "shields", "sheet",
             "faster", "master", "first", "there", "their", "these", "those", "which", "where", "while", "other",
             "after", "about", "would", "could", "should", "throw", "throws", "smash", "attack", "attacks", "frame",
             "frames", "start", "stage", "state", "states", "ledge", "games", "times", "moves", "faces", "space",
             "spaced", "kills", "jumps", "mario", "samus", "yoshi", "zelda", "peach", "pichu", "kirby", "luigi",
             "safer", "roles", "fails", "combo", "combos", "punish", "punished", "option", "options", "happen",
             "happens", "replay", "replays", "damage", "percent", "second", "better", "follow", "people", "player",
             "players", "usually", "active", "action", "actions", "special", "specials", "aerial", "aerials",
             "ground", "crouch", "cancel", "landing", "hitbox", "hitboxes", "startup", "ending", "really", "shined",
             "marks", "focus", "folks", "docks", "notes", "noted", "pound", "pounds", "rolls", "falls", "walls"}


@dataclass
class Ent:
    kind: str      # CHAR MOVE STATE STAGE SET PCT DIST NUM FRAMES
    value: object
    text: str
    i: int         # token index
    n: int = 1     # tokens covered
    implied: bool = False
    me: bool = False   # the user's own character, read from "I" / "my" or from a move with no owner (nlu.bind_ents)


def words(text: str) -> list[str]:
    t = text.replace(chr(0x2019), "'").replace("`", "'")
    t = re.sub("'s" + chr(92) + "b", "", t)                # possessive: fox's -> fox
    t = t.lower().replace("&", " and ").replace("'", "")
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)           # "dr." "mr." and sentence ends, not 12.5
    return _WORD.findall(t.replace("-", " "))


def _norm(s: str) -> tuple[str, ...]:
    return tuple(words(s))


def _build() -> tuple[dict, int]:
    table: dict[tuple[str, ...], list] = {}

    def add(phrase, kind, value, extra=None):
        table.setdefault(_norm(phrase), []).append((kind, value, extra))

    for code, names in CHARS.items():
        for nm in names:
            add(nm, "CHAR", code)
    for mv, names in MOVES.items():
        add(mv, "MOVE", mv)
        for nm in names:
            add(nm, "MOVE", mv)
    for ph, (mv, chars, imply) in SPECIFIC.items():
        add(ph, "MOVE", mv, (chars, imply))
    for frag, names in STATES.items():
        for nm in names:
            add(nm, "STATE", frag)
    for st, names in STAGES.items():
        for nm in names:
            add(nm, "STAGE", st)
    for st, names in SETS.items():
        for nm in names:
            add(nm, "SET", st)
    return table, max(len(k) for k in table)


_TABLE, _MAXLEN = _build()
_PRIORITY = {"CHAR": 0, "MOVE": 1, "STAGE": 2, "SET": 3, "STATE": 4}
_SINGLE = {k[0]: v for k, v in _TABLE.items() if len(k) == 1 and len(k[0]) >= 5
           and any(e[0] in ("CHAR", "MOVE") for e in v)}


def find(text: str, main: str | None = None) -> tuple[list[str], list[Ent]]:
    """The question's tokens and its entities in order. Longest phrase first; a character beats a move beats a stage
    beats a state topic for the same words; character-specific slang ("rest", "knee") counts only for its character,
    or implies that character when the question names none. main = the user's own character: its slang counts
    without the character being named ("does rest kill fox" with Jigglypuff as the main)."""
    camel = {m.group(0).lower(): m.group(0) for m in _CAMEL.finditer(text)}
    toks = words(text)
    paths, at = {}, 0                   # "ranked/MARTH_master-master": a replay set's folder, never a character in it
    for m in _PATH.finditer(text):
        if "_" not in m.group(0) and not m.group(0).lower().startswith("ranked/"):
            continue                    # "up/down": words, not a folder
        w = words(m.group(0))
        for j in range(at, len(toks) - len(w) + 1):
            if w and toks[j:j + len(w)] == w:
                paths[j] = (len(w), m.group(0))
                at = j + len(w)
                break
    ents: list[Ent] = []
    cond: list[tuple[Ent, tuple]] = []
    i = 0
    while i < len(toks):
        hit = None
        if i in paths:
            n, raw = paths[i]
            ents.append(Ent("SET", raw, raw, i, n))
            i += n
            continue
        if toks[i] in camel and (toks[i],) not in _TABLE:
            ents.append(Ent("STATE", camel[toks[i]], toks[i], i))
            i += 1
            continue
        for n in range(min(_MAXLEN, len(toks) - i), 0, -1):
            cands = _TABLE.get(tuple(toks[i:i + n]))
            if cands:
                hit = (n, sorted(cands, key=lambda c: (_PRIORITY[c[0]], c[2] is not None)))
                break
        if hit is None and len(toks[i]) >= 3 and toks[i].endswith("s"):      # "foxs nair": fox's without the apostrophe
            base = [c for c in _TABLE.get((toks[i][:-1],), []) if c[0] == "CHAR"]
            if base:
                hit = (1, base)
        if hit is None and len(toks[i]) >= 5 and toks[i] not in _NO_FUZZY and not toks[i][0].isdigit():
            w = toks[i]                        # a typo: two neighbouring letters swapped ("fsamsh"), else a near match
            swaps = [w[:j] + w[j + 1] + w[j] + w[j + 2:] for j in range(len(w) - 1)]
            close = [x for x in swaps if x in _SINGLE][:1] or difflib.get_close_matches(w, _SINGLE, n=1, cutoff=0.86)
            if close:
                hit = (1, [c for c in _SINGLE[close[0]] if c[0] in ("CHAR", "MOVE") and c[2] is None])
                if not hit[1]:
                    hit = None
        if hit is None:
            if re.fullmatch(r"\d+(?:\.\d+)?", toks[i]):
                v = float(toks[i])
                v = int(v) if v.is_integer() else v
                nxt = toks[i + 1] if i + 1 < len(toks) else ""
                prev = toks[i - 1] if i else ""
                if nxt in ("%", "percent", "pct"):
                    ents.append(Ent("PCT", v, toks[i], i, 2))
                    i += 2
                    continue
                kind = ("FRAMES" if nxt in ("frame", "frames", "f") or prev in ("frame", "frames")
                        else "DIST" if nxt in ("units", "unit", "away", "apart") or prev in ("distance", "spacing")
                        else "NUM")
                ents.append(Ent(kind, v, toks[i], i))
            i += 1
            continue
        n, cands = hit
        if cands[0][0] == "CHAR" and i and toks[i - 1] in ("on", "at", "in"):
            stage = [c for c in cands if c[0] == "STAGE"]       # "on yoshis": the stage, not the character
            cands = stage or cands
        kind, value, extra = cands[0]
        e = Ent(kind, value, " ".join(toks[i:i + n]), i, n)
        if extra is not None:
            cond.append((e, extra))
        ents.append(e)
        i += n
    named = {e.value for e in ents if e.kind == "CHAR"}
    for e, (chars, imply) in cond:                      # character-specific slang
        if named & set(chars):
            continue
        if main and main in chars:
            ents.append(Ent("CHAR", main, e.text, e.i, 0, implied=True, me=True))
            named = named | {main}
            continue
        if not named and imply:
            ents.append(Ent("CHAR", imply, e.text, e.i, 0, implied=True))
        elif named or not chars:
            ents.remove(e)
    ents.sort(key=lambda e: (e.i, e.kind != "CHAR"))
    return toks, ents


_TAG = {"CHAR": "C", "MOVE": "M", "PCT": "P", "DIST": "D", "NUM": "N", "FRAMES": "N"}


def delex(text: str, main: str | None = None) -> str:
    toks, ents = find(text, main)
    at = {e.i: e for e in ents if e.kind in _TAG and e.n}
    out, i = [], 0
    while i < len(toks):
        e = at.get(i)
        if e:
            out.append(_TAG[e.kind])
            i += e.n
        else:
            out.append(toks[i])
            i += 1
    return " ".join(out)


def char_name(code: str) -> str:
    return CHARS.get(code, [code])[0]


def state_fragment(value: str) -> str:
    """A state topic, a move name or a literal state name -> the fragment the states tool filters on."""
    return MOVE_STATE.get(value, value)
