"""The GUI's local web server: one page, a JSON API on 127.0.0.1, jobs behind it (see ssbm.app.gui's docstring).

Every /api request must carry the header X-Lab-Token (a fresh random key per start, handed to the page in the address
the app opens) and a Host of 127.0.0.1:PORT or localhost:PORT; a request from another origin is refused, and no CORS
header is ever sent. Static files come only from this package's static folder, by exact name.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ... import config
from .. import NAME, VERSION
from .. import intents as I
from .. import lexicon as L
from .. import menus, nlu, say, ui
from . import jobs as J

STATIC = Path(__file__).resolve().parent / "static"
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
                ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}
LOCK = config.DATA / "app" / "gui.lock"
STATE_TTL = 3.0                      # seconds a state answer is reused (the doctor's check reads the disk)
FILES = {"progress.html": config.DATA / "app" / "progress.html"}      # pages a job makes, served by /api/files/NAME
SMALL = {"a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "vs", "with"}

# What the page may ask the App to do beyond the menu tree's own entries, and which keyword each method takes from it.
EXTRA_METHODS = ("ledgedash_tables", "choose_codes_replay")
PARAMS = {"matchup_sheet": {"opp": str}, "first_setup": {"iso_path": str}, "import_my_games": {"path": str},
          "setup_status": {"full": bool}, "progress_run": {"by": str, "claude": bool}, "ledgedash_tables": {"char": str},
          "choose_codes_replay": {"path": str}}
HIDDEN = ("ask_loop",)               # the terminal's Ask loop: the page has its own Ask box
METHOD_LANE = {"matchup_sheet": "scene", "free_scene": "scene", "ledgedash_tables": "scene",
               "first_setup": "heavy", "sim_setup": "heavy", "measure_menu": "heavy", "packs_menu": "heavy",
               "replay_pack": "heavy", "import_my_games": "heavy", "build_set": "heavy"}
# ledgedash_tables opens up to 4 scenes of its own: as a BIG_TOOLS job it takes the gate (no measuring child beside it)
# and make_room closes the kept engine_scene engines first, so the PC stays within the engine cap
METHOD_TOOL = {"ledgedash_tables": "ledgedash"}
METHOD_TITLE = {"ledgedash_tables": "Ledgedash Reference Tables", "choose_codes_replay": "UCF Codes",
                "first_setup": "Set Up", "free_scene": "Free Scene", "matchup_sheet": "Matchup Sheet"}
SCENE_INTENTS = ("replay_ledgedash",)     # a replay question that may measure in the engine (the reference tables)


def title_case(text: str) -> str:
    """'Which character?' -> 'Which Character?' (labels on the page are title case)."""
    words = text.split(" ")
    out = []
    for n, w in enumerate(words):
        core = w.lstrip("(\"'")
        if not core or (n and core.lower().strip("?:,.)") in SMALL) or not core[0].islower():
            out.append(w)
        else:
            out.append(w[:len(w) - len(core)] + core[0].upper() + core[1:])
    return " ".join(out)


def examples() -> list[dict]:
    """ui.EXAMPLES as [{q, note}] for the Ask box's suggestions."""
    out = []
    for line in ui.EXAMPLES.splitlines()[1:]:
        m = re.match(r"^  (\S.*?)(?:\s{2,}\((.*)\))?$", line)
        if m:
            out.append({"q": m.group(1).strip(), "note": m.group(2) or ""})
    return out


