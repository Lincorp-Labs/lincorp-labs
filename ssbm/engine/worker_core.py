"""The engine protocol's frame machinery, shared by every worker backend: a "run" plan (trace rows, per-port step
programs, hit reactions, stop and idle conditions, prefix forks) advanced one point at a time.

Stdlib only and free of any emulator API: a backend passes `read(type, addr)` (memory at a point) and
`apply(frame)` (the pads for the frame about to run), and may pass `read_row(ops)` (one call for a whole trace row:
the sim reads it from one memory snapshot per struct) and `fork_save(slot, snapshot)` / `fork_drop(slot)` (the game
state kept at a fork point, see below). ssbm.sim.worker (melee-sim-light) imports it; the Dolphin worker gets it
embedded as the module W (ssbm.engine.felk.worker_script writes felk_worker.py plus this file into one script, as
Felk runs one file). One copy of the logic: `python -m ssbm.sim check` compares the two backends.

Timeline: a point is the start of a frame, before its logic runs. A plan of n frames records trace[0..n] and applies
inputs[0..n-1]; see felk_worker.py's header for every option ("steps", "pads" cycling, "react", "stop", "idle").

Prefix forks (2026-10-25, the follow-up search's escape runs): runs that share every input up to a point share the game
state there, so the state can be saved once and the rest started from it. A plan's "fork" is one of
  {"probe": [{"slot": S, "port": P, "steps": [...], "keep": "always"|"stopped"}, ...]}
      each probe is a step machine for port P run beside the port's real program and never applied: at every point
      its pad must equal the pad the real program applies (else the run raises: the prefix was not shared). At the
      point where its last step ends the plan's state is snapshotted (fork_snapshot) and the backend asked to keep
      the game state under S (fork_save); "stopped" keeps it only if the plan's stop condition fired by the end
      (the follow-up search: only a follow-up that hit gets escapes). The reply's "fork" says per slot {"at": the point,
      or None when the probe never completed (then any plan whose port-P steps begin with the probe's steps is this
      run, frame for frame), "ended": the probe's step ends, "kept": whether the state is held}.
  {"load": S}
      the plan starts at the snapshot's point from that saved game state (fork_resume): its trace, step ends and
      reactions up to there are the snapshot's, and it must match the snapshot's signature (the same trace ops,
      every, n, stop, idle, reactions, frame inputs before the point, and per port the steps up to the one in
      progress; for port P the probe's steps). Exact by construction: identical inputs on identical state give
      identical states, so the snapshot is the state the full run would have reached.
"""
from __future__ import annotations

NEUTRAL = {"A": False, "B": False, "X": False, "Y": False, "Z": False, "Start": False, "Up": False, "Down": False,
           "Left": False, "Right": False, "L": False, "R": False, "StickX": 0.0, "StickY": 0.0,
           "CStickX": 0.0, "CStickY": 0.0, "TriggerLeft": 0.0, "TriggerRight": 0.0}

CMP = {"eq": lambda a, b: a == b, "ne": lambda a, b: a != b, "lt": lambda a, b: a < b, "le": lambda a, b: a <= b,
       "gt": lambda a, b: a > b, "ge": lambda a, b: a >= b, "in": lambda a, b: a in b,
       "notin": lambda a, b: a not in b, "band": lambda a, b: (int(a) & int(b)) != 0}


def cond_value(read, t, a):
    """A condition reads one address, or the sum of a list of them (e.g. position + ECB offset)."""
    return sum(read(t, x) for x in a) if isinstance(a, list) else read(t, a)


def _band(a, b):
    return (int(a) & int(b)) != 0


def _isin(a, b):
    return a in b


def _notin(a, b):
    return a not in b


import operator as _op  # noqa: E402

# the same tests as CMP, as plain functions (a group is checked several times a frame: 2026-11-10 profile)
_FAST = {"eq": _op.eq, "ne": _op.ne, "lt": _op.lt, "le": _op.le, "gt": _op.gt, "ge": _op.ge, "in": _isin,
         "notin": _notin, "band": _band}
_COMPILED: dict = {}


def _compile(group) -> tuple:
    """A condition group as ((type, addr or tuple of addrs, test, value), ...): "in" / "notin" lists as frozensets
    when every member is hashable (membership is the same: equal numbers hash alike)."""
    out = []
    for t, a, o, v in group:
        if o in ("in", "notin") and isinstance(v, list):
            try:
                v = frozenset(v)
            except TypeError:
                pass
        out.append((t, tuple(a) if isinstance(a, list) else a, _FAST[o], v))
    return tuple(out)


