"""The sim engine's worker (runs in WSL, or on Windows itself against the native build of ssbm.sim.native; stdlib +
ctypes): one melee-sim-light match behind the same newline-delimited
JSON protocol as Dolphin's felk_worker.py, so ssbm.engine.sim.SimEngine is an Engine like any other.

    python3 ssbm/sim/worker.py --port P --chars Sk,Fx --stage GrNLa.dat [--costumes 0,0] [--symbols JSON]
                               [--rows 0|1] [--rowcheck]

Listens on 127.0.0.1:P (WSL forwards it to Windows' localhost), serves one connection, exits when it closes.
Addresses are Dolphin's (ssbm.sim.memory maps them onto the sim's native structs). Frames run only inside a
command (there is no free-running game): "run" (worker_core plans), "until" (step until conditions hold).

Supported ops: ping mem bytes run until save load drop savefile loadfile pads pause resume bye, plus the sim's own
"motion" / "served" (ssbm.engine.services on this backend). Dolphin-only ops (banner, osd, capture) are accepted and
do nothing; "resim" is refused (replay re-simulation is Dolphin-only).

Trace rows are read in one call per frame (AddressSpace.row_reader; --rows 0 reads one op at a time as before);
--rowcheck reads both ways and raises on any difference. A run's "fork" (worker_core: probes that keep the game
state at a fork point, and runs resumed from one) keeps the sim's save blob with the plan's snapshot in `forks`.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import struct
import sys
import time
import traceback
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from ssbm.engine import worker_core as W          # noqa: E402  (stdlib only)
from ssbm.sim import layout                       # noqa: E402
from ssbm.sim.ffi import Sim                      # noqa: E402
from ssbm.sim.memory import SYNTH_FIGHTER, SYNTH_GOBJ, AddressSpace, Region   # noqa: E402

SAVE_MAGIC = b"SSBMSIM1"     # raw state after the meta
SAVE_MAGIC_Z = b"SSBMSIMZ"   # zlib level 1 (2026-11-10: ~1 MB -> ~65 KB, ~1 ms each way; files written since are this)
STATIC_PLAYER_SIZE = 0xE90


class Worker:
    def __init__(self, a):
        self.chars = a.chars.split(",")
        self.stage = a.stage
        self.costumes = [int(x) for x in a.costumes.split(",")] if a.costumes else [0] * len(self.chars)
        self.symbols = json.loads(a.symbols) if a.symbols else {}
        self.sim = Sim()
        self.space = AddressSpace(layout.build())
        self.native: dict = {}
        self.slots: dict[str, bytes] = {}
        self.forks: dict[str, tuple] = {}          # fork slot -> (save blob, plan snapshot)
        self.pads: dict = {}
        self.alive = True
        self.rows = bool(int(a.rows))
        self.record = to_wsl(a.record) if getattr(a, "record", "") else ""
        self.args = {k: v for k, v in vars(a).items() if k not in ("port", "record")}
        self.blast = None                           # blast-zone override (op "blast"), re-applied after every restore
        from ssbm.sim.stretch import Stretcher
        st = Stretcher(self)
        self.stretcher = st if st.fn is not None else None
        self.rowcheck = bool(a.rowcheck)
        self._regions()
        self.sim.reset(self.chars, self.stage, self.costumes, seed=int(a.seed))
        self.refresh()
        self._check_sizes()

    # ---- address space ------------------------------------------------------------------------------------------
    def _regions(self) -> None:
        sp = self.space
        nat = self.native
        for k, ch in enumerate(self.chars):
            sp.add(Region(SYNTH_FIGHTER + k * 0x4000, sp.roots["Fighter"], (lambda k=k: nat.get(("f", k), 0)),
                          char=ch, label=f"Fighter[P{k + 1}]", player=k))
            sp.add(Region(SYNTH_GOBJ + k * 0x100, sp.roots["HSD_GObj"], (lambda k=k: nat.get(("g", k), 0)),
                          label=f"HSD_GObj[P{k + 1}]"))
        if "player_slots" in self.symbols:
            for k in range(6):
                sp.add(Region(self.symbols["player_slots"] + k * STATIC_PLAYER_SIZE, sp.roots["StaticPlayer"],
                              (lambda k=k: nat.get(("s", k), 0)), label=f"StaticPlayer[{k}]"))
        # hurtbox world positions: computed on demand (msl_hook_hurt_world), as the GameCube keeps them every frame
        starts = {x[8]: x[0] for x in sp.roots["Fighter"].leaves}
        for i in range(15):
            a0 = starts.get(f"hurt_capsules[{i}].capsule.a_pos.x")
            b0 = starts.get(f"hurt_capsules[{i}].capsule.b_pos.x")
            if a0 is not None and b0 == a0 + 12:
                sp.add_virtual("Fighter", a0, 24, lambda r, i=i: self.sim.hurt_world(r.player, i))
        if "seed" in self.symbols:
            sp.add(Region(self.symbols["seed"], None, lambda: nat.get("seed", 0), label="seed"))

    def refresh_frame(self) -> None:
        """After a frame: the fighters' addresses only (they exist from the match start and do not move; checked
        each frame all the same, and everything re-read when one changes)."""
        s, nat = self.sim, self.native
        for k in range(len(self.chars)):
            if s.fighter(k) != nat.get(("f", k)):
                self.refresh()
                return

    def refresh(self) -> None:
        """Native addresses of the mapped objects, re-read after anything that may move or create them."""
        s, nat = self.sim, self.native
        for k in range(len(self.chars)):
            nat[("f", k)], nat[("g", k)] = s.fighter(k), s.gobj(k)
        for k in range(6):
            nat[("s", k)] = s.static_player(k)
        nat["seed"] = s.seed()
        self.space.refresh_pointers()

    def _check_sizes(self) -> None:
        got = self.sim.sizes()
        for root, rm in self.space.roots.items():
            want = layout.build()["roots"][root]["native_size"]
            if got.get(root) not in (None, want):
                raise RuntimeError(f"layout map says native sizeof({root}) = {want}, the library says {got[root]}: "
                                   "rebuild the map (python -m ssbm.sim layout)")

    # ---- frames ---------------------------------------------------------------------------------------------------
    def apply(self, frame: dict) -> None:
        pads = {p: None for p in range(4)}
        pads.update({int(p): v for p, v in self.pads.items()})
        pads.update({int(p): v for p, v in frame.items() if v})
        self.sim.set_pads(pads)
        self.sim.step()
        self.refresh_frame()

    def read(self, t, a):
        if t.startswith("raw:"):                   # N bytes as hex (felk_worker's read_list does the same)
            return self.space.read_bytes(a, int(t[4:])).hex()
        return self.space.read(t, a)

    def read_row(self, ops):
        """A trace row's values in one call (ssbm.sim.memory.row_reader; --rowcheck: against one read per op)."""
        row = self.space.row_reader(ops, self.read)()
        if self.rowcheck:
            one = [self.read(t, a) for t, a in ops]
            if [_key(v) for v in row] != [_key(v) for v in one]:
                bad = [(i, t, hex(a), x, y) for i, ((t, a), x, y) in enumerate(zip(ops, row, one)) if _key(x) != _key(y)]
                raise RuntimeError(f"row reader disagrees with single reads: {bad[:4]}")
        return row

    def fork_save(self, slot: str, snap: dict) -> None:
        self.forks[slot] = (self.sim.save(), snap)

    def fork_drop(self, slot: str) -> None:
        self.forks.pop(slot, None)

    def run(self, msg, rid) -> dict:
        if "inputs_rle" in msg:                    # SimEngine.run's compact form
            msg = dict(msg, inputs=[fr for k, fr in msg["inputs_rle"] for _ in range(k)])
        pl = W.new_plan(msg, rid)
        if pl["fork_load"]:                        # resumed at a fork: that state, not the root's
            if pl["fork_load"] not in self.forks:
                raise RuntimeError(f"fork load: no fork state {pl['fork_load']!r} in this worker")
            blob, snap = self.forks[pl["fork_load"]]
            self._restore(blob)
            self.refresh()
            W.fork_resume(pl, snap)
        elif msg.get("load"):                      # SimEngine folds the branch's root load into the run
            self._restore(self.slots[msg["load"]])
            self.refresh()
        seeds = msg.get("seeds")                   # the RNG seed to set before each frame (ssbm.sim.check --sync-rng)
        read_row = self.read_row if self.rows else None
        stretch = self.stretcher.try_stretch if (self.stretcher is not None and not seeds) else None
        while True:
            if stretch is not None:                # frames where nothing but row / inputs / step happens: in C
                stretch(pl)
            reply = W.plan_point(pl, self.read, self._apply_pending, read_row, self.fork_save, self.fork_drop)
            if reply is None and seeds and pl["j"] - 1 < len(seeds) and seeds[pl["j"] - 1] is not None:
                self.space.write("u32", self.symbols["seed"], seeds[pl["j"] - 1])
            if reply is not None:
                reply["frame"] = self.sim.frames
                packed = pack_trace(reply["trace"]) if msg.get("zb") else None
                if packed is not None:             # binary columns (2026-11-10: JSON decode was 25 s of a cell)
                    reply.pop("trace")
                    reply["trace_b"] = packed
                elif msg.get("z"):                 # the trace zlib-compressed (the relay is the bottleneck)
                    reply["trace_z"] = base64.b64encode(zlib.compress(json.dumps(reply.pop("trace")).encode(), 1)).decode()
                return reply
            self.apply(self._pending)

    def _restore(self, blob) -> None:
        """A savestate back, then the blast-zone override if one is set (a restore brings the stage's own zones)."""
        self.sim.restore(blob)
        if self.blast is not None:
            self.sim.blast_zone(self.blast)

    def _apply_pending(self, frame: dict) -> None:
        self._pending = frame                      # the frame runs once plan_point returns (a point = before logic)

    def until(self, msg) -> dict:
        conds = msg.get("conds") or [[msg["addr"], "ne", msg["ne"]]]
        mx = int(msg.get("max", 1 << 30))
        k = 0
        while True:
            self.apply({})
            vals = [self.space.read("u32", a) for a, _o, _v in conds]
            ok = all((x == v) if o == "eq" else (x != v) for x, (_a, o, v) in zip(vals, conds))
            if ok or k >= mx:
                return {"frame": self.sim.frames, "value": vals[0], "values": vals, "met": ok, "waited": k}
            k += 1

    # ---- commands -------------------------------------------------------------------------------------------------
    def handle(self, msg: dict) -> dict | None:
        op, rid = msg.get("op"), msg.get("id")
        if op == "stagehold":                      # frozen stage conditions (ssbm.analysis.stagecond)
            return {"state": self.sim.stage_hold(int(msg.get("streams", 0)), msg.get("fod"),
                                                 int(msg.get("fod_mask", 0)), int(msg.get("whispy", -1)))}
        if op == "blast":                          # {"zones": [l, r, t, b]} override kept across restores; null clears
            if "zones" in msg:
                self.blast = list(msg["zones"]) if msg["zones"] is not None else None
                if self.blast is not None:
                    self.sim.blast_zone(self.blast)
                elif "stage_zones" in msg:
                    self.sim.blast_zone(msg["stage_zones"])
            return {"zones": self.sim.blast_zone()}
        if op == "ping":
            return {"frame": self.sim.frames, "paused": True, "backend": "sim"}
        if op == "mem":
            for t, a, v in msg.get("w", []):
                self.space.write(t, a, v)
            return {"r": [self.space.read(t, a) for t, a in msg.get("r", [])]}
        if op == "bytes":
            for a, h in msg.get("w", []):
                self.space.write_bytes(a, bytes.fromhex(h))
            return {"r": [self.space.read_bytes(a, n).hex() for a, n in msg.get("r", [])]}
        if op == "run":
            return self.run(msg, rid)
        if op == "until":
            return self.until(msg)
        if op == "save":
            t = time.perf_counter()
            self.slots[msg["slot"]] = self.sim.save()
            return {"bytes": len(self.slots[msg["slot"]]), "ms": (time.perf_counter() - t) * 1000}
        if op == "load":
            t = time.perf_counter()
            self._restore(self.slots[msg["slot"]])
            self.refresh()
            return {"ms": (time.perf_counter() - t) * 1000}
        if op == "drop":
            for s in msg.get("slots") or [msg["slot"]]:
                self.slots.pop(s, None)
                self.forks.pop(s, None)
            return {"ok": True}
        if op == "savefile":
            t = time.perf_counter()
            with self.sim.verified():
                blob = self.sim.save()
            meta = json.dumps({"chars": self.chars, "stage": self.stage}).encode()
            path = to_wsl(msg["path"])
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(SAVE_MAGIC_Z + len(meta).to_bytes(4, "little") + meta + zlib.compress(blob, 1))
            os.replace(tmp, path)
            return {"ms": (time.perf_counter() - t) * 1000, "bytes": len(blob)}
        if op == "loadfile":
            t = time.perf_counter()
            data = open(to_wsl(msg["path"]), "rb").read()
            if not data.startswith((SAVE_MAGIC, SAVE_MAGIC_Z)):
                return {"error": f"{msg['path']} is not a sim savestate (a Dolphin .sav cannot load in the sim)"}
            n = int.from_bytes(data[8:12], "little")
            meta = json.loads(data[12:12 + n])
            if meta["chars"] != self.chars or meta["stage"] != self.stage:
                return {"error": f"{msg['path']} is {meta['chars']} on {meta['stage']}, this engine runs "
                                 f"{self.chars} on {self.stage}"}
            body = data[12 + n:]
            with self.sim.verified():
                self._restore(zlib.decompress(body) if data.startswith(SAVE_MAGIC_Z) else body)
            self.refresh()
            return {"ms": (time.perf_counter() - t) * 1000}
        if op == "pads":
            for p, inp in msg["pads"].items():
                if inp is None:
                    self.pads.pop(p, None)
                else:
                    self.pads[p] = inp
            return {"ok": True}
        if op in ("pause", "resume", "banner", "osd", "capture"):
            return {"ok": True}
        if op == "motion":
            self.sim.request_motion(int(msg["slot"]), int(msg["msid"]), int(msg.get("flags", 0)),
                                    float(msg.get("frame", 0.0)), float(msg.get("rate", 1.0)), float(msg.get("blend", 0.0)))
            return {"ok": True}
        if op == "served":
            return {"served": self.sim.motion_served(int(msg["slot"]))}
        if op == "bye":
            self.alive = False
            return {"ok": True}
        if op == "resim":
            return {"error": "replay re-simulation runs on Dolphin engines only"}
        return {"error": f"unknown op {op!r}"}


