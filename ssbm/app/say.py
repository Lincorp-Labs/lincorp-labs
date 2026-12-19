"""Tool results in plain English: short sentences and small tables for the terminal.

    say(intent, args, result) -> str      # result = what ssbm.mcp.tools returned for the intent's call

Frames are counted the way the tools count them: in frame data, frame 1 is the press; in engine scenes, frame 0 is
the first frame after the fighters are placed. Numbers are the engine's own; where a number comes from a rule
instead (the L-cancel halving), the text says so.
"""
from __future__ import annotations

import contextvars
import json
import re

from . import intents as I
from . import lexicon as L

STATE_WORDS = [
    ("Wait", "standing"), ("SquatWait", "crouching"), ("Squat", "crouching"), ("GuardSetOff", "shield stun"),
    ("GuardOn", "shield coming up"), ("GuardOff", "shield dropping"), ("Guard", "shielding"),
    ("CatchWait", "holding the opponent"), ("CatchPull", "pulling the opponent in"), ("CatchCut", "grab broken"),
    ("CatchAttack", "pummel"), ("Catch", "grab"), ("CaptureWait", "held in the grab"), ("CaptureJump", "broke free"),
    ("CaptureCut", "broke free"), ("Capture", "grabbed"), ("ThrowF", "forward throw"), ("ThrowB", "back throw"),
    ("ThrowHi", "up throw"), ("ThrowLw", "down throw"), ("Thrown", "being thrown"), ("KneeBend", "jumpsquat"),
    ("JumpAerial", "double jump"), ("Jump", "jump"), ("FallSpecial", "helpless fall"), ("Fall", "falling"),
    ("LandingAir", "aerial landing lag"), ("LandingFallSpecial", "landing lag"), ("Landing", "landing"),
    ("DamageFly", "launched"), ("DamageFall", "tumbling"), ("Damage", "hit, flinching"),
    ("DownBoundU", "missed tech, face up"), ("DownBoundD", "missed tech, face down"),
    ("DownBound", "hits the floor (no tech)"), ("DownWait", "lying on the floor"), ("DownStand", "getting up"),
    ("DownAttack", "getup attack"), ("Down", "on the floor"), ("PassiveStandF", "tech roll forward"),
    ("PassiveStandB", "tech roll back"), ("PassiveWall", "wall tech"), ("PassiveCeil", "ceiling tech"),
    ("Passive", "tech in place"), ("Attack11", "jab"), ("Attack12", "jab 2"), ("Attack13", "jab 3"),
    ("AttackDash", "dash attack"), ("AttackS3", "forward tilt"), ("AttackHi3", "up tilt"), ("AttackLw3", "down tilt"),
    ("AttackS4", "forward smash"), ("AttackHi4", "up smash"), ("AttackLw4", "down smash"),
    ("AttackAirN", "neutral air"), ("AttackAirF", "forward air"), ("AttackAirB", "back air"),
    ("AttackAirHi", "up air"), ("AttackAirLw", "down air"), ("SpecialAirN", "neutral special (air)"),
    ("SpecialAirS", "side special (air)"), ("SpecialAirHi", "up special (air)"), ("SpecialAirLw", "down special (air)"),
    ("SpecialN", "neutral special"), ("SpecialS", "side special"), ("SpecialHi", "up special"),
    ("SpecialLw", "down special"), ("EscapeAir", "air dodge"), ("EscapeN", "spot dodge"), ("EscapeF", "roll forward"),
    ("EscapeB", "roll back"), ("CliffWait", "hanging on the ledge"), ("CliffCatch", "grabbing the ledge"),
    ("CliffClimb", "ledge getup"), ("CliffAttack", "ledge attack"), ("CliffEscape", "ledge roll"),
    ("CliffJump", "ledge jump"), ("Dash", "dash"), ("Run", "run"), ("Turn", "turn"), ("Walk", "walk"),
    ("Dead", "KO"), ("Rebirth", "respawn"), ("Pass", "drops through the platform"), ("Furafura", "shield broken, dizzy"), ("Rebound", "rebound"),
]


def state_word(name: str) -> str:
    name = str(name)
    for pre, word in STATE_WORDS:
        if name.startswith(pre):
            # the ledge options come in a Quick and a Slow form (the slow one at 100% damage or more): keep them apart
            return word + (" (100%+, slow)" if name.startswith("Cliff") and "Slow" in name else "")
    return name


def nm(code) -> str:
    return L.char_name(code) if code else "?"


def spans(v) -> str:
    """[[3, 6], [9, 9]] -> 'frames 3 to 6 and 9'."""
    if not v:
        return "none"
    parts = [f"{a}" if a == b else f"{a} to {b}" for a, b in v]
    word = "frame " if len(parts) == 1 and "to" not in parts[0] else "frames "
    return word + (" and ".join(parts) if len(parts) < 3 else ", ".join(parts))


def num(x) -> str:
    if isinstance(x, float):
        return f"{x:.2f}".rstrip("0").rstrip(".")
    return str(x)


# A caller that shows tables as real tables (the GUI) sets `capture` to a list for its thread: table() then keeps
# {"head", "rows"} there and returns the marker of marked(n) in place of the laid-out text. Unset: plain text, as ever.
capture: contextvars.ContextVar = contextvars.ContextVar("ssbm_app_say_tables", default=None)
MARK = "\x1e"


def marked(n: int) -> str:
    return f"{MARK}T{n}{MARK}"


def table(rows: list[list], head: list[str] | None = None) -> str:
    rows = [[str(c) for c in r] for r in rows]
    cap = capture.get()
    if cap is not None and (rows or head):
        cap.append({"head": list(head) if head else None, "rows": rows})
        return marked(len(cap) - 1)
    if head:
        rows = [head] + rows
    if not rows:
        return ""
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    out = ["  " + "  ".join(c.ljust(w[i]) for i, c in enumerate(r)).rstrip() for r in rows]
    if head:
        out.insert(1, "  " + "  ".join("-" * x for x in w))
    return "\n".join(out)


def seq_words(seq: str) -> str:
    """'Wait@0 Attack11@1 Wait@18' -> 'standing, jab from frame 1, standing from frame 18'."""
    out = []
    for part in seq.split():
        name, _, at = part.partition("@")
        word = state_word(name)
        if out and out[-1][0] == word:
            continue
        out.append((word, at))
    return ", ".join(w if at == "0" else f"{w} from frame {at}" for w, at in out[:9]) + (" ..." if len(out) > 9 else "")


