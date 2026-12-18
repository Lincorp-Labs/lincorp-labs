"""Shield episodes from the replay frame cache: every time a player's shield is hit, what hit it, how they left shield,
and who was hit first afterwards.

    from ssbm.replay import corpus as C, shield_episodes as SE
    recs = C.scan("ranked/SHEIK_master-master", SE.detect, char="Sk", vs=("Fc", "Dr"))   # one record per shield hit
    recs = C.scan("public", functools.partial(SE.detect, opts={"both": True}))            # every player as the shielder

Also the melee MCP tool `shield_episodes` (ssbm/replay/mcp_shield.py). Shield / frame-trap questions
("what hits my shield, how do I get out, who is hit first, what do master Sheiks do after the same move", "jumps out
of shield", "after a falling aerial into shine") share one detector, kept here once. Pure: numpy + ssbm.replay.corpus, no engine.

A shield block: consecutive frames in GuardOn / Guard / GuardSetOff / GuardReflect (GuardOff, the release, is not in
it). Each run of GuardSetOff (shield stun, hitlag included) inside a block is one HIT; a block with no hit is ignored.
  free      the first frame after the hit's last GuardSetOff frame (the first frame the shielder may act)
  move      the attacker's state on the stun's first frame, named: nair fair bair uair dair (AttackAir* / LandingAir*),
            jab, dash attack, ftilt utilt dtilt, fsmash usmash dsmash, specials by button (Fox / Falco down-B = shine,
            neutral-B = laser; Puff down-B = rest, ...); when the attacker is not attacking (a projectile that was already
            out, as a laser fired before he moved on) it is "projectile" (Fox / Falco: "laser", Doc: "pill", ...)
  prev_move the previous hit's move in the same block (None on the block's first hit): "dair" then "shine" = a falling
            aerial into shine on shield; gap = frames from the previous hit's free frame to this hit's stun
  exit      what the shielder did after this hit (delay = frames from `free` to the exit's first frame, 0 = on the first
            free frame):
              held: hit again   still in the same block when the next hit lands (delay = frames to it)
              held: grabbed / held: hit / held: shield break   taken out of shield by the opponent
              shield grab       Catch out of shield (a jump-cancelled grab included)
              jump <aerial>     KneeBend, then an aerial within 25 frames of leaving the ground (nair fair bair uair dair)
              wavedash          KneeBend, air dodge, LandingFallSpecial within 12 frames of the dodge (or straight to it)
              jump airdodge     an air dodge that did not land quickly
              jump special      another special in the air (its name in `follow`)
              jump empty        none of those within 25 frames
              up-B              up-B out of shield (straight from shield or jump-cancelled, aerial up-B right after jumping)
              up smash          jump-cancelled up smash (KneeBend -> AttackHi4)
              rest              Jigglypuff's Rest within the first states out of shield (straight or after the jump)
              roll in / roll away   EscapeF/B toward / away from the attacker's side (by where the roll moved her)
              spotdodge         EscapeN
              shield drop       Pass out of shield (through a platform), `then` = what followed in the air (an aerial,
                                airdodge, waveland, special, jump, land, fall)
              release           GuardOff, `then` = the first action after it (then_delay from the end of GuardOff);
                                a jump or spotdodge straight out of GuardOff (it interrupts the release) is classed
                                as that jump / spotdodge with via = "release" (delay counted to the jump itself)
              pushed off        airborne straight out of shield (slid off an edge)
  jump_dir  jumps / wavedashes: toward / away / up, by the shielder's x 12 frames after leaving KneeBend relative to the
            attacker (2 units either way; Puff drifts slowly, so her "up" includes slight drift)
  plat      on a platform when the hit landed (ground ids where players drop through platforms: PASSABLE below; FD none;
            other stages: y > 8)
  opp_busy  frames from the shielder's free frame to the attacker's first free frame after the stun began (negative =
            he was free first). Free = not in an attack, special, landing lag, grab, dodge or rebound state (being hit
            ends it too, so after a Rest OOS it is the frames until the Rest landed);
            his jump out of a shine counts from KneeBend (the shine itself counts as busy, so this is his commitment,
            not always his true frame advantage)
  race      within `within` frames (default 45) of `free`, who is hit first: "got hit" (the shielder: percent rose, or
            grabbed, or shield broken), "hit them", "trade" (same frame), "neither"; race_at = frames from `free`;
            dmg = damage of that first punish (until 60 frames pass without more, capped at 300), stock = it took a stock.
            Always from the shielder's side, whichever player the filters pin.
"""
from __future__ import annotations

