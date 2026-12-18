# Runs INSIDE Felk's scripting Dolphin (embedded CPython 3.12, isolated, stdlib only).
# Launched by ssbm.engine.felk with:  Dolphin.exe --script <user dir>/worker.py  (env SSBM_WORKER_PORT), a copy of
# this file with ssbm/engine/worker_core.py embedded as the module W (felk.worker_script): the run plans (trace rows,
# step programs, hit reactions, stop and idle) are that shared code, the same the sim worker (ssbm/sim/worker.py) runs.
#
# Connects to the orchestrator on 127.0.0.1:SSBM_WORKER_PORT and speaks newline-delimited
# JSON. The game is frozen whenever this script is blocked waiting for a command: the
# frameadvance callback runs on the emulation (CPU) thread, so Dolphin waits for us.
#
# Timeline convention: a "point" is the moment right after `await event.frameadvance()`
# returns, i.e. the start of a frame, before the game's logic for that frame runs. Inputs
# set at a point apply to that frame's controller poll. A plan of n frames records
# trace[0..n] (state at each point, trace[0] = where the plan started) and applies
# inputs[0..n-1].
#
# Commands (request -> reply):
#   {"op":"ping"}                                  -> {"frame":f,"paused":b}
#   {"op":"mem","w":[[t,addr,val]...],"r":[[t,addr]...]} -> {"r":[...]}   writes first
#   {"op":"pause"} / {"op":"resume"}               -> {"ok":true}
#   {"op":"pads","pads":{"0":{...}|null,...}}      -> persistent per-port inputs while running
#   {"op":"run","inputs":[{"0":{...},"1":{...}}...],"trace":[[t,addr]...],"every":1}
#                                                  -> {"trace":[[...]...],"frame":f} after n frames
#       optional "steps":{"0":[step...]} drives that port by a step machine instead of inputs:
#       step = {"pad":{...}, "frames":n} or {"pad":{...}, "until":[[t,addr,op,v]...], "max":n};
#       "pads":[{...},...] instead of "pad" cycles them one per frame (SDI mashing);
#       at each point the current step ends when its frames are used up or all its conditions
#       hold (op: eq ne lt le gt ge in notin; addr may be a list, read as the sum), then the (new) current step's pad is applied; after the
#       last step the port is neutral. The reply adds "steps":{"0":[frame each step ended]}
#       optional "react":{"1":{"hitlag":[t,addr],"motion":[t,addr],"damage":[ids],"pads":[...],
#       "last":{...},"tail":n,"upto":n}}: while that port is in hitlag in a damage state its pad is replaced
#       (only for the first `upto` hits when given: one DI on a starter's first hit, the next hits left alone;
#       "by_hit":[[pads],[pads],...]: hit i gets its own pads, [] none, "pads" for the hits after the list)
#       (hit reactions: DI held or SDI mashed through hitlag, "last" on the final hitlag frames,
#       e.g. DI plus a C-stick ASDI, then "pads"[0] for `tail` more frames); the reply adds
#       "react":{"1":[frame of each hit reacted to]}. Engine-measured (2026-10-07): SDI reads
#       each frozen frame's own input (points with hitlag >= 2), while DI and ASDI read the
#       input of the last frozen frame (the point where hitlag reads 2), not the exit frame's
#       (hitlag 1), so "last" is applied from hitlag 2 on
#       the reply adds "torn":[j...]: points reached while the game's logic for the previous frame was still running
#       (SSBM_LOGIC_CLOCK had not advanced), whose rows are half a frame; none with felk's default 2x emulated CPU
#       optional "idle":{"0":[[t,addr,op,v]...]}: the plan ends at the first point where that port's step
#       program is over and every condition holds (a run whose outcome can no longer change); or a list of such
#       groups, any one holding (2026-10-12: combo.ko_stop)
#       optional "fork": worker_core's prefix forks: {"probe":[{"slot":s,"port":"1","steps":[...],"keep":k}]}
#       (the game state kept at the point the probe's steps end; the reply adds "fork":{s:{"at","ended","kept"}})
#       or {"load":s} (the plan resumed from that state at that point; no "load" op before it)
#   {"op":"save","slot":"root"}                    -> {"bytes":n,"ms":x}
#   {"op":"load","slot":"root"}                    -> {"ms":x}
#   {"op":"drop","slot":"root"} / "slots":[...]    -> {"ok":true}   savestate slots and fork states alike
#   {"op":"bytes","w":[[addr,hex]...],"r":[[addr,n]...]} -> {"r":[hex...]}     writes first
#   {"op":"resim","block":a,"entry":n,"ring":r,"entries":{"k":hex}|null}  -> {"ok":true}
#       replay re-simulation feed (ssbm.replay.resim): at every point, read the frame index the
#       injected hook keeps at block+0 and write the entries for the next two frames into the
#       4-slot ring at block+ring (slot = index & 3); before the match (index = 0x7FFFFFFF)
#       the first frame's entry is staged instead
#   {"op":"until","addr":a,"ne":v,"max":n}         -> {"frame":f,"value":x,"waited":k}
#       run until the u32 at addr differs from v (checked at each point, at most n frames),
#       then pause there; or "conds":[[addr,"eq"|"ne",v]...]: until all hold
#   {"op":"savefile","path":p} / {"op":"loadfile","path":p}   -> {"ms":x}   state on disk
#   {"op":"bye"}                                   -> closes the connection
#   {"op":"banner","lines":[[text,argb]...],"ms":t,"y":f} -> {"ok":true}  text centred on screen, its top at
#                                                     fraction y of the height, redrawn every frame for t ms
#   {"op":"osd","msgs":[[text,ms,argb]...],"clear":b} -> {"ok":true}  Dolphin on-screen messages (drawn while
#                                                     the game runs; a frozen game shows them on the next frame)
#   {"op":"capture","prefix":p|null}               -> {"ok":true}  with SSBM_CAPTURE_DIR set: while
#       a prefix is set, every drawn frame is written to <dir>/<prefix><j>.rgb (u32 width, u32
#       height, RGB bytes), j being the run's frame index at drawing time: the picture of the
#       state at the start of frame j (trace row j); a later draw at the same j overwrites
#
# If SSBM_WORKER_PATCHES names a JSON file [[addr, hex], ...], those bytes are written at the
# first frame (before the game reaches any match code), e.g. hooks in unused code regions,
# followed by a savestate round trip that flushes the JIT cache. Felk's memory API has no
# byte-string calls, so bytes go out as u32 writes.
import json
import math
import os
import select
import socket
import time
import traceback