# ---- frame data -----------------------------------------------------------------------------------------------------
def _hitboxes(hbs: list) -> str:
    rows = []
    for h in hbs:
        fr = spans(h["frames"]) if h.get("frames") else (f"frames {h.get('start')} to {h.get('end')}" if h.get("start") else "")
        kb = f"base {h.get('bkb', 0)}, growth {h.get('kbg', 0)}" + (f", fixed {h['wkb']}" if h.get("wkb") else "")
        ang = "361 (Sakurai angle)" if h.get("angle") == 361 else str(h.get("angle"))
        rows.append([fr.replace("frames ", "").replace("frame ", ""), num(h.get("damage", 0)) + "%", ang, kb])
    return table(rows, ["active", "damage", "angle", "knockback"])


def _move_block(md: dict, air: bool) -> list[str]:
    out = []
    fa, act = md.get("first_active"), md.get("actionable")
    hbs = [h for h in md.get("hitboxes") or [] if isinstance(h, dict)]
    if fa:
        out.append(f"First active on frame {fa}." + ("" if hbs else " (No hitbox of its own was seen.)"))
    elif not md.get("projectiles"):
        out.append("No hitbox.")
    if hbs:
        out.append(_hitboxes(hbs))
    for p in md.get("projectiles") or []:
        phb = [h for h in p.get("hitboxes") or [] if isinstance(h, dict)]
        dmg = f", {num(phb[0].get('damage', 0))}% per hit" if phb else ""
        out.append(f"Projectile {p.get('item')}: appears on frame {p.get('spawned')}{dmg}.")
    if act:
        out.append(f"Can act again on frame {act}" + (" (if still in the air)." if air else f" ({act - 1} frames in total)."))
    if md.get("jump_cancel_from"):
        out.append(f"Jump-cancellable from frame {md['jump_cancel_from']}.")
    if md.get("intangible"):
        out.append(f"Intangible on {spans(md['intangible'])}.")
    if md.get("invincible"):
        out.append(f"Invincible on {spans(md['invincible'])}.")
    return out


def frame_data(a: dict, r: dict) -> str:
    who = nm(r.get("char"))
    if "error" in r:
        return f"{who} has no move called {a.get('move')!r} in the frame data. Moves: " + ", ".join(r["error"].split("moves: ")[-1].strip("[]").replace("'", "").split(", "))
    out = [f"{who}, {r['move']} (frame 1 is the press)"]
    md, sp = r.get("move_data"), r.get("special")
    if md:
        block = _move_block(md, md.get("start") == "air")
        if sp and sp.get("projectiles"):
            block = [ln for ln in block if ln != "No hitbox."]
        out += block
    if sp:
        if md:
            extra = [ln for ln in _move_block(sp, sp.get("start") == "air") if ln.startswith(("Projectile", "Jump-cancel"))]
            out += extra
        else:
            out += _move_block(sp, sp.get("start") == "air")
    land = r.get("landing")
    if land and land.get("lag"):
        lag = land["lag"].get("lag")
        out.append(f"Landing lag: {lag} frames; {lag // 2} with an L-cancel (the game halves it, rounded down).")
        ac = (land.get("landing_map") or {}).get("auto_cancel")
        if ac:
            out.append(f"Auto-cancels (normal landing) when landing on aerial {spans(ac)}.")
    th = r.get("throw")
    if th:
        by = th.get("by_percent") or {}
        p0 = by.get("0") or next(iter(by.values()), None)
        if p0:
            t = p0.get("throw") or {}
            total = sum(d for _, d in p0.get("dummy_damage_events") or [])
            out.append(f"Releases on frame {p0.get('release_frame')}; the thrower can act on frame {p0.get('actionable')}.")
            out.append(f"Damage {num(total)}% in total (the throw itself {num(t.get('damage', 0))}%), angle "
                       f"{t.get('angle')}, knockback base {t.get('bkb')}, growth {t.get('kbg')}.")
            if p0.get("thrower_invincible"):
                out.append(f"The thrower is invincible on {spans(p0['thrower_invincible'])}.")
        if th.get("weight_dependent"):
            out.append("Its speed depends on the victim's weight.")
    g = r.get("grab")
    if g and "back_in_catchwait" in g:
        dm = g.get("dummy_damage_events") or []
        out.append(f"Pummel: hits on frame {dm[0][0]} for {num(dm[0][1])}%, " if dm else "Pummel: ")
        out[-1] += f"can act again on frame {g['back_in_catchwait']}."
    led = r.get("ledge")
    if led:
        rows = []
        for k, v in led.items():
            if not isinstance(v, dict):
                continue
            imm = v.get("immediate") or {}
            rows.append([k, state_word(v.get("state", "")), spans(imm.get("intangible")).replace("frames ", "")])
        out.append(table(rows, ["option", "what it is", "intangible frames"]))
    if len(out) == 1:
        out.append("The frame data has an entry but nothing this app knows how to word. Raw data:")
        out.append(json.dumps({k: v for k, v in r.items() if k not in ("char", "move", "frames")}, indent=1)[:1500])
    return "\n".join(out)


ATTR_WORDS = [("weight", "Weight"), ("jump_startup_time", "Jumpsquat (frames)"), ("max_jumps", "Jumps"),
              ("gravity", "Gravity"), ("terminal_velocity", "Top fall speed"), ("fast_fall_velocity", "Fast-fall speed"),
              ("dash_initial_velocity", "Initial dash speed"), ("dash_max_velocity", "Top dash speed"),
              ("jump_v_initial_velocity", "Full hop launch speed"), ("hop_v_initial_velocity", "Short hop launch speed"),
              ("air_jump_v_multiplier", "Double jump multiplier")]


def move_list(a: dict, r: dict) -> str:
    out = [f"{nm(r.get('char'))}"]
    at = r.get("attributes") or {}
    out.append(table([[w, num(round(at[k], 3)) if isinstance(at[k], float) else at[k]] for k, w in ATTR_WORDS if k in at]))
    out.append("Moves with frame data: " + ", ".join(r.get("moves") or []) + ".")
    if r.get("throws"):
        out.append("Throws: " + ", ".join(r["throws"]) + "; also grab and pummel.")
    if r.get("ledge"):
        out.append("Ledge options: " + ", ".join(sorted({k.split()[0] for k in r["ledge"]})) + " (below and from 100%).")
    return "\n".join(out)


def states(a: dict, r: dict) -> str:
    st = r.get("states") or {}
    q = a.get("query") or ""
    if not st:
        return f"{nm(r.get('char'))} has no action state with {L.state_fragment(q)!r} in its name."
    rows = [[i, n, state_word(n) if state_word(n) != n else ""] for i, n in list(st.items())[:45]]
    head = f"{nm(r.get('char'))}: {len(st)} action state{'s' if len(st) != 1 else ''}" + (f" matching {L.state_fragment(q)!r}" if q else "")
    more = f"\n  ... and {len(st) - 45} more (narrow it with a topic)" if len(st) > 45 else ""
    return head + "\n" + table(rows, ["id", "name", "in words"]) + more