import numpy as np

from . import corpus as C

STAGE_BY_ID = {2: "FoD", 3: "PS", 8: "YS", 28: "DL", 31: "BF", 32: "FD"}
# ground ids players dropped through (state Pass) in 400 public games, per stage: the passable platforms
PASSABLE = {2: {0, 1, 2}, 3: {35, 36}, 8: {1, 4, 5}, 28: {0, 1, 2}, 31: {2, 3, 4}, 32: set()}
GUARD = (178, 179, 181, 182)        # GuardOn, Guard, GuardSetOff, GuardReflect (common ids, the same for every fighter)
GUARD_OFF, STUN, KNEEBEND, PASS, ESCAPE_AIR, LFS = 180, 181, 24, 244, 236, 43
AERIAL = {"AttackAirN": "nair", "AttackAirF": "fair", "AttackAirB": "bair", "AttackAirHi": "uair", "AttackAirLw": "dair",
          "LandingAirN": "nair", "LandingAirF": "fair", "LandingAirB": "bair", "LandingAirHi": "uair", "LandingAirLw": "dair"}
GROUND = {"Attack11": "jab", "Attack12": "jab", "Attack13": "jab", "Attack100Start": "jab", "Attack100Loop": "jab",
          "Attack100End": "jab", "AttackDash": "dash attack", "AttackHi3": "utilt", "AttackLw3": "dtilt",
          "AttackHi4": "usmash", "AttackLw4": "dsmash"}
SPECIAL_NAMES = {("Fx", "Lw"): "shine", ("Fc", "Lw"): "shine", ("Fx", "N"): "laser", ("Fc", "N"): "laser",
                 ("Pr", "Lw"): "rest", ("Pr", "N"): "rollout", ("Pr", "S"): "pound", ("Pr", "Hi"): "sing",
                 ("Dr", "N"): "pill", ("Mr", "N"): "fireball", ("Sk", "N"): "needles", ("Ca", "S"): "raptor boost",
                 ("Ca", "Lw"): "falcon kick", ("Gn", "Lw"): "wizard foot", ("Ms", "N"): "shield breaker",
                 ("Ms", "S"): "dancing blade", ("Fe", "S"): "dancing blade", ("Pe", "Lw"): "turnip"}
PROJECTILE = {"Fx": "laser", "Fc": "laser", "Dr": "pill", "Mr": "fireball", "Sk": "needles", "Pe": "turnip",
              "Lk": "projectile", "Cl": "projectile", "Ss": "projectile", "Pk": "projectile", "Pc": "projectile",
              "Ns": "projectile", "Lg": "fireball", "Ys": "egg", "Kp": "flame", "Gw": "projectile", "Pp": "projectile"}
BUSY_PREFIX = ("Attack", "Special", "LandingAir", "LandingFallSpecial", "Catch", "Escape", "Rebound", "Throw", "Item",
               "Light", "Heavy", "Swing")       # the fighter's own commitment; being hit (Damage, Capture, ...) ends it
CAUGHT = (223, 224, 225, 226, 227, 228, 231, 232, 205, 206)   # Capture* (grabbed; not CaptureCut / Jump), ShieldBreakFly/Fall
WITHIN = 45


def _special(code: str, name: str) -> str | None:
    if not name.startswith("Special"):
        return None
    b = name[7:]
    b = b[3:] if b.startswith("Air") else b
    for k in ("Lw", "Hi", "N", "S"):
        if b.startswith(k):
            return SPECIAL_NAMES.get((code, k), {"Lw": "down-B", "Hi": "up-B", "N": "neutral-B", "S": "side-B"}[k])
    return "special"