from dolphin import controller, event, memory, savestate

READ = {"u8": memory.read_u8, "u16": memory.read_u16, "u32": memory.read_u32,
        "s8": memory.read_s8, "s16": memory.read_s16, "s32": memory.read_s32,
        "f32": memory.read_f32}
WRITE = {"u8": memory.write_u8, "u16": memory.write_u16, "u32": memory.write_u32,
         "s8": memory.write_s8, "s16": memory.write_s16, "s32": memory.write_s32,
         "f32": memory.write_f32}

def write_bytes(addr, data):
    if hasattr(memory, "write_bytes"):
        memory.write_bytes(addr, data)
        return
    i = 0
    while i + 4 <= len(data):
        memory.write_u32(addr + i, int.from_bytes(data[i:i + 4], "big"))
        i += 4
    for j in range(i, len(data)):
        memory.write_u8(addr + j, data[j])


def read_bytes(addr, n):
    if hasattr(memory, "read_bytes"):
        return bytes(memory.read_bytes(addr, n))
    return bytes(memory.read_u8(addr + i) for i in range(n))


PATCHES = []
if os.environ.get("SSBM_WORKER_PATCHES"):
    with open(os.environ["SSBM_WORKER_PATCHES"], encoding="utf-8") as fh:
        PATCHES = [(a, bytes.fromhex(h)) for a, h in json.load(fh)]

port = int(os.environ.get("SSBM_WORKER_PORT", "0"))
sock = socket.create_connection(("127.0.0.1", port), timeout=30)
sock.settimeout(None)
buf = b""

st = {"paused": False, "frame": 0, "pads": {}, "plan": None, "slots": {}, "alive": True, "resim": None,
      "until": None, "clock": None, "torn": False, "forks": {}}
SENTINEL = 0x7FFFFFFF


def send(obj):
    sock.sendall((json.dumps(obj) + "\n").encode())


def recv(block):
    global buf
    while b"\n" not in buf:
        if not block:
            r, _, _ = select.select([sock], [], [], 0)
            if not r:
                return None
        chunk = sock.recv(1 << 16)
        if not chunk:
            st["alive"] = False
            return None
        buf += chunk
    line, buf = buf.split(b"\n", 1)
    return json.loads(line)