def lookup(a: dict, r: dict) -> str:
    res = r.get("results") or []
    if not res:
        return ("The notes have nothing on this yet. (They are the file NOTES.md next to the app's files; findings you "
                "add there under a '## ' heading become searchable.)")
    out = [f"From the notes ({len(res)} section{'s' if len(res) != 1 else ''}):"]
    for x in res[:4]:
        ex = " ".join(x["excerpt"].split())
        out.append(f"\n* {x['title']}  ({x['source']}, line {x['line']})\n  " + (ex[:480] + (" ..." if len(ex) > 480 else "")))
    return "\n".join(out)


def shield(a: dict, r: dict) -> str:
    who = nm(r.get("attacker"))
    if not r.get("moves") and not r.get("punish"):
        return (f"The on-shield tables for {who} are not built on this PC yet. Setup, Analysis packs, builds them in the "
                "engine (about 20 minutes for your character against everyone, both directions). Meanwhile an engine "
                "scene with a ground move on a shield and a named punish works, for example \"can Sheik shield grab "
                "Fox's up smash\".")
    out = []
    if r.get("moves"):
        out.append(f"{who} on {nm(r.get('advantage_defender'))}'s shield (aerials short-hopped, fast-fallen, L-cancelled). "
                   "Advantage: negative means the defender is free first.")
        rows = []
        for k, v in list(r["moves"].items())[:24]:
            rng = v.get("range") or [v.get("best"), v.get("best")]
            rows.append([k, f"{v.get('best'):+d}" if isinstance(v.get("best"), int) else v.get("best"),
                         f"{rng[0]:+d} to {rng[1]:+d}" if all(isinstance(x, int) for x in rng) else "",
                         num(v.get("farthest_spacing", ""))])
        out.append(table(rows, ["move", "best case", "range over timings", "farthest spacing"]))
    if r.get("punish_error"):
        out.append("No punish table for that pair: " + r["punish_error"].split("; ")[-1])
    if r.get("punish"):
        out.append("Out-of-shield punishes (those that hit whatever the attacker does next):")
        rows = []
        for k, v in list(r["punish"].items())[:12]:
            rows.append([k, v.get("advantage"), ", ".join(v.get("punished_by") or []) or "none guaranteed",
                         ", ".join(v.get("hits_if_attacker_shields") or []) or "-"])
        out.append(table(rows, ["attack", "advantage", "always punished by", "only if the attacker shields"]))
    return "\n".join(out)


# ---- replays --------------------------------------------------------------------------------------------------------
def replay_sets(a: dict, r: dict) -> str:
    if not r:
        return ("No replays are loaded. To add some: put .slp files in a folder data/replays/<name> inside the app's "
                "files, then choose Setup, Build a replay set.")
    return "Replay sets loaded:\n" + table([[k, v.get("games"), v.get("from") or "", v.get("to") or ""] for k, v in r.items()],
                                           ["set", "games", "first", "last"])


def _first_set(r: dict) -> tuple[str, dict]:
    k = next(iter(r))
    return k, r[k]


def _ref_set(r: dict) -> tuple[str | None, dict | None]:
    """The comparison set of a result with two sets (the user's own games next to master players), else (None, None)."""
    ks = list(r)
    return (ks[1], r[ks[1]]) if len(ks) > 1 and isinstance(r[ks[1]], dict) else (None, None)


def _share(n: int, total: int) -> str:
    return f"{100 * n / max(1, total):.0f}%"


def _who_line(a: dict, set_: str, d: dict, what: str, ref_name: str | None = None) -> str:
    vs = f" against {nm(a['vs'])}" if a.get("vs") else ""
    if set_ == "mine":
        return (f"You ({nm(a.get('char'))}){vs}, {what}: {d.get('events', 0)} times in {d.get('games_with_event', 0)} of "
                "your games" + (f", next to master {nm(a.get('char'))} players ('{ref_name}')" if ref_name else "") + ".")
    return (f"{nm(a.get('char'))}{vs}, {what}: {d.get('events', 0)} times in {d.get('games_with_event', 0)} games of the "
            f"replay set '{set_}' (what these players did then, not a recommendation).")


def _ledge_word(k) -> str:
    """What came after hanging on the ledge: falling there is letting go (a drop, the start of a ledgedash or a stall)."""
    return "let go (drop)" if k == "Fall" else state_word(k)


def _groups(d: dict, words=state_word, key_extra: str | None = None, top: int = 8, ref: dict | None = None) -> str:
    total = d.get("events", 0)
    rg, rt = (ref or {}).get("groups") or {}, (ref or {}).get("events", 0)
    rows = []
    for k, g in list((d.get("groups") or {}).items())[:top]:
        # a group key of None: nothing came next inside the window (the game ended first)
        row = [words(k) if k not in (None, "None") else "nothing (the game ended)", g["n"], _share(g["n"], total)]
        if key_extra and isinstance(g.get(key_extra), dict) and "median" in g[key_extra]:
            row.append(num(g[key_extra]["median"]))
        elif key_extra:
            row.append("")
        if ref is not None:
            row.append(_share(rg[k]["n"], rt) if k in rg else "-")
        rows.append(row)
    return table(rows, ["what they did", "times", "share"] + (["median frames until then"] if key_extra else [])
                 + (["masters' share"] if ref is not None else []))


def replay(intent: str, a: dict, r: dict) -> str:
    if intent == "replay_oos" and any(isinstance(v, dict) and "exits" in v for v in r.values()):
        return shield_episodes(a, r)
    set_, d = _first_set(r)
    ref_name, ref = _ref_set(r)
    if d.get("events", 0) == 0:
        return (f"No such moment in the replay set '{set_}'" + (f" ({'; '.join(d['errors'][:1])})" if d.get("errors") else "")
                + ". Check the set (menu: Replays) or ask about another matchup.")
    if intent == "replay_oos":
        return _who_line(a, set_, d, "shield hit, what came next", ref_name) + "\n" + _groups(d, key_extra="act_at", ref=ref)
    if intent == "replay_tech":
        return _who_line(a, set_, d, "landing from a knockdown", ref_name) + "\n" + _groups(d, ref=ref)
    if intent == "replay_ledge":
        return (_who_line(a, set_, d, "hanging on the ledge, what came next", ref_name) + "\n"
                + _groups(d, words=_ledge_word, key_extra="act_at", ref=ref))
    out = d.get("overall", {}).get("out", {})
    rout = (ref or {}).get("overall", {}).get("out", {})
    who = "you were" if set_ == "mine" else f"{nm(a.get('char'))} was"
    words = {"me hit": f"{who} hit first", "opp hit": "the opponent was hit first",
             "neither": "nobody was hit within 45 frames", "trade": "both hit on the same frame"}
    rows = [[words.get(k, k), v] + ([rout.get(k, "-")] if ref is not None else []) for k, v in out.items()]
    return (_who_line(a, set_, d, f"{a.get('move')} started", ref_name) + "\n"
            + table(rows, ["then", "times"] + (["masters"] if ref is not None else [])))


