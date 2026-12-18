"""Stretches: the frames of a worker_core plan run in C (scripts/simlight/hook/msl_stretch.c), for the sim worker.

At a point of a plan, `try_stretch` works out how many points from here can only be "record the trace row, apply
the same inputs, step" (worker_core.plan_point with no step ending, no stop, idle, probe or hit reaction firing),
and the break groups that would end that early: the current steps' until groups, the probes', the stop groups (not
yet stopped), the idle groups of finished programs, and per hit reaction (hitlag > 0 and motion in its damage set).
C runs those points, checking the break groups before each one, and hands back the rows; the plan's counters are
moved on as plan_point would have moved them. Anything C does not reproduce exactly (a read other than a direct
member or a bitfield, a non-numeric condition value, a reaction still in its after-frames, probe pads differing
from the real ones, per-frame RNG seeds) means no stretch: plan_point handles that point as always.

Proof (2026-11-10): scripts/simlight/replay.py, every reply of recorded worker streams identical with and without
(SSBM_SIM_STRETCH=0 turns it off), python -m ssbm.sim check, and a combo tree node for node.
"""
from __future__ import annotations

import ctypes as C
import os
import struct

from ..engine import worker_core as W

ENABLED = os.environ.get("SSBM_SIM_STRETCH", "1") != "0"
MIN_POINTS = 3                 # shorter stretches are not worth the setup
OPS = {"eq": 0, "ne": 1, "lt": 2, "le": 3, "gt": 4, "ge": 5, "in": 6, "notin": 7, "band": 8}
_INT_GC = {"s8", "u8", "s16", "u16", "s32", "u32"}


class Unsupported(Exception):
    pass


