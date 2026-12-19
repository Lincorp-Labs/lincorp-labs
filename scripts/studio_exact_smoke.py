"""End-to-end test of exact replay moments through the studio API (no browser): re-simulate a
public sample replay to a frame (POST /api/replay/exact), check that the session engine holds
the replay's exact state, step one frame, then run the engine search from that exact state.
Local only (127.0.0.1); engine windows stay hidden. The search step runs only where the studio's search
extension is installed. --replay takes a path, or a name in data/replays/samples/ (slippi-js's test replays).

Usage: python scripts/studio_exact_smoke.py [--replay techTester.slp] [--frame 1115] [--focus 2]
                                            [--workers 4] [--no-search]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["SSBM_ENGINE_VISIBLE"] = "0"

from ssbm.replay import slp  # noqa: E402
from ssbm.studio import server  # noqa: E402


def call(base: str, path: str, body: dict | None = None, timeout: float = 600) -> dict:
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--replay", default="techTester.slp")
    ap.add_argument("--frame", type=int, default=1115)
    ap.add_argument("--focus", type=int, default=2)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--no-search", action="store_true")
    args = ap.parse_args()
    path = Path(args.replay) if Path(args.replay).is_file() else ROOT / "data" / "replays" / "samples" / args.replay
    if "search" not in server.FEATURES:
        args.no_search = True
    rep = slp.parse(path)
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    ok = True
    try:
        t0 = time.time()
        r = call(base, "/api/replay/exact", {"path": str(path), "frame": args.frame})
        sc, st = r["scenario"], r["status"]
        v = sc["source"]["verify"]
        print(f"exact state at frame {args.frame} in {time.time() - t0:.1f}s; verified {v.get('frames_checked')} "
              f"fighter-frames, first divergence {v.get('first_divergence')}")
        live = {p["port"]: p["fighter"] for p in st.get("players", [])}
        for port, post in rep.frames[args.frame].post.items():
            lp = live.get(port + 1)
            same = lp is not None and lp["pos"][0] == post["x"] and lp["pos"][1] == post["y"]
            ok &= same
            print(f"  P{port + 1}: engine {lp and lp['pos']} motion {lp and lp['motion']} | replay ({post['x']}, {post['y']}) "
                  f"state {post['action_state']} -> {'exact' if same else 'DIFFERENT'}")
        st2 = call(base, "/api/engine/step", {"frames": 1})
        moved = {p["port"]: p["fighter"]["pos"][:2] for p in st2.get("players", [])}
        print(f"  after one step: {moved}")
        if not args.no_search:
            t1 = time.time()
            jid = call(base, "/api/search/start", {"scenario": sc, "focus": args.focus, "workers": args.workers})["id"]
            while True:
                j = call(base, f"/api/search/status?id={jid}")
                if j["state"] != "running":
                    break
                time.sleep(2)
            if j["state"] != "done":
                print("search failed:", j.get("error"))
                ok = False
            else:
                res = j["result"]
                print(f"search from the exact state in {time.time() - t1:.0f}s: start_state={res.get('start_state')}")
                print("  equilibrium:", res["equilibrium"]["focus_mix"][:4], "vs", res["equilibrium"]["opponent_mix"][:4])
                print("  recommendation:", json.dumps(res["recommendation"].get("recommended"))[:300])
        call(base, "/api/engine/close", {})
    finally:
        httpd.shutdown()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