def shield_episodes(a: dict, r: dict) -> str:
    """replay_oos through the shield_episodes tool: per way of leaving shield, how often and how it went, with the
    master set beside the user's own games; then the costliest and the best option, with a game to watch."""
    set_, d = _first_set(r)
    ref_name, ref = _ref_set(r)
    mine = set_ == "mine"
    vs = f" against {nm(a['vs'])}" if a.get("vs") else ""
    if not d.get("hits"):
        return f"No hits on {'your' if mine else nm(a.get('char')) + chr(39) + 's'} shield{vs} in the replay set '{set_}'."
    head = (f"{'Your' if mine else nm(a.get('char')) + chr(39) + 's'} shield{vs}: {d['hits']} hits in {d['games']} games "
            f"of '{set_}'" + (f", next to '{ref_name}' ({ref.get('hits')} hits)" if ref else "") + ". Got hit first = "
            "within 45 frames of the first free frame.")
    rex = (ref or {}).get("exits") or {}
    rows = []
    for k, e in d["exits"].items():
        if "n" not in e:
            continue
        row = [k, e["n"], e["share"], e["got_hit"], e["hit_them"], num(e.get("delay"))]
        if ref is not None:
            x = rex.get(k) or {}
            row += [x.get("share", "-"), x.get("got_hit", "-"), x.get("hit_them", "-")]
        rows.append(row)
    rare = d["exits"].get("(rare)") or {}
    rare_n = [(k, v) for k, v in rare.items() if isinstance(v, int)]
    rare_line = ", ".join(f"{k} {v}" for k, v in rare_n[:8]) + (f" and {len(rare_n) - 8} more" if len(rare_n) > 8 else "")
    if rows:
        out = [head, table(rows, ["how they left shield", "times", "share", "got hit first", "hit first",
                                  "frames after free"] + (["masters: share", "got hit", "hit first"] if ref is not None else []))]
        if rare_line:
            out.append(f"Too rare to rate: {rare_line}.")
    else:                                    # every way out seen too few times for rates: the counts alone
        out = [head, f"Each way out of shield happened too few times to rate; the counts: {rare_line or 'none'}."
                     " More games (a larger replay set) give the rates."]
    real = {k: e for k, e in d["exits"].items() if "n" in e and e["n"] >= 10 and k.split(":")[0] != "held"}
    if real:
        net = lambda e: int(str(e.get("net", "0")).replace("+", "") or 0)  # noqa: E731
        worst = min(real, key=lambda k: net(real[k]))
        best = max(real, key=lambda k: net(real[k]))
        who = "you" if mine else "they"
        out.append(f"Costliest: {worst} ({real[worst]['got_hit']} got hit first, {real[worst]['n']} times)"
                   + (f"; watch {real[worst]['eg']}" if real[worst].get("eg") else "")
                   + f". Best that {who} use: {best} (hit first {real[best]['hit_them']}, got hit {real[best]['got_hit']}).")
        missing = [k for k, x in rex.items() if "n" in x and x["n"] >= 0.05 * ref.get("hits", 1) and k not in d["exits"]]
        if missing:
            out.append("Masters use, and " + ("you" if mine else "this set") + " never did: " + ", ".join(
                f"{k} ({rex[k]['share']}, hit first {rex[k]['hit_them']})" for k in missing) + ".")
    return "\n".join(out)


# ---- engine scenes --------------------------------------------------------------------------------------------------
def _engine(r: dict) -> str:
    return "the sim (melee-sim-light)" if r.get("backend") == "sim" else "Dolphin (the real game)"


def _spans(ds: list, grid: list) -> str:
    """Distances of a sweep as ranges of neighbouring grid points: "4 to 14 units"."""
    if not ds:
        return "nowhere"
    idx = [grid.index(d) for d in ds]
    out, start = [], idx[0]
    for x, y in zip(idx, idx[1:] + [None]):
        if y is None or y - x > 1:
            out.append(f"{grid[start]} to {grid[x]}" if start != x else f"{grid[x]}")
            start = y
    return " and ".join(out) + " units"


def _posture_sweep(a: dict, r: dict) -> str:
    at, de = nm(a["attacker"]), nm(a["defender"])
    grid, post = r["distances"], a["posture"]
    stand = [d for d in grid if r["standing"].get(d) in ("hit", "grabbed")]
    word = "grabs" if any(v == "grabbed" for v in r["standing"].values()) else "hits"
    head = (f"{at}'s {a['move']} against {de}, tried from {grid[0]} to {grid[-1]} units apart in {_engine(r)}, with {de} "
            f"standing and with {de} {'crouching' if post == 'crouch' else 'holding a full shield'}.")
    def where(ds):
        return f"it {word} from {_spans(ds, grid)}" if ds else f"it never {word}"
    lines = [head, f"  Standing: {where(stand)}."]
    if post == "crouch":
        low = [d for d in grid if r["crouch"].get(d) in ("hit", "grabbed")]
        lines.append(f"  Crouching: {where(low)}.")
        if not stand:
            lines.insert(1, f"It never connects on a standing {de} in this scene, so the crouch cannot be judged.")
        elif not low:
            lines.insert(1, f"Yes: a crouching {de} is under it at every distance.")
        elif len(low) < len(stand):
            safe = [d for d in stand if d not in low]
            lines.insert(1, f"Partly: crouching avoids it from {_spans(safe, grid)}, but not closer or farther than that.")
        else:
            lines.insert(1, f"No: it {word} a crouching {de} wherever it {word} a standing one.")
    else:
        poke = [d for d in grid if r["shield"].get(d) in ("hit", "grabbed")]
        block = [d for d in grid if r["shield"].get(d) == "shield"]
        if any(v == "grabbed" for v in r["shield"].values()):
            lines.insert(1, f"It is a grab: a shield does not stop it (from {_spans(poke, grid)}).")
        elif poke:
            lines.insert(1, f"Yes: it goes past a full shield and hits {de} from {_spans(poke, grid)}.")
        elif block:
            lines.insert(1, f"No: a full shield blocks it at every distance it reaches ({_spans(block, grid)}).")
        else:
            lines.insert(1, f"It never reaches the shield in this scene.")
        lines.append(f"  Shielding: blocked from {_spans(block, grid)}; "
                     + (f"hits past the shield from {_spans(poke, grid)}." if poke else "never hits past the shield."))
        lines.append("  (A full, fresh shield. A shield that has been held or hit is smaller and easier to poke.)")
    if a["move"] in I.AERIALS:
        lines.append("  (The aerial is a short hop with the attack on the first airborne frame, no drift.)")
    return "\n".join(lines)