def move_name(code: str, name: str) -> str:
    """A state name -> the move it belongs to (nair, jab, ftilt, shine, ...); None when it is not an attack."""
    if name in AERIAL:
        return AERIAL[name]
    if name in GROUND:
        return GROUND[name]
    if name.startswith("AttackS3"):
        return "ftilt"
    if name.startswith("AttackS4"):
        return "fsmash"
    return _special(code, name)


def _is_rest(code: str, name: str) -> bool:
    return code == "Pr" and name.startswith(("SpecialLw", "SpecialAirLw"))


def _is_upb(name: str) -> bool:
    return name.startswith(("SpecialHi", "SpecialAirHi"))


class _Names:
    """Per-fighter state id -> name, as a fast lookup."""
    def __init__(self, code: str):
        self.code = code
        self.d = C.state_names(code)

    def __call__(self, s) -> str:
        return self.d.get(int(s), str(int(s)))


def _seq(nm, st, i, n, k):
    """Collapsed state names from index i for k frames: [(name, first index)]."""
    out = []
    for j in range(i, min(n, i + k)):
        a = nm(st[j])
        if not out or out[-1][0] != a:
            out.append((a, j))
    return out


def _run_end(st, i, n, ids):
    j = i
    while j < n and int(st[j]) in ids:
        j += 1
    return j


def _dir(dx: float, toward: int) -> str:
    v = dx * toward
    return "toward" if v > 2 else "away" if v < -2 else "up"


def _after_air(nm, code, seq):
    """What followed a drop / jump in the air: (kind, follow)."""
    for k, (a, j) in enumerate(seq):
        if a.startswith(("Jump", "Fall", "KneeBend", "Pass")) or a == "FallAerial":
            continue
        if a in AERIAL and a.startswith("AttackAir"):
            return "aerial", AERIAL[a]
        if a == "EscapeAir":
            nxt = [b for b, jj in seq[k + 1:] if jj - j <= 12]
            return ("wavedash" if "LandingFallSpecial" in nxt else "airdodge"), None
        if a == "LandingFallSpecial":
            return "wavedash", None
        if _is_rest(code, a):
            return "rest", None
        if _is_upb(a):
            return "up-B", None
        if a.startswith("Special"):
            return "special", _special(code, a)
        if a.startswith("Landing"):
            return "land", None
        return "other", a
    return "none", None


_ACT = (("Catch", "grab"), ("KneeBend", "jump"), ("Guard", "shield"), ("Walk", "walk"), ("Dash", "dash"),
        ("Run", "dash"), ("Turn", "turn"), ("Squat", "crouch"), ("EscapeN", "spotdodge"), ("EscapeF", "roll"),
        ("EscapeB", "roll"), ("Damage", "got hit"), ("Capture", "got grabbed"), ("Pass", "platform drop"),
        ("Fall", "fall"), ("Landing", "land"), ("Jump", "jump"))


def _act(code: str, name: str) -> str:
    """A state the shielder entered after releasing shield -> a short action name."""
    m = move_name(code, name)
    if m:
        return m
    return next((v for k, v in _ACT if name.startswith(k)), name)


def detect(g, opts: dict | None = None) -> list[dict]:
    """Every shield hit in one game (corpus.Game), the focus player as the shielder (opts side 'attack': the focus is
    the attacker; opts both: each human in turn, for unfiltered scans). opts within: race window (frames)."""
    opts = opts or {}
    if g.me is None or g.opp is None:
        return []
    g.require()          # pre-2.0 games have no ground id or airborne field: corpus.scan counts them as skipped
    if opts.get("both"):
        pairs = [(g.me, g.opp), (g.opp, g.me)]
    elif opts.get("side") == "attack":
        pairs = [(g.opp, g.me)]
    else:
        pairs = [(g.me, g.opp)]
    out = []
    for p, o in pairs:
        out += _detect(g, p, o, int(opts.get("within", WITHIN)))
    return out


