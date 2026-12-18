"""MCP tool `tightness` (registered on ssbm.mcp.tools by file name): how frame tight an input is, from a constructed scene
(ssbm.engine.tightness.scene, on the sim), optionally priced against real players' delays for the same out-of-shield
option (ssbm.replay.shield_episodes over a replay set).

A real replay moment as the source (game + frame) needs a parked re-simulation fork on Dolphin, which only some copies
have: such a copy sets REPLAY to fn(args: dict) -> the result dict (same keys as the scene's, "source": "replay").
"""
from __future__ import annotations

import time
from functools import partial

from . import tightness as TT
from ..mcp.tools import I, N, S, _obj, code, default_backend, tool

EXIT = {"jc nair": "jump nair", "jc fair": "jump fair", "jc bair": "jump bair", "jc uair": "jump uair",
        "jc dair": "jump dair", "shield grab": "shield grab", "jc up smash": "up smash", "wavedash in": "wavedash",
        "wavedash out": "wavedash", "rest oos": "rest", "up-B oos": "up-B", "roll in": "roll in", "roll away": "roll away",
        "spotdodge": "spotdodge", "pound oos": "jump special", "jump shine": "jump special"}
DEFAULT_SET = {"Sk": "ranked/SHEIK_master-master", "Pr": "ranked/JIGGLYPUFF_master-master"}
REPLAY = None                       # fn(args) for the replay-moment source, where a copy has one


def real_delays(action_name: str, real: dict, char: str, vs: str | None) -> dict | None:
    """Real players' delays (0 = on the first free frame) for the out-of-shield option matching `action_name`."""
    from ..replay import corpus as C
    from ..replay import shield_episodes as SE
    ex = {k.lower(): v for k, v in EXIT.items()}.get(str(action_name).strip().lower())
    if not ex:
        return {"error": f"no replay exit matches {action_name!r} (have: {', '.join(EXIT)})"}
    c0 = code(real.get("char") or char)
    st = real.get("set") or (DEFAULT_SET[c0] if c0 in DEFAULT_SET and C.has_set(DEFAULT_SET[c0]) else C.default_set())
    c = code(real.get("char") or char)
    v = real.get("vs", vs)
    v = [code(x) for x in ([v] if isinstance(v, str) else v)] if v else None
    mv = real.get("move")
    mv = [mv] if isinstance(mv, str) else mv
    t = time.time()
    recs = C.scan(st, partial(SE.detect, opts={"side": "shield", "within": 45, "both": False}), char=[c], vs=v,
                  me=C.ME if st == "mine" else None)
    recs = [r for r in recs if "error" not in r and r["exit"] == ex and (not mv or r["move"] in mv)]
    if not recs:
        return {"error": f"no '{ex}' exits for {c}" + (f" vs {v}" if v else "") + (f" after {mv}" if mv else "") + f" in {st}"}
    src = f"shield_episodes '{ex}' delays, {st}, {c}" + (f" vs {'/'.join(v)}" if v else "") + (f", after {'/'.join(mv)}" if mv else "")
    return {"delays": [r["delay"] for r in recs], "source": src + f" ({len(recs)} exits, {time.time() - t:.0f} s scan)"}