def scene_hit(a: dict, r: dict) -> str:
    if r.get("sweep"):
        return _posture_sweep(a, r)
    run = (r.get("runs") or [{}])[0]
    w = run.get("watch") or {}
    at, de = nm(a["attacker"]), nm(a["defender"])
    post = {"standing": "standing", "crouch": "crouching", "shield": "shielding"}[a.get("posture", "standing")]
    head = (f"{at}'s {a['move']} against {de} {post} {num(a.get('distance', 10))} units away at {num(a.get('percent', 0))}%, "
            f"run in {_engine(r)}. Frame 0 is the start; the move is pressed on the first frame.")
    p2 = run.get("p2") or {}
    end = p2.get("end") or {}
    if w.get("grabbed") is not None:
        res = f"Yes: {de} is grabbed on frame {w['grabbed']}."
    elif w.get("hit") is not None:
        gain = end.get("percent", 0) - float(a.get("percent", 0))
        res = (f"Yes: it hits on frame {w['hit']}. {de} takes {num(round(gain, 1))}% in all and ends "
               f"{num(round(abs(end.get('x', 0) - 0), 1))} units from {at}'s starting spot.")
    elif w.get("shield_hit") is not None:
        res = f"It hits the shield on frame {w['shield_hit']} (no damage to {de})."
    else:
        res = f"No: it does not connect from there within {r.get('frames', 100)} frames."
    lines = [head, res, f"  {at}: {seq_words((run.get('p1') or {}).get('seq', ''))}", f"  {de}: {seq_words(p2.get('seq', ''))}"]
    if a["move"] in I.AERIALS:
        lines.append("  (The aerial is a short hop with the attack on the first airborne frame, no drift.)")
    return "\n".join(lines)


def scene_range(a: dict, r: dict) -> str:
    hits = []
    for run in r.get("runs") or []:
        w = run.get("watch") or {}
        f = w.get("grabbed") if w.get("grabbed") is not None else w.get("hit")
        if f is not None:
            hits.append((run["vars"]["d"], f))
    at, de = nm(a["attacker"]), nm(a["defender"])
    head = f"{at}'s {a['move']} against a standing {de} at 0%, tried every 2 units from 4 to 80 apart, in {_engine(r)}."
    if not hits:
        return head + "\nIt never connects at any of those distances."
    ds = [d for d, _ in hits]
    runs_, start = [], ds[0]
    for x, y in zip(ds, ds[1:] + [None]):
        if y is None or y - x > 2:
            runs_.append((start, x))
            start = y
    span = " and ".join(f"{lo} to {hi} units" if lo != hi else f"{lo} units" for lo, hi in runs_)
    fr = sorted({f for _, f in hits})
    return (head + f"\nIt connects from {span} (so its reach on {de} is about {ds[-1]} units, measured between the two "
            f"fighters' positions). It lands on frame {fr[0]}" + (f" to {fr[-1]}" if len(fr) > 1 else "") + ".")


def scene_trade(a: dict, r: dict) -> str:
    run = (r.get("runs") or [{}])[0]
    w = run.get("watch") or {}
    at, de = nm(a["attacker"]), nm(a["defender"])

    def first(*keys):
        v = [w.get(k) for k in keys if w.get(k) is not None]
        return min(v) if v else None
    t1, t2 = first("p1_hit", "p1_grabbed"), first("p2_hit", "p2_grabbed")
    head = (f"{at}'s {a['move']} and {de}'s {a['move2']}, both pressed on the same frame, {num(a.get('distance', 12))} "
            f"units apart at 0%, in {_engine(r)}.")
    if t1 is None and t2 is None:
        res = "Neither connects."
    elif t2 is not None and (t1 is None or t2 < t1):
        res = f"{at}'s {a['move']} wins: {de} is hit on frame {t2}" + (f"; {at} is only hit later, on frame {t1}." if t1 is not None else f" and {de}'s {a['move2']} never lands.")
    elif t1 is not None and (t2 is None or t1 < t2):
        res = f"{de}'s {a['move2']} wins: {at} is hit on frame {t1}" + (f"; {de} is only hit later, on frame {t2}." if t2 is not None else f" and {at}'s {a['move']} never lands.")
    else:
        res = f"They trade: both are hit on frame {t1}."
    return "\n".join([head, res, f"  {at}: {seq_words((run.get('p1') or {}).get('seq', ''))}",
                      f"  {de}: {seq_words((run.get('p2') or {}).get('seq', ''))}"])


def _race(a: dict, r: dict, setup: str, took: str) -> str:
    at, de = nm(a["attacker"]), nm(a["defender"])
    esc = "jump away" if a["punish"] == "grab" else "shield"
    head = (f"{setup} Then {de} answers with {a['punish']} as early as it works, and {at} tries to {esc} on the first "
            f"frame that is possible. Run in {_engine(r)}; frame 0 is the start.")
    runs = r.get("runs") or []
    if not runs:
        why = "; ".join((r.get("tally") or {}).get("dropped") or {})
        if "defender" in why:
            return (head + f"\nNo: {de}'s {a['punish']} never lands here, even if {at} just stands still afterwards "
                    f"(the {a['move']} does not {took.replace('hits', 'hit', 1)}, or pushes {de} out of reach).")
        if "attacker" in why:
            return (head + f"\nNo clear result: {at} never gets to {esc} within the scene after the {a['move']}, so the "
                    "race cannot be run.")
        return head + f"\nNo clear result: the race cannot be run in this scene" + (f" ({why})." if why else ".")
    run = runs[0]
    w = run.get("watch") or {}
    pun, got_away = w.get("punished"), w.get("escaped")
    first = w.get("move_hit") if w.get("move_hit") is not None else w.get("shield_hit")
    k = (run.get("earliest") or {}).get("k")
    jump = a["punish"] == "down special" and took == "hits the shield"     # intents.scene_oos: k = drift in the air
    if pun is not None and (got_away is None or pun <= got_away):
        how = (f"{de} jumps at {at} on the first frame out of shieldstun and presses {a['punish']} "
               + (f"after drifting toward them for {k} frame{'' if k == 1 else 's'}" if k else "on the first frame in the air")
               if jump
               else f"{de} presses {a['punish']} {k} frames later")
        res = f"Yes: the {a['move']} {took} on frame {first}, {how}, and it lands on frame {pun}, before {at} can {esc}."
    else:
        res = (f"No: the {a['move']} {took} on frame {first}, but {at} gets to {esc} on frame {got_away}, before "
               f"{de}'s {a['punish']} can land.")
    return "\n".join([head, res, f"  {at}: {seq_words((run.get('p1') or {}).get('seq', ''))}",
                      f"  {de}: {seq_words((run.get('p2') or {}).get('seq', ''))}"])