def read_one(t, a):
    # "raw:N": N bytes from addr as hex (whole structs, for ssbm.sim.check's layout comparison)
    return read_bytes(a, int(t[4:])).hex() if t.startswith("raw:") else READ[t](a)


def apply_inputs(inputs):
    for p, inp in inputs.items():
        if inp:
            controller.set_gc_buttons(int(p), inp)


def resim_feed():
    rs = st["resim"]
    idx = memory.read_u32(rs["block"])
    if idx == SENTINEL:
        want = [rs["first"]]
    else:
        idx = idx - (1 << 32) if idx & 0x80000000 else idx
        want = [idx + 1, idx + 2]
    for k in want:
        e = rs["entries"].get(k)
        if e is not None:
            write_bytes(rs["block"] + rs["ring"] + (k & 3) * rs["entry"], e)


def read_list(ops):
    return [read_one(t, a) for t, a in ops]


# ssbm.engine.padhook: the plan's inputs written into the game's pad queue entry inside each logic frame (the polls
# follow an OS alarm, not this callback, and drift past it). 0 = no hook in this engine.
PADHOOK = int(os.environ.get("SSBM_PADHOOK") or 0)
PAD_BITS = {"Left": 0x1, "Right": 0x2, "Down": 0x4, "Up": 0x8, "Z": 0x10, "R": 0x20, "L": 0x40,
            "A": 0x100, "B": 0x200, "X": 0x400, "Y": 0x800, "Start": 0x1000}


def pad_status(pad):
    """padhook.status (kept identical): a Felk input dict as the PADStatus a poll returns."""
    pad = pad or {}

    # Dolphin's MapFloat rounds the sum 128 + 127 x with lround (half away from zero, and the sum is positive): -0.5 is
    # -63, where Python's round (half to even) gave -64 and the check called it "other" (2026-12-13)
    def s8(v):
        return math.floor(127 * max(-1.0, min(1.0, float(v or 0.0))) + 0.5) & 0xFF

    def u8(v):
        return math.floor(255 * max(0.0, min(1.0, float(v or 0.0))) + 0.5)
    b = sum(bit for k, bit in PAD_BITS.items() if pad.get(k))
    return bytes([b >> 8, b & 0xFF, s8(pad.get("StickX")), s8(pad.get("StickY")), s8(pad.get("CStickX")),
                  s8(pad.get("CStickY")), u8(pad.get("TriggerLeft")), u8(pad.get("TriggerRight")), 0, 0, 0, 0])


def padhook_check(pl):
    """Dolphin's own poll for the logic frame just run (kept by the hook) against what was injected: "same", "prev"
    (the poll had the input of the point before: the drift the hook exists for) or "other" (pad_status differs from
    Dolphin's conversion: a bug here, samples kept)."""
    ph = pl.get("padhook")
    if not ph or ph["last"] is None:
        return
    mask, ours, prev = ph["last"]
    orig = read_bytes(PADHOOK + 0x48, 48)
    for p in range(4):
        if mask & (1 << p):
            o, a = orig[12 * p:12 * p + 8], ours[12 * p:12 * p + 8]
            if o == a:
                ph["same"] += 1
            elif prev is not None and o == prev[12 * p:12 * p + 8]:
                ph["prev"] += 1
            elif prev is None:          # the plan's first frame: the input before it is unknown (with codes "vsync"
                ph["first"] += 1        # Dolphin's own poll is always the point before's: every frame is "prev")
            else:
                ph["other"] += 1
                if len(ph["samples"]) < 6:
                    ph["samples"].append([pl["j"] - 1, p, a.hex(), o.hex()])


def padhook_inject(pl, frame):
    ph = pl.get("padhook")
    if ph is None:
        return
    mask, data = 0, bytearray(48)
    for p, pad in frame.items():
        p = int(p)
        if 0 <= p < 4:
            mask |= 1 << p
            data[12 * p:12 * p + 12] = pad_status(pad)
    write_bytes(PADHOOK + 8, bytes(data))
    memory.write_u32(PADHOOK + 4, memory.read_u32(LOGIC_CLOCK))
    memory.write_u32(PADHOOK, mask)
    ph["last"] = (mask, bytes(data), ph["last"][1] if ph["last"] else None)