@tool(_obj({"action": {"anyOf": [S, {"type": "object"}]}, "chars": {"type": "array", "items": S}, "stage": S,
            "place": {"type": "array"}, "before": {"type": "array"}, "opp": {"type": "array"}, "situation": S,
            "success": S, "game": S, "frame": I, "clock": S, "set": S, "port": I, "char": S, "free": I, "delays": I,
            "gap_range": I, "angle_range": N, "angle_step": N, "within": I, "backend": S, "real": {"type": "object"},
            "facing": I, "toward": I, "drift": {"anyOf": [S, N]}}, ["action"]),
      """How frame tight is an input ('how tight is the JC nair from shield after shine', 'how hard is Rest OOS here'): the
action's delay from the first free frame, each later input's timing and its stick angle are swept, and the answer is the
working window per dimension (frames, degrees), the latest timing that works with its demo and the one-frame-later miss
(tipper), and a difficulty read: inputs, same-frame presses, sequenced gaps, stick window, and the chance a human lands it
(planned: practiced-interval spread 0.49 f consistent / 1.03 f typical and angle spread 4.3 / 7.1 deg, from ranked
masters' ledgedashes; reaction: measured reaction times to the hit; real_players: the share of real players' delays for
the same option inside the window), each with its data source. Delay 0 = the first frame the game takes the first
input, found by trying.
Two sources. (a) A constructed scene (sim, seconds; engine_scene's formats; the actor is p1 = chars[0]): chars, stage
(BF FD YS DL FoD PS), place (default actor in shield at x 0, opponent at 9), opp = the opponent's steps (what he does: the
answer the window is measured against, e.g. Falco shine then jump and dair: [{hold:{B:true,StickY:-1}},
{pads:[{X:true},{}],frames:8}, {hold:{},until:[['self','airborne','==',1]],max:20}, {hold:{CStickY:-1}}]), before = the
actor's steps up to the decision (situation 'shield' default: hold R until the hit lands). (b) Where this copy has replay forks:
a real replay moment (Dolphin fork, ~1 s a run after the moment is parked): game + frame or clock, set, port or char,
free (override); the opponent replays his recorded inputs.
action: a name (shield: jc nair/fair/bair/uair/dair, jc up smash, shield grab, wavedash in/out, roll in/away, spotdodge,
up-B oos, rest oos / pound oos for Puff, jump shine for Fox/Falco, shield drop <aerial> / shield drop rest on platforms;
situation ground: jc grab, grab, rest, jump rest...; air: aerials, air dodge, rest) or custom {events:[{pad:{R:true,X:true}},
{pad:{A:true}, gap:'auto'|n, hold:1, angle:{deg:17, toward:1}}], first:['KneeBend'], came_out:['AttackAirN']} (in-game stick
units). success: 'hit_first' (default: the opponent hit or grabbed first, with this move, within `within` frames, default
45) | 'came_out'. delays (default 30 scene / 12 replay), gap_range, angle_range / angle_step: sweep limits (a sweep stops
once its window has closed). real: {set, char, vs, move} prices the delay window against real players' delays for the
same out-of-shield option (default set: the actor's ranked master set; ~15-45 s scan). drift: the main stick held sideways
from the first press to the last ('toward' | 'away' | 'none' | a number, + = toward him; default none, Puff's Rest oos
toward); from a replay where nothing works the player's own drift and timing are tried as the anchor. Jigglypuff fully
supported.""")
def tightness(action, chars=None, stage: str = "FD", place=None, before=None, opp=None, situation: str = "shield",
              success: str = "hit_first", game: str | None = None, frame: int | None = None, clock: str | None = None,
              set: str | None = None, port: int | None = None, char: str | None = None, free: int | None = None,  # noqa: A002
              delays: int | None = None, gap_range: int | None = None, angle_range: float = 30, angle_step: float = 5,
              within: int = 45, backend: str | None = None, real: dict | None = None, facing: int | None = None,
              toward: int | None = None, drift=None) -> dict:
    t0 = time.time()
    if game:
        if REPLAY is None:
            raise ValueError("a replay moment (game) is not available in this copy: give chars for a constructed scene")
        out = REPLAY({"action": action, "game": game, "frame": frame, "clock": clock, "set": set, "port": port,
                      "char": char, "free": free, "situation": situation, "success": success, "delays": delays,
                      "gap_range": gap_range, "angle_range": angle_range, "angle_step": angle_step, "within": within,
                      "real": real, "facing": facing, "toward": toward, "drift": drift})
    else:
        if not chars:
            raise ValueError("give chars (a constructed scene) or game (a replay moment)")
        cs = [code(c) for c in chars]
        samples = real_delays(action, real, cs[0], real.get("vs", cs[1])) if real is not None and isinstance(action, str) else None
        out = {"source": "scene", **TT.scene(chars, action, stage, place, before, opp, situation, success,
                                             delays if delays is not None else 30, gap_range if gap_range is not None else 15,
                                             angle_range, angle_step, within, backend or default_backend(),
                                             facing=facing, toward=toward, drift=drift,
                                             samples=samples if samples and "delays" in samples else None)}
        if samples and "error" in samples and "difficulty" in out:
            out["difficulty"]["chance"]["real_players"] = samples
        out["seconds"] = round(time.time() - t0, 1)
    _trim_demo(out)
    return out


def _trim_demo(out: dict) -> None:
    """Keep the demos but drop the engine_scene's per-frame step list length when long (compact JSON)."""
    for k in ("edge", "tipper"):
        d = (out.get(k) or {}).get("demo", {}).get("engine_scene")
        if d:
            prog = d["inputs"][0]
            merged = []
            for s in prog:
                if merged and "frames" in s and "frames" in merged[-1] and s.get("hold") == merged[-1].get("hold") \
                        and "until" not in s and "until" not in merged[-1]:
                    merged[-1]["frames"] += s["frames"]
                else:
                    merged.append(dict(s))
            d["inputs"][0] = merged


SMOKE_NEEDS = ("sim",)          # scripts/mcp_smoke.py skips smoke() until the sim is built


def smoke(check) -> None:
    """Sim, constructed (~30 s with two boots): Sheik's JC nair out of shield after a Falco shine that he jumps out of
    and presses nair at once has a 2-frame window (delay 0-1, A 3-4 frames after X; engine 2026-12-04), and Puff's Rest out of
    shield after a Fox shine on Pokemon Stadium comes out and hits first."""
    falco = [{"hold": {"B": True, "StickY": -1}}, {"pads": [{"X": True}, {}], "frames": 8},
             {"hold": {}, "until": [["self", "airborne", "==", 1]], "max": 20}, {"hold": {"CStickY": -1}},
             {"hold": {}, "frames": 80}]
    r = tightness("jc nair", chars=["Sk", "Fc"], place=[{"x": 0, "state": "shield"}, {"x": 9}], opp=falco)
    w = r["window"]
    check("tightness: Sheik JC nair after Falco shine -> jump dair: delay 0-1, X->A 3-4",
          w["delay"]["ranges"] == [[0, 1]] and w["gap X -> nair"]["ranges"] == [[3, 4]], w)
    fox = [{"hold": {"B": True, "StickY": -1}}, {"pads": [{"X": True}, {}], "frames": 8}, {"hold": {}, "frames": 80}]
    r = tightness("rest oos", chars=["Pr", "Fx"], stage="PS", place=[{"x": 0, "state": "shield"}, {"x": 8}], opp=fox)
    check("tightness: Puff Rest OOS after a Fox shine (PS) has a working window",
          r["window"]["delay"]["width"] >= 1 and r["difficulty"]["chance"]["planned_typical"]["p"] > 0, r["window"])