def scene_cc(a: dict, r: dict) -> str:
    return _race(a, r, f"{nm(a['defender'])} crouches at {num(a.get('percent', 0))}%, 12 units from {nm(a['attacker'])}, "
                       f"and takes the {a['move']} while holding down (crouch cancel).", "hits")


def scene_oos(a: dict, r: dict) -> str:
    if "attacker" in r and "chars" not in r:          # an aerial: answered from the on-shield tables instead
        return ("An aerial on shield depends on its spacing and timing, so this is answered from the on-shield tables "
                "instead of one engine run.\n" + shield(a, r))
    return _race(a, r, f"{nm(a['defender'])} holds shield 12 units from {nm(a['attacker'])}, who uses {a['move']} on it.",
                 "hits the shield")


def _zone(how: str | None) -> str:
    return "off the top" if (how or "").startswith("DeadUp") else "off the side"


def scene_kill(a: dict, r: dict) -> str:
    at, de = nm(a["attacker"]), nm(a["defender"])
    head = f"{at}'s {a['move']} on {de}, who stands in the middle of Final Destination. Run in {_engine(r)}."
    if r.get("no_hit"):
        return head + f"\nThe {a['move']} never hits a standing {de} here (a grab or a move that does no damage has no KO percent)."
    lines = [head]
    aerial = a["move"] in I.AERIALS
    how = (f"short hop, pressed {r['delay']} frames after leaving the ground, " if aerial and r.get("delay") else
           "short hop, pressed at once, " if aerial else "")
    weaker = [x for x in r.get("spots", []) if x < r["damage"]]
    lines.append(f"The strongest hit ({num(r['damage'])}%) lands from {r['distance']} units away ({how}launching at about "
                 f"{r['angle']} degrees)" + (f"; weaker hits of this move do {', '.join(num(x) for x in weaker)}%." if weaker else "."))
    rows = r.get("rows") or []
    none = next((x for x in rows if x["di"] is None), None)
    dis = [x for x in rows if x["di"] is not None]
    surv = max(dis, key=lambda x: (x["ko_from"] is None, x["ko_from"] or 0), default=None)

    def frm(x):
        if x["ko_from"] is None:
            return f"does not KO up to {I.KO_MAX}%"
        return f"KOs from {x['ko_from']}% ({_zone(x['how'])})"
    if none:
        lines.append(f"  No DI: {frm(none)}.")
    if surv:
        lines.append(f"  Survival DI ({surv['label']}): {frm(surv)}.")
    if a.get("percent") is not None and none and "at" in none:
        p = num(a["percent"])
        ko0 = none["at"]["ko"]
        ko1 = surv["at"]["ko"] if surv and "at" in surv else ko0
        if ko0 and ko1:
            ans = f"Yes: at {p}% it KOs {de} even with survival DI."
        elif ko0:
            ans = f"At {p}% it KOs {de} without DI, but {de} lives with survival DI."
        elif ko1:
            ans = f"At {p}% it does not KO without DI (with the stick {surv['label'][6:]} it does)."
        else:
            ans = f"No: at {p}% it does not KO {de}."
            if none["at"].get("how") == "DeadDown":
                ans += f" It does send {de} off the stage, so {de} has to recover."
        lines.insert(2, ans)
    lines.append(f"  (Percent is {de}'s before the hit. A KO means the hit carries {de} into a blast zone while {de} drifts "
                 "back toward the stage; jumps and up-B are not played out, so a hit that only sends off stage is not "
                 "counted. Closer to a ledge or on a smaller stage the same hit KOs earlier.)")
    return "\n".join(lines)


def matchup_row(section: str, a: dict, r: dict) -> list:
    """One line of the matchup sheet (a table row)."""
    if section == "duck":
        grid = r["distances"]
        stand = [d for d in grid if r["standing"].get(d) in ("hit", "grabbed")]
        low = [d for d in grid if r["crouch"].get(d) in ("hit", "grabbed")]
        verdict = ("does not reach a standing target here" if not stand else "yes, at every distance" if not low
                   else "no" if len(low) >= len(stand) else f"partly (still hit from {_spans(low, grid)})")
        return [a["move"], verdict, f"hit from {_spans(stand, grid)}" if stand else ""]
    if r.get("no_hit"):
        return [a["move"], "", "does not hit a standing target", ""]
    rows = r.get("rows") or []
    none = next((x for x in rows if x["di"] is None), None)
    surv = max((x for x in rows if x["di"] is not None), key=lambda x: (x["ko_from"] is None, x["ko_from"] or 0), default=None)

    def frm(x):
        if x is None:
            return ""
        return f"over {I.KO_MAX}%" if x["ko_from"] is None else f"{x['ko_from']}% ({_zone(x['how'])[4:]})"
    return [a["move"], f"{num(r['damage'])}%", frm(none), frm(surv)]


def matchup(me: str, opp: str, done: dict, backend: str | None = None) -> str:
    """The sheet from the finished tasks (done: "section/move" -> {"a": slots, "r": result})."""
    out = [f"{nm(me)} against {nm(opp)}: measured in the engine on Final Destination, both in the middle of the stage. "
           "KO percents are the target's percent before the hit, to the nearest 4%; survival DI is the better of the "
           "two stick directions square to the launch. Recoveries are not played out. Every move is its strongest hit "
           "on a target standing on the ground (an aerial is a short hop aerial), so a move that only connects on "
           "an airborne target shows a weak hit or none."]
    for sec, title, head in (("mine", f"Your KO moves on {nm(opp)}", ["move", "damage", "KO from, no DI", "with survival DI"]),
                             ("theirs", f"{nm(opp)}'s KO moves on you", ["move", "damage", "KO from, no DI", "with survival DI"]),
                             ("duck", f"Can you crouch under {nm(opp)}'s moves", ["move", "crouch under it?", "standing"])):
        rows = [matchup_row(sec, v["a"], v["r"]) for k, v in done.items() if k.startswith(sec + "/")]
        if rows:
            out.append(f"\n{title}:\n" + table(rows, head))
    return "\n".join(out)


def plat_drop(a: dict, r: dict) -> str:
    """The exchange tool's coach-style result, kept close to its own words (its fields are grouped spacing ranges)."""
    at, de = nm(a["attacker"]), nm(a["defender"])
    head = (f"{de} shields {at}'s {a['move']} on the {a.get('platform', 'left')} platform of "
            f"{I.STAGE_NAMES.get(a.get('stage'), a.get('stage'))}, shield drops and uses {a['punish']}.")
    sh = (r.get("responses") or {}).get("shield")
    if not sh:
        keep = {k: r[k] for k in ("summary", "best", "groups", "punish", "tip", "note") if k in r}
        return head + "\n" + json.dumps(keep or r, indent=1, default=str)[:3000]
    lines = [head, f"By spacing ({_engine(r)}; d = units between them when the attacker starts):"]
    lines += [f"  {x}" for x in sh.get("summary", [])]
    best = sh.get("attacker_best") or {}
    if best:
        lines.append(f"The attacker's best spacing: d {num(best.get('d'))}, " + (
            f"punished by {', '.join(best['punish'])}." if best.get("punish") else "nothing punishes there."))
    if sh.get("tipper"):
        lines.append("Where it changes: " + "; ".join(sh["tipper"]))
    return "\n".join(lines)