def holds(read, group) -> bool:
    """Every condition of the group holds (a group is compiled once, keyed by the list object: plans keep their
    condition lists alive while they run, and the cache is cleared with each new plan)."""
    c = _COMPILED.get(id(group))
    if c is None or c[0] is not group:
        c = _COMPILED[id(group)] = (group, _compile(group))
    for t, a, f, v in c[1]:
        x = read(t, a) if a.__class__ is not tuple else sum(read(t, y) for y in a)
        if not f(x, v):
            return False
    return True


def groups(conds) -> list:
    """An "idle" entry: one group of conditions [[t, addr, op, v], ...], or a list of groups (any one holding)."""
    return conds if conds and isinstance(conds[0][0], list) else [conds]


def new_machine(steps: list) -> dict:
    return {"steps": steps, "i": 0, "k": 0, "ended": []}


def new_plan(msg: dict, rid) -> dict:
    _COMPILED.clear()
    steps = {p: new_machine(v) for p, v in (msg.get("steps") or {}).items()}
    react = {p: {**r, "damage": set(r["damage"]), "k": 0, "post": 0, "hits": []}
             for p, r in (msg.get("react") or {}).items()}
    fk = msg.get("fork") or {}
    probes = [{"slot": p["slot"], "port": str(p["port"]), "keep": p.get("keep", "always"), "m": new_machine(p["steps"]),
               "at": None, "saved": False} for p in fk.get("probe", [])]
    return {"id": rid, "inputs": msg.get("inputs", []), "n": int(msg.get("n", len(msg.get("inputs", [])))),
            "ops": msg.get("trace", []), "opkeys": [tuple(x) for x in msg.get("trace", [])],
            "every": max(1, int(msg.get("every", 1))),
            "j": 0, "trace": [], "steps": steps, "react": react,
            "stop": msg.get("stop"), "stop_after": int(msg.get("stop_after", 0)), "stopped": False,
            "idle": msg.get("idle"), "torn": [],
            # the signature of a fork: what a plan resumed from this one's snapshot must share
            "sig": {"ops": msg.get("trace", []), "every": max(1, int(msg.get("every", 1))),
                    "n": int(msg.get("n", len(msg.get("inputs", [])))), "stop": msg.get("stop"),
                    "stop_after": int(msg.get("stop_after", 0)), "idle": msg.get("idle"), "react": msg.get("react")},
            "probes": probes, "fork_load": fk.get("load")}


def advance(m: dict, read, j: int):
    """One port's step machine at point j: the steps whose frames are used up or whose conditions hold end here,
    then the current step's pad for this frame (None once the program is over)."""
    while m["i"] < len(m["steps"]):
        st_ = m["steps"][m["i"]]
        if "frames" in st_:
            done = m["k"] >= st_["frames"]
        else:
            # "until": every condition holds; "until_any": every condition of any one group
            groups = [st_["until"]] if "until" in st_ else st_["until_any"]
            done = m["k"] >= st_.get("max", 1 << 30) or any(holds(read, g) for g in groups)
        if not done:
            break
        m["ended"].append(j)
        m["i"] += 1
        m["k"] = 0
    if m["i"] < len(m["steps"]):
        stp = m["steps"][m["i"]]
        # "pads": cycled one per frame (e.g. a tilt and neutral alternating: SDI every other frame)
        pad = stp["pads"][m["k"] % len(stp["pads"])] if "pads" in stp else stp["pad"]
        m["k"] += 1
        return pad
    return None


def step_pads(pl, read):
    """Advance each port's step machine at this point and return its pad (or None when done)."""
    return {p: advance(m, read, pl["j"]) for p, m in pl["steps"].items()}


def react_pads(pl, frame, read):
    """Hit reactions: override a port's pad while it is in hitlag in a damage state, and for a few frames after
    (hitlag 2 = the last frozen frame: its input is what DI and ASDI read on exit)."""
    for p, r in pl["react"].items():
        h = read(r["hitlag"][0], r["hitlag"][1])
        m = read(r["motion"][0], r["motion"][1])
        if "upto" in r and len(r["hits"]) >= r["upto"] and not r["post"]:
            continue                        # "upto": n: only the first n hits get this reaction
        if h > 0 and m in r["damage"]:
            if not r["post"]:
                r["hits"].append(pl["j"])
                # "by_hit": [pads for hit 1, for hit 2, ...]: each hit its own DI ([] = none), "pads" after the list
                bh = r.get("by_hit")
                r["cur"] = bh[len(r["hits"]) - 1] if bh and len(r["hits"]) <= len(bh) else r["pads"]
            pads = r.get("cur", r["pads"])
            if pads:
                if h > 2:
                    frame[p] = pads[r["k"] % len(pads)]
                    r["k"] += 1
                else:
                    frame[p] = r.get("last") or pads[0]
            r["post"] = r.get("tail", 3) + 1
        elif r["post"] > 1:
            pads = r.get("cur", r["pads"])
            if pads:
                frame[p] = pads[0]
            r["post"] -= 1
        elif r["post"] == 1:
            r["post"], r["k"] = 0, 0


