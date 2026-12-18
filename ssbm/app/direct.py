"""Searches over the target's percent on one placed scene.

engine_scene (ssbm.mcp.tools) places the fighters and saves a state for every variant of `place`, and a percent is
part of `place`: a KO search over 30 percents is 30 placements. In Dolphin a placement costs seconds and each saved
state stays in the emulator's memory (a KO search measured 2026-12-04: 94 runs, 581 s, 3.4 GB). ssbm.engine.quick's
Scene can write the percent on a loaded state instead, so here a scene is placed once per spacing and run as often
as needed, the search stops at the first percent that decides it, and the states are dropped afterwards.

    with Direct(tools, ["Pr", "Fx"]) as dx:
        key = dx.place({"x": 0, "facing": 1}, {"x": 2, "facing": -1})
        rows = dx.run(key, [p1_steps, p2_steps], frames=220, percent=40)      # rows[j]["p2"]["motion"] ...

Steps and conditions are written as for engine_scene (ssbm.app.intents) and converted by the tools' own helpers, so
the two paths press the same inputs; ssbm.app.intents.run_kill gives the same percents on either.
"""
from __future__ import annotations


class Direct:
    def __init__(self, tools, chars: list[str], stage: str = "FD"):
        self.T, self.chars = tools, list(chars)
        self.backend = tools.default_backend()
        self.sc = tools._scene(chars[0], chars[1], stage, self.backend)
        self.keys: list[str] = []
        self.runs = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()

    def place(self, p1: dict, p2: dict) -> str:
        key = self.sc.place(p1=dict(p1), p2=dict(p2))
        self.keys.append(key)
        return key

    def run(self, key: str, inputs: list, frames: int, percent: float | None = None) -> list[dict]:
        T = self.T
        self.runs += 1
        return self.sc.run(key, p1=T._steps(inputs[0], self.chars, 0), p2=T._steps(inputs[1], self.chars, 1),
                           n=int(frames), percent=(None, percent))

    def pred(self, cond: list):
        """A condition in engine_scene's form (['p2', 'motion', 'in', ['Dead*']]) as a function of a row."""
        return self.T._pred(cond, self.chars)

    def motion_name(self, slot: int, motion) -> str:
        return self.T._names(self.chars[slot]).get(motion, str(motion))

    def release(self) -> None:
        """Drop the states this object saved in the engine (best effort: an engine that cannot just keeps them)."""
        for k in self.keys:
            try:
                self.sc.eng.call("drop", slot=k)
            except Exception:  # noqa: BLE001
                break
        self.keys.clear()


def release_placed(tools) -> None:
    """Drop the states engine_scene has saved so far (its cache of placed scenes), so a long session of sweeps in
    Dolphin does not keep every one of them in memory. The next call places again what it needs."""
    import json
    for key, slot in list(tools._PLACED.items()):
        try:
            chars, stage, backend, _ = json.loads(key)
            sc = tools._SCENES.get((chars[0], chars[1], stage, backend))
            if sc is not None:
                sc.eng.call("drop", slot=slot)
        except Exception:  # noqa: BLE001
            pass
        tools._PLACED.pop(key, None)
