"""The standing follow-up library: a character's grounded moves as step programs from a standing Wait, by the names the
follow-up search uses ("down tilt", "forward smash", "sh nair", "fh fair late", "dash attack +4", "grab", ...).

The reach envelopes (ssbm.analysis.reach) and the edgeguard tools (ssbm.analysis.edgeguard, eg_moves, the MCP tool
`edgeguard`) measure and press these. They are the follow-up search's own follow_ups(toward, grounded) in its default
state: no hub (not inside a shine), no extra moves, aerials without the L-cancel / fast-fall twins, ready as soon as
the attacker is actionable (actionable_any with no landing lag given, no throw being measured). The follow-up search adds
its run-time variants on top; where that module exists, a check holds the two equal (follow_ups_check smoke).

    from ssbm.engine import followups as FU
    dict(FU.follow_ups(1.0, True))["down tilt"]      # the steps, stick toward = +1
"""
from __future__ import annotations

from .pad import stick
from .pool import MS, actionable_any, cond
from .setups import aerial_pad

HORIZON = 90                         # frames a follow-up is traced (the follow-up search's horizon)
# kinds the reach envelopes cannot judge (fighter hitboxes from a standing start on open ground): projectiles and item
# hits, and moves whose path depends on where the stage ends
ALWAYS_RUN = ("needles", "run off", "side B")
AERIALS = ("nair", "fair", "uair", "bair", "dair")
WAITS = (0, 2, 4, 8, 12)             # frames of dash toward the victim before the move (2: a short turn-around)


def attacker_ready() -> list[list]:
    """The attacker's "ready" groups: the first actionable frame (no landing lag given)."""
    return actionable_any("self", None)


def follow_ups(toward: float, grounded: bool = True) -> list[tuple[str, list[dict]]]:
    """(name, steps) for the attacker; toward = stick x from the attacker to the victim. grounded: from the ground
    (short / full hop aerials and the ground moves) or from the air (aerials, double-jump aerials)."""
    ready = {"pad": {}, "until_any": attacker_ready(), "max": 60}
    air = [cond("self", "airborne", "eq", 1)]
    squat = {"pads": [{"X": True}, {}], "until_any": [[cond("self", "motion", "eq", MS["ftCo_MS_KneeBend"])], air], "max": 20}
    drift = [{"pad": {"StickX": toward}, "frames": 20}]
    out: list[tuple[str, list[dict]]] = []
    for w in WAITS:
        move = [{"pad": {"StickX": toward}, "frames": w}] if w else []
        tag = f" +{w}" if w else ""
        for a in AERIALS:
            act = [{"pad": aerial_pad(a, toward), "frames": 1}] + drift
            for late in (0, 5):
                lt = " late" if late else ""
                hold = [{"pad": {"StickX": toward}, "frames": late}] if late else []
                if grounded:
                    # X pulsed until the jumpsquat (a press in a smash turn is dropped and a held X never presses again)
                    sh = [squat, {"pad": {"StickX": toward}, "until": air, "max": 15}]
                    fh = [squat, {"pad": {"X": True, "StickX": toward}, "until": air, "max": 15}]
                    out.append((f"sh {a}{lt}{tag}", [ready] + move + sh + hold + act))
                    out.append((f"fh {a}{lt}{tag}", [ready] + move + fh + hold + act))
                else:
                    out.append((f"{a}{lt}{tag}", [ready] + move + hold + act))
                    out.append((f"dj {a}{lt}{tag}", [ready] + move + [{"pad": {"X": True, "StickX": toward}, "frames": 1}]
                                + hold + act))
        if grounded:
            out.append((f"up smash{tag}", [ready] + move + [{"pad": {"CStickY": 1.0}, "frames": 1}]))
            # a tilt input during a dash is a dash attack: from +4 the tilts duplicate "dash attack +w" and are left out
            if w <= 2:
                out.append((f"up tilt{tag}", [ready] + move + [{"pad": {**stick(0.0, 0.5), "A": True}, "frames": 1}]))
            if not w:
                out.append((f"forward tilt{tag}", [ready] + move + [{"pad": {**stick(0.5 * toward, 0.0), "A": True}, "frames": 1}]))
                out.append((f"down tilt{tag}", [ready] + move + [{"pad": {**stick(0.0, -0.5), "A": True}, "frames": 1}]))
            if w >= 4:   # A while dashing: after 1-3 frames of dash a forward smash (a fresh smash tap), from 4 a dash attack
                out.append((f"dash attack{tag}", [ready] + move + [{"pad": {"StickX": toward, "A": True}, "frames": 1}]))
            out.append((f"forward smash{tag}", [ready] + move + [{"pad": {"CStickX": toward}, "frames": 1}]))
            out.append((f"down smash{tag}", [ready] + move + [{"pad": {"CStickY": -1.0}, "frames": 1}]))
            out.append((f"grab{tag}", [ready] + move + [{"pad": {"Z": True}, "frames": 1}]))
            out.append((f"side B{tag}", [ready] + move + [{"pad": {"B": True, "StickX": toward}, "frames": 1}]))
    return out
