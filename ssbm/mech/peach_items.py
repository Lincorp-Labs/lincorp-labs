"""Peach's forward smash items (golf club, frying pan, tennis racket): the game's rule, their hitboxes, and forcing one.

Decomp ftPe_AttackS4_Enter (ft/kinds/ftPeach/ftpeachattacks4.c): msid = HSD_Randi(3) + ftPe_MS_AttackS4Club, drawn
again while it equals fp->u.pe.attacks4_motion_id (the item she last pulled), then stored there. So the item is never
the previous one: after a club the next forward smash is pan or racket, 50/50. The remembered item is ftCo_MS_None
when the fighter is set up (ftpeach.c), so the first forward smash is 1/3 each.

Forcing an item in the engine (studies, clips): remember another item so the wanted one can come, and try RNG
seeds until the press draws it. The draw happens inside the press frame after anything else that frame draws, so the
seed is found by trying it on that engine from that state (exact; a computed LCG step would miss those draws).

    from ssbm.mech import peach_items as PI
    PI.ITEMS                       # {"club": motion id, "pan": ..., "racket": ...} from the decomp's enum
    PI.next_odds("club")           # {"pan": 0.5, "racket": 0.5}
    PI.press(eng, fp, "racket", {"CStickX": 1.0}, other_pads={1: pad})   # step the press frame drawing the racket
    combo.run(..., root_hook=PI.root_hook("pan"), root_tag="item=pan")     # a tree whose starter press pulls the pan
    PI.hitboxes("racket")          # damage / angle / knockback of each hitbox (data/gt/fighters/Pe.json)
"""
from __future__ import annotations

import json
from functools import lru_cache

from ..config import DATA
from ..engine import layout as L

NAMES = ("club", "pan", "racket")
MOTION = {"club": "AttackS4Club", "pan": "AttackS4Pan", "racket": "AttackS4Racket"}


@lru_cache(maxsize=1)
def _ids() -> dict[str, int]:
    from ..replay.convert import motion_names, roster
    names = motion_names(next(r.kind for r in roster() if r.code == "Pe"))
    by_name = {n.split("_MS_")[-1]: i for i, n in names.items()}
    return {k: by_name[v] for k, v in MOTION.items()}


def __getattr__(name: str):
    if name == "ITEMS":                       # resolved from the decomp on first use
        return dict(_ids())
    raise AttributeError(name)


def item_of(motion_id: int) -> str | None:
    return next((k for k, v in _ids().items() if v == motion_id), None)


def remembered_offset() -> int:
    """Fighter offset of ftPeach_FighterVars.attacks4_motion_id (the item she last pulled)."""
    return L.fighter_var_offset("ftPeach", "attacks4_motion_id")


def next_odds(last: str | None) -> dict[str, float]:
    """The next forward smash's item odds given the last one pulled (None: the stock's first, 1/3 each)."""
    rest = [n for n in NAMES if n != last]
    return {n: 1 / len(rest) for n in rest}


# the remembered item written to make each one possible; fixed (not "any other"), since the seed found depends on it
# and so does every later draw (the 100%+ tumble roll): the first studies' choice, kept so their results reproduce
ENABLE = {"club": "pan", "pan": "club", "racket": "pan"}


def enabling(item: str) -> str:
    """The remembered item written so that `item` can come (ENABLE)."""
    return ENABLE[item]


SEEDS = [(0x1234567 + 7919 * k) & 0xFFFFFFFF for k in range(64)]


def writes(fp: int, item: str, seed: int) -> list[tuple]:
    return [("u32", fp + remembered_offset(), _ids()[enabling(item)]), ("u32", L.symbols()["seed"].address, seed)]


def press(eng, fp: int, item: str, pad: dict, port: int = 0, other_pads: dict | None = None,
          slot: str = "_press") -> int | None:
    """Step one frame pressing `pad` (a forward smash input) so that Peach pulls `item`. Returns the seed used, or
    None when Peach could not forward smash on that frame (e.g. she was already hit)."""
    eng.save(slot)
    for k, seed in enumerate(SEEDS):
        if k:
            eng.load(slot)
        eng.mem(writes=writes(fp, item, seed))
        eng.run([{port: pad, **(other_pads or {})}])
        m = eng.mem([("s32", fp + L.fighter_offset("motion_id"))])[0]
        if m == _ids()[item]:
            eng.drop(slot)
            return seed
        if m not in _ids().values():
            eng.drop(slot)
            return None
    eng.drop(slot)
    raise RuntimeError(f"could not force {item}")


def root_hook(item: str, slot: int = 0, pad: dict | None = None):
    """combo.run(root_hook=...): Peach (slot) pulls `item` on a forward smash pressed on the root's first frame.
    Leaves the engine at the root with the item and seed written (the state to keep)."""
    pad = pad or {"CStickX": 1.0}

    def hook(eng, fps) -> None:
        fp = fps[slot]
        eng.save("_ih")
        seed = press(eng, fp, item, pad, port=slot, slot="_ih2")
        if seed is None:
            raise RuntimeError(f"Peach cannot forward smash from this root ({item})")
        eng.load("_ih")
        eng.mem(writes=writes(fp, item, seed))
        eng.drop("_ih")
    return hook


@lru_cache(maxsize=1)
def _gt() -> dict:
    return json.loads((DATA / "gt" / "fighters" / "Pe.json").read_text(encoding="utf-8"))


def hitboxes(item: str) -> list[dict]:
    """The item swing's hitboxes (damage, angle, kbg, bkb, size, frames) from the exported game data."""
    want = f"ftPe_MS_{MOTION[item]}"
    m = next(m for m in _gt()["motions"] if want in m.get("states", []))
    return m["summary"]["hitboxes"]
