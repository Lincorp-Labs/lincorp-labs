"""A question in player language -> one prepared call (an intent of ssbm.app.intents with its slots filled).

    route("can shiek shield grab fox's upsmash")  ->  Routed(intent="scene_oos", args={"attacker": "Fx", "move": "up smash",
                                                             "defender": "Sk", "punish": "grab"}, how="fallback")

Two layers, both prewritten here:
  - the seed library (seeds.json: question -> intent + slots, a few hundred, in player wording). The question's nearest
    seeds are found on the delexicalized text (characters, moves and numbers replaced by type tags);
  - the fallback: the nearest seeds vote for the intent, and the best seed's slots are refilled from the question's
    own entities, bound by ownership ("fox's upsmash") and by cue words ("cc", "shield", "oos"), else by order.
    Numbers, the replay set and the target's posture are read by rule (rules()).

The user's own character (MAIN, set_main): "I" / "my" / "me", and a move nobody owns in a question that names at
most one character, are that character (bind_ents). The seeds are written by a Jigglypuff player (SEED_MAIN); their
slots are stored as positions among the question's characters, so they serve any main.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import intents as I
from . import lexicon as L

HERE = Path(__file__).resolve().parent
MODEL_SLOTS = ("CHAR", "MOVE", "TOPIC")          # slots bound from the question's entities; the rest is read by rule
K_EXAMPLES = 4                                   # nearest seeds kept with a routing (Routed.near)
SEED_MAIN = "Pr"                                 # whose "I" the seed library's questions are
MAIN: str | None = None                          # the user's own character (None = "I" names nobody)
ME_WORDS = {"i", "my", "me", "im", "ive", "myself"}


def set_main(code: str | None) -> None:
    global MAIN
    MAIN = code if code in L.CHARS else None


@dataclass
class Seed:
    q: str
    intent: str
    args: dict
    grams: Counter
    ents: list
    refs: dict           # slot -> (entity kind, index among the question's entities of that kind) | ("CONST", value)
    sig: tuple           # (characters, moves) in the question


@dataclass
class Routed:
    intent: str
    args: dict
    how: str                      # fallback | exact
    score: float = 0.0            # similarity of the nearest seed
    near: list = field(default_factory=list)
    missing: list = field(default_factory=list)   # required slots the question did not give
    note: str = ""


_TAGS = {"C", "M", "P", "D", "N"}


def _stem(w: str) -> str:
    if w in _TAGS or len(w) <= 3:
        return w
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3 and not w.endswith("ss"):
            return w[:-len(suf)]
    return w


_FUNC = set("a an and are as at be by can could do does did for from had has have how i if in is it its me my of on or "
            "our that the their there these this to was we what whats when where which who why with would you your "
            "any some C M P D N".split())


def _grams(delexed: str) -> Counter:
    """Features of a delexicalized sentence: stemmed words, word pairs that hold at least one content word, and
    4-letter word starts (so "installed" and "installation", "example" and "examples" meet)."""
    raw = delexed.split()
    t = [_stem(w) for w in raw]
    pairs = [a + "_" + b for (a, ra), (b, rb) in zip(zip(t, raw), zip(t[1:], raw[1:])) if not (ra in _FUNC and rb in _FUNC)]
    return Counter(t + pairs + ["^" + w[:4] for w in t if len(w) >= 5])


def _kinds(ents: list, kind: str) -> list:
    if kind == "TOPIC":
        return [e for e in ents if e.kind in ("STATE", "MOVE")]
    return [e for e in ents if e.kind == kind]


def _value(e, kind: str):
    return L.state_fragment(e.value) if kind == "TOPIC" else e.value


def _refs(intent: str, args: dict, ents: list) -> dict:
    out = {}
    used = defaultdict(set)
    for s in I.INTENTS[intent].slots:
        if s.name not in args:
            continue
        v = args[s.name]
        hit = None
        for kind in ((s.kind,) if s.kind in MODEL_SLOTS else (s.kind, "NUM")):
            for n, e in enumerate(_kinds(ents, kind)):
                if _value(e, kind) == v and n not in used[kind]:
                    hit = (kind, n)
                    used[kind].add(n)
                    break
            if hit:
                break
        out[s.name] = hit or ("CONST", v)
    return out


class Library:
    def __init__(self, path: Path | None = None):
        raw = json.loads((path or HERE / "seeds.json").read_text(encoding="utf-8"))
        self.seeds: list[Seed] = []
        df: Counter = Counter()
        for q, intent, args in raw:
            if intent not in I.INTENTS:
                raise ValueError(f"seed {q!r}: unknown intent {intent}")
            toks, ents = L.find(q, SEED_MAIN)
            g = _grams(L.delex(q, SEED_MAIN))
            df.update(set(g))
            bents = bind_ents(toks, ents, SEED_MAIN)
            self.seeds.append(Seed(q, intent, args, g, bents, _refs(intent, args, bents),
                                   (sum(e.kind == "CHAR" for e in ents), sum(e.kind == "MOVE" for e in ents))))
        n = len(self.seeds)
        self.idf = {t: math.log(1 + n / c) for t, c in df.items()}
        self.unseen = math.log(1 + n)
        self.norm = [self._norm(s.grams) for s in self.seeds]

    def _norm(self, g: Counter) -> float:
        return math.sqrt(sum((c * self.idf.get(t, self.unseen)) ** 2 for t, c in g.items())) or 1.0

    def rank(self, question: str, ents: list) -> list[tuple[float, Seed]]:
        g = _grams(L.delex(question, MAIN))
        qn = self._norm(g)
        sig = (sum(e.kind == "CHAR" for e in ents), sum(e.kind == "MOVE" for e in ents))
        out = []
        for s, sn in zip(self.seeds, self.norm):
            dot = sum(c * s.grams[t] * self.idf.get(t, self.unseen) ** 2 for t, c in g.items() if t in s.grams)
            sim = dot / (qn * sn)
            sim *= max(0.2, 1 - 0.18 * abs(sig[0] - s.sig[0]) - 0.22 * abs(sig[1] - s.sig[1]))
            out.append((sim, s))
        out.sort(key=lambda x: -x[0])
        return out


_LIB: Library | None = None


def library() -> Library:
    global _LIB
    if _LIB is None:
        _LIB = Library()
    return _LIB


# ---- binding: which character / move plays which role ----------------------------------------------------------------
_CUE = {"cc", "ccs", "ccing", "crouch", "crouches", "crouching", "cancel", "cancels", "cancelled", "canceled",
        "cancelling", "canceling", "asdi", "shield", "shields", "shielding", "shieldgrab", "oos", "drop", "drops",
        "sdrop", "shielddrop", "dropping"}
CC_WORDS = {"cc", "ccs", "ccing", "ccd", "crouch", "crouches", "crouching", "crouched", "asdi"}
OOS_WORDS = {"shield", "shields", "shielding", "shielded", "shieldgrab", "shieldgrabs", "shieldgrabbable", "oos",
             "block", "blocks", "blocking", "blocked"}
STATE_WORDS = {"state", "states", "id", "ids", "action", "internal", "number", "numbers"}
PLAT_WORDS = {"plat", "plats", "platform", "platforms"}
KILL_WORDS = {"kill", "kills", "killing", "killed", "ko", "kos", "koed", "die", "dies", "dying", "dead", "death",
              "survive", "survives", "survival", "live", "lives", "living"}
HOWTO_WORDS = {"tips", "tip", "advice", "matchup", "matchups", "gameplan", "strategy", "strats", "setups", "setup",
               "combos", "combo", "edgeguard", "edgeguarding", "recover", "recovery"}
LEDGEDASH_WORDS = {"ledgedash", "ledgedashes", "ledgedashing", "galint"}
EDGE_WORDS = {"edgeguard", "edgeguards", "edgeguarding", "edgeguarded", "gimp", "gimps", "gimping", "gimped",
              "recovery", "recoveries", "recovering", "recover", "recovers", "firefox", "firebird", "offstage",
              "ledgehop", "ledgehopped", "ledgehopping", "ledgehops"}
START_LEDGE = {"ledge", "ledgehop", "ledgehops", "ledgehopped", "ledgehopping", "plank", "planking"}
START_AIR = {"offstage", "midair"}
REPLAY_WORDS = {"replay", "replays", "games", "matches", "players", "player", "real", "actual", "actually", "usually",
                "often", "common", "commonly", "habit", "habits", "statistically", "stats", "people", "typically",
                "frequently", "tend", "tends", "tendencies", "rate", "rates", "popular", "tournament", "tournaments",
                "sets", "pros", "top"}


def _owner(ents: list, toks: list) -> dict:
    """move entity index -> the character entity that owns it: the character named right before the move ("fox's
    upsmash", "fox up smash"), or right after it with "of / from / by" between ("the jab of falcon")."""
    chars = [e for e in ents if e.kind == "CHAR" and e.n]
    own = {}
    for m in (e for e in ents if e.kind == "MOVE"):
        for c in chars:
            if c.i + c.n == m.i:
                own[m.i] = c
            elif m.i + m.n + 1 == c.i and toks[m.i + m.n] in ("of", "from", "by"):
                own.setdefault(m.i, c)
        if m.i not in own:
            imp = [e for e in ents if e.kind == "CHAR" and e.implied and e.i == m.i]
            if imp:
                own[m.i] = imp[0]
    return own


def bind_ents(toks: list, ents: list, main: str | None) -> list:
    """The entities with the user's own character added where the question means it: at "I" / "my" / "me", else as
    the owner of a move nobody owns (the one that is not a cued answer, when there is a choice), else, when the
    question names no character at all, in front. Nothing is added when the question names two characters, names
    the main itself, or says who the speaker plays ("as fox", "playing marth")."""
    if not main:
        return ents
    named = [e for e in ents if e.kind == "CHAR"]
    codes = {e.value for e in named}
    if main in codes or len(codes) >= 2:
        return ents
    if any(e.n and e.i and toks[e.i - 1] in ("as", "playing") for e in named):
        return ents
    covered = {j for e in ents for j in range(e.i, e.i + e.n)}
    me = [j for j, t in enumerate(toks) if t in ME_WORDS and j not in covered]
    if me:
        new = L.Ent("CHAR", main, toks[me[0]], me[0], 1, me=True)
    else:
        own = _owner(ents, toks)
        free = [m for m in ents if m.kind == "MOVE" and m.i not in own]
        if free:
            m = next((x for x in free if not _cued(x, toks, False)), free[0])
            new = L.Ent("CHAR", main, m.text, m.i, 0, implied=True, me=True)
        elif not named:
            new = L.Ent("CHAR", main, "", -1, 0, implied=True, me=True)
        else:
            return ents
    return sorted(ents + [new], key=lambda e: (e.i, e.kind != "CHAR"))


def _cued(m, toks: list, owned: bool, ents: list = ()) -> bool:
    """The move is the defender's answer: "cc grab", "shield grab", "crouch cancel into dsmash" (a cue right before
    it, unless a character owns it: in "crouch cancels marth's ftilt" the ftilt is what gets cancelled), or "nair
    oos", "up b out of shield" (a cue right after it, also past the character it hits: "rest fox out of shield")."""
    j = m.i + m.n
    hit = next((e for e in ents if e.kind == "CHAR" and e.i == j), None)
    after = toks[j:j + 3]
    if hit:
        past = toks[j + hit.n:j + hit.n + 3]
        if past[:1] == ["oos"] or past[:3] == ["out", "of", "shield"]:
            return True
    if after[:1] == ["oos"] or after[:3] == ["out", "of", "shield"] or after[:2] == ["out", "of"]:
        return True
    if owned:
        return False
    before = toks[max(0, m.i - 3):m.i]
    return bool(set(before[-2:]) & _CUE) or (len(before) == 3 and before[0] in _CUE and before[1] in ("into", "and", "then", "to"))


def bind_pair(intent: str, ents: list, toks: list) -> dict | None:
    """Roles for the two-character scenes from the sentence itself, when it is clear: the attacked move is the one a
    character owns ("fox's jab"), the punish is the move next to a cue word (cc / shield / oos / out of shield)."""
    chars = [e for e in ents if e.kind == "CHAR"]
    moves = [e for e in ents if e.kind == "MOVE"]
    codes = list(dict.fromkeys(c.value for c in chars))
    if len(codes) != 2 or len(moves) != 2:
        return None
    own = _owner(ents, toks)
    if intent in ("scene_cc", "scene_oos", "plat_drop"):
        said = {i for i, c in own.items() if c.n}        # owned in so many words ("fox's jab", "my bair")
        cue = [m for m in moves if _cued(m, toks, m.i in said, ents)]
        owned = [m for m in moves if m.i in said]
        a, b = moves
        if a.i in own and b.i in said and own[b.i].i == a.i + a.n and own[a.i].value != own[b.i].value:
            cue = [a]                                    # "can i rest falco's fsmash oos": the first move is the verb
        if len(cue) == 1:
            punish = cue[0]
        elif len(owned) == 1:
            punish = next(m for m in moves if m is not owned[0])
        else:
            return None
        attack = next(m for m in moves if m is not punish)
        if attack.i in own:
            attacker = own[attack.i].value
        elif punish.i in own:
            attacker = next(c for c in codes if c != own[punish.i].value)
        else:                                  # "can sheik shield grab ...": the character before the punish defends
            before = [c for c in chars if c.i < punish.i and c.n]
            if not before:
                return None
            attacker = next(c for c in codes if c != before[-1].value)
        return {"attacker": attacker, "move": attack.value, "defender": next(c for c in codes if c != attacker),
                "punish": punish.value}
    if intent == "scene_trade":
        if len(own) != 2 or own[moves[0].i].value == own[moves[1].i].value:
            return None
        return {"attacker": own[moves[0].i].value, "move": moves[0].value, "defender": own[moves[1].i].value,
                "move2": moves[1].value}
    return None


def allowed(intent: str, toks: list, ents: list) -> bool:
    """Intents that need their cue word: a crouch-cancel scene says cc / crouch / asdi, an out-of-shield scene says
    shield / oos / block. The setup check never takes a question that names replays, a move or ledgedashes."""
    w = set(toks)
    if intent == "scene_cc":
        return bool(w & CC_WORDS)
    if intent == "scene_oos":
        return bool(w & OOS_WORDS)
    if intent == "states":
        return bool(w & STATE_WORDS) or any(e.kind == "STATE" and e.value not in L.STATES for e in ents)
    if intent == "plat_drop":
        return bool(w & PLAT_WORDS)
    if intent == "scene_kill":
        return bool(w & KILL_WORDS)
    if intent in ("ledgedash", "replay_ledgedash"):
        return bool(w & LEDGEDASH_WORDS) or ("ledge" in w and "dash" in w)
    if intent == "edgeguard":
        return bool(w & EDGE_WORDS)
    if intent == "doctor":          # "check my replays" is about games, not the install ("check my setup")
        return not (w & LEDGEDASH_WORDS or any(e.kind in ("SET", "MOVE") for e in ents))
    return True


def default_intent(ents: list) -> str:
    """What a question means when no seed is close: a character and a move is a frame data question, a character
    alone asks about the character, anything else goes to the notes."""
    chars = {e.value for e in ents if e.kind == "CHAR"}
    moves = [e for e in ents if e.kind == "MOVE"]
    if len(chars) == 1 and len(moves) == 1:
        return "frame_data"
    if len(chars) == 1 and not moves:
        return "move_list"
    return "lookup"


def weight(intent: str, toks: list, ents: list) -> float:
    """How much an intent's vote counts for this question: replay intents lean on words about real play ("players",
    "usually", "in replays", a plural like "marths"); intents with more move or character slots than the question
    has entities count less."""
    w = 1.0
    if intent.startswith("replay_") and intent != "replay_sets":
        plural = any(e.kind == "CHAR" and e.n and e.text.endswith("s") and not L.char_name(e.value).lower().endswith("s")
                     for e in ents)
        mine = any(e.kind == "SET" for e in ents)
        w *= 1.6 if (set(toks) & REPLAY_WORDS or plural or mine) else 0.3
    howto = intent == "lookup" and (set(toks) & HOWTO_WORDS or toks[:3] == ["what", "should", "i"]
                                    or toks[:2] in (["how", "do"], ["how", "should"], ["how", "to"]))
    if howto:
        w *= 1.5                                    # advice and technique questions belong to the notes
    it = I.INTENTS[intent]
    for kind in ("CHAR", "MOVE"):
        need = sum(s.kind == kind and s.required for s in it.slots)
        have = len({e.value for e in ents if e.kind == kind})
        if have < need:
            w *= 0.6
    slots = sum(s.kind == "MOVE" for s in it.slots) + sum(s.kind == "TOPIC" for s in it.slots)
    extra = sum(e.kind == "MOVE" for e in ents) - slots
    if intent == "edgeguard":                       # the victim's recovery move ("fox's firefox") is no extra move
        extra -= sum(e.kind == "MOVE" and e.value == "up special" for e in ents)
    if extra > 0 and not howto:                     # a move the intent has no place for
        w *= 0.5 ** extra
    return w


def _bind_seed(seed: Seed, ents: list) -> tuple[dict, list]:
    """The seed's slots refilled from this question's entities by position; (args, missing required slots)."""
    args, missing = {}, []
    for s in I.INTENTS[seed.intent].slots:
        if s.kind not in MODEL_SLOTS:
            continue
        ref = seed.refs.get(s.name)
        if ref is None:
            continue
        kind, n = ref
        if kind == "CONST":
            if s.kind == "TOPIC" and not _kinds(ents, "TOPIC"):
                args[s.name] = n
            continue
        have = _kinds(ents, kind)
        if n < len(have):
            args[s.name] = _value(have[n], kind)
        elif s.required:
            missing.append(s.name)
    return args, missing


def rules(intent: str, args: dict, question: str, toks: list, ents: list, sets: list | None) -> dict:
    """What is always read by rule: numbers (percent, distance), the replay set, the target's posture, an unused
    second character as the opponent, the owner of a single move, and two different characters in two roles."""
    it = I.INTENTS[intent]
    names = {s.name: s for s in it.slots}
    out = {k: v for k, v in args.items() if k in names and v is not None}
    pct = [e.value for e in ents if e.kind == "PCT"]
    dist = [e.value for e in ents if e.kind == "DIST"]
    num = [e for e in ents if e.kind == "NUM"]
    for e in num:                                   # a bare number: "at 80" is a percent, "from 20" a distance
        prev = toks[e.i - 1] if e.i else ""
        if "distance" not in names or (prev == "at" and "percent" in names and not pct):
            pct.append(e.value)
        else:
            dist.append(e.value)
    if "percent" in names and pct:
        out["percent"] = pct[0]
    if "distance" in names and dist:
        out["distance"] = dist[0]
    if "set" in names:
        known = {s.lower(): s for s in (sets or [])}
        named = [known.get(str(e.value).lower(), e.value) for e in ents if e.kind == "SET"]
        low = " ".join(toks)
        named += [s for s in (sets or []) if s != "mine" and re.search(r"\b" + re.escape(s.lower()) + r"\b", low)]
        if named:
            out["set"] = named[0]
        else:
            out.pop("set", None)
    if "stage" in names:
        st = [e.value for e in ents if e.kind == "STAGE"]
        out.pop("stage", None)
        if st:
            out["stage"] = st[0]
    if "platform" in names:
        w = set(toks)
        out.pop("platform", None)
        if "top" in w:
            out["platform"] = "top"
        elif "right" in w:
            out["platform"] = "right"
        elif w & {"left", "side"}:
            out["platform"] = "left"
    topics = [s.name for s in it.slots if s.kind == "TOPIC"]
    states_named = [e.value for e in ents if e.kind == "STATE"]
    if topics and states_named and not out.get(topics[0]):
        out[topics[0]] = states_named[0]            # "falcon's ledge states": the topic the question names
    if "start" in names:
        w = set(toks)
        out.pop("start", None)
        if w & START_LEDGE:
            out["start"] = "ledge"
        elif w & START_AIR:
            out["start"] = "air"
    if intent == "edgeguard" and out.get("move") == "up special":
        other = [e.value for e in ents if e.kind == "MOVE" and e.value != "up special"]
        if other:                                   # "bair fox's firefox": the up special is the victim's recovery
            out["move"] = other[0]
    if "posture" in names:
        w = set(toks)
        out.pop("posture", None)
        if w & {"crouch", "crouching", "crouched", "ducking", "crouches", "duck", "ducks", "ducked"}:
            out["posture"] = "crouch"
        elif w & {"shield", "shielding", "shielded", "shields", "blocking"}:
            out["posture"] = "shield"
    codes = list(dict.fromkeys(e.value for e in ents if e.kind == "CHAR"))
    cslots = [s.name for s in it.slots if s.kind == "CHAR"]
    mslots = [s.name for s in it.slots if s.kind == "MOVE"]
    moves = [e for e in ents if e.kind == "MOVE"]
    if cslots and len(mslots) == 1 and len(moves) == 1:      # "fox's nair": the move's owner has the first role
        own = _owner(ents, toks).get(moves[0].i)
        if own is not None:
            out[cslots[0]] = own.value
            out[mslots[0]] = moves[0].value
            if len(cslots) == 2 and out.get(cslots[1]) == own.value:
                out.pop(cslots[1])
    if len(cslots) == 1 and len(codes) == 1 and not out.get(cslots[0]):
        out[cslots[0]] = codes[0]                            # one character named, one character slot
    others = list(dict.fromkeys(e.value for e in ents if e.kind == "CHAR" and not e.me))
    if len(cslots) == 1 and len(others) == 1 and len(codes) == 2:
        # one slot, a named character and the user's own: the named one ("how long is falco stuck after a missed
        # grab", "with fox, how long am i invincible"), unless the move is said to be the user's ("my bair")
        own = _owner(ents, toks).get(moves[0].i) if len(moves) == 1 else None
        if not (own is not None and own.me and not own.implied):
            out[cslots[0]] = others[0]
    if len(cslots) == 2 and len(codes) == 2:                 # two characters named: two different roles
        a, b = out.get(cslots[0]), out.get(cslots[1])
        if a and (b is None or b == a):
            out[cslots[1]] = next(c for c in codes if c != a)
        elif b and a is None:
            out[cslots[0]] = next(c for c in codes if c != b)
    return out


def _finish(intent: str, args: dict, question: str, toks: list, ents: list, sets, how: str, score: float,
            near: list, note: str = "") -> Routed:
    args = rules(intent, args, question, toks, ents, sets)
    missing = [s.name for s in I.INTENTS[intent].slots
               if s.required and s.kind != "TEXT" and args.get(s.name) in (None, "")]
    kinds = {s.name: s.kind for s in I.INTENTS[intent].slots}
    open_chars = [m for m in missing if kinds[m] == "CHAR"]
    # a ditto ("when does marth's fsmash kill me" from a Marth main): the main is named, and "me" is the other role
    covered = {j for e in ents for j in range(e.i, e.i + e.n)}
    ditto = any(t in ME_WORDS and j not in covered for j, t in enumerate(toks))
    if MAIN and len(open_chars) == 1 and (MAIN not in args.values() or ditto):
        args[open_chars[0]] = MAIN                           # the one role nobody was named for is the user's own
        missing.remove(open_chars[0])
    return Routed(intent, args, how, score, near, missing, note)


# ---- the fallback ---------------------------------------------------------------------------------------------------
def fallback(question: str, sets: list | None = None, ranked=None, found=None) -> Routed:
    if found is None:
        toks, ents = L.find(question, MAIN)
        ranked = ranked or library().rank(question, ents)
        ents = bind_ents(toks, ents, MAIN)
    else:
        toks, ents = found
    near = [s for _, s in ranked[:K_EXAMPLES]]
    best = ranked[0][0] if ranked else 0.0
    if best < 0.12:
        d = default_intent(ents)
        args = {"char": next(e.value for e in ents if e.kind == "CHAR")} if d != "lookup" else {}
        if d == "frame_data":
            args["move"] = next(e.value for e in ents if e.kind == "MOVE")
        return _finish(d, args, question, toks, ents, sets, "fallback", best, near,
                       "" if d != "lookup" else "nothing prepared is close to this question; searching the notes")
    votes: dict = defaultdict(float)
    voters = 0
    for sim, s in ranked[:40]:                 # the 8 nearest seeds whose intent this question may mean
        if allowed(s.intent, toks, ents):
            votes[s.intent] += sim ** 3 * weight(s.intent, toks, ents)
            voters += 1
            if voters == 8:
                break
    order = sorted(votes, key=lambda k: (not feasible(k, toks, ents), -votes[k]))   # intents the question can fill first
    top = ranked[0][1].intent if ranked and ranked[0][0] >= 0.85 else None
    if top in votes and top != order[0]:
        order.remove(top)                      # all but a seed's own words although a slot is open ("sdrop rest vs
        order.insert(0, top)                   # marth on bf side plat": no move named): that intent, the app asks
    else:
        top = None
    partial = None
    for intent in order:
        cands = [(sim, s) for sim, s in ranked[:60] if s.intent == intent]
        pair = bind_pair(intent, ents, toks)
        if pair:
            return _finish(intent, pair, question, toks, ents, sets, "fallback", cands[0][0], near)
        tries = [(_bind_seed(s, ents), sim) for sim, s in cands]
        full = [t for t in tries if not t[0][1]]
        if full:
            (args, _), sim = full[0]
            return _finish(intent, args, question, toks, ents, sets, "fallback", sim, near)
        if partial is None and tries:
            partial = (intent, tries[0])
            if intent == top:
                break
    if partial:                                # the question leaves a slot open: the app asks for it
        intent, ((args, _), sim) = partial
        return _finish(intent, args, question, toks, ents, sets, "fallback", sim, near)
    return _finish("lookup", {}, question, toks, ents, sets, "fallback", best, near,
                   "nothing prepared fits this question; searching the notes")


# ---- routing --------------------------------------------------------------------------------------------------
def feasible(intent: str, toks: list, ents: list) -> bool:
    """The question has what the intent needs: its cue word (allowed) and at least as many characters and moves as
    the intent has required slots for them."""
    if not allowed(intent, toks, ents):
        return False
    it = I.INTENTS[intent]
    chars = {e.value for e in ents if e.kind == "CHAR"}
    moves = [e for e in ents if e.kind == "MOVE"]
    return (sum(s.kind == "CHAR" and s.required for s in it.slots) <= len(chars)
            and sum(s.kind == "MOVE" and s.required for s in it.slots) <= len(moves))


def route(question: str, sets: list | None = None) -> Routed:
    """The question's intent and slots, by the seed library and the rules (fallback)."""
    toks, ents = L.find(question, MAIN)
    ranked = library().rank(question, ents)
    return fallback(question, sets, ranked, (toks, bind_ents(toks, ents, MAIN)))