# ---- prefix forks ----------------------------------------------------------------------------------------------
def _pad_key(pad) -> dict:
    """A pad as the inputs it asserts: None, {} and a neutral dict are the same input (every backend converts them
    to the same raw row)."""
    return {k: v for k, v in (pad or {}).items() if v}


def _marks(pl) -> dict:
    """The plan's mutable state at the top of a point, as the lengths of its append-only lists and the counters:
    enough to rebuild the snapshot once a probe completes later in the same point (fork_snapshot)."""
    return {"j": pl["j"], "n": pl["n"], "stopped": pl["stopped"], "trace": len(pl["trace"]), "torn": len(pl["torn"]),
            "steps": {p: (m["i"], m["k"], len(m["ended"])) for p, m in pl["steps"].items()},
            "react": {p: (r["k"], r["post"], len(r["hits"]), r.get("cur")) for p, r in pl["react"].items()},
            "probes": [(pr["m"]["i"], pr["m"]["k"], len(pr["m"]["ended"])) for pr in pl["probes"]],
            "padhook": dict(pl["padhook"], samples=list(pl["padhook"]["samples"])) if pl.get("padhook") else None}


def fork_snapshot(pl, marks: dict, probe: dict, pm0: tuple) -> dict:
    """The plan's state at the top of the point where `probe` completed (its port's machine being the probe's own,
    at the state pm0 it had at the top), plus the signature a resumed plan must match."""
    steps = {p: {"i": i, "k": k, "ended": pl["steps"][p]["ended"][:n]} for p, (i, k, n) in marks["steps"].items()}
    steps[probe["port"]] = {"i": pm0[0], "k": pm0[1], "ended": probe["m"]["ended"][:pm0[2]]}
    sig_steps = {p: pl["steps"][p]["steps"][:i + 1] for p, (i, _k, _n) in marks["steps"].items()}
    sig_steps[probe["port"]] = probe["m"]["steps"][:pm0[0] + 1]
    return {"j": marks["j"], "n": marks["n"], "stopped": marks["stopped"], "trace": pl["trace"][:marks["trace"]],
            "torn": pl["torn"][:marks["torn"]], "steps": steps,
            "react": {p: {"k": k, "post": post, "hits": pl["react"][p]["hits"][:n], "cur": cur}
                      for p, (k, post, n, cur) in marks["react"].items()},
            "padhook": marks["padhook"],
            "sig": {**pl["sig"], "inputs": pl["inputs"][:marks["j"]], "steps": sig_steps}}


def fork_resume(pl, snap: dict) -> None:
    """Start `pl` at the snapshot's point: its state up to there is the snapshot's. Raises when the plan would not
    have produced that state (its signature differs)."""
    sig = snap["sig"]
    for key in ("ops", "every", "n", "stop", "stop_after", "idle", "react"):
        if pl["sig"][key] != sig[key]:
            raise RuntimeError(f"fork load: this run's {key!r} differs from the saved run's")
    if pl["inputs"][:snap["j"]] != sig["inputs"]:
        raise RuntimeError("fork load: the frame inputs before the fork point differ from the saved run's")
    if set(pl["steps"]) != set(sig["steps"]):
        raise RuntimeError(f"fork load: ports with step programs {sorted(pl['steps'])} against the saved run's "
                           f"{sorted(sig['steps'])}")
    for p, st_ in sig["steps"].items():
        if pl["steps"][p]["steps"][:len(st_)] != st_:
            raise RuntimeError(f"fork load: port {p}'s steps up to the fork point differ from the saved run's")
    pl["j"], pl["n"], pl["stopped"] = snap["j"], snap["n"], snap["stopped"]
    pl["trace"] = list(snap["trace"])
    pl["torn"] = list(snap["torn"])
    for p, s in snap["steps"].items():
        m = pl["steps"][p]
        m["i"], m["k"], m["ended"] = s["i"], s["k"], list(s["ended"])
    for p, s in snap["react"].items():
        r = pl["react"][p]
        r["k"], r["post"], r["hits"] = s["k"], s["post"], list(s["hits"])
        if s["cur"] is not None:
            r["cur"] = s["cur"]
    if snap.get("padhook") is not None:
        pl["padhook"] = dict(snap["padhook"], samples=list(snap["padhook"]["samples"]))
    pl["resumed"] = True