class Refused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class Gui:
    """The App, its jobs and what the page asks of them. One per server."""

    def __init__(self, test: bool = False):
        os.environ.setdefault("SSBM_SCENE_CAP", str(J.SCENE_CAP))
        tools = sys.modules.get("ssbm.mcp.tools")
        if tools is not None:
            tools.SCENE_CAP = min(tools.SCENE_CAP, J.SCENE_CAP)
        self.app = ui.App()
        self.jobs = J.JobManager()
        self.token = secrets.token_urlsafe(16)
        self.port = 0
        self.test = test
        self.quit = threading.Event()
        self._lock = threading.RLock()
        self._state: dict | None = None
        self._state_at = 0.0
        self._pick = threading.Lock()

    # ---- state -------------------------------------------------------------------------------------------------------
    def touch(self) -> None:
        self._state_at = 0.0

    def state(self) -> dict:
        """What is set up, in booleans with the doctor's words for each gap. App.ready maps a stage to its gap text
        ("" = usable), so truthy there means NOT ready; this is the one place the page's view of it is made."""
        with self._lock:
            if self._state is None or time.time() - self._state_at > STATE_TTL:
                app = self.app
                app.refresh()
                gaps = dict(app.ready)
                try:
                    iso = config.iso_path()
                    iso = {"path": str(iso), "found": Path(iso).is_file()}
                except Exception:  # noqa: BLE001 - none configured yet
                    iso = {"path": "", "found": False}
                live = app.live_chars()
                self._state = {
                    "name": NAME, "version": VERSION,
                    "main": {"code": app.main, "name": L.char_name(app.main)} if app.main else None,
                    "engine": app.engine(),
                    "ready": {k: not v for k, v in gaps.items()},
                    "hints": {k: v for k, v in gaps.items() if v},
                    "frame_data": {"have": len(live), "of": len(L.CHARS), "chars": live},
                    "sets": [{"name": n, "games": c} for n, c in app.sets_count()],
                    "my_games": "mine" in app.sets and bool(config.me_code()),
                    "iso": iso,
                    "first_run": bool(gaps.get("gt")) or not app.main,
                    "can_build_sim": app.can_build_sim(),
                    "folder": str(config.REPO),
                    "extras": self.extras(),
                }
                self._state_at = time.time()
            return {**self._state, "jobs": [j.public() for j in self.jobs.running()]}

    def extras(self) -> list[dict]:
        """The optional steps after setup, each with what it is for, how long it takes and whether it is done."""
        app = self.app
        me = app.you()
        name = L.char_name(me)
        engine, sim = bool(app.engine()) and not app.ready.get("gt"), app.engine() == "sim"
        out = []
        states = [app.live_state(c) for c in L.CHARS]
        full = sum(s == "full" for s in states)
        out.append({"id": "measure", "title": "Measure Frame Data", "method": "measure_menu", "kwargs": {},
                    "done": full == len(states), "ready": engine,
                    "text": f"Frame data is measured from your own disc image, once per character: {full} of "
                            f"{len(states)} complete. About a minute a character in the fast engine, 20 in Dolphin. A "
                            "character is also measured the first time you ask about it.",
                    "why": "" if engine else "Needs the game data and an engine (step 3)."})
        try:
            from .. import packs as P
            st = P.steps("shield", me, "all") if sim else []
            out.append({"id": "shield", "title": "On-Shield Tables", "method": "packs_menu", "kwargs": {},
                        "done": sim and not st, "ready": sim,
                        "text": f"Which of {name}'s moves are safe on shield and what punishes them, both directions, "
                                "against every character" + (f": about {P.minutes(st)} minutes." if st else "."),
                        "why": "" if sim else "Needs the fast engine."})
        except Exception:  # noqa: BLE001 - a copy without the packs
            pass
        missing = app.ledgedash_missing(me)
        mins = max(1, -(-len(missing) // 4)) * (1 if sim else 3)
        out.append({"id": "ledgedash", "title": "Ledgedash Reference Tables", "method": "ledgedash_tables", "kwargs": {},
                    "done": not missing, "ready": engine,
                    "text": f"The engine's best ledgedash for {name} on each legal stage. A review of real ledgedashes is "
                            "compared with it: until it is measured, the Best and Frames Lost To columns of that "
                            "review stay empty" + (f". About {mins} minute{'s' if mins > 1 else ''}, once." if missing else "."),
                    "why": "" if engine else "Needs the game data and an engine (step 3)."})
        out.append({"id": "import", "title": "Import My Games", "method": "import_my_games", "kwargs": {},
                    "done": "mine" in app.sets and bool(config.me_code()), "ready": not app.ready.get("gt"),
                    "text": "Your own Slippi replays, for questions about what you do: out of shield, on the ledge, your "
                            "ledgedashes. They are read on this PC only. A few seconds per hundred games.",
                    "why": "" if not app.ready.get("gt") else "Needs the game data (step 3)."})
        ranked = I.reference_set(me, app.sets)
        out.append({"id": "ranked", "title": "Download Ranked Games", "method": "replay_pack", "kwargs": {},
                    "done": bool(ranked), "ready": not app.ready.get("gt"),
                    "text": f"Real ranked games of master-rank {name} players from a public, anonymized dataset, for "
                            "questions about what strong players do. Sizes and times are shown before anything is "
                            "downloaded.",
                    "why": "" if not app.ready.get("gt") else "Needs the game data (step 3)."})
        ucf = self.ucf()
        out.append({"id": "ucf", "title": "UCF Codes", "method": "choose_codes_replay", "kwargs": {},
                    "done": ucf["on"], "ready": not app.ready.get("gt"),
                    "text": ("The engine uses UCF (dashback and shield drop as on Slippi), read from "
                             f"{ucf['file']}." if ucf["on"] else
                             "The engine runs without UCF, which only changes dashback and shield drop. To use UCF, "
                             "point the app at one Slippi online replay of your own: only its code list is read."),
                    "why": "" if not app.ready.get("gt") else "Needs the game data (step 3)."})
        return out

    def ucf(self) -> dict:
        codes = sys.modules.get("ssbm.engine.codes")
        if codes is None:
            ref = os.environ.get("SSBM_CODES_REPLAY") or config._local_config().get("codes_replay") \
                or config.DATA / "replays" / "samples" / "ranked_game1_tiebreak.slp"
            return {"on": Path(ref).is_file() and "ucf" in os.environ.get("SSBM_CODES", "ucf"), "file": Path(ref).name}
        return {"on": Path(codes.REFERENCE).is_file() and "ucf" in codes.DEFAULT, "file": Path(codes.REFERENCE).name}

    def vocab(self) -> dict:
        return {"chars": [[c, v[0]] for c, v in L.CHARS.items()], "moves": list(L.MOVES),
                "scene_moves": list(I.SCENE_MOVES), "stages": [[k, v] for k, v in I.STAGE_NAMES.items()],
                "postures": list(I.POSTURES), "platforms": list(I.PLATFORMS), "starts": list(I.STARTS),
                "examples": examples(), "intents": {k: v.about for k, v in I.INTENTS.items()}}

    def methods(self) -> set[str]:
        return (set(menus.methods(self.app)) | set(EXTRA_METHODS)) - set(HIDDEN)

    def menus(self) -> dict:
        """The menu tree for the page: per item its tile title, the terminal's words as its description, and how
        the page opens it (go: "form" = an intent's form, "method_form" = a method with a form of its own, "run" =
        a method run as it is, "menu" = another node, "main" = the character picker)."""
        app = self.app
        mine_why = menus.mine_blocked(app.sets)
        out = {}
        for nid, node in menus.tree(app).items():
            items = []
            for it in node.items:
                kind = it.action[0]
                if kind == "method" and it.action[1] in HIDDEN:
                    continue
                go = {"intent": "form", "menu": "menu", "ask": "ask"}.get(kind, "run")
                if kind == "method" and it.action[1] in ("matchup_sheet", "free_scene"):
                    go = "method_form"
                if kind == "method" and it.action[1] == "choose_main":
                    go = "main"
                lane = self.lane(it.action[1]) if kind == "intent" else METHOD_LANE.get(it.action[1], "") if kind == "method" else ""
                items.append({"label": it.label, "short": it.short or it.label, "action": list(it.action), "go": go,
                              "lane": lane, "blocked": mine_why if it.needs == "mine" else ""})
            out[nid] = {"id": nid, "title": node.title, "short": node.short or node.title, "guard": node.guard,
                        "items": items}
        return out

    def form(self, intent: str = "", preset: dict | None = None, method: str = "") -> dict:
        if method == "matchup_sheet":
            me = self.app.main
            chars = [[c, v[0]] for c, v in L.CHARS.items() if c != me]
            return {"method": method, "title": "Matchup Sheet", "preset": {},
                    "about": "KO percents both ways and what you can crouch under, measured in the engine and kept, "
                             "so a sheet is made once.",
                    "fields": [{"name": "opp", "kind": "choice", "label": "Against Which Character?", "hint": "",
                                "required": True, "default": None, "choices": chars, "empty": None}]}
        if method == "free_scene":
            return {"method": method, "title": "Free Scene", "preset": {}, "about":
                    "Two characters on Final Destination: choose what each presses and on which frame.",
                    "fields": self._free_fields()}
        if intent not in I.INTENTS:
            raise Refused(400, f"unknown intent {intent!r}")
        preset = self._args(intent, preset or {})
        fields = I.form_fields(intent, preset, self.app.main, self.app.sets)
        for f in fields:
            f["label"] = title_case(f["label"])
        return {"intent": intent, "about": I.INTENTS[intent].about, "preset": I.form_preset(intent, preset, self.app.main),
                "fields": fields}

    def _free_fields(self) -> list[dict]:
        chars = [[c, v[0]] for c, v in L.CHARS.items()]
        acts = [["", "Nothing"], ["crouch", "Crouch"], ["shield", "Shield"]] + [[m, m] for m in I.SCENE_MOVES]

        def f(name, kind, label, default=None, choices=None, hint="", required=False):
            return {"name": name, "kind": kind, "label": label, "hint": hint, "required": required, "default": default,
                    "choices": choices, "empty": None}
        return [f("p1", "choice", "Left Character (Faces Right)", "Fx", chars, required=True),
                f("act1", "choice", "What The Left Character Does", "", acts),
                f("frame1", "number", "On Which Frame It Is Pressed", 0, hint="Empty: 0, at once"),
                f("pct1", "number", "Left Character's Percent", 0, hint="Empty: 0"),
                f("p2", "choice", "Right Character (Faces Left)", "Ms", chars, required=True),
                f("act2", "choice", "What The Right Character Does", "", acts),
                f("frame2", "number", "On Which Frame It Is Pressed", 0, hint="Empty: 0, at once"),
                f("pct2", "number", "Right Character's Percent", 0, hint="Empty: 0"),
                f("distance", "number", "Distance Between Them (Units)", 12, hint="Empty: 12")]

    # ---- routing and arguments ---------------------------------------------------------------------------------------
    def _args(self, intent: str, args: dict) -> dict:
        """Only the intent's own slots, each in its type; empty values dropped (an empty number means "not given")."""
        out = {}
        if not isinstance(args, dict):
            raise Refused(400, "args must be an object")
        for s in I.INTENTS[intent].slots:
            v = args.get(s.name)
            if v is None or v == "":
                continue
            if s.kind in ("PCT", "DIST"):
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    raise Refused(400, f"{s.name} must be a number") from None
                v = int(v) if v.is_integer() else v
            elif s.kind == "CHAR":
                if v not in L.CHARS:
                    raise Refused(400, f"{s.name}: unknown character {v!r}")
            elif s.kind == "SET":
                if v not in self.app.sets:
                    raise Refused(400, f"{s.name}: no replay set {v!r}")
            elif s.kind == "MOVE":
                v = ui.parse_move(str(v), ui.move_owner(s.name, args)) or str(v)
            elif s.kind == "POSTURE" and v not in I.POSTURES or s.kind == "PLAT" and v not in I.PLATFORMS \
                    or s.kind == "START" and v not in I.STARTS or s.kind == "STAGE" and v not in I.STAGE_NAMES:
                raise Refused(400, f"{s.name}: {v!r} is not one of the choices")
            else:
                v = v if s.kind not in ("TEXT", "TOPIC") else str(v)[:300]
            out[s.name] = v
        return out

    def route(self, q: str) -> dict:
        """How a typed question is understood, without running anything."""
        q = (q or "").strip()[:500]
        if not q:
            raise Refused(400, "no question")
        r = nlu.route(q, self.app.sets)
        reading = None
        fields = I.form_fields(r.intent, {}, None, self.app.sets)
        try:
            a = I.fill(r.intent, r.args, q, self.app.sets)
            sweep = r.intent == "scene_hit" and a.get("posture") != "standing" and r.args.get("distance") is None
            reading = say.reading("scene_hit_sweep" if sweep else r.intent, a)
        except ValueError:
            pass
        for f in fields:
            f["label"] = title_case(f["label"])
            if f["name"] in r.args:
                f["default"] = r.args[f["name"]]
        return {"q": q, "intent": r.intent, "about": I.INTENTS[r.intent].about, "args": r.args, "missing": list(r.missing),
                "reading": reading, "note": r.note, "fields": fields, "lane": self.lane(r.intent)}

    def lane(self, intent: str) -> str:
        need = I.INTENTS[intent].needs
        return "scene" if need == "engine" or need.startswith("tool:") or intent in SCENE_INTENTS else "light"

    # ---- jobs --------------------------------------------------------------------------------------------------------
    def start(self, body: dict) -> J.Job:
        kind = body.get("kind")
        app = self.app
        title = str(body.get("title") or "")[:160]
        if kind == "ask":
            q = str(body.get("q") or "").strip()[:500]
            if not q:
                raise Refused(400, "no question")
            r = nlu.route(q, app.sets)
            args = {**r.args, **self._args(r.intent, body.get("args") or {})}

            def fn(job):
                if r.note:
                    ui.out(r.note)
                app.answer(r.intent, args, q)
            return self._submit("ask", q, self.lane(r.intent), fn, {"intent": r.intent, "q": q,
                                                                    "tool": I.INTENTS[r.intent].tool})
        if kind == "intent":
            intent = body.get("intent")
            if intent not in I.INTENTS:
                raise Refused(400, f"unknown intent {intent!r}")
            args = self._args(intent, body.get("args") or {})

            def fn(job):
                app.answer(intent, args, args.get("query", "") if intent == "lookup" else "")
            return self._submit("intent", title or title_case(intent.replace("_", " ")), self.lane(intent), fn,
                                {"intent": intent, "args": args, "tool": I.INTENTS[intent].tool})
        if kind == "action":
            method = body.get("method")
            if method not in self.methods():
                raise Refused(400, f"unknown action {method!r}")
            kw = {}
            for k, v in (body.get("kwargs") or {}).items():
                typ = PARAMS.get(method, {}).get(k)
                if typ is None or not isinstance(v, typ):
                    raise Refused(400, f"{method} takes no {k!r} like that")
                kw[k] = v
            if method == "matchup_sheet" and kw.get("opp") not in L.CHARS:
                raise Refused(400, "matchup_sheet needs an opponent")
            if method == "matchup_sheet" and not app.main:
                raise Refused(409, "Choose your character first.")
            if "char" in kw and kw["char"] not in L.CHARS:
                raise Refused(400, "unknown character")

            def fn(job):
                getattr(app, method)(**kw)
            lane = METHOD_LANE.get(method, "light")
            return self._submit("action", title or METHOD_TITLE.get(method) or title_case(method.replace("_", " ")),
                                lane, fn, {"method": method, "tool": METHOD_TOOL.get(method, "engine_scene" if lane == "scene" else "")})
        if kind == "free_scene":
            return self._free_scene(body, title)
        if kind == "test" and self.test:
            return self._test_job(body)
        raise Refused(400, f"unknown job kind {kind!r}")

    def _submit(self, kind, title, lane, fn, meta=None) -> J.Job:
        def run(job):
            try:
                fn(job)
            finally:
                self.touch()
        return self.jobs.submit(kind, title, lane, run, meta)

    def _free_scene(self, body: dict, title: str) -> J.Job:
        app = self.app

        def num(key, default):
            v = body.get(key)
            try:
                return default if v in (None, "") else float(v)
            except (TypeError, ValueError):
                raise Refused(400, f"{key} must be a number") from None
        p1, p2 = body.get("p1"), body.get("p2")
        if p1 not in L.CHARS or p2 not in L.CHARS:
            raise Refused(400, "free_scene needs two characters")
        acts = []
        for n in ("1", "2"):
            a = body.get("act" + n) or ""
            if a in ("crouch", "shield"):
                acts.append((a, None, 0))
            elif a in I.SCENE_MOVES:
                acts.append(("standing", a, int(num("frame" + n, 0))))
            elif a == "":
                acts.append(("standing", None, 0))
            else:
                raise Refused(400, f"the scenes cannot press {a!r}")
        dist, pct1, pct2 = num("distance", 12), num("pct1", 0), num("pct2", 0)

        def fn(job):
            if app.ready.get("gt") or not app.engine():
                ui.out("No engine is set up yet. Choose Setup in the menu.")
                return
            app.free_scene_run(p1, p2, dist, pct1, pct2, acts)
        return self._submit("free_scene", title or f"Free Scene: {L.char_name(p1)} And {L.char_name(p2)}", "scene", fn,
                            {"tool": "engine_scene"})

    def _test_job(self, body: dict) -> J.Job:
        """Jobs for scripts/app/gui_smoke.py only (a server started with test=True): a child that sleeps, a loop that
        talks, a job that asks."""
        what, lane = body.get("what"), body.get("lane") or "heavy"

        def fn(job):
            if what == "child":
                code = "import time,sys; print('child up', flush=True); time.sleep(%d); print('child end')" % int(body.get("seconds", 60))
                rc = ui.C.current.get().run([sys.executable, "-c", code], cwd=str(config.REPO))
                ui.out(f"child exit {rc}")
            elif what == "loop":
                for n in range(int(body.get("n", 600))):
                    ui.out(f"tick {n}")
                    time.sleep(0.05)
            elif what == "prompt":
                y = ui.yes("Yes or no?", True)
                t = ui.ask("Type a word", "word")
                c = ui.C.current.get().choose("Pick one", [("First", "a"), ("Second", "b")])
                ui.out(f"got {y} {t} {c}")
            elif what == "table":
                ui.out("Before\n" + say.table([["a", 1], ["b", 22]], ["name", "n"]) + "\nAfter", role="answer")
        return self.jobs.submit("test", f"test {what}", lane, fn, {"tool": ""})

    # ---- settings, files, dialogs ------------------------------------------------------------------------------------
    def settings(self, body: dict) -> dict:
        if "main" in body:
            if body["main"] not in L.CHARS:
                raise Refused(400, "unknown character")
            self.app.set_main(body["main"])
        if "progress_focus" in body:
            from .. import progress as P
            focus = body["progress_focus"]
            if not (isinstance(focus, list) and len(focus) == 2 and all(k in P.METRICS for k in focus)):
                raise Refused(400, "progress_focus is two of: " + ", ".join(P.METRICS))
            ui.set_local("progress_focus", focus)
        self.touch()
        return self.state()

    def focus(self) -> dict:
        from .. import progress as P
        _, focus, _ = P.settings(char=None)
        return {"metrics": [{"key": k, "label": v["label"], "what": v["what"]} for k, v in P.METRICS.items()],
                "focus": focus}

    def pick(self, kind: str) -> dict:
        """A file or folder dialog in a child process (ssbm.app.gui.pick), so the server needs no window toolkit."""
        from . import pick as P
        if kind not in P.KINDS:
            raise Refused(400, f"kind is one of {', '.join(P.KINDS)}")
        if not self._pick.acquire(blocking=False):
            raise Refused(409, "A file dialog is already open.")
        try:
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            env = dict(os.environ)
            if self.test:
                env.setdefault("SSBM_GUI_PICK", "none")      # a test server never opens a dialog
            r = subprocess.run([sys.executable, "-m", "ssbm.app.gui.pick", kind], cwd=str(config.REPO), env=env,
                               capture_output=True, timeout=900, creationflags=flags)
            try:
                return {"path": json.loads(r.stdout.decode("utf-8", errors="replace").strip().splitlines()[-1]).get("path")}
            except (ValueError, IndexError):
                return {"path": None, "error": "The file dialog could not be opened; type the path instead."}
        except subprocess.TimeoutExpired:
            return {"path": None}
        finally:
            self._pick.release()

    def close(self) -> None:
        self.jobs.close()
        self.app.close()
        J.close_kept_engines()


# ---- HTTP -------------------------------------------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LincorpLabs"
    gui: Gui = None                      # set on the subclass made by make_server

    def log_message(self, *a) -> None:   # quiet: the console window shows one line, the address
        pass

    # -- plumbing
    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, status: int = 200) -> None:
        self._send(status, json.dumps(obj, default=str).encode("utf-8"), "application/json; charset=utf-8")

    def _refuse(self, status: int, message: str) -> None:
        self._json({"error": message}, status)

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in (f"127.0.0.1:{self.gui.port}", f"localhost:{self.gui.port}")

    def _api_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{self.gui.port}", f"http://localhost:{self.gui.port}"):
            return False
        return hmac.compare_digest(self.headers.get("X-Lab-Token", "").encode(), self.gui.token.encode())

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1 << 20:
            raise Refused(413, "too large")
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise Refused(400, "the body must be JSON") from None
        if not isinstance(body, dict):
            raise Refused(400, "the body must be a JSON object")
        return body

    def _job(self, jid: str) -> J.Job:
        job = self.gui.jobs.jobs.get(jid)
        if job is None:
            raise Refused(404, "no such job")
        return job

    # -- routes
    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def _handle(self, verb: str) -> None:
        url = urlsplit(self.path)
        path, q = url.path, {k: v[-1] for k, v in parse_qs(url.query).items()}
        try:
            if not self._host_ok():
                if verb == "POST":
                    self.close_connection = True
                return self._refuse(403, "this app answers on its own local address only")
            if not path.startswith("/api/"):
                if verb != "GET":
                    return self._refuse(405, "GET only")
                return self._static(path)
            if not self._api_ok():
                if verb == "POST":
                    self.close_connection = True
                return self._refuse(403, "missing or wrong key: open the app from its own window")
            body = self._body() if verb == "POST" else {}
            return self._api(verb, path[5:], q, body)
        except Refused as e:
            return self._refuse(e.status, e.message)
        except (BrokenPipeError, ConnectionError):
            self.close_connection = True
        except Exception as e:  # noqa: BLE001 - the server keeps answering
            try:
                self._refuse(500, f"{type(e).__name__}: {e}")
            except OSError:
                self.close_connection = True

    def _static(self, path: str) -> None:
        name = "index.html" if path in ("/", "/index.html") else path.removeprefix("/static/") if path.startswith("/static/") else ""
        names = {p.name for p in STATIC.iterdir() if p.is_file()} if STATIC.is_dir() else set()
        if not name or name not in names:
            return self._refuse(404, "not found")
        # a fixed map, not mimetypes: on Windows mimetypes reads HKCR\.<ext> "Content Type" from the registry, and a
        # PC where an editor mapped .js to text/plain would serve app.js as text/plain, which nosniff makes the
        # browser refuse to run (a blank, dead page)
        ctype = STATIC_TYPES.get(Path(name).suffix.lower(), "application/octet-stream")
        # inline styles and blob frames are for the charts page a job makes (static HTML with its own style block)
        csp = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-src blob:; "
               "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self._send(200, (STATIC / name).read_bytes(), ctype, {"Content-Security-Policy": csp})

    def _api(self, verb: str, path: str, q: dict, body: dict) -> None:
        gui = self.gui
        parts = [p for p in path.split("/") if p]
        if verb == "GET":
            if path == "ping":
                return self._json({"name": NAME, "version": VERSION, "pid": os.getpid()})
            if path == "state":
                return self._json(gui.state())
            if path == "vocab":
                return self._json(gui.vocab())
            if path == "menus":
                return self._json(gui.menus())
            if path == "focus":
                return self._json(gui.focus())
            if path == "form":
                try:
                    preset = json.loads(q.get("preset") or "{}")
                except ValueError:
                    raise Refused(400, "preset must be JSON") from None
                return self._json(gui.form(q.get("intent", ""), preset, q.get("method", "")))
            if path == "report":
                job = gui.start({"kind": "action", "method": "setup_status", "kwargs": {"full": True},
                                 "title": "Technical Report"})
                return self._json({"id": job.id})
            if path == "jobs":
                return self._json({"jobs": [j.public() for j in gui.jobs.snapshot()]})
            if len(parts) == 2 and parts[0] == "files":
                f = FILES.get(parts[1])
                if f is None or not f.is_file():
                    raise Refused(404, "not made yet")
                return self._send(200, f.read_bytes(), "text/html; charset=utf-8")
            if len(parts) == 2 and parts[0] == "jobs":
                job = self._job(parts[1])
                after = max(0, int(q.get("after") or 0))
                wait = min(25.0, max(0.0, float(q.get("wait") or 0)))
                return self._json({"job": job.public(), "events": job.after(after, wait)})
            if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "stream":
                return self._stream(self._job(parts[1]), q)
            raise Refused(404, "not found")
        if path == "route":
            return self._json(gui.route(str(body.get("q") or "")))
        if path == "jobs":
            job = gui.start(body)
            return self._json({"id": job.id, "title": job.title, "lane": job.lane})
        if path == "settings":
            return self._json(gui.settings(body))
        if path == "pick":
            return self._json(gui.pick(str(body.get("kind") or "")))
        if path == "quit":
            self._json({"ok": True})
            gui.quit.set()
            return None
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "cancel":
            job = self._job(parts[1])
            gui.jobs.cancel(job)
            return self._json({"job": job.public()})
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "reply":
            job = self._job(parts[1])
            value = body.get("value")
            shown = str(body.get("shown") if body.get("shown") is not None else ("" if value is None else value))[:300]
            if not job.reply(str(body.get("id") or ""), value, shown):
                raise Refused(409, "that question is not waiting for an answer")
            return self._json({"ok": True})
        raise Refused(404, "not found")

    def _stream(self, job: J.Job, q: dict) -> None:
        """Server-sent events: every event of the job from Last-Event-ID (or ?after=) on, a comment line every 15 s
        so the connection stays open, and `end` once the job is over and everything is sent."""
        try:
            n = max(0, int(self.headers.get("Last-Event-ID") or q.get("after") or 0))
        except ValueError:
            n = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True
        try:
            while not self.gui.quit.is_set():
                evs = job.after(n, 15.0)
                for ev in evs:
                    self.wfile.write(f"id: {ev['n']}\nevent: {ev['type']}\ndata: {json.dumps(ev, default=str)}\n\n".encode())
                    n = ev["n"]
                if not evs:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
                if job.state in J.FINAL and len(job.events) <= n:
                    self.wfile.write(f"event: end\ndata: {json.dumps(job.public(), default=str)}\n\n".encode())
                    self.wfile.flush()
                    return
        except (OSError, ValueError):
            pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def make_server(gui: Gui, port: int = 0) -> Server:
    handler = type("LabHandler", (Handler,), {"gui": gui})
    srv = Server(("127.0.0.1", port), handler)          # this PC only
    gui.port = srv.server_address[1]
    return srv


def url(gui: Gui) -> str:
    return f"http://127.0.0.1:{gui.port}/?t={gui.token}"


# ---- one instance -----------------------------------------------------------------------------------------------------
def running_instance() -> str | None:
    """The address of an instance that is already answering (its lock file names port and key), else None."""
    try:
        d = json.loads(LOCK.read_text(encoding="utf-8"))
        req = urllib.request.Request(f"http://127.0.0.1:{int(d['port'])}/api/ping", headers={"X-Lab-Token": d["token"]})
        with urllib.request.urlopen(req, timeout=1.5) as r:
            if json.loads(r.read()).get("name") == NAME:
                return f"http://127.0.0.1:{int(d['port'])}/?t={d['token']}"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def write_lock(gui: Gui) -> None:
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    LOCK.write_text(json.dumps({"pid": os.getpid(), "port": gui.port, "token": gui.token}), encoding="utf-8")


def remove_lock(gui: Gui) -> None:
    try:
        if json.loads(LOCK.read_text(encoding="utf-8")).get("pid") == os.getpid():
            LOCK.unlink()
    except (OSError, ValueError):
        pass


def open_page(address: str) -> None:
    try:
        import webbrowser
        webbrowser.open(address)
    except Exception:  # noqa: BLE001 - the address is printed either way
        pass


def serve(open_browser: bool = True, port: int = 0, test: bool = False, ready=None, lock: bool = True) -> int:
    """Run the GUI until Quit (the page's button, POST /api/quit) or Ctrl+C. ready(gui, server) is called once the
    server answers (tests use it)."""
    if lock:
        other = running_instance()
        if other:
            print(f"{NAME} is already running: {other}", flush=True)
            if open_browser:
                open_page(other)
            return 0
    gui = Gui(test=test)
    srv = make_server(gui, port)
    if lock:
        write_lock(gui)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, name="gui-http", daemon=True)
    t.start()
    print(f"{NAME} {VERSION} is open in your browser: {url(gui)}   (keep this window open; Quit on the page or "
          "Ctrl+C here closes it)", flush=True)
    if ready:
        ready(gui, srv)
    if open_browser:
        open_page(url(gui))
    try:
        while not gui.quit.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        gui.quit.set()
        try:
            gui.close()
        finally:
            srv.shutdown()
            srv.server_close()
            if lock:
                remove_lock(gui)
    print("Bye.", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m ssbm.app gui", description="The clickable app in your browser, on this PC only.")
    ap.add_argument("--no-browser", action="store_true", help="only print the address")
    ap.add_argument("--port", type=int, default=0, help="a fixed port on 127.0.0.1 (default: any free one)")
    a = ap.parse_args(argv or [])
    if not (STATIC / "index.html").is_file():        # a copy made without the page's files: the menus still work
        print(f"The page's files are missing from {STATIC}; starting the menus in this window instead.", flush=True)
        return ui.run()
    if os.name == "nt":
        os.system(f"title {NAME}")
    return serve(open_browser=not a.no_browser, port=a.port)
