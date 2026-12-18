"""Replay a sim worker's recorded requests in one process: exact before/after timing and a reply-for-reply check for
changes to the worker's frame loop (ssbm/engine/worker_core.py, ssbm/sim/worker.py, ssbm/sim/memory.py).

Record (Windows side): set SSBM_SIM_RECORD=DIR before a search; each sim worker writes DIR/<pid>.jsonl (its launch
arguments, then every request with its reply). Replay (WSL):

    python3 scripts/simlight/replay.py DIR/123.jsonl [--limit N] [--profile] [--no-check]

Replies are compared with timings ("ms") left out and compressed traces expanded. savefile / loadfile paths go to a
scratch directory, so a replay never writes into data/. Exit 1 on any difference.
"""
from __future__ import annotations

import argparse
import base64
import cProfile
import json
import os
import pstats
import sys
import tempfile
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from ssbm.sim import worker as SW  # noqa: E402

VOLATILE = {"ms", "id", "tb"}


def norm(r):
    if not isinstance(r, dict):
        return r
    r = {k: v for k, v in r.items() if k not in VOLATILE}
    if "trace_z" in r:
        r["trace"] = json.loads(zlib.decompress(base64.b64decode(r.pop("trace_z"))))
    if "trace_b" in r:
        from ssbm.engine.sim import unpack_trace
        r["trace"] = unpack_trace(r.pop("trace_b"))
    return json.loads(json.dumps(r))            # tuples -> lists, as the wire has them


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--profile", action="store_true")
    ap.add_argument("--no-check", action="store_true")
    a = ap.parse_args(argv)
    lines = open(a.file).read().splitlines()
    args = argparse.Namespace(**json.loads(lines[0])["args"], record="")
    recs = [json.loads(x) for x in lines[1:]]
    if a.limit:
        recs = recs[:a.limit]
    w = SW.Worker(args)
    scratch = tempfile.mkdtemp(prefix="simreplay-")
    paths: dict = {}

    def local(rec):
        msg = rec["msg"]
        if msg.get("op") in ("savefile", "loadfile"):
            p = paths.setdefault(msg["path"], os.path.join(scratch, f"{len(paths)}.sav"))
            if msg["op"] == "loadfile" and "file_b64" in rec:     # written by another worker: as recorded
                with open(p, "wb") as f:
                    f.write(base64.b64decode(rec["file_b64"]))
            return dict(msg, path=p)
        return msg

    def go():
        bad = 0
        for i, rec in enumerate(recs):
            msg = local(rec)
            try:
                got = w.handle(msg)
            except Exception as e:
                got = {"error": f"{type(e).__name__}: {e}"}
            if got is not None:
                got["id"] = msg.get("id")
            if not a.no_check and norm(got) != norm(rec["reply"]):
                bad += 1
                if bad <= 3:
                    print(f"DIFF at #{i} op={msg.get('op')}: {str(norm(got))[:300]} vs {str(norm(rec['reply']))[:300]}")
        return bad

    ops = {}
    for r in recs:
        ops[r["msg"].get("op")] = ops.get(r["msg"].get("op"), 0) + 1
    t = time.perf_counter()
    if a.profile:
        pr = cProfile.Profile()
        bad = pr.runcall(go)
    else:
        bad = go()
    dt = time.perf_counter() - t
    frames = w.sim.frames
    print(f"{len(recs)} requests {ops}: {dt:.2f} s, {frames} frames, {dt / max(frames, 1) * 1e6:.1f} us/frame, "
          f"{'no check' if a.no_check else ('identical' if not bad else f'{bad} DIFFERENT')}")
    if a.profile:
        pstats.Stats(pr).sort_stats("tottime").print_stats(25)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
