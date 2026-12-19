"""HTTP server for the scenario studio (stdlib only).

Routes
  GET  /                      the app (static/index.html)
  GET  /api/meta              stages index, cast with size/physics summary, presets, the extension features
  GET  /api/stage?file=       full stage geometry (collision lines + derived ledges/platforms)
  GET  /api/fighter?code=     attributes + motion states (id, name, motion, anim frames)
  GET  /api/scenarios         saved scenarios
  GET  /api/scenario?name=    one scenario
  POST /api/scenario          save (validated by ssbm.scenario.normalize)
  DELETE /api/scenario?name=  delete
  GET  /api/replay/dirs | list?dir= | summary?path= | tracks?path= | scenario?path=&frame=   replays (ssbm.replay.convert)
  POST /api/replay/upload?name=   a dropped .slp, kept under data/replays/uploads
  POST /api/replay/exact      {path, frame}: re-simulate the replay to that frame in a hidden engine
                              (ssbm.replay.resim), then show the exact state in the session engine
  GET  /api/engine/status     the studio's engine session (ssbm.engine.session)
  POST /api/engine/apply      boot (or reuse) the visible engine with the scenario, frozen
  POST /api/engine/step | play | pause | reset | close | program
  GET  /api/search/status?id= a background job's progress (jobs started by an extension)

Extensions: a module named ssbm/<pkg>/studio_*.py (found by file name, like the MCP server's extra tools) adds routes
and features with route(); /api/meta lists the features and the page shows only the panels whose feature is there.
A copy without extensions has the scene editor, replays, the exact replay moment and the engine session.

Ground truth is read from data/gt/; if it is missing it is extracted from the ISO first.
"""
from __future__ import annotations

import json
import mimetypes
import sys
import threading
import traceback
from functools import lru_cache
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from collections import OrderedDict
from typing import Callable

from .. import scenario as scn
from ..config import DATA

STATIC = Path(__file__).parent / "static"
GT = DATA / "gt"


def ensure_ground_truth() -> None:
    if not (GT / "fighters" / "index.json").exists():
        print("extracting fighter ground truth from the ISO (one-time, ~10 s)...")
        from ..gt import fighters
        fighters._main(["export"])
    if not (GT / "stages" / "index.json").exists():
        print("extracting stage geometry from the ISO (one-time)...")
        from ..gt import stages
        stages._main(["export"])


