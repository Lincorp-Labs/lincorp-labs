"""Pokemon Stadium held in one transformation (2026-12-11: a question asked how Puff's Rollout behaves on the grass
form, and the engine could only run the base layout).

Dolphin only. melee-sim-light is built as Frozen Stadium (its grStadium_801D4548 returns at once and the transformation
loader is compiled out, data/simlight/.../grpstadium.c), so a transformation cannot exist there.

How (grStadium_801D4548, the Stadium controller, map gobj 2, its Ground's u.stadium vars):
  state xDC 0 counts xD8 down; when the count was below zero it picks the next form, xDE, with HSD_Randi from
  {3 fire, 4 grass, 6 rock, 9 water} (5 = the base layout), then states 1-5 load the form's file, sink the old
  layout, raise the new one, and state 6 sets xD8 to the form's duration and returns to 0.
  transform() sets xD8 to -1 and tries RNG seeds until the pick is the asked form (about four tries), runs the
  transition until state 0 again, then writes xD8 = 0x7FFFFFFF: the count never runs out, so the form holds for the
  rest of the match (about 1.1 years of frames). The fighters stand at their spawns meanwhile; place them after.

Offsets come from the decomp at runtime: StageInfo.map_gobjs (gr/types.h) and grStadium_GroundVars' gp+ annotations.

    from ssbm.engine import stadium
    stadium.transform(eng, "grass")      # eng: a Dolphin Engine standing in a Pokemon Stadium match, paused
"""
from __future__ import annotations

import re
from functools import lru_cache

from ..config import DECOMP
from . import layout as L

FORMS = {"fire": 3, "grass": 4, "rock": 6, "water": 9}
BASE = 5
CONTROLLER = 2          # grStadium_801D10F8(2): the map gobj whose proc runs grStadium_801D4548
HOLD = 0x7FFFFFFF


@lru_cache(maxsize=1)
def offsets() -> dict:
    """{"map_gobjs": offset in StageInfo, "xD8"/"xDC"/"xDE": Ground offsets} from gr/types.h; raises if the decomp
    moved them."""
    text = (DECOMP / "src" / "melee" / "gr" / "types.h").read_text(encoding="utf-8")
    si = text[text.index("struct StageInfo {"):]
    si = si[:si.index("\n};")]
    # map_gobjs[64] is followed by x280, named for its offset, so map_gobjs starts 64 pointers before it
    m = re.search(r"Ground_GObj\*\s+map_gobjs\[(\d+)\];\s*\n\s*HSD_JObj\*\s+x([0-9A-Fa-f]+)\[", si)
    if not m:
        raise LookupError("StageInfo: map_gobjs followed by x<offset> not found in gr/types.h")
    out = {"map_gobjs": int(m.group(2), 16) - 4 * int(m.group(1))}
    gv = text[text.index("struct grStadium_GroundVars {"):]
    gv = gv[:gv.index("};")]
    for name in ("xD8", "xDC", "xDE"):
        f = re.search(r"gp\+([0-9A-Fa-f]+)\s*\*/\s*[\w ]+\s+" + name + r"\s*;", gv)
        if not f:
            raise LookupError(f"grStadium_GroundVars.{name}: no gp+ annotation")
        out[name] = int(f.group(1), 16)
    if out["xDC"] + 2 != out["xDE"]:
        raise LookupError("grStadium_GroundVars: xDE no longer follows xDC (the until() read relies on it)")
    return out


def _ground(eng) -> int:
    o = offsets()
    gobj = eng.mem(reads=[("u32", L.symbols()["stage_info"].address + o["map_gobjs"] + 4 * CONTROLLER)])[0]
    if not gobj:
        raise RuntimeError("Pokemon Stadium controller gobj not found (is the match on Pokemon Stadium?)")
    gp = eng.mem(reads=[("u32", gobj + L.GOBJ_USER_DATA)])[0]
    if not gp:
        raise RuntimeError("Pokemon Stadium controller has no Ground")
    return gp


def state(eng) -> dict:
    """The controller now: state xDC, form xDE (name), countdown xD8."""
    o, gp = offsets(), _ground(eng)
    d8, dc, de = eng.mem(reads=[("s32", gp + o["xD8"]), ("s16", gp + o["xDC"]), ("s16", gp + o["xDE"])])
    name = {v: k for k, v in FORMS.items()}.get(de, "base" if de == BASE else de)
    return {"state": dc, "form": name, "countdown": d8}


def transform(eng, form: str, tries: int = 64, max_frames: int = 4000) -> dict:
    """Turn the Stadium into `form` (fire / grass / rock / water) and hold it. Returns {form, seed_tries, frames}."""
    if form not in FORMS:
        raise ValueError(f"Pokemon Stadium form {form!r}: one of {', '.join(FORMS)}")
    if getattr(eng, "backend", None) == "sim" or type(eng).__name__ == "SimEngine":
        raise ValueError("Pokemon Stadium transformations need the Dolphin backend (the sim is Frozen Stadium)")
    o, gp = offsets(), _ground(eng)
    want = FORMS[form]
    now = state(eng)
    if now["state"] != 0 or now["form"] != "base":
        raise RuntimeError(f"Pokemon Stadium is not resting in its base layout: {now}")
    seed_addr = L.symbols()["seed"].address
    eng.save("ps_pre")
    got = None
    for k in range(tries):
        eng.load("ps_pre")
        eng.mem(writes=[("s32", gp + o["xD8"], -1), ("u32", seed_addr, 0x5EED0000 + k)])
        eng.run([{}])
        de = eng.mem(reads=[("s16", gp + o["xDE"])])[0]
        if de == want:
            got = k + 1
            break
    eng.drop("ps_pre")
    if got is None:
        raise RuntimeError(f"Pokemon Stadium never picked {form} in {tries} seeds")
    # the transition: states 1..6, then back to 0 with the form set; xDC and xDE read as one u32 (s16 pair)
    r = eng.until([(gp + o["xDC"], "eq", want)], max_frames=max_frames)
    now = state(eng)
    if not r.get("met") or now["state"] != 0 or now["form"] != form:
        raise RuntimeError(f"Pokemon Stadium transition did not finish: {now} ({r})")
    eng.mem(writes=[("s32", gp + o["xD8"], HOLD)])
    return {"form": form, "seed_tries": got, "frames": r.get("waited")}