class Stretcher:
    def __init__(self, worker):
        self.w = worker
        lib = worker.sim.lib
        try:
            self.fn = lib.msl_stretch_run
        except AttributeError:
            self.fn = None
            return
        P = C.c_void_p
        self.fn.restype = C.c_int
        self.fn.argtypes = [P, P, P, P, C.c_int, C.c_int, C.c_int, C.c_int, C.c_int, P, P, P, P, C.c_int, P, P, P, P,
                            C.c_int, P, P, P, P]
        self.read_desc: dict = {}             # (t, addr) -> (region, desc without base, bits list, is_int)
        self.row_size = C.sizeof(type(worker.sim.inputs.players[0]))
        self.cache: dict = {}                 # plan-state signature -> compiled C arrays (_compile), per plan
        self._pl = None
        self._out = None
        self._flags = (C.c_int * 2)()

    # ---- reads ----------------------------------------------------------------------------------------------
    def _desc(self, t: str, addr: int):
        d = self.read_desc.get((t, addr))
        if d is not None:
            return d
        sp = self.w.space
        plan = sp._plans.get((t, addr))
        if plan is None:
            plan = sp._plans[(t, addr)] = sp._plan(t, addr)
        if plan[0] == "direct":
            _k, r, n_off, nfmt, bits, signed, is_f = plan
            n_size = struct.calcsize(nfmt)
            if is_f:
                d = (r, [0, n_off, n_size, 0, 0, 0, 0], [], False)
            else:
                if bits >= 64 or n_size > 8:
                    raise Unsupported(f"{t}@{addr:#x}: 64-bit int")
                d = (r, [1, n_off, n_size, bits, int(signed), int(nfmt[1].islower()), 0], [], True)
        elif plan[0] == "bits" and t in _INT_GC:
            _k, r, off, size, units = plan
            enc = [len(units)]
            for g_off, g_size, parts in units:
                enc += [g_off, g_size, len(parts)]
                for n_off, n_size, fs in parts:
                    enc += [n_off, n_size, len(fs)]
                    for first, width, sgn, g_width, shift in fs:
                        enc += [first, width, int(sgn), g_width, shift]
            d = (r, [2, off, size, 8 * size, int(t[0] == "s"), 0, 0], enc, True)
        else:
            raise Unsupported(f"{t}@{addr:#x}: {plan[0]} read")
        self.read_desc[(t, addr)] = d
        return d

    # ---- the stretch ----------------------------------------------------------------------------------------
    def try_stretch(self, pl: dict) -> int:
        """Run what can be run in C from pl's current point; returns the points run (0: none)."""
        if self.fn is None or not ENABLED:
            return 0
        try:
            return self._stretch(pl)
        except Unsupported:
            return 0

    def _limit(self, pl: dict, groups: list, pads: dict) -> int:
        j, n = pl["j"], pl["n"]
        lim = n - j
        if lim < MIN_POINTS:
            return 0
        inputs = pl["inputs"]
        if j < len(inputs):
            f0 = inputs[j]
            k = j + 1
            while k < len(inputs) and k < j + lim and (inputs[k] is f0 or inputs[k] == f0):
                k += 1
            if k - j < lim:
                if k < len(inputs) or (k == len(inputs) and f0 != {}):
                    lim = k - j                 # the frame inputs change (or end into {}) there
        for p, m in pl["steps"].items():
            if m["i"] >= len(m["steps"]):
                pads[p] = ("static", None)
                continue
            lim = min(lim, self._machine(m, groups, pads, p))
            if lim < MIN_POINTS:
                return 0
        for pr in pl["probes"]:
            if pr["at"] is not None:
                continue
            pm, p = pr["m"], pr["port"]
            if pm["i"] >= len(pm["steps"]):
                return 0
            probe_pads: dict = {}
            lim = min(lim, self._machine(pm, groups, probe_pads, p))
            kind, pad = probe_pads[p]
            actual = pads.get(p)
            if actual is None:
                frame = inputs[j] if j < len(inputs) else {}
                actual = ("static", frame.get(p))
            if kind != "static" or actual[0] != "static" or W._pad_key(pad) != W._pad_key(actual[1]):
                return 0
            if lim < MIN_POINTS:
                return 0
        if pl["stop"] and not pl["stopped"]:
            groups.extend(pl["stop"])
        if pl["idle"]:
            for p, conds in pl["idle"].items():
                m = pl["steps"].get(p)
                if m is not None and m["i"] >= len(m["steps"]):
                    groups.extend(W.groups(conds))
        for p, r in pl["react"].items():
            if r["post"]:
                return 0
            groups.append([[r["hitlag"][0], r["hitlag"][1], "gt", 0.0],
                           [r["motion"][0], r["motion"][1], "in", sorted(r["damage"])]])
        return lim

    @staticmethod
    def _machine(m: dict, groups: list, pads: dict, p: str) -> int:
        st = m["steps"][m["i"]]
        k = m["k"]
        if "frames" in st:
            lim = st["frames"] - k
        else:
            lim = st.get("max", 1 << 30) - k
            groups.extend([st["until"]] if "until" in st else st["until_any"])
        if "pads" in st:
            pads[p] = ("cycle", st["pads"], k)
        else:
            pads[p] = ("static", st["pad"])
        return lim

    def _stretch(self, pl: dict) -> int:
        groups: list = []
        pads: dict = {}
        lim = self._limit(pl, groups, pads)
        if lim < MIN_POINTS:
            return 0
        w = self.w
        if pl is not self._pl:                 # a new plan: object ids in the cache keys mean nothing any more
            self._pl = pl
            self.cache.clear()
        frame0 = pl["inputs"][pl["j"]] if pl["j"] < len(pl["inputs"]) else None
        sig = (tuple((p, id(m["steps"][m["i"]]) if m["i"] < len(m["steps"]) else None) for p, m in pl["steps"].items()),
               tuple(id(pr["m"]["steps"][pr["m"]["i"]]) for pr in pl["probes"] if pr["at"] is None),
               pl["stopped"], id(frame0), tuple(w.pads.keys()), tuple(id(v) for v in w.pads.values()),
               tuple(w.native.values()))
        ent = self.cache.get(sig)
        if ent is None:
            ent = self.cache[sig] = self._compile(pl, groups, pads, frame0 if frame0 is not None else {})
        k0 = [0, 0, 0, 0]
        for p, spec in pads.items():
            if spec[0] == "cycle":
                k0[int(p)] = spec[2]
        a_k0 = (C.c_int32 * 4)(*k0)
        n_trace = ent["n_trace"]
        need = lim * max(1, n_trace)
        if self._out is None or len(self._out) < need:
            self._out = (C.c_double * need)()
        out = self._out
        sim = w.sim
        flags = self._flags
        got = self.fn(sim.h, C.addressof(sim.inputs), sim.obs, sim.term, lim, pl["j"], pl["every"], ent["n_reads"],
                      n_trace, ent["reads"], ent["bits"], ent["groups"], ent["vals"], self.row_size, ent["len"], a_k0,
                      ent["off"], ent["rows"], ent["nf"], ent["fighters"], out, ent["scratch"], flags)
        if got < 0:
            raise RuntimeError(f"msl_batch_step: {-1 - got}")
        sim._last.clear()                      # the input rows were written here, not by set_pads
        if got == 0:
            return 0
        sim.frames += got
        # rows: the points j0 + t (t < got) with j % every == 0, values typed as the Python reads give them
        conv = ent["conv"]
        j0, every = pl["j"], pl["every"]
        r = 0
        trace = pl["trace"]
        for t in range(got):
            if (j0 + t) % every == 0:
                base = r * n_trace
                trace.append([j0 + t] + [f(v) for f, v in zip(conv, out[base:base + n_trace])])
                r += 1
        pl["j"] = j0 + got
        for m in pl["steps"].values():
            if m["i"] < len(m["steps"]):
                m["k"] += got
        for pr in pl["probes"]:
            if pr["at"] is None:
                pr["m"]["k"] += got
        if flags[0]:
            w.refresh()
        return got

    def _compile(self, pl: dict, groups: list, pads: dict, frame0: dict) -> dict:
        """The C arrays of a stretch from this plan state: reads (the trace's, then the conditions'), the break
        groups, and each port's input rows (cycled ones in order); kept per state for the rest of the plan."""
        w = self.w
        index: dict = {}
        order: list = []
        for t, a in pl["ops"]:
            key = (t, a)
            if key not in index:
                index[key] = len(order)
            order.append(key)                  # a repeated op is read twice: the row has it twice
        n_trace = len(order)
        enc_groups = [len(groups)]
        vals: list = []
        for g in groups:
            enc_groups.append(len(g))
            for t, a, o, v in g:
                addrs = a if isinstance(a, list) else [a]
                enc_groups.append(len(addrs))
                for x in addrs:
                    key = (t, x)
                    if key not in index:
                        index[key] = len(order)
                        order.append(key)
                    enc_groups.append(index[key])
                if o not in OPS:
                    raise Unsupported(o)
                vs = list(v) if isinstance(v, (list, tuple, set, frozenset)) else [v]
                for x in vs:
                    if x.__class__ not in (int, float) and not isinstance(x, bool):
                        raise Unsupported("value")
                enc_groups += [OPS[o], len(vals), len(vs)]
                vals += [float(x) for x in vs]
        reads, bits, is_int = [], [], []
        for t, a in order:
            r, desc, enc, isint = self._desc(t, a)
            base = r.native()
            if not base:
                raise Unsupported("no object")
            if desc[0] == 2:
                desc = list(desc)
                desc[5] = len(bits)
                bits += enc
            reads += [base] + desc
            is_int.append(isint)
        # the inputs of each port as plan_point + Worker.apply build them: {0..3: None}, the worker's own pads, the
        # frame's inputs, a step program's pad (NEUTRAL when it is over); a falsy pad is no pad
        cyc = {p: [None] for p in range(4)}
        own = {int(p): v for p, v in w.pads.items()}
        for p, v in own.items():
            cyc[p] = [v]
        for p, v in frame0.items():
            if v:
                cyc[int(p)] = [v]
        for p, spec in pads.items():
            if spec[0] == "static":
                pad = spec[1] if spec[1] is not None else W.NEUTRAL
                # plan_point sets frame[p] to the step's pad; Worker.apply skips a falsy one, so the port then has
                # the worker's own pad or none (not the frame's input)
                cyc[int(p)] = [pad] if pad else [own.get(int(p))]
            else:
                lst = [x if x is not None else W.NEUTRAL for x in spec[1]]
                if not all(lst):
                    raise Unsupported("falsy cycled pad")
                cyc[int(p)] = lst
        sim = w.sim
        rows = bytearray()
        cyc_len, cyc_off = [], []
        for p in range(4):
            cyc_off.append(len(rows) // self.row_size)
            cyc_len.append(len(cyc[p]))
            for pad in cyc[p]:
                raw = _raw_for(sim, pad)
                rows += C.string_at(C.addressof(raw), self.row_size)
        nf = len(w.chars)
        fighters = [w.native.get(("f", k), 0) or 0 for k in range(nf)]
        I64 = C.c_int64
        return {"n_trace": n_trace, "n_reads": len(order),
                "reads": (I64 * len(reads))(*reads), "bits": (I64 * max(1, len(bits)))(*bits),
                "groups": (I64 * len(enc_groups))(*enc_groups), "vals": (C.c_double * max(1, len(vals)))(*vals),
                "len": (C.c_int32 * 4)(*cyc_len), "off": (C.c_int32 * 4)(*cyc_off),
                "rows": (C.c_uint8 * len(rows)).from_buffer(rows), "rows_keep": rows, "nf": nf,
                "fighters": (I64 * max(1, nf))(*fighters), "scratch": (C.c_double * len(order))(),
                "conv": [int if is_int[i] else float for i in range(n_trace)]}


def _raw_for(sim, pad):
    """The InputPlayer row Sim.set_pads would write for this pad (its conversion cache)."""
    from .ffi import InputPlayer, to_raw
    key = tuple(sorted(pad.items())) if pad else ()
    raw = sim._raw.get(key)
    if raw is None:
        raw = InputPlayer()
        to_raw(pad, raw)
        if len(sim._raw) < 4096:
            sim._raw[key] = raw
    return raw