def fork_save(slot, snap):
    """worker_core's fork hook: the game state at a probe's fork point, with the logic clock and torn flag the
    "save" op keeps (a resumed plan starts where the snapshot's point was, so its first point skips the checks the
    main loop makes before a point: the snapshot already holds their effect)."""
    st["forks"][slot] = (savestate.save_to_bytes(), st["clock"], st["torn"], snap)


def fork_drop(slot):
    st["forks"].pop(slot, None)


def plan_point():
    """At a point: the shared plan step (worker_core.plan_point); True once the plan has finished and replied. A
    failure inside the step (a fork probe refused, a bad condition) is replied as an error for the run, as handle()
    replies one for an op: until 2026-10-25 it ended this script and the orchestrator waited out its timeout."""
    try:
        return _plan_point()
    except Exception as e:  # noqa: BLE001 - reported to the orchestrator, the worker kept
        send({"id": st["plan"]["id"], "error": f"{type(e).__name__}: {e}", "tb": traceback.format_exc()[-800:]})
        if st["plan"].get("padhook"):
            memory.write_u32(PADHOOK, 0)
        st["plan"] = None
        st["paused"] = True
        return True


def _plan_point():
    pl = st["plan"]
    resumed = pl.pop("resumed", False)
    if PADHOOK and LOGIC_CLOCK and st["resim"] is None and "padhook" not in pl:
        pl["padhook"] = {"last": None, "same": 0, "prev": 0, "first": 0, "other": 0, "samples": [],
                         "inj0": memory.read_u32(PADHOOK + 0x38), "mis0": memory.read_u32(PADHOOK + 0x3C),
                         "empty0": memory.read_u32(PADHOOK + 0x44)}
    if pl.get("padhook") and not resumed:
        padhook_check(pl)

    def apply(frame):
        apply_inputs(frame)
        padhook_inject(pl, frame)
    reply = W.plan_point(pl, read_one, apply, None, fork_save, fork_drop)
    if reply is None:
        # the RNG seed to set before each frame (as the sim worker's "seeds"; clips: the sim's own stream, which
        # Pokemon Stadium's background, drawn here and not in the sim, would otherwise move)
        seeds = pl.get("seeds")
        if seeds and pl["j"] - 1 < len(seeds) and seeds[pl["j"] - 1] is not None:
            memory.write_u32(pl["seed_addr"], seeds[pl["j"] - 1])
        return False
    reply["frame"] = st["frame"]
    ph = pl.get("padhook")
    if ph:
        memory.write_u32(PADHOOK, 0)                     # disarmed: free runs and other plans are left alone
        reply["padhook"] = {"injected": memory.read_u32(PADHOOK + 0x38) - ph["inj0"],
                            "tag_mismatch": memory.read_u32(PADHOOK + 0x3C) - ph["mis0"],
                            "empty": memory.read_u32(PADHOOK + 0x44) - ph["empty0"],
                            "same": ph["same"], "prev": ph["prev"], "first": ph["first"], "other": ph["other"],
                            "samples": ph["samples"]}
    send(reply)
    st["plan"] = None
    st["paused"] = True
    return True


