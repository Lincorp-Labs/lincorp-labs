"""Engine pools and input programs: the engine-level core every search, study and tool runs on.

EnginePool boots `workers` engines (Dolphin or melee-sim-light, ssbm.engine.sim) frozen at a scenario and runs
branches on them in parallel; a branch is a {slot: Program}, a Program being per-frame inputs or a step program whose
steps end on symbolic conditions (who, field, op, value) resolved here to worker conditions. The common motion-state
sets (MS, CAPTURED, DAMAGE, ...) and trace helpers (trace_ops, split) live here too.

Kept in the engine package so the engine core stands on its own; higher-level search modules build on it.
"""
from __future__ import annotations

import collections
import os
import sys
import threading
from dataclasses import dataclass, field

from .. import decomp
from . import layout as L
from . import trace as _trace
from .apply import Applier
from .felk import Engine
from .gecko import MatchSpec, Slot
from .sim import launch_engine


MS = decomp.common_motion_states()
NAMES = decomp.invert(MS)


def ms(*names: str) -> list[int]:
    return [MS["ftCo_MS_" + n] for n in names]


GROUND_ACTIONABLE = set(ms("Wait", "WalkSlow", "WalkMiddle", "WalkFast", "Turn", "TurnRun", "Dash", "Run", "RunBrake",
                           "Squat", "SquatWait", "SquatRv", "GuardOn", "Guard", "KneeBend",
                           # teetering: an aerial's landing lag on a platform edge with momentum outward is cut into
                           # Ottotto (the edge cancel); jump, smash, jab, shield all come out on its first frame
                           # (Sheik's dair on Yoshi's side platform, sim, 2026-10-13: 2 frames of LandingAirLw, not 20)
                           "Ottotto", "OttottoWait"))
AIR_ACTIONABLE = set(ms("JumpF", "JumpB", "JumpAerialF", "JumpAerialB", "Fall", "FallF", "FallB", "FallAerial",
                        "FallAerialF", "FallAerialB"))
DEAD = {v for k, v in MS.items() if k.startswith(("ftCo_MS_Dead", "ftCo_MS_Rebirth"))}   # incl. the respawn platform
CLIFF_STATES = {MS[n] for n in MS if n.startswith("ftCo_MS_Cliff")}
GUARD = set(ms("GuardOn", "Guard", "GuardSetOff", "GuardReflect"))
SHIELD_STUN = ms("GuardSetOff")[0]
CAPTURED = {v for k, v in MS.items() if k.startswith("ftCo_MS_Capture")}
DOWN = set(ms("DownBoundU", "DownBoundD", "DownWaitU", "DownWaitD", "DownDamageU", "DownDamageD"))
DOWN_WAIT = set(ms("DownWaitU", "DownWaitD"))
TUMBLE = set(ms("DamageFall", "DamageFlyHi", "DamageFlyN", "DamageFlyLw", "DamageFlyTop", "DamageFlyRoll"))
TECHED = set(ms("Passive", "PassiveStandF", "PassiveStandB"))
GETUP = {"stand": ms("DownStandU", "DownStandD"), "getup attack": ms("DownAttackU", "DownAttackD"),
         "roll forward": ms("DownFowardU", "DownFowardD"), "roll back": ms("DownBackU", "DownBackD"),
         "tech in place": ms("Passive"), "tech forward": ms("PassiveStandF"), "tech back": ms("PassiveStandB")}
ALLOW_INTERRUPT = 0x80                      # Fighter.allow_interrupt = fp+0x2218 bit 0 (MSB-first bitfield)
SHIELD = {"R": True, "TriggerRight": 1.0}
# step-condition fields: name -> (type, Fighter field, extra offset), defined once in ssbm.engine.trace
COND_FIELDS = _trace.FIELDS
ATTACKING = {MS[n] for n in MS if n.startswith(("ftCo_MS_Attack", "ftCo_MS_LandingAir"))}
DAMAGE = {MS[n] for n in MS if n.startswith("ftCo_MS_Damage")}      # hitlag in these is a hit taken
SPECIAL_MIN = MS["ftCo_MS_Count"]          # character-specific states (specials among them) start here


def cond(who: str, fld: str, op: str, value) -> list:
    return [who, fld, op, sorted(value) if isinstance(value, (set, frozenset)) else value]


