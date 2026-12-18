"""A skill proxy for a replay's players, from the replay's own frames.

Per player:
  lcancel      L-cancel success rate over lagged aerial landings: Slippi's post-frame l_cancel
               field is 1 (success) or 2 (missed) on the frame an aerial lands into its
               LandingAir state; at least MIN_LANDINGS needed
  autocancel   share of aerial landings that skipped the landing lag (the aerial landed into a
               plain Landing/other grounded state instead of LandingAir*): those are never
               judged as L-cancels, so they do not dilute the rate
  sheik_fair_autocancel   for Sheik: auto-cancelled forward airs over all of her forward airs
               that landed (a good marker of skill)
  apm          new presses of A, B, X, Y, Z, L, R per minute (physical buttons, pre-frame)

Used to pick higher-level games out of public replay sets: no one
number is skill, but low-level play is reliably low on all of them.
"""
from __future__ import annotations

from pathlib import Path

from . import slp

BUTTONS = 0x0100 | 0x0200 | 0x0400 | 0x0800 | 0x0010 | 0x0020 | 0x0040   # A B X Y Z R L (physical bits)
MIN_LANDINGS = 8
AERIALS = {65: "nair", 66: "fair", 67: "bair", 68: "uair", 69: "dair"}       # AttackAir* action states
LANDING_AIR = {70, 71, 72, 73, 74}                                           # LandingAir* (lagged)
LANDING = 42                                                                 # plain Landing: auto-cancelled
VERSION = 2
SHEIK = 7                                                                    # internal character id


def skill(path: str | Path) -> dict:
    r = slp.parse(path)
    ports = r.active_ports()
    st = {p: {"ok": 0, "miss": 0, "lagged": 0, "auto": 0, "fair_auto": 0, "fair_lag": 0, "presses": 0,
              "prev_buttons": 0, "prev_state": None, "prev_air": None, "char": None,
              "judged_off_lag": 0} for p in ports}
    frames = 0
    for i in sorted(r.frames):
        if i < 0:                                # the countdown before GO
            continue
        fr = r.frames[i]
        frames += 1
        for p in ports:
            s, po, pr = st[p], fr.post.get(p), fr.pre.get(p)
            if pr is not None:
                b = pr.get("physical_buttons", 0) & BUTTONS
                s["presses"] += bin(b & ~s["prev_buttons"]).count("1")
                s["prev_buttons"] = b
            if po is None:
                continue
            s["char"] = po.get("character", s["char"])
            a, air = po.get("action_state"), po.get("airborne")
            if po.get("lcancel") in (1, 2):
                s["ok" if po["lcancel"] == 1 else "miss"] += 1
                if a not in LANDING_AIR:
                    s["judged_off_lag"] += 1     # the check that auto-cancels are never judged
            # an aerial landing: in an AttackAir state while airborne, grounded now, into its
            # LandingAir state (lagged) or a plain Landing (auto-cancelled); anything else (hit on
            # the landing frame) counts as neither. In public tournament games the only judged
            # L-cancel outside a LandingAir state was a landing hit on the same frame.
            if s["prev_state"] in AERIALS and s["prev_air"] and not air and (a in LANDING_AIR or a == LANDING):
                lagged = a in LANDING_AIR
                s["lagged" if lagged else "auto"] += 1
                if AERIALS[s["prev_state"]] == "fair" and s["char"] == SHEIK:
                    s["fair_lag" if lagged else "fair_auto"] += 1
            s["prev_state"], s["prev_air"] = a, air
    minutes = max(frames / 3600.0, 1e-6)
    out = {"version": VERSION, "frames": frames, "players": {}}
    for p in ports:
        s = st[p]
        n, landed = s["ok"] + s["miss"], s["lagged"] + s["auto"]
        fair = s["fair_auto"] + s["fair_lag"]
        out["players"][str(p)] = {
            "character": s["char"], "lcancel": round(s["ok"] / n, 3) if n >= MIN_LANDINGS else None, "judged": n,
            "aerial_landings": landed, "autocancel": round(s["auto"] / landed, 3) if landed else None,
            "sheik_fair_landings": fair, "sheik_fair_autocancel": round(s["fair_auto"] / fair, 3) if fair else None,
            "apm": round(s["presses"] / minutes, 1), "judged_off_lag": s["judged_off_lag"]}
    return out