def handle(msg):
    op = msg.get("op")
    rid = msg.get("id")
    if op == "ping":
        return {"frame": st["frame"], "paused": st["paused"]}
    if op == "mem":
        for t, a, v in msg.get("w", []):
            WRITE[t](a, v)
        return {"r": read_list(msg.get("r", []))}
    if op == "bytes":
        for a, h in msg.get("w", []):
            write_bytes(a, bytes.fromhex(h))
        return {"r": [read_bytes(a, n).hex() for a, n in msg.get("r", [])]}
    if op == "resim":
        if msg.get("entries") is None:
            st["resim"] = None
        else:
            ents = {int(k): bytes.fromhex(h) for k, h in msg["entries"].items()}
            st["resim"] = {"block": msg["block"], "ring": msg["ring"], "entry": msg["entry"],
                           "entries": ents, "first": min(ents) if ents else 0}
        return {"ok": True}
    if op == "until":
        conds = msg.get("conds") or [[msg["addr"], "ne", msg["ne"]]]
        st["until"] = {"id": rid, "conds": conds, "max": int(msg.get("max", 1 << 30)), "k": 0}
        st["paused"] = False
        return None  # replied when the condition holds
    if op == "savefile":
        t = time.perf_counter()
        path = msg["path"]
        if os.path.exists(path):
            os.remove(path)
        savestate.save_to_file(path)
        # Dolphin compresses and writes the file on a background thread (a .tmp renamed at the end),
        # so the call returns before the file exists; a caller that closes the engine or loads the
        # file at once would race it. Wait for the finished file.
        deadline = time.time() + float(msg.get("wait", 60))
        size = -1
        while time.time() < deadline:
            now = os.path.getsize(path) if os.path.exists(path) else -1
            if now > 0 and now == size:
                break
            size = now
            time.sleep(0.05)
        else:
            return {"error": f"savestate not on disk after {msg.get('wait', 60)}s: {path}"}
        return {"ms": (time.perf_counter() - t) * 1000, "bytes": size}
    if op == "loadfile":
        t = time.perf_counter()
        savestate.load_from_file(msg["path"])
        return {"ms": (time.perf_counter() - t) * 1000}
    if op == "pause":
        st["paused"] = True
        return {"ok": True}
    if op == "resume":
        st["paused"] = False
        return {"ok": True}
    if op == "pads":
        for p, inp in msg["pads"].items():
            if inp is None:
                st["pads"].pop(p, None)
            else:
                st["pads"][p] = inp
        return {"ok": True}
    if op == "run":
        pl = W.new_plan(msg, rid)
        if pl["fork_load"]:
            # resumed at a fork point: that game state (as the "load" op restores one), the plan's state from the
            # snapshot (worker_core.fork_resume)
            if pl["fork_load"] not in st["forks"]:
                return {"error": f"fork load: no fork state {pl['fork_load']!r} in this worker"}
            data, st["clock"], st["torn"], snap = st["forks"][pl["fork_load"]]
            savestate.load_from_bytes(data)
            W.fork_resume(pl, snap)
        if msg.get("seeds"):
            pl.update(seeds=msg["seeds"], seed_addr=int(msg["seed_addr"]))
        st["plan"] = pl
        st["paused"] = False
        return None  # replied when the plan finishes
    if op == "save":
        t = time.perf_counter()
        data = savestate.save_to_bytes()
        st["slots"][msg["slot"]] = (data, st["clock"], st["torn"])
        return {"bytes": len(data), "ms": (time.perf_counter() - t) * 1000}
    if op == "load":
        t = time.perf_counter()
        data, st["clock"], st["torn"] = st["slots"][msg["slot"]]
        savestate.load_from_bytes(data)
        return {"ms": (time.perf_counter() - t) * 1000}
    if op == "drop":
        for s in msg.get("slots") or [msg["slot"]]:
            st["slots"].pop(s, None)
            st["forks"].pop(s, None)
        return {"ok": True}
    if op == "bye":
        st["alive"] = False
        return {"ok": True}
    if op == "banner":
        BANNER["lines"] = [(t, int(c)) for t, c in msg.get("lines", [])]
        BANNER["until"] = time.time() + msg.get("ms", 3000) / 1000
        BANNER["y"] = float(msg.get("y", 1 / 3))
        return {"ok": True}
    if op == "osd":
        from dolphin import gui
        if msg.get("clear"):
            gui.clear_osd_messages()
        for text, ms, argb in msg.get("msgs", []):
            gui.add_osd_message(text, int(ms), int(argb))
        return {"ok": True}
    if op == "capture":
        if not CAPTURE["dir"]:
            return {"error": "no SSBM_CAPTURE_DIR: launch the engine with capture_dir"}
        CAPTURE["prefix"] = msg.get("prefix")
        return {"ok": True}
    return {"error": f"unknown op {op!r}"}


CAPTURE = {"dir": os.environ.get("SSBM_CAPTURE_DIR"), "prefix": None}
LOGIC_CLOCK = int(os.environ.get("SSBM_LOGIC_CLOCK") or 0)   # u32 incremented after each logic frame (gm_80479D58)
BANNER = {"lines": [], "until": 0.0, "y": 1 / 3}
CHAR_W, LINE_H = 7, 16          # Dolphin's ImGui font (ProggyClean 13 px): 7 px per character


def draw_banner():
    """Centred text with a dark backing, drawn for the frame about to be rendered (Felk's gui keeps a drawing for
    one frame only, so it is redrawn every frame until BANNER["until"])."""
    if not BANNER["lines"]:
        return
    if time.time() > BANNER["until"]:
        BANNER["lines"] = []
        return
    from dolphin import gui
    w, h = gui.get_display_size()
    y = h * BANNER["y"]
    wide = max(len(t) for t, _c in BANNER["lines"]) * CHAR_W
    gui.draw_rect_filled((w / 2 - wide / 2 - 12, y - 8), (w / 2 + wide / 2 + 12, y + LINE_H * len(BANNER["lines"]) + 4),
                         0xB0000000, 6)
    for i, (t, c) in enumerate(BANNER["lines"]):
        gui.draw_text((w / 2 - len(t) * CHAR_W / 2, y + i * LINE_H), c, t)