def _key(v):
    """A trace value for an exact comparison (floats by their bits: -0.0 and 0.0 apart, NaN equal to itself)."""
    return ("f", struct.pack("<d", v)) if isinstance(v, float) else v


def pack_trace(rows: list) -> dict | None:
    """A trace as {"fmt": one struct code per column, "n": rows, "data": base64 zlib bytes}: a column of ints only
    is "q", of floats only "d" (the values are doubles already: f32 reads widen exactly), so unpacking gives the
    same Python values JSON would. None (send JSON) for an empty trace, ragged rows, or any other value (a "raw:N"
    hex string, a bool, a column mixing ints and floats). ssbm.engine.sim.unpack_trace is the other half."""
    if not rows:
        return None
    k = len(rows[0])
    fmt = []
    for c in range(k):
        col_t = None
        for r in rows:
            if len(r) != k:
                return None
            t = r[c].__class__
            if t is not int and t is not float:
                return None
            if col_t is None:
                col_t = t
            elif t is not col_t:
                return None
        fmt.append("q" if col_t is int else "d")
    f = "".join(fmt)
    try:
        data = struct.pack("<" + f * len(rows), *[v for r in rows for v in r])
    except struct.error:                           # an int past 64 bits
        return None
    return {"fmt": f, "n": len(rows), "data": base64.b64encode(zlib.compress(data, 1)).decode()}