@dataclass
class Program:
    name: str
    family: str
    params: dict
    frames: list[dict] = field(default_factory=list)
    steps: list[dict] | None = None

    def at(self, j: int) -> dict:
        return self.frames[j] if j < len(self.frames) else {}

    def describe(self) -> list:
        return self.steps if self.steps is not None else self.frames



def actionable_any(who: str = "self", landing_lag: float | None = None) -> list[list]:
    """until_any groups: a grounded actionable state, an airborne one (jumping or falling), or the interrupt bit
    (IASA; in a damage state it marks the end of hitstun). The airborne group was added 2026-10-10: Jump*/Fall*
    never set the 0x2218 interrupt bit (engine-checked: full hop, short hop, double jump), so before it a fighter
    already rising or falling at the start "waited" until it landed or the step's cap ran out."""
    out = [[cond(who, "motion", "in", GROUND_ACTIONABLE)], [cond(who, "motion", "in", AIR_ACTIONABLE)],
           [cond(who, "iasa", "band", ALLOW_INTERRUPT)]]
    if landing_lag is not None:
        # a plain landing can be interrupted from the fighter's normal landing lag on (ftCo_Landing_IASA: anim frame
        # >= co_attrs.normal_landing_lag); it never sets the interrupt bit, so without this group a landed fighter
        # "waited" out the whole Landing animation (~20 frames late; found 2026-10-11 on S2J's string)
        out.append([cond(who, "motion", "eq", MS["ftCo_MS_Landing"]), cond(who, "frame", "ge", float(landing_lag))])
    return out

# ---- engines ----------------------------------------------------------------------------
def resolve_conds(fps: list[int | None], group: list, self_slot: int = 0, other_slot: int = 1) -> list:
    """Symbolic conditions (who, field, op, value) -> worker conditions [type, addr, op, value];
    who is "self", "other" or a fighter slot."""
    conds = []
    for who, fld, op, value in group:
        t, name, extra = COND_FIELDS[fld]
        fp = fps[who if isinstance(who, int) else self_slot if who == "self" else other_slot]
        if isinstance(name, list):               # a sum of fields
            addr = [fp + L.fighter_offset(n) + off for n, off in name]
        else:
            addr = fp + (L.fighter_offset(name) if name else 0) + extra
        conds.append([t, addr, op, value])
    return conds


def resolve_steps(fps: list[int | None], steps: list[dict], self_slot: int, other_slot: int) -> list[dict]:
    """Symbolic step conditions (who, field, op, value) -> worker conditions [type, addr, op, value]."""
    def resolve(group: list) -> list:
        return resolve_conds(fps, group, self_slot, other_slot)
    out = []
    for st in steps:
        st = dict(st)
        if "until" in st:
            st["until"] = resolve(st["until"])
        if "until_any" in st:                    # any one group of conditions
            st["until_any"] = [resolve(g) for g in st["until_any"]]
        out.append(st)
    return out


def branch_inputs(fps: list, progs: dict[int, Program], horizon: int) -> tuple[list[dict], dict]:
    """Per-frame inputs for frame programs and resolved step programs, for one branch."""
    slots = list(progs)
    inputs = [{slot: pr.at(j) for slot, pr in progs.items() if pr.steps is None} for j in range(horizon)]
    steps = {}
    for slot, pr in progs.items():
        if pr.steps is not None:
            other = next((s for s in slots if s != slot), 1 - slot)
            steps[slot] = resolve_steps(fps, pr.steps, slot, other)
    return inputs, steps


BUTTONS = ("A", "B", "X", "Y", "Z", "L", "R", "Start", "Up", "Down", "Left", "Right")
# the RNG seed written into every non-exact root state (EnginePool); SSBM_RNG_SEED=boot keeps each engine's own
RNG_SEED = None if os.environ.get("SSBM_RNG_SEED", "") == "boot" else int(os.environ.get("SSBM_RNG_SEED", "1"), 0)
# backends on which EnginePool.run uses prefix forks (run(forks=)); proven node for node on the sim
# (2026-10-25); the Dolphin worker has the same code but no such proof, so forks are ignored there
FORK_BACKENDS = ("sim",)