@lru_cache(maxsize=64)
def fighter(code: str) -> dict:
    return json.loads((GT / "fighters" / f"{code}.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=64)
def stage(file: str) -> dict:
    name = Path(file).name.removesuffix(".dat")
    return json.loads((GT / "stages" / f"{name}.json").read_text(encoding="utf-8"))


def ledge_hang() -> dict:
    p = GT / "ledge_hang.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


@lru_cache(maxsize=1)
def meta() -> dict:
    stages_index = json.loads((GT / "stages" / "index.json").read_text(encoding="utf-8"))
    legal = [s for f in scn.LEGAL_STAGES for s in stages_index if s["file"] == f]
    others = [s for s in stages_index if s["file"] not in scn.LEGAL_STAGES]
    cast = []
    hang = ledge_hang()
    for code, display in scn.CAST.items():
        fd = fighter(code)
        a = fd["attributes"]
        cast.append({
            "code": code, "name": display, "kind": fd["kind"],
            "height": round(a["name_tag_height"] * 0.8, 2),
            "weight": a["weight"], "gravity": round(a["gravity"], 4),
            "terminal_velocity": round(a["terminal_velocity"], 4),
            "fast_fall_velocity": round(a["fast_fall_velocity"], 4),
            "jumpsquat": a["jump_startup_time"], "max_jumps": a["max_jumps"],
            "air_speed": round(a["air_drift_max"], 4), "run_speed": round(a["dash_max_velocity"], 4),
            # engine-measured hang position relative to the ledge vertex (scripts/calibrate_ledge.py)
            "ledge_hang": ({"out": abs(hang[code][side]["dx"]), "down": -hang[code][side]["dy"]}
                           if code in hang and (side := next(iter(hang[code]))) and hang[code][side].get("ok") else None),
        })
    return {"stages": legal + others, "legal": scn.LEGAL_STAGES, "cast": cast,
            "presets": scn.PRESETS, "features": sorted(FEATURES)}


JOBS: dict[str, dict] = {}
EXACT_LOCK = threading.Lock()


# ---- extensions --------------------------------------------------------------------------------------------------
GET_ROUTES: dict[str, Callable[[dict], object]] = {}     # path -> fn(query) -> JSON; checked before the built-in routes
POST_ROUTES: dict[str, Callable[[dict], object]] = {}    # path -> fn(body) -> JSON
FEATURES: set[str] = set()                                # panels the page shows: analyze, search, review, moments, kb
EXTENSIONS: list[str] = []


def route(method: str, path: str, fn: Callable[[dict], object], feature: str | None = None) -> None:
    """Add (or replace) a route; `feature` names the page panel it serves."""
    (GET_ROUTES if method == "GET" else POST_ROUTES)[path] = fn
    if feature:
        FEATURES.add(feature)


def start_job(kind: str, work: Callable[[dict], dict | None], **info) -> str:
    """Run work(job) on a thread; it may update job["progress"], and its return value becomes job["result"]. Poll with
    /api/search/status?id=."""
    import time as _t
    import uuid
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "kind": kind, "state": "running", "progress": "starting", "started": _t.time(), **info}
    JOBS[jid] = job

    def run() -> None:
        try:
            res = work(job)
            job.update(state="done", progress="done", **({"result": res} if res is not None else {}))
        except Exception as e:  # surfaced to the UI
            traceback.print_exc()
            job.update(state="error", error=f"{type(e).__name__}: {e}")

    threading.Thread(target=run, daemon=True).start()
    return jid


def load_extensions() -> None:
    """SSBM_STUDIO_EXT=0 skips them (to see the studio as a copy without extensions has it)."""
    import importlib
    import os
    if os.environ.get("SSBM_STUDIO_EXT") == "0":
        return
    root = Path(__file__).resolve().parents[1]
    for f in sorted(root.glob("*/studio_*.py")):
        name = f"ssbm.{f.parent.name}.{f.stem}"
        if f.parent.name == "studio" or name in EXTENSIONS:
            continue
        try:
            importlib.import_module(name)
            EXTENSIONS.append(name)
        except Exception as e:  # noqa: BLE001 - a broken extension must not take the studio down
            print(f"studio: extension {name} not loaded: {type(e).__name__}: {e}", file=sys.stderr)


def engine_status() -> dict:
    from ..engine import session
    if session.alive():
        try:
            return session.status()
        except Exception as e:  # session died mid-read
            return {"connected": False, "managed": True, "reason": f"session read failed: {e}"}
    return {"connected": False, "managed": True, "reason": "no engine yet: To engine boots one"}


def engine_apply(scenario: dict) -> dict:
    """Boot (or reuse) the studio's visible engine and instantiate the scenario, frozen."""
    from ..engine import session
    report = session.apply(scenario)
    errors = [p["error"] for p in report["players"] if p.get("error")]
    return {"applied": not errors, "report": report,
            "reason": "; ".join(errors + report.get("warnings", [])) or "scenario applied and frozen"}


REPLAYS: "OrderedDict[str, tuple[float, object]]" = OrderedDict()
UPLOADS = DATA / "replays" / "uploads"


def get_replay(path: str):
    """Parsed replay, cached by path and mtime (8 most recent)."""
    from ..replay import slp
    p = Path(path)
    mtime = p.stat().st_mtime
    hit = REPLAYS.get(str(p))
    if hit and hit[0] == mtime:
        REPLAYS.move_to_end(str(p))
        return hit[1]
    rep = slp.parse(p)
    REPLAYS[str(p)] = (mtime, rep)
    while len(REPLAYS) > 8:
        REPLAYS.popitem(last=False)
    return rep


def replay_dirs() -> list[dict]:
    home = Path.home()
    cands = [("Slippi replays", home / "Documents" / "Slippi"), ("Uploaded", UPLOADS),
             ("Samples (slippi-js test files)", DATA / "replays" / "samples")]
    return [{"label": label, "path": str(p)} for label, p in cands if p.exists()]


def replay_list(directory: str, limit: int = 400) -> list[dict]:
    d = Path(directory)
    files = sorted(d.rglob("*.slp"), key=lambda f: f.stat().st_mtime, reverse=True)[:limit]
    return [{"path": str(f), "name": str(f.relative_to(d)), "size": f.stat().st_size,
             "mtime": f.stat().st_mtime} for f in files]


def fighter_view(code: str) -> dict:
    d = fighter(code)
    motions = {m["index"]: m for m in d["motions"]}
    states = []
    for s in d["states"]:
        m = motions.get(s["anim_id"]) if s["anim_id"] >= 0 else None
        states.append({"id": s["id"], "name": s["name"], "motion": m["name"] if m else None,
                       "anim_frames": m.get("anim_frames") if m else None})
    return {"code": code, "name": scn.CAST.get(code, d["name"]), "attributes": d["attributes"],
            "states": states}


class Handler(BaseHTTPRequestHandler):
    server_version = "ssbm-studio/0.1"

    def log_message(self, fmt: str, *args) -> None:  # quieter console
        if "/api/" in (args[0] if args else ""):
            return
        sys.stderr.write("studio: " + fmt % args + "\n")

    # ---- helpers -------------------------------------------------------------
    def _json(self, obj, status: int = 200) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, msg: str) -> None:
        self._json({"error": msg}, status)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def _static(self, rel: str) -> None:
        path = (STATIC / rel).resolve()
        if STATIC.resolve() not in path.parents and path != STATIC.resolve() or not path.is_file():
            return self._error(404, "not found")
        data = path.read_bytes()
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") or ctype.endswith("javascript") else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ---- routes --------------------------------------------------------------
    def do_GET(self) -> None:
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ("/", "/index.html"):
                return self._static("index.html")
            if u.path.startswith("/static/"):
                return self._static(u.path.removeprefix("/static/"))
            if u.path in GET_ROUTES:
                return self._json(GET_ROUTES[u.path](q))
            if u.path == "/api/meta":
                return self._json(meta())
            if u.path == "/api/stage":
                return self._json(stage(q["file"]))
            if u.path == "/api/fighter":
                return self._json(fighter_view(q["code"]))
            if u.path == "/api/scenarios":
                return self._json(scn.list_all())
            if u.path == "/api/scenario":
                return self._json(scn.load(q["name"]))
            if u.path == "/api/replay/dirs":
                return self._json(replay_dirs())
            if u.path == "/api/replay/list":
                return self._json(replay_list(q["dir"]))
            if u.path in ("/api/replay/summary", "/api/replay/tracks", "/api/replay/scenario"):
                from ..replay import convert
                rep = get_replay(q["path"])
                if u.path.endswith("summary"):
                    return self._json(convert.summary(rep))
                if u.path.endswith("tracks"):
                    return self._json(convert.tracks(rep))
                return self._json(convert.frame_to_scenario(rep, int(q["frame"])))
            if u.path == "/api/search/status":
                job = JOBS.get(q["id"])
                if job is None:
                    return self._error(404, "no such search")
                return self._json(job if job["state"] != "running" else {k: v for k, v in job.items() if k != "result"})
            if u.path == "/api/engine/status":
                return self._json(engine_status())
            return self._error(404, "not found")
        except KeyError as e:
            return self._error(400, f"missing parameter {e}")
        except FileNotFoundError as e:
            return self._error(404, str(e))
        except Exception as e:  # surface the traceback in the console, the message in the UI
            traceback.print_exc()
            return self._error(500, f"{type(e).__name__}: {e}")

    def do_POST(self) -> None:
        u = urlparse(self.path)
        if u.path == "/api/replay/upload":
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            n = int(self.headers.get("Content-Length") or 0)
            data = self.rfile.read(n)
            name = Path(q.get("name", "upload.slp")).name
            if not name.lower().endswith(".slp") or not data.startswith(b"{Uraw"):
                return self._error(400, "not a .slp file")
            UPLOADS.mkdir(parents=True, exist_ok=True)
            dst = UPLOADS / name
            dst.write_bytes(data)
            return self._json({"path": str(dst)})
        try:
            body = self._body()
            if u.path in POST_ROUTES:
                return self._json(POST_ROUTES[u.path](body))
            if u.path == "/api/scenario":
                path = scn.save(body)
                return self._json({"saved": path.name, "scenario": scn.normalize(body)})
            if u.path == "/api/replay/exact":
                from ..engine import session
                from ..replay import resim
                with EXACT_LOCK:
                    sc = resim.exact_moment(body["path"], int(body["frame"]))
                    report = session.load_state(sc, sc["source"]["state_file"])
                return self._json({"scenario": sc, "report": report, "status": session.status()})
            if u.path == "/api/engine/program":
                from ..engine import session
                return self._json(session.play_program(body["programs"], int(body.get("frames", 90))))
            if u.path == "/api/engine/apply":
                return self._json(engine_apply(scn.normalize(body)))
            if u.path in ("/api/engine/step", "/api/engine/play", "/api/engine/pause",
                          "/api/engine/reset", "/api/engine/close"):
                from ..engine import session
                op = u.path.rsplit("/", 1)[-1]
                if op == "step":
                    return self._json(session.step(int(body.get("frames", 1)), body.get("inputs")))
                return self._json(getattr(session, op)())
            return self._error(404, "not found")
        except ValueError as e:
            return self._error(400, str(e))
        except Exception as e:
            traceback.print_exc()
            return self._error(500, f"{type(e).__name__}: {e}")

    def do_DELETE(self) -> None:
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/scenario" and "name" in q:
            p = scn.SCENARIOS / f"{scn.slug(q['name'])}.json"
            if p.exists():
                p.unlink()
                return self._json({"deleted": p.name})
            return self._error(404, "no such scenario")
        return self._error(404, "not found")


def serve(host: str = "127.0.0.1", port: int = 8740, open_browser: bool = False) -> None:
    ensure_ground_truth()
    httpd = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/"
    print(f"scenario studio on {url}  (Ctrl+C to stop)")
    if open_browser:
        import webbrowser
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


load_extensions()