def _detect(g, p, o, within):
    st = g.post(p, "action_state").astype(np.int32)
    n = len(st)
    shield = np.isin(st, GUARD)
    if not (st == STUN).any():
        return []
    pc, oc = g.char(p), g.char(o)
    nm, onm = _Names(pc), _Names(oc)
    ost = g.post(o, "action_state").astype(np.int32)
    pct, opct = g.post(p, "percent").astype(np.float64), g.post(o, "percent").astype(np.float64)
    stk, ostk = g.post(p, "stocks"), g.post(o, "stocks")
    x, ox = g.post(p, "x").astype(np.float64), g.post(o, "x").astype(np.float64)
    y, oy = g.post(p, "y").astype(np.float64), g.post(o, "y").astype(np.float64)
    gid = g.post(p, "ground_id")
    oair = g.post(o, "airborne")
    shp = g.post(p, "shield")
    pas = PASSABLE.get(g.stage)
    stage = STAGE_BY_ID.get(g.stage, str(g.stage))
    i_min = max(0, -g.f0)
    # "hurt" marks: percent rose, or entered a grabbed / shield break state (shield hits never raise percent)
    def hurt_mask(states, pc_):
        d = np.diff(pc_, prepend=pc_[:1]) > 0.01
        cap = np.isin(states, CAUGHT)
        return d | (cap & ~np.concatenate(([False], cap[:-1])))
    hurt_me, hurt_opp = hurt_mask(st, pct), hurt_mask(ost, opct)
    obusy = np.array([onm(s).startswith(BUSY_PREFIX) for s in range(max(int(ost.max()) + 1, 400))])

    def chain(h, k):
        """Damage of the punish starting at frame k on the player whose percent is h."""
        e, end = min(n - 1, k + 300), k
        for j in range(k, e):
            if h[j + 1] > h[j] + 0.01:
                end = j + 1
            elif j - end > 60:
                break
        return round(float(h[end] - h[max(0, k - 1)]), 1)

    out = []
    blk_starts, blk_ends = C.starts(shield), C.ends(shield)
    for a, z in zip(blk_starts, blk_ends):
        a, b = int(a), int(z) + 1               # block [a, b); b = first frame out of shield
        if a < i_min or b >= n - 2:
            continue
        sm = st[a:b] == STUN
        if not sm.any():
            continue
        s0s = C.starts(sm) + a
        s1s = C.ends(sm) + a
        prev_move, prev_free = None, None
        for h, (s0, s1) in enumerate(zip(s0s.tolist(), s1s.tolist())):
            free = s1 + 1
            ms = onm(ost[s0])
            mv = move_name(oc, ms)
            if mv is None:
                mv = PROJECTILE.get(oc, "projectile")
            toward = 1 if ox[min(free, n - 1)] >= x[min(free, n - 1)] else -1
            rec = {"stage": stage, "char": pc, "opp": oc, "hit": h + 1, "hits": len(s0s), "move": mv, "move_state": ms,
                   "prev_move": prev_move, "gap": None if prev_free is None else s0 - prev_free,
                   "plat": bool(int(gid[s0]) in pas) if pas is not None else bool(y[s0] > 8),
                   "pct": round(float(pct[s0])), "shield": round(float(shp[min(free, n - 1)]), 1),
                   "dist": round(float(abs(x[min(free, n - 1)] - ox[min(free, n - 1)])), 1),
                   "opp_dy": round(float(oy[min(free, n - 1)] - y[min(free, n - 1)]), 1),
                   "opp_air": bool(oair[min(free, n - 1)])}
            jd = follow = then = then_delay = via = None
            if h + 1 < len(s0s):
                exit_, delay = "held: hit again", int(s0s[h + 1] - free)
            else:
                s = nm(st[b])
                if s == "GuardOff":            # GuardOff is interruptible by a jump or a spotdodge: those count as such
                    j = _run_end(st, b, n, {GUARD_OFF})
                    if j < n and nm(st[j]) in ("KneeBend", "EscapeN"):
                        via, b = "release", j
                        s = nm(st[b])
                delay = b - free
                if s == "KneeBend":
                    j = _run_end(st, b, n, {KNEEBEND})
                    first = nm(st[j]) if j < n else ""
                    seq = _seq(nm, st, j, n, 25)
                    jd = _dir(float(x[min(n - 1, j + 12)] - x[b]), toward)
                    if first.startswith("AttackHi4"):
                        exit_ = "up smash"
                    elif first.startswith("Catch"):
                        exit_ = "shield grab"
                    elif _is_upb(first):
                        exit_ = "up-B"
                    elif any(_is_rest(pc, q) for q, _ in seq[:3]):
                        exit_ = "rest"
                    else:
                        kind, follow = _after_air(nm, pc, seq)
                        exit_ = {"aerial": f"jump {follow}", "wavedash": "wavedash", "airdodge": "jump airdodge",
                                 "rest": "rest", "up-B": "up-B", "special": "jump special"}.get(kind, "jump empty")
                        if kind in ("land", "none", "other"):
                            follow = None
                    if not exit_.startswith(("jump", "wavedash")):
                        jd = None
                elif s.startswith("Catch"):
                    exit_ = "shield grab"
                elif s in ("EscapeF", "EscapeB"):
                    e = min(n - 1, b + 20)
                    exit_ = "roll in" if (x[e] - x[b]) * toward > 0 else "roll away"
                elif s == "EscapeN":
                    exit_ = "spotdodge"
                elif s == "Pass":
                    exit_ = "shield drop"
                    kind, f = _after_air(nm, pc, _seq(nm, st, b, n, 30))
                    then = {"aerial": f, "wavedash": "waveland", "special": f}.get(kind, kind)
                    if kind == "other":
                        then = _act(pc, f)
                elif s == "GuardOff":
                    exit_ = "release"
                    j = _run_end(st, b, n, {GUARD_OFF})
                    then = "stand"
                    for q, jj in _seq(nm, st, j, n, 30):
                        if q in ("Wait",):
                            continue
                        then = _act(pc, q)
                        then_delay = jj - j
                        break
                elif _is_upb(s):
                    exit_ = "up-B"
                elif _is_rest(pc, s):
                    exit_ = "rest"
                elif s.startswith("Capture"):
                    exit_ = "held: grabbed"
                elif s.startswith("ShieldBreak"):
                    exit_ = "held: shield break"
                elif s.startswith(("Damage", "Dead")):
                    exit_ = "held: hit"
                elif s.startswith(("Fall", "Ottotto", "MissFoot")) or s == "JumpF" or s == "JumpB":
                    exit_ = "pushed off"
                else:
                    exit_ = "other: " + s
            rec.update(exit=exit_, delay=int(delay), via=via, jump_dir=jd, follow=follow, then=then, then_delay=then_delay)
            # the attacker's first free frame since the stun began
            k = s0
            while k < n and k < s0 + 120 and obusy[ost[k]]:
                k += 1
            rec["opp_busy"] = int(k - free)
            e = min(n, free + within + 1)
            hm = np.nonzero(hurt_me[free:e])[0]
            ho = np.nonzero(hurt_opp[free:e])[0]
            a1 = int(hm[0]) if len(hm) else None
            b1 = int(ho[0]) if len(ho) else None
            if a1 is None and b1 is None:
                race, at = "neither", None
            elif b1 is None or (a1 is not None and a1 < b1):
                race, at = "got hit", a1
            elif a1 is None or b1 < a1:
                race, at = "hit them", b1
            else:
                race, at = "trade", a1
            rec.update(race=race, race_at=at)
            if race in ("got hit", "trade"):
                k = free + at
                rec["dmg"] = chain(pct, k)
                rec["stock"] = bool(stk[min(n - 1, k + 300)] < stk[k - 1]) if k > 0 else False
            elif race == "hit them":
                k = free + at
                rec["dmg"] = chain(opct, k)
                rec["stock"] = bool(ostk[min(n - 1, k + 300)] < ostk[k - 1]) if k > 0 else False
            rec.update(_game=g.path.replace("\\", "/").rsplit("/", 1)[-1], _clock=g.clock(s0), _frame=int(g.frame(s0)),
                       _port=int(p))
            out.append(rec)
            prev_move, prev_free = mv, free
    return out