class EnginePool:
    """`workers` engines frozen at the scenario: applied through game logic (Applier), or, with
    start_state, loaded from a parked savestate (ssbm.replay.resim: an exact replay moment), which
    every branch releases after loading."""

    def __init__(self, sc: dict, workers: int = 4, start_state: str | None = None, preroll=None,
                 backend: str | None = None, stage_hold: dict | None = None):
        """preroll(eng): run after the scenario is applied and before the root savestate, to reach
        a moment the applier cannot set directly (e.g. a throw already released). backend: "sim"
        (melee-sim-light, ssbm.engine.sim) or "dolphin"; default SSBM_ENGINE, else the sim."""
        from ..engine.sim import backend_default
        self.sc, self.n, self.start_state, self.preroll = sc, workers, start_state, preroll
        # a frozen stage condition (ssbm.analysis.stagecond), held from the match start: in "boot", so every scenario
        # applied, every branch and every reapply runs under it (sim engines: the replay stage-event path)
        self.stage_hold = stage_hold or sc.get("stage_hold")
        self.backend = backend or ("dolphin" if self.stage_hold and "ps" in self.stage_hold else backend_default())
        if self.stage_hold and "ps" in self.stage_hold and self.backend == "sim":
            raise ValueError("a Pokemon Stadium form needs backend='dolphin' (the sim is Frozen Stadium)")
        if start_state and self.backend == "sim":
            raise ValueError("start_state (an exact replay moment's Dolphin savestate) needs backend='dolphin'")
        self.engines: list[Engine] = []
        self.apply_reports: list[dict] = []
        self.fps: dict[int, list] = {}
        self.step_ends: dict = {}             # branch key -> {port: [frame each step ended]}
        self.forks: dict = {}                 # fork slot -> where it is held and what its probe found (run(forks=))
        self.last_runs = 0                    # engine runs in the last run() (branches answered by a copy excluded)
        self.last_stolen = 0                  # of them, fork loads an idle engine ran from the root instead

    def __enter__(self) -> "EnginePool":
        slots: list[Slot | None] = [None] * 4
        for p in self.sc["players"]:
            slots[p["port"] - 1] = Slot(p["character"], color=p.get("costume", 0) or 0)
        while slots and slots[-1] is None:
            slots.pop()
        spec = MatchSpec(self.sc["stage"], slots)
        errs: list[BaseException] = []

        def boot(i: int) -> None:
            eng = None
            try:
                # draw=False: nothing to see in a hidden Null-video engine, and skipping the draw pass halves the run time
                eng = launch_engine(spec, self.backend, name=f"search{i}", speed=0.0, video="Null", services=True,
                                    draw=False)
                eng.wait_for_match()
                if self.stage_hold and "ps" in self.stage_hold:   # Pokemon Stadium form: Dolphin only (stadium.py)
                    from . import stadium
                    stadium.transform(eng, self.stage_hold["ps"])
                elif self.stage_hold:
                    eng.call("stagehold", **self.stage_hold)
                if not self.start_state:
                    eng.save("boot")              # the match start, kept for reapply (another scenario, same match)
                rep = self._apply(eng, self.sc)
                self.engines.append(eng)
                self.apply_reports.append(rep)
            except BaseException as e:  # noqa: BLE001 - reported below
                errs.append(e)
                if eng is not None:      # launched, then failed: an engine left running at full speed holds a core
                    try:
                        eng.close()
                    except Exception:  # noqa: BLE001
                        pass

        ths = [threading.Thread(target=boot, args=(i,)) for i in range(self.n)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        if not self.engines:
            raise RuntimeError(f"no engine booted: {errs[:1]}") from (errs[0] if errs else None)
        if errs:                         # fewer engines than asked for: the pool works, more slowly
            print(f"WARNING: {len(errs)} of {self.n} engines did not boot: {type(errs[0]).__name__}: {errs[0]}",
                  file=sys.stderr)
        return self

    def _apply(self, eng: Engine, sc: dict) -> dict:
        """The scenario applied on an engine standing at the match start, the RNG seed written, the result saved as
        the root "root"; the fighter pointers cached."""
        if self.start_state:
            eng.load_file(self.start_state)
            rep = {"state_file": self.start_state, "exact": True}
        else:
            rep = Applier(eng, sc).apply()
        if self.preroll:
            rep = {**rep, "preroll": self.preroll(eng)}
        if not self.start_state and RNG_SEED is not None:
            # Melee's RNG seed differs from boot to boot (menu and load timing), and each worker boots its
            # own engine, so without this a random choice (the tumble roll, DamageFlyRoll, taken with
            # HSD_Randf in ftCo_Damage) depended on which worker ran a job. Exact replay states keep theirs.
            eng.mem(writes=[("u32", L.symbols()["seed"].address, RNG_SEED)])
            rep = {**rep, "rng_seed": RNG_SEED}
        eng.save("root")
        self.fps[id(eng)] = eng.fighter_ptrs()
        return rep

    def reapply(self, sc: dict) -> list[dict]:
        """Another scenario of the same match (characters, costumes, stage) applied on every engine from the match
        start it booted to ("boot"), replacing the root: one pool for a sweep's cells instead of a boot per
        cell (2026-10-25: booting six sim engines was 5.9 s of a 25 s cell). The state a cell starts from is the one
        a fresh pool reaches: the same engine, the same match start, the same apply and seed write."""
        if self.start_state:
            raise ValueError("reapply: a pool on an exact replay state keeps that moment")
        want = [(p["character"], p.get("costume", 0) or 0) for p in sc["players"]]
        have = [(p["character"], p.get("costume", 0) or 0) for p in self.sc["players"]]
        if (sc.get("stage_hold") or self.stage_hold) and sc.get("stage_hold") != self.stage_hold:
            raise ValueError(f"reapply: stage condition {sc.get('stage_hold')} differs from the pool's {self.stage_hold}")
        if want != have or sc["stage"] != self.sc["stage"]:
            raise ValueError(f"reapply: {want} on {sc['stage']} is another match than {have} on {self.sc['stage']}")
        reps: list = [None] * len(self.engines)
        errs: list = []

        def one(i: int, eng: Engine) -> None:
            try:
                eng.load("boot")
                reps[i] = self._apply(eng, sc)
            except BaseException as e:  # noqa: BLE001 - raised below, once every engine has stopped
                errs.append(e)
        ths = [threading.Thread(target=one, args=(i, e)) for i, e in enumerate(self.engines)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        if errs:
            # a thread's failure used to die alone: the pool then took the new scenario as applied and every later run
            # started from the previous scenario's root, with no error anywhere
            raise errs[0]
        self.sc, self.apply_reports, self.step_ends = sc, reps, {}
        return reps

    def __exit__(self, *exc) -> None:
        torn = sum(e.torn_rows for e in self.engines)
        if torn:   # rows read mid-logic (felk.dolphin_ini): expected 0 with the default 2x emulated CPU
            print(f"WARNING: {torn} trace rows were read while the game's logic was still running", file=sys.stderr)
        for e in self.engines:
            e.close()

    def _react(self, eng: Engine, spec: dict | None) -> dict | None:
        """{slot: reaction} -> worker hit reactions with that fighter's addresses."""
        if not spec:
            return None
        fps = self.fps[id(eng)]
        return {s: {**r, "hitlag": ["f32", fps[s] + L.fighter_offset("x195c_hitlag_frames")],
                    "motion": ["s32", fps[s] + L.fighter_offset("motion_id")], "damage": sorted(DAMAGE)}
                for s, r in spec.items()}

    def add_root(self, name: str, path: str) -> None:
        """Every engine loads a savestate file and keeps it as the root `name`, for branches that
        start from a later moment (a combo tree's nodes): run(..., root=name)."""
        errs: list = []

        def one(eng: Engine) -> None:
            try:
                eng.load_file(path)
                eng.save(name)
            except BaseException as e:  # noqa: BLE001 - raised below, once every engine has stopped
                errs.append(e)
        ths = [threading.Thread(target=one, args=(e,)) for e in self.engines]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        if errs:
            # until 2026-11-10 a thread's failure (a savestate the library refuses) died alone, and the caller met
            # a KeyError for the missing root later
            raise errs[0]

    def add_scenario_root(self, name: str, sc: dict) -> list[dict]:
        """Every engine applies another scenario with the same characters (other positions,
        facings, states) from the boot root and keeps it as the root `name`: one pool for a grid
        of setups instead of a boot per setup. Returns the apply reports."""
        reps: list = [None] * len(self.engines)
        errs: list = []

        def one(i: int, eng: Engine) -> None:
            try:
                eng.load("root")
                reps[i] = Applier(eng, sc).apply()
                eng.save(name)
            except BaseException as e:  # noqa: BLE001 - raised below (as add_root): else an older root of this name ran on
                errs.append(e)
        ths = [threading.Thread(target=one, args=(i, e)) for i, e in enumerate(self.engines)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        if errs:
            raise errs[0]
        return reps

    def drop_root(self, name: str) -> None:
        self.forks_clear()
        for eng in self.engines:
            eng.call("drop", slot=name)

    def forks_clear(self) -> None:
        """Drop every fork state the engines hold (run(forks=)): one call per engine."""
        if not self.forks:
            return
        by_eng: dict = {}
        for slot, f in self.forks.items():
            by_eng.setdefault(id(f["engine"]), (f["engine"], []))[1].append(slot)
        for eng, slots in by_eng.values():
            eng.call("drop", slots=slots)
        self.forks = {}

    def capture(self, progs: dict, horizon: int, ops: list, path: str, root: str = "root", react: dict | None = None,
                stop: list | None = None, stop_after: int = 0, seed: int | None = None) -> list:
        """Run one branch on the first engine (from `root`) and write the state where it ended to
        a savestate file (stop: as in run, e.g. the frame a hit's hitlag ends). Returns its trace. seed: the game's
        RNG seed written first (combo.run(rng_chance=True): the same branch under another random stream)."""
        eng = self.engines[0]
        eng.load(root)
        if seed is not None:
            eng.mem(writes=[("u32", L.symbols()["seed"].address, int(seed) & 0xFFFFFFFF)])
        inputs, steps = branch_inputs(self.fps[id(eng)], progs, horizon)
        stops = [resolve_conds(self.fps[id(eng)], g) for g in stop] if stop else None
        rows = eng.run(inputs, trace=ops, steps=steps or None, n=horizon, react=self._react(eng, react),
                       stop=stops, stop_after=stop_after)
        eng.save_file(path)
        return rows

    def run(self, branches: list[tuple], horizon: int, ops: list, every: int = 1, progress=None,
            stop: list | None = None, stop_after: int = 0, root: str = "root", idle: dict | None = None,
            forks: dict | None = None) -> list:
        """branches: [(key, {slot: Program})] or [(key, {slot: Program}, {slot: reaction})], a
        reaction being a felk_worker hit reaction (situations.di_reactions) for that slot's fighter.
        stop: groups of symbolic conditions (slot, field, op, value) that end a branch early,
        stop_after frames after any one group holds entirely. root: the savestate every branch
        starts from (add_root). idle: {slot: symbolic conditions}: a branch ends at the first frame where that
        slot's step program is over and all hold (felk_worker "idle"; nothing after it can change the outcome), or
        {slot: [groups of them]}: any one group.
        forks: prefix forks (worker_core's "fork"; on the backends in FORK_BACKENDS, else ignored), by branch key:
          {"probe": [(slot, port, steps, keep)]}: the branch also runs a probe step machine for that port and keeps
            the game state where its steps end (keep "always" or "stopped": only if the branch's stop fired);
          {"load": slot}: the branch starts from that state on the engine holding it, its trace up to there the
            probing run's. A probe that never completed means the branch is the probing run frame for frame: its
            rows are copied, nothing runs. A branch whose state was not kept runs from the root as any other, as
            does a pinned branch an idle engine steals (both exact; self.forks says what happened to each slot).
        Returns [(key, trace rows)] in input order; self.last_runs counts the engine runs."""
        done = [0]
        lock = threading.Lock()
        out: list = [None] * len(branches)
        use_forks = forks and self.backend in FORK_BACKENDS
        shared: collections.deque = collections.deque()
        pinned: dict = {id(e): collections.deque() for e in self.engines}
        runs, stolen = [0], [0]
        for i, b in enumerate(branches):
            f = forks.get(b[0]) if use_forks else None
            if f and "load" in f:
                fs = self.forks.get(f["load"])
                if fs is None:
                    raise ValueError(f"run: branch {b[0]!r} loads fork {f['load']!r}, which no probe of this pool made")
                if fs["at"] is None:              # the probe never completed: this branch is the probing run itself
                    out[i] = (b[0], fs["rows"])
                    self.step_ends[b[0]] = {**fs["ends"], fs["port"]: fs["ended"]}
                    done[0] += 1
                    continue
                if fs["kept"]:
                    pinned[id(fs["engine"])].append((i, b, f))
                    continue
                f = None
            shared.append((i, b, f))

        def take(eng: Engine):
            with lock:
                mine = pinned[id(eng)]
                if mine:
                    return mine.popleft()
                if shared:
                    return shared.popleft()
                # nothing of its own left: a branch pinned to the busiest engine, run from the root instead
                longest = max(pinned.values(), key=len)
                if longest:
                    i, b, _f = longest.pop()
                    stolen[0] += 1
                    return i, b, None
            return None

        errs: list = []

        def work(eng: Engine) -> None:
            try:
                work_(eng)
            except BaseException as e:  # noqa: BLE001 - raised once every engine has stopped
                errs.append(e)

        def work_(eng: Engine) -> None:
            fps = self.fps[id(eng)]
            while True:
                job = take(eng)
                if job is None or errs:
                    return
                i, (key, progs, *rest), f = job
                fork = None
                if f and "load" in f:
                    fork = {"load": f["load"]}
                else:
                    eng.load(root)
                    if self.start_state and root == "root":
                        from ..replay.resim import release
                        release(eng)
                    if f and "probe" in f:
                        slots = list(progs)
                        fork = {"probe": [{"slot": s, "port": p, "keep": keep,
                                           "steps": resolve_steps(fps, st, p, next((o for o in slots if o != p), 1 - p))}
                                          for s, p, st, keep in f["probe"]]}
                inputs, steps = branch_inputs(fps, progs, horizon)
                react = self._react(eng, rest[0] if rest else None)
                stops = [resolve_conds(fps, g) for g in stop] if stop else None
                idles = {s: [resolve_conds(fps, x, s) for x in g] if g and isinstance(g[0], list)
                         else resolve_conds(fps, g, s) for s, g in idle.items()} if idle else None
                rows = eng.run(inputs, trace=ops, every=every, steps=steps or None, n=horizon, react=react,
                               stop=stops, stop_after=stop_after, idle=idles, fork=fork)
                self.step_ends[key] = eng.last_steps or {}
                out[i] = (key, rows)
                if fork and "probe" in fork:
                    for s, p, _st, _keep in f["probe"]:
                        r = eng.last_fork[s]
                        self.forks[s] = {"engine": eng, "at": r["at"], "ended": r["ended"], "kept": r["kept"],
                                         "port": str(p), "rows": rows, "ends": self.step_ends[key], "key": key}
                with lock:
                    runs[0] += 1
                    done[0] += 1
                if progress:
                    progress(done[0], len(branches))

        ths = [threading.Thread(target=work, args=(e,)) for e in self.engines]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        self.last_runs, self.last_stolen = runs[0], stolen[0]
        if errs:
            # a worker's failure (an engine error, a fork probe refused) ends the whole call: until 2026-10-25 the
            # thread died alone and the caller got None rows
            raise errs[0]
        return out


# ---- outcomes ---------------------------------------------------------------------------
FIELDS = ["motion", "frame", "x", "y", "airborne", "percent", "hurt", "intang", "stocks", "flags2218", "hitlag"]


def trace_ops(eng: Engine, slots: list[int], fields: list[str] = FIELDS) -> list:
    """Per fighter of `slots`, the reads of `fields` (any of FIELDS, in that order; the follow-up search reads 8 of them,
    combo.TRACE, since 2026-10-12): split(rows, n, fields) names them back."""
    fps = eng.fighter_ptrs()
    ops = []
    for s in slots:
        fp = fps[s]
        pos = fp + L.fighter_offset("cur_pos")
        op = {"motion": ("s32", fp + L.fighter_offset("motion_id")), "frame": ("f32", fp + L.fighter_offset("cur_anim_frame")),
              "x": ("f32", pos), "y": ("f32", pos + 4), "airborne": ("s32", fp + L.fighter_offset("ground_or_air")),
              "percent": ("f32", fp + L.fighter_offset("x1830_percent")), "hurt": ("s32", fp + L.fighter_offset("x198C")),
              "intang": ("s32", fp + L.fighter_offset("x1990")),
              "stocks": ("s8", L.player_slot(s) + L.STATIC_PLAYER["stocks"][0]),
              "flags2218": ("u8", fp + 0x2218), "hitlag": ("f32", fp + L.fighter_offset("x195c_hitlag_frames"))}
        ops += [op[f] for f in fields]
    return ops


def split(rows: list, n_fighters: int, fields: list[str] = FIELDS) -> list[list[dict]]:
    k = len(fields)
    per = [[] for _ in range(n_fighters)]
    for row in rows:
        for i in range(n_fighters):
            vals = row[1 + i * k:1 + (i + 1) * k]
            d = dict(zip(fields, vals))
            d["j"] = row[0]
            per[i].append(d)
    return per