def to_wsl(path: str) -> str:
    """C:\\Users\\x -> /mnt/c/Users/x (paths come from the Windows side)."""
    if os.name == "nt":                            # the native Windows worker (ssbm.sim.native): as given
        return path
    p = path.replace("\\", "/")
    if len(p) > 2 and p[1] == ":":
        return f"/mnt/{p[0].lower()}{p[2:]}"
    return p


def serve(w: Worker, port: int) -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(1)
    print(f"listening on 127.0.0.1:{port}", flush=True)
    conn, _ = srv.accept()
    srv.close()
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    f = conn.makefile("rb")

    def send(obj):
        conn.sendall((json.dumps(obj) + "\n").encode())
    send({"hello": "sim_worker", "pid": os.getpid(), "backend": "sim"})
    rec = None
    if w.record:                                   # --record DIR: every request and reply (scripts/simlight/replay.py)
        os.makedirs(w.record, exist_ok=True)
        rec = open(os.path.join(w.record, f"{os.getpid()}.jsonl"), "w")
        rec.write(json.dumps({"args": w.args}) + "\n")
    while w.alive:
        line = f.readline()
        if not line:
            break
        msg = json.loads(line)
        try:
            reply = w.handle(msg)
        except Exception as e:  # report and keep serving
            reply = {"error": f"{type(e).__name__}: {e}", "tb": traceback.format_exc()[-1500:]}
        if reply is not None:
            reply["id"] = msg.get("id")
            send(reply)
        if rec is not None:
            entry = {"msg": msg, "reply": reply}
            if msg.get("op") == "loadfile":         # the file itself: another worker may have written it
                try:
                    entry["file_b64"] = base64.b64encode(open(to_wsl(msg["path"]), "rb").read()).decode()
                except OSError:
                    pass
            rec.write(json.dumps(entry) + "\n")
    if rec is not None:
        rec.close()
    conn.close()


def main(argv: list[str] | None = None) -> None:
    """argv: the worker's arguments (default sys.argv[1:]). A frozen app that has no python.exe is started again as
    `app.exe --ssbm-sim-worker ARGS` (ssbm.sim.native.worker_command) and its entry point calls main(ARGS)."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--chars", required=True)
    ap.add_argument("--stage", required=True)
    ap.add_argument("--costumes", default="")
    ap.add_argument("--seed", default="0")
    ap.add_argument("--symbols", default="")
    ap.add_argument("--rows", default="1")
    ap.add_argument("--rowcheck", action="store_true")
    ap.add_argument("--record", default="", help="a directory: write every request and reply there (one file per worker)")
    a = ap.parse_args(argv)
    serve(Worker(a), a.port)


if __name__ == "__main__":
    main()