def _probe_point(pl, pads: dict, frame: dict, marks: dict | None, read, fork_save) -> None:
    """The pending probes at this point: each advanced beside the real program (pad for pad), the ones that
    complete here snapshotted and their game state kept."""
    for pr, pm0 in zip(pl["probes"], marks["probes"] if marks else [None] * len(pl["probes"])):
        if pr["at"] is not None:
            continue
        pm, p = pr["m"], pr["port"]
        pad = advance(pm, read, pl["j"])
        if pm["i"] >= len(pm["steps"]):
            pr["at"] = pl["j"]
            if fork_save is not None and marks is not None and pl["j"] > 0:
                fork_save(pr["slot"], fork_snapshot(pl, marks, pr, pm0))
                pr["saved"] = True
            continue
        actual = pads[p] if p in pads else frame.get(p)
        if _pad_key(pad) != _pad_key(actual):
            raise RuntimeError(f"fork probe {pr['slot']!r}: port {p}'s program applies {_pad_key(actual)} at point "
                               f"{pl['j']}, the probe {_pad_key(pad)}: the prefix is not shared")


def plan_point(pl, read, apply, read_row=None, fork_save=None, fork_drop=None) -> dict | None:
    """At a point: record the trace row, then apply the next inputs (returns None) or finish (returns the reply,
    without "frame", which the backend adds). read_row(ops): the trace row's values in one call (else one read per
    op); fork_save / fork_drop: the backend's keeping of a probe's game state (module docstring).

    Memory is one state for the whole point (the inputs are applied after every read, the backend's own writes come
    after this returns), so each address is read once per point: the trace row first, when the point records one,
    and the stop, idle, step, probe and reaction conditions from it where they name a traced field (2026-10-25:
    the follow-up search's conditions read mostly fields of its trace, 3.85 us a read on the sim)."""
    cache: dict = {}

    def cread(t, a):
        k = (t, a)
        v = cache.get(k, cache)
        if v is cache:
            v = cache[k] = read(t, a)
        return v

    def row_values() -> list:
        row = read_row(pl["ops"]) if read_row is not None else [read(t, a) for t, a in pl["ops"]]
        cache.update(zip(pl["opkeys"], row))
        return row
    pending = [pr for pr in pl["probes"] if pr["at"] is None]
    marks = _marks(pl) if pending and fork_save is not None else None
    row = row_values() if pl["j"] % pl["every"] == 0 else None
    if pl["stop"] and not pl["stopped"] and pl["j"] < pl["n"] and any(holds(cread, g) for g in pl["stop"]):
        pl["stopped"] = True
        pl["n"] = min(pl["n"], pl["j"] + pl["stop_after"])
    if pl["idle"] and pl["j"] < pl["n"]:
        for p, conds in pl["idle"].items():
            m = pl["steps"].get(p)
            if m is not None and m["i"] >= len(m["steps"]) and any(holds(cread, g) for g in groups(conds)):
                pl["n"] = pl["j"]
                break
    if row is None and pl["j"] == pl["n"]:
        row = row_values()
    if row is not None:
        pl["trace"].append([pl["j"]] + row)
    if pl["j"] < pl["n"]:
        frame = dict(pl["inputs"][pl["j"]]) if pl["j"] < len(pl["inputs"]) else {}
        pads = step_pads(pl, cread) if pl["steps"] else {}
        if pending:
            _probe_point(pl, pads, frame, marks, cread, fork_save)
        for p, pad in pads.items():
            frame[p] = pad if pad is not None else NEUTRAL
        if pl["react"]:
            react_pads(pl, frame, cread)
        apply(frame)
        pl["j"] += 1
        return None
    reply = {"id": pl["id"], "trace": pl["trace"]}
    if pl["steps"]:
        reply["steps"] = {p: m["ended"] for p, m in pl["steps"].items()}
    if pl["react"]:
        reply["react"] = {p: r["hits"] for p, r in pl["react"].items()}
    if pl["torn"]:
        reply["torn"] = pl["torn"]
    if pl["probes"]:
        out = {}
        for pr in pl["probes"]:
            kept = pr["saved"] and (pr["keep"] != "stopped" or pl["stopped"])
            if pr["saved"] and not kept and fork_drop is not None:
                fork_drop(pr["slot"])
            out[pr["slot"]] = {"at": pr["at"], "ended": pr["m"]["ended"], "kept": kept}
        reply["fork"] = out
    return reply