def edgeguard(a: dict, r: dict) -> str:
    """The edgeguard tool's test: its coach line, a row per recovery family, the demo."""
    if r.get("error"):
        if "recovery library" in r["error"]:
            return (f"{r['error'][:1].upper() + r['error'][1:]}. Setup, Analysis packs, Edgeguard libraries builds it (Fox and Falco: "
                    "about 2 minutes a stage; others from your replay sets, about a minute).")
        return f"That edgeguard did not run: {r['error']}"
    out = [f"{nm(a['attacker'])}'s {r.get('move')} against {nm(a['victim'])}'s {r.get('library', 'recoveries')} on "
           f"{I.STAGE_NAMES.get(r.get('stage'), r.get('stage'))}, run in {_engine(r)}.", r.get("coach", "")]
    rows = []
    for fam, f in (r.get("families") or {}).items():
        kills = ", ".join(f"{k} {v}" for k, v in (f.get("kills") or {}).items())
        win = (f.get("windows") or [None])[0]
        rows.append([fam, f"{f.get('reached', 0)} of {f.get('recoveries', 0)}", kills or "-",
                     f"{win[0]} to {win[1]} frames from {f.get('windows_from', 'the start')}" if win else "-"])
    if rows:
        out.append(table(rows, ["recovery family", "reached", "kills (no DI saves it)", "press window"]))
    d = r.get("demo")
    if d:
        saved = [k for k, v in (d.get("by_di") or {}).items() if v != "dead"]
        out.append(f"Example: {d.get('start')}, pressed {d.get('press_from_cue')} frames after {d.get('cue')}, at "
                   f"{num(d.get('percent'))}%: " + ("every DI dies." if not saved else f"survives with DI {', '.join(saved)}."))
    return "\n".join(x for x in out if x)


def replay_ledgedash(a: dict, r: dict) -> str:
    """ledgedash_review over a replay set: per stage the success, the GALINT, the timing, the best possible. A result
    {"mine": ..., "compare": ..., "compare_set": name} (the user's own games next to master players) gets both."""
    if "mine" in r and "compare" in r:
        mine, ref = r["mine"], r["compare"]
        text = replay_ledgedash(a, mine)
        rows = []
        for key, v in (mine.get("by") or {}).items():
            x = (ref.get("by") or {}).get(key) or {}
            j = lambda w: num(((w.get("inputs") or {}).get("jump_to_dodge") or {}).get("median"))  # noqa: E731
            dj = lambda w: num(((w.get("inputs") or {}).get("drop_to_jump") or {}).get("median"))  # noqa: E731
            rows.append([key.split()[-1], v.get("made_with_intangibility"), x.get("made_with_intangibility", "-"),
                         dj(v), dj(x) if x else "-", j(v), j(x) if x else "-"])
        if rows:
            text += (f"\nNext to master players ('{r.get('compare_set')}'):\n"
                     + table(rows, ["stage", "you: intangible", "masters", "you: drop to jump", "masters",
                                    "you: jump to dodge", "masters"]))
        return text
    if not r.get("attempts"):
        return f"No ledgedashes by {nm(a['char'])} in the replay set '{r.get('source')}'."
    n, pg = r["attempts"], r.get("player_games", "?")
    head = (f"{n} ledgedash{'es' if n != 1 else ''} by {nm(a['char'])} in '{r.get('source')}' "
            f"({pg} player-game{'s' if pg != 1 else ''}).")
    if not r.get("by"):
        return (head + " No stage has the 3 or more a summary needs; a set with more of "
                f"{nm(a['char'])}'s games answers this.")
    out = [head + " GALINT = intangible frames left on the first frame they can act; best = the engine's best from "
           "the same hang."]
    rows = []
    for key, v in (r.get("by") or {}).items():
        g, inp, bp = v.get("galint") or {}, v.get("inputs") or {}, v.get("best_possible") or {}
        sf = v.get("shortfall_made") or {}
        rows.append([key.split()[-1], v.get("n"), v.get("made_with_intangibility"), num(g.get("median")),
                     bp.get("galint", "-"), num((inp.get("hang") or {}).get("median")),
                     num((inp.get("jump_to_dodge") or {}).get("median")),
                     ", ".join(f"{k} {num(sf[k])}" for k in ("hang", "jump", "dodge", "air") if k in sf) or "-"])
    out.append(table(rows, ["stage", "tries", "landed intangible", "GALINT median", "best", "hang (frames)",
                            "jump to dodge", "frames lost to"]))
    c = r.get("coach") or {}
    if c.get("decided_by"):
        b = c["decided_by"][0]

        def pct(s):
            m = re.match(r"\s*([\d.]+)%", str(s or ""))
            return float(m.group(1)) if m else None
        lo, hi = pct(b.get("show_rate_below")), pct(b.get("show_rate_above"))
        means = str(c.get("show_means", "")).replace(" (too few", ", as too few").replace(")", "")
        if lo is None or hi is None or abs(lo - hi) >= 15:      # a split of 99% against 93% separates nothing
            out.append(f"What separates the good ones ({means}): {b['by']} at or below {num(b.get('at_or_below'))} "
                       f"({b.get('show_rate_below')}) against above it ({b.get('show_rate_above')}).")
    return "\n".join(out)


def _stage_name(k: str) -> str:
    """A stage code as words; the engine tools spell Fountain of Dreams FOD, the app FoD."""
    return I.STAGE_NAMES.get("FoD" if k == "FOD" else k, k)


def _frames(n) -> str:
    return f"{n} frame{'' if n == 1 else 's'}"


def ledgedash(a: dict, r: dict) -> str:
    rows = []

    def walk(d, path):
        if isinstance(d, dict):
            if "galint" in d and isinstance(d.get("best"), dict):
                b = d["best"]
                rows.append([_stage_name(path[0]) if path else "", d["galint"],
                             f"jump {_frames(b.get('jump_after_drop'))} after the drop, air dodge "
                             f"{_frames(b.get('airdodge_after_jump'))} after the jump, {abs(b.get('angle_deg_down', 0))} degrees "
                             f"{'below' if b.get('angle_deg_down', 0) >= 0 else 'above'} level"])
                return
            for k, v in d.items():
                walk(v, path + [k] if k in I.STAGE_NAMES or k == "FOD" or path else path)
    walk(r, [])
    if not rows:
        return json.dumps(r, indent=1, default=str)[:3000]
    return (f"{nm(a['char'])}'s best plain ledgedash (drop from the ledge, double jump, air dodge onto the stage), "
            f"searched in {_engine(r)}. GALINT = intangible frames left on the first frame {nm(a['char'])} can act.\n"
            + table(rows, ["stage", "GALINT", "how"]))