def on_drawn(width, height, data):
    """Felk's framedrawn event: save the frame while a capture prefix is set (scripts/capture_gif.py)."""
    pl = st.get("plan")
    if CAPTURE["prefix"] is None or pl is None:
        return
    path = os.path.join(CAPTURE["dir"], f"{CAPTURE['prefix']}{pl['j']:05d}.rgb")
    with open(path, "wb") as f:
        f.write(int(width).to_bytes(4, "little") + int(height).to_bytes(4, "little") + data)
    with open(os.path.join(CAPTURE["dir"], f"{CAPTURE['prefix']}vi.txt"), "a") as f:   # VIs since boot: audio sync
        f.write(f"{pl['j']} {st['frame']} {memory.read_u32(0x804D7420)}\n")   # + the game's retraceCount (vi.c)
    if LOGIC_CLOCK:     # which logic frame the picture shows: the game's clock when drawn vs the last point's
        with open(os.path.join(CAPTURE["dir"], f"{CAPTURE['prefix']}draws.txt"), "a") as f:
            f.write(f"{pl['j']} {memory.read_u32(LOGIC_CLOCK)} {st['clock']}\n")


if CAPTURE["dir"]:
    os.makedirs(CAPTURE["dir"], exist_ok=True)
    event.on_framedrawn(on_drawn)

send({"hello": "felk_worker", "pid": os.getpid()})

while st["alive"]:
    await event.frameadvance()  # noqa: F704 - Felk's runner executes the module as a coroutine
    st["frame"] += 1
    if LOGIC_CLOCK:
        # a point where the game's logic-frame counter has not moved since the last one came mid-logic
        c = memory.read_u32(LOGIC_CLOCK)
        st["torn"] = c == st["clock"]
        st["clock"] = c
    if BANNER["lines"]:
        draw_banner()
    if PATCHES:
        for a, data in PATCHES:
            write_bytes(a, data)
        PATCHES = []
        # loading a state clears Dolphin's JIT block cache, so patched code that already ran
        # (and was compiled) is recompiled from the patched bytes
        savestate.load_from_bytes(savestate.save_to_bytes())
        # our patched build (scripts/engine/keep_jit_on_load.patch) can keep the cache across a
        # load (DOLPHIN_KEEP_JIT_ON_LOAD), so flush explicitly where the call exists
        if hasattr(savestate, "flush_jit"):
            savestate.flush_jit()
    if st["resim"] is not None:
        resim_feed()
    if st["until"] is not None:
        un = st["until"]
        vals = [memory.read_u32(a) for a, _o, _v in un["conds"]]
        ok = all((x == v) if o == "eq" else (x != v) for x, (_a, o, v) in zip(vals, un["conds"]))
        if ok or un["k"] >= un["max"]:
            send({"id": un["id"], "frame": st["frame"], "value": vals[0], "values": vals, "met": ok,
                  "waited": un["k"]})
            st["until"] = None
            st["paused"] = True
        else:
            un["k"] += 1
    if st["plan"] is not None:
        if st["torn"] and not st["plan"].get("resumed"):
            st["plan"]["torn"].append(st["plan"]["j"])
        if not plan_point():
            continue
    elif st["pads"]:
        apply_inputs(st["pads"])
    while st["alive"]:
        msg = recv(block=st["paused"])
        if msg is None:
            break
        try:
            reply = handle(msg)
        except Exception as e:  # report and keep serving
            reply = {"error": f"{type(e).__name__}: {e}", "tb": traceback.format_exc()[-800:]}
        if reply is not None:
            reply["id"] = msg.get("id")
            send(reply)
        if st["plan"] is not None:
            # j=0 point is now: record trace[0], apply inputs[0]; a zero-frame plan
            # finishes immediately and we stay here, paused (a resumed plan: its fork point)
            if st["torn"] and not st["plan"].get("resumed"):
                st["plan"]["torn"].append(st["plan"]["j"])
            if not plan_point():
                break
        if not st["paused"]:
            # running free: drain any further queued commands without blocking
            continue

try:
    sock.close()
except OSError:
    pass