def scene_free(p1, p2, distance, pct1, pct2, acts, r: dict) -> str:
    run = (r.get("runs") or [{}])[0]
    w = run.get("watch") or {}
    names = (nm(p1), nm(p2))

    def did(i):
        posture, move, delay = acts[i]
        if move:                     # intents.facing: a back air is pressed with the back turned to the other
            turned = ", back turned to the other so it can hit" if move == "back air" else ""
            return f"presses {move} on frame {delay}{turned}"
        return {"crouch": "holds crouch", "shield": "holds shield"}.get(posture, "does nothing")
    out = [f"{names[0]} (left, {num(pct1)}%) {did(0)}; {names[1]} (right, {num(pct2)}%, {num(distance)} units away) "
           f"{did(1)}. Run in {_engine(r)} for 120 frames; frame 0 is the start."]
    for i, lab in enumerate(("p1", "p2")):
        me = names[i]
        ev = []
        if w.get(lab + "_grabbed") is not None:
            ev.append(f"is grabbed on frame {w[lab + '_grabbed']}")
        if w.get(lab + "_hit") is not None:
            ev.append(f"is hit on frame {w[lab + '_hit']}")
        if w.get(lab + "_shield_hit") is not None:
            ev.append(f"blocks a hit on frame {w[lab + '_shield_hit']}")
        end = (run.get(lab) or {}).get("end") or {}
        out.append(f"{me} " + (" and ".join(ev) if ev else "is never hit") + f"; ends at {num(end.get('percent', 0))}%.")
        out.append(f"  {me}: {seq_words((run.get(lab) or {}).get('seq', ''))}")
    return "\n".join(out)


def say(intent: str, a: dict, r) -> str:
    """The answer in words. a = the intent's filled slots (ssbm.app.intents.fill), r = the tool's result."""
    try:
        if intent in ("frame_data", "move_list", "states", "lookup", "shield", "replay_sets", "scene_hit",
                      "scene_range", "scene_trade", "scene_cc", "scene_oos", "scene_kill", "plat_drop", "ledgedash",
                      "edgeguard", "replay_ledgedash"):
            return globals()[intent](a, r)
        if intent.startswith("replay_"):
            return replay(intent, a, r)
    except Exception as e:  # noqa: BLE001 - a result this wording does not expect is shown as it is, never hidden
        return (f"(Could not word this result: {type(e).__name__}: {e}. The raw result follows.)\n"
                + json.dumps(r, indent=1, default=str)[:3000])
    return json.dumps(r, indent=1, default=str)[:3000]


def _setw(a: dict) -> str:
    return "your own games (compared with master players when that set is loaded)" if a.get("set") == "mine"         else f"real games ({a.get('set')})"


def reading(intent: str, a: dict) -> str:
    """One line that says how the question was understood, so a wrong reading is visible at once."""
    g = lambda k: nm(a.get(k))  # noqa: E731
    m = {
        "frame_data": lambda: f"frame data for {g('char')}'s {a.get('move')}",
        "move_list": lambda: f"{g('char')}'s moves and attributes",
        "states": lambda: f"{g('char')}'s action states" + (f" about {L.state_fragment(a['query'])!r}" if a.get("query") else ""),
        "lookup": lambda: f"what the notes say about: {a.get('query')}",
        "shield": lambda: f"{g('attacker')}'s {a.get('move') or 'moves'} on " + (f"{g('defender')}'s shield" if a.get("defender") else "shield"),
        "replay_sets": lambda: "the replay sets that are loaded",
        "replay_oos": lambda: f"{_setw(a)}: what {g('char')} does after a shield hit" + (f" against {g('vs')}" if a.get("vs") else ""),
        "replay_tech": lambda: f"{_setw(a)}: {g('char')}'s tech choices" + (f" against {g('vs')}" if a.get("vs") else ""),
        "replay_ledge": lambda: f"{_setw(a)}: what {g('char')} does from the ledge" + (f" against {g('vs')}" if a.get("vs") else ""),
        "replay_move": lambda: f"{_setw(a)}: {g('char')}'s {a.get('move')}" + (f" against {g('vs')}" if a.get("vs") else ""),
        "scene_hit": lambda: f"engine: does {g('attacker')}'s {a.get('move')} hit {g('defender')} ({a.get('posture')}, {num(a.get('distance'))} units, {num(a.get('percent'))}%)",
        "scene_hit_sweep": lambda: (f"engine: can {g('defender')} crouch under {g('attacker')}'s {a.get('move')}" if a.get("posture") == "crouch"
                                    else f"engine: does {g('attacker')}'s {a.get('move')} poke {g('defender')}'s shield"),
        "scene_range": lambda: f"engine: how far {g('attacker')}'s {a.get('move')} reaches on {g('defender')}",
        "scene_trade": lambda: f"engine: {g('attacker')}'s {a.get('move')} against {g('defender')}'s {a.get('move2')} on the same frame",
        "scene_cc": lambda: f"engine: {g('defender')} crouch cancels {g('attacker')}'s {a.get('move')} at {num(a.get('percent'))}% and answers with {a.get('punish')}",
        "scene_oos": lambda: f"engine: {g('defender')} shields {g('attacker')}'s {a.get('move')} and answers with {a.get('punish')} out of shield",
        "scene_kill": lambda: (f"engine: does {g('attacker')}'s {a.get('move')} KO {g('defender')} at {num(a.get('percent'))}%"
                               if a.get("percent") is not None else
                               f"engine: from what percent {g('attacker')}'s {a.get('move')} KOs {g('defender')}"),
        "plat_drop": lambda: (f"{g('defender')} shields {g('attacker')}'s {a.get('move')} on a platform "
                              f"({a.get('stage')}, {a.get('platform')}), shield drops and uses {a.get('punish')}"),
        "ledgedash": lambda: f"{g('char')}'s best ledgedash on each stage",
        "replay_ledgedash": lambda: f"{_setw(a)}: how {g('char')} players ledgedash",
        "edgeguard": lambda: (f"engine: {g('attacker')}'s {a.get('move')} from the {a.get('start') or 'stage'} against "
                              f"{g('victim')}'s recoveries on {I.STAGE_NAMES.get(a.get('stage') or 'FD', a.get('stage'))}"),
        "doctor": lambda: "what is set up on this PC",
        "help": lambda: "what this app can do",
    }
    return m[intent]()
