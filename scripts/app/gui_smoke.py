"""Headless check of the clickable app (ssbm.app.gui): the server on 127.0.0.1 in a thread, driven with urllib only.

    python scripts/app/gui_smoke.py             # no browser, no engine: about half a minute
    python scripts/app/gui_smoke.py --engine    # also one engine scene on the sim, a cancel mid-search, the next scene

What it proves: the key and Host checks and the bind address; state / vocab / menus; every menu entry opens (its
intent exists and has a form, its method is one the server runs); a question is read exactly as the terminal reads
it (20 questions of the tuning set); an answer's blocks, with tables laid out again, are byte for byte the
terminal's text (skipped with the reason where no frame data is measured yet); a job's questions and their replies;
a child process cancelled within seconds, gone with its tree; a talking loop cancelled at its next line; a second
long job waiting its turn; Quit removing the lock file; and that the terminal app is still there (--terminal, ask).
No file dialog is opened and no browser is started.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ssbm import config  # noqa: E402
from ssbm.app import intents as I  # noqa: E402
from ssbm.app import nlu, say  # noqa: E402
from ssbm.app.gui import jobs as J  # noqa: E402
from ssbm.app.gui import server as S  # noqa: E402

FAILED: list[str] = []
FINAL = ("done", "error", "cancelled")


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"  {'ok  ' if ok else 'FAIL'}  {name}" + (f": {detail}" if detail and not ok else ""), flush=True)
    if not ok:
        FAILED.append(name)
    return ok


def skip(name: str, why: str) -> None:
    print(f"  skip  {name}: {why}", flush=True)


class Client:
    def __init__(self, port: int, token: str):
        self.base, self.token = f"http://127.0.0.1:{port}", token

    def call(self, path: str, body: dict | None = None, token: str | None = "", host: str | None = None,
             method: str | None = None, timeout: float = 40):
        """(status, parsed JSON or text). token="" = the right key, None = none at all."""
        headers = {}
        if token is not None:
            headers["X-Lab-Token"] = token or self.token
        if host:
            headers["Host"] = host
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw, status, ctype = r.read(), r.status, r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            raw, status, ctype = e.read(), e.code, e.headers.get("Content-Type", "")
        text = raw.decode("utf-8", errors="replace")
        return status, (json.loads(text) if "json" in ctype else text)

    def job(self, body: dict) -> str:
        status, d = self.call("/api/jobs", body)
        assert status == 200, (status, d)
        return d["id"]

    def events(self, jid: str, until=None, timeout: float = 60) -> tuple[list[dict], dict]:
        """Poll a job until it is over (or until(events) is true). Returns (events, the job's summary)."""
        evs: list[dict] = []
        t0 = time.time()
        info = {}
        while time.time() - t0 < timeout:
            _, d = self.call(f"/api/jobs/{jid}?after={len(evs)}&wait=1")
            evs += d["events"]
            info = d["job"]
            if (until and until(evs)) or (info["state"] in FINAL and info["events"] <= len(evs)):
                break
        return evs, info

    def state_of(self, jid: str) -> str:
        return self.call(f"/api/jobs/{jid}?after=100000")[1]["job"]["state"]

    def wait_state(self, jid: str, states: tuple, timeout: float = 15) -> str:
        t0 = time.time()
        st = self.state_of(jid)
        while st not in states and time.time() - t0 < timeout:
            time.sleep(0.05)
            st = self.state_of(jid)
        return st


def render(blocks: list[dict]) -> str:
    """An answer event's blocks as the terminal's text: tables laid out by say.table again."""
    return "".join(b["p"] if "p" in b else say.table(b["table"]["rows"], b["table"]["head"]) for b in blocks)


def alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                         creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return str(pid) in out


# ---- the checks -------------------------------------------------------------------------------------------------------
def security(c: Client, gui: S.Gui, srv) -> None:
    print("access")
    check("the server listens on 127.0.0.1 only", srv.server_address[0] == "127.0.0.1", str(srv.server_address))
    check("ping with the key", c.call("/api/ping")[0] == 200)
    check("no key: 403", c.call("/api/state", token=None)[0] == 403)
    check("a wrong key: 403", c.call("/api/state", token="not-the-key")[0] == 403)
    check("another Host: 403", c.call("/api/state", host="example.invalid")[0] == 403)
    check("another Host on the page itself: 403", c.call("/", token=None, host=f"example.invalid:{gui.port}")[0] == 403)
    check("localhost as Host is accepted", c.call("/api/ping", host=f"localhost:{gui.port}")[0] == 200)
    check("a POST without the key starts nothing", c.call("/api/jobs", {"kind": "test", "what": "loop"}, token=None)[0] == 403
          and not gui.jobs.jobs)
    status, page = c.call("/", token=None)
    check("the page is served without the key (it holds no data)", status == 200 and "<title>" in page)
    import mimetypes
    mimetypes.add_type("text/plain", ".js")          # what a Windows registry entry for .js does to mimetypes
    mimetypes.add_type("text/plain", ".css")
    for name, want in (("app.js", "text/javascript"), ("app.css", "text/css"), ("index.html", "text/html")):
        with urllib.request.urlopen(f"http://127.0.0.1:{gui.port}/static/{name}", timeout=10) as r:
            ctype = r.headers.get("Content-Type", "")
        check(f"{name} goes out as {want} whatever the registry maps it to (nosniff)", ctype.startswith(want), ctype)
    for name in ("index.html", "app.js", "app.css"):
        text = (S.STATIC / name).read_text(encoding="utf-8")
        check(f"{name} loads nothing from the internet", "http://" not in text and "https://" not in text and "//cdn" not in text)
        check(f"{name} is served", c.call(f"/static/{name}", token=None)[0] == 200)
    check("no file outside the static folder", c.call("/static/../server.py", token=None)[0] == 404
          and c.call("/server.py", token=None)[0] == 404)
    check("an unknown job kind is refused", c.call("/api/jobs", {"kind": "shell"})[0] == 400)
    check("an action outside the menus is refused", c.call("/api/jobs", {"kind": "action", "method": "close"})[0] == 400
          and c.call("/api/jobs", {"kind": "action", "method": "set_main"})[0] == 400)
    check("a keyword a method does not take is refused",
          c.call("/api/jobs", {"kind": "action", "method": "measure_menu", "kwargs": {"first_run": True}})[0] == 400)


def data(c: Client, gui: S.Gui) -> None:
    print("state, vocabulary, menus")
    status, st = c.call("/api/state")
    ready = st.get("ready", {})
    check("state", status == 200 and st["name"] and isinstance(st["first_run"], bool)
          and all(isinstance(v, bool) for v in ready.values()) and set(ready) >= {"gt", "dolphin", "sim", "replays"})
    check("ready is the opposite of the doctor's gap text", all(ready[k] == (not gui.app.ready[k]) for k in ready)
          and all(st["hints"][k] == gui.app.ready[k] for k in st["hints"]))
    check("the extras name the ledgedash reference tables", any(x["id"] == "ledgedash" and "Frames Lost To" in x["text"]
                                                                 for x in st["extras"]))
    status, vocab = c.call("/api/vocab")
    check("vocab", status == 200 and len(vocab["chars"]) == 26 and len(vocab["examples"]) >= 10
          and all(e["q"] for e in vocab["examples"]))
    status, menus = c.call("/api/menus")
    check("menus", status == 200 and set(menus) == {"main", "scene", "replay", "progress", "setup"})
    allowed = gui.methods()
    bad = []
    n_items = 0
    for node in menus.values():
        for it in node["items"]:
            n_items += 1
            kind, name = it["action"][0], it["action"][1]
            if it.get("blocked"):           # My Games entries before any import: the page shows why, no form opens
                continue
            if kind == "intent":
                preset = it["action"][2]
                s2, form = c.call("/api/form?intent=" + urllib.request.quote(name) + "&preset="
                                  + urllib.request.quote(json.dumps(preset)))
                if name not in vocab["intents"] or s2 != 200 or not isinstance(form.get("fields"), list) \
                        or any(f["name"] in form["preset"] for f in form["fields"]) \
                        or any(f["kind"] == "choice" and not f["choices"] for f in form["fields"]):
                    bad.append(f"{node['id']}: {it['short']}")
            elif kind == "method":
                if name not in allowed or not hasattr(gui.app, name):
                    bad.append(f"{node['id']}: {it['short']} ({name})")
                if it["go"] == "method_form" and c.call("/api/form?method=" + name)[0] != 200:
                    bad.append(f"{node['id']}: {it['short']} (form)")
            elif kind == "menu" and name not in menus:
                bad.append(f"{node['id']}: {it['short']} -> {name}")
    check(f"every one of the {n_items} menu entries opens", not bad, "; ".join(bad))
    check("the terminal's Ask loop is not a tile", all(it["action"][1] != "ask_loop" for it in menus["main"]["items"]))
    check("every intent has a form", all(c.call("/api/form?intent=" + k)[0] == 200 for k in vocab["intents"]))
    check("an unknown intent has none", c.call("/api/form?intent=nope")[0] == 400)


def routing(c: Client, gui: S.Gui) -> None:
    print("reading a question")
    items = json.loads((ROOT / "ssbm" / "app" / "devset.json").read_text(encoding="utf-8"))
    step = max(1, len(items) // 20)
    qs = [it["q"] for it in items[::step]][:20]
    diff = []
    for q in qs:
        r = nlu.route(q, gui.app.sets)
        status, d = c.call("/api/route", {"q": q})
        want = json.loads(json.dumps({"intent": r.intent, "args": r.args, "missing": r.missing}))
        if status != 200 or {k: d[k] for k in want} != want:
            diff.append(q)
    check(f"{len(qs)} questions are read as the terminal reads them", not diff, "; ".join(diff))
    before = len(gui.jobs.jobs)
    c.call("/api/route", {"q": "what percent does rest kill fox"})
    check("reading a question runs nothing", len(gui.jobs.jobs) == before)
    status, d = c.call("/api/route", {"q": "how many frames is marth's fair"})
    check("a complete question has its reading line", status == 200 and d["reading"] and not d["missing"], str(d)[:200])
    status, d = c.call("/api/route", {"q": "does it kill"})
    check("an incomplete one names what is missing, with fields for it",
          status == 200 and (not d["missing"] or {f["name"] for f in d["fields"]} >= set(d["missing"])), str(d)[:200])


def answers(c: Client, gui: S.Gui) -> None:
    print("answers")
    jid = c.job({"kind": "test", "what": "table", "lane": "light"})
    evs, info = c.events(jid)
    ans = [e for e in evs if e["type"] == "answer"]
    check("a table reaches the page as rows and cells",
          info["state"] == "done" and len(ans) == 1 and [("p" in b, "table" in b) for b in ans[0]["blocks"]]
          == [(True, False), (False, True), (True, False)] and ans[0]["blocks"][1]["table"]["rows"] == [["a", "1"], ["b", "22"]]
          and say.MARK not in json.dumps(evs), json.dumps(ans)[:300])
    check("its blocks put back together are the terminal's text",
          bool(ans) and render(ans[0]["blocks"]) == "Before\n" + say.table([["a", 1], ["b", 22]], ["name", "n"]) + "\nAfter")
    live = sorted(p.stem for p in (config.DATA / "gt" / "live").glob("*.json"))
    if not live:
        return skip("answer parity with the terminal", "no frame data is measured on this PC yet (data/gt/live)")
    from ssbm.mcp import tools as T
    ch = "Ms" if "Ms" in live else live[0]
    cases = [("frame_data", {"char": ch, "move": "forward air"}), ("frame_data", {"char": ch, "move": "grab"}),
             ("move_list", {"char": ch}), ("states", {"char": ch, "query": "shield"})]
    for intent, args in cases:
        a = I.fill(intent, args, "", gui.app.sets)
        tool, targs = I.expand(intent, args, "", gui.app.sets)
        want = say.say(intent, a, T.call(tool, targs))
        evs, info = c.events(c.job({"kind": "intent", "intent": intent, "args": args}))
        ans = [e for e in evs if e["type"] == "answer"]
        ok = info["state"] == "done" and len(ans) == 1 and render(ans[0]["blocks"]) == want
        check(f"{intent} {args}: byte for byte the terminal's answer ({sum('table' in b for b in ans[0]['blocks']) if ans else 0} "
              "tables)", ok, (render(ans[0]["blocks"])[:200] if ans else json.dumps(evs)[:300]))
    q = f"how many frames is {I.L.char_name(ch).lower()}'s fair"
    term = subprocess.run([sys.executable, "-m", "ssbm.app", "ask", q], cwd=ROOT, capture_output=True, timeout=120,
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    term_text = term.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
    evs, info = c.events(c.job({"kind": "ask", "q": q}))
    ans = [e for e in evs if e["type"] == "answer"]
    mine = (ans[0]["reading"] + "\n\n" + render(ans[0]["blocks"]) + "\n") if ans and ans[0]["reading"] else ""
    check("a typed question: the terminal's `ask` prints the same reading and answer", term.returncode == 0 and mine == term_text,
          f"terminal {term_text[:160]!r} page {mine[:160]!r}")
    check("the reading is shown before the answer", [e["type"] for e in evs if e["type"] in ("reading", "answer")] == ["reading", "answer"])
    evs, info = c.events(c.job({"kind": "intent", "intent": "frame_data", "args": {"char": ch}}))
    check("a missing slot is said in words, not raised", info["state"] == "done"
          and any("needs one more thing" in e.get("text", "") for e in evs), json.dumps(evs)[:300])
    status, d = c.call("/api/jobs", {"kind": "intent", "intent": "frame_data", "args": {"char": "Nobody"}})
    check("a character that does not exist is refused", status == 400)


def prompts(c: Client) -> None:
    print("questions a job asks")
    jid = c.job({"kind": "test", "what": "prompt", "lane": "light"})

    def ask(n):
        evs, _ = c.events(jid, until=lambda e: sum(x["type"] == "prompt" for x in e) >= n, timeout=10)
        got = [x for x in evs if x["type"] == "prompt"]
        return got[n - 1] if len(got) >= n else {"id": "", "kind": "", "evs": evs}
    p1 = ask(1)
    check("a yes / no question", p1["kind"] == "yes" and p1["default"] is True and c.wait_state(jid, ("waiting",)) == "waiting",
          json.dumps(p1)[:400])
    check("a reply to another question is refused", c.call(f"/api/jobs/{jid}/reply", {"id": "p99", "value": True})[0] == 409)
    c.call(f"/api/jobs/{jid}/reply", {"id": p1["id"], "value": False, "shown": "No"})
    p2 = ask(2)
    check("a typed answer, with its default", p2["kind"] == "text" and p2.get("default") == "word")
    c.call(f"/api/jobs/{jid}/reply", {"id": p2["id"], "value": "  abc "})
    p3 = ask(3)
    check("a choice", p3["kind"] == "choose" and p3.get("options") == ["First", "Second"])
    check("the same question cannot be answered twice", c.call(f"/api/jobs/{jid}/reply", {"id": p1["id"], "value": True})[0] == 409)
    c.call(f"/api/jobs/{jid}/reply", {"id": p3["id"], "value": 1, "shown": "Second"})
    evs, info = c.events(jid)
    check("the job went on with the replies", info["state"] == "done" and any(e.get("text") == "got False abc b" for e in evs),
          json.dumps([e for e in evs if e["type"] == "text"]))
    jid = c.job({"kind": "test", "what": "prompt", "lane": "light"})
    c.events(jid, until=lambda e: any(x["type"] == "prompt" for x in e), timeout=10)
    c.call(f"/api/jobs/{jid}/cancel", {})
    check("a job waiting for an answer can be cancelled", c.wait_state(jid, FINAL, 5) == "cancelled")


def cancelling(c: Client, gui: S.Gui) -> None:
    print("cancel and lanes")
    a = c.job({"kind": "test", "what": "child", "seconds": 120, "lane": "heavy"})
    c.events(a, until=lambda e: any(x.get("text") == "child up" for x in e), timeout=20)
    kids = list(gui.jobs.jobs[a].children)
    check("the child process runs and its lines arrive", len(kids) == 1 and kids[0].poll() is None)
    b = c.job({"kind": "test", "what": "loop", "lane": "heavy"})
    time.sleep(0.6)
    check("a second long job waits its turn", c.state_of(b) == "queued" and c.state_of(a) == "running")
    d = c.job({"kind": "test", "what": "child", "seconds": 120, "lane": "light"})
    time.sleep(0.6)
    evs, _ = c.events(d, until=lambda e: True)
    check("a child from another lane waits for the one that runs", c.state_of(d) == "running"
          and not gui.jobs.jobs[d].children and any("Waiting for another" in e.get("text", "") for e in evs))
    c.call(f"/api/jobs/{d}/cancel", {})
    check("and can be cancelled while it waits", c.wait_state(d, FINAL, 3) == "cancelled")
    t0 = time.time()
    c.call(f"/api/jobs/{a}/cancel", {})
    st = c.wait_state(a, FINAL, 6)
    took = time.time() - t0
    pid = kids[0].pid if kids else 0
    check(f"the child job is cancelled within 3 s ({took:.1f} s)", st == "cancelled" and took < 3.0, st)
    check("its process is gone", bool(kids) and kids[0].poll() is not None and not alive(pid))
    check("the waiting job starts", c.wait_state(b, ("running",), 5) == "running")
    t0 = time.time()
    c.call(f"/api/jobs/{b}/cancel", {})
    st = c.wait_state(b, FINAL, 5)
    check(f"a talking loop stops at its next line ({time.time() - t0:.1f} s)", st == "cancelled" and time.time() - t0 < 3.0, st)
    q = c.job({"kind": "test", "what": "child", "seconds": 120, "lane": "heavy"})
    q2 = c.job({"kind": "test", "what": "loop", "lane": "heavy"})
    c.call(f"/api/jobs/{q2}/cancel", {})
    check("a queued job leaves the queue when cancelled", c.wait_state(q2, FINAL, 3) == "cancelled")
    c.call(f"/api/jobs/{q}/cancel", {})
    c.wait_state(q, FINAL, 6)
    status, d = c.call("/api/jobs")
    check("the job list", status == 200 and {j["id"] for j in d["jobs"]} >= {a, b, q})
    # the stream: the same events as the poll, then `end`
    req = urllib.request.Request(c.base + f"/api/jobs/{a}/stream", headers={"X-Lab-Token": c.token})
    with urllib.request.urlopen(req, timeout=10) as r:
        text = r.read().decode("utf-8")
        ctype = r.headers.get("Content-Type", "")
    ids = [int(line[4:]) for line in text.splitlines() if line.startswith("id: ")]
    check("the event stream replays a job and ends", ctype.startswith("text/event-stream") and ids == list(range(1, len(ids) + 1))
          and len(ids) == len(gui.jobs.jobs[a].events) and "event: end" in text)
    req.add_header("Last-Event-ID", str(ids[-2]))
    with urllib.request.urlopen(req, timeout=10) as r:
        again = [int(line[4:]) for line in r.read().decode("utf-8").splitlines() if line.startswith("id: ")]
    check("and resumes after Last-Event-ID", again == ids[-1:])


def engine(c: Client, gui: S.Gui) -> None:
    print("engine (sim)")
    if not gui.app.engine():
        return skip("engine scene", "no engine is set up on this PC")
    from ssbm.engine import felk
    top = [0]
    stop = threading.Event()

    def watch():
        while not stop.wait(0.05):
            top[0] = max(top[0], len(felk.LIVE))
    threading.Thread(target=watch, daemon=True).start()
    try:
        evs, info = c.events(c.job({"kind": "intent", "intent": "scene_range",
                                    "args": {"attacker": "Fx", "move": "jab", "defender": "Ms"}}), timeout=240)
        check("a scene runs and answers", info["state"] == "done" and any(e["type"] == "answer" for e in evs), json.dumps(evs)[-400:])
        jid = c.job({"kind": "intent", "intent": "scene_kill", "args": {"attacker": "Ms", "move": "forward smash", "defender": "Pr"}})
        c.wait_state(jid, ("running",), 30)
        t0 = time.time()
        while not len(felk.LIVE) and time.time() - t0 < 60:
            time.sleep(0.1)
        time.sleep(1.0)
        t0 = time.time()
        c.call(f"/api/jobs/{jid}/cancel", {})
        st = c.wait_state(jid, FINAL, 30)
        check(f"a search is cancelled mid-run ({time.time() - t0:.1f} s)", st == "cancelled", st)
        check("its engines are closed", len(felk.LIVE) == 0, str(len(felk.LIVE)))
        evs, info = c.events(c.job({"kind": "intent", "intent": "scene_hit",
                                    "args": {"attacker": "Fx", "move": "up smash", "defender": "Ms", "distance": 8}}), timeout=240)
        check("the next scene runs", info["state"] == "done" and any(e["type"] == "answer" for e in evs), json.dumps(evs)[-400:])
        for pair in (("Fc", "Sk"), ("Ca", "Pe")):
            c.events(c.job({"kind": "intent", "intent": "scene_hit",
                            "args": {"attacker": pair[0], "move": "jab", "defender": pair[1], "distance": 8}}), timeout=240)
        from ssbm.mcp import tools as T
        check(f"at most {J.SCENE_CAP} scenes are kept open", len(T._SCENES) <= J.SCENE_CAP and len(felk.LIVE) <= J.SCENE_CAP,
              f"{len(T._SCENES)} scenes, {len(felk.LIVE)} engines")
    finally:
        stop.set()
    check(f"never more than 8 engines (most at once: {top[0]})", top[0] <= 8)


def terminal() -> None:
    print("the terminal app is still there")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    # a fresh checkout asks for the user's character first (and offers setup, which "0" declines): name one here
    env = {**os.environ, "MELEE_APP_MAIN": os.environ.get("MELEE_APP_MAIN") or "Pr"}
    r = subprocess.run([sys.executable, "-m", "ssbm.app", "--terminal"], input=b"0\n", cwd=ROOT, capture_output=True,
                       timeout=120, creationflags=flags, env=env)
    out = r.stdout.decode("utf-8", errors="replace")
    check("--terminal with 0 typed: the menu, then exit 0", r.returncode == 0 and "Main menu" in out and out.rstrip().endswith("Bye."),
          out[-200:])
    r = subprocess.run([sys.executable, "-m", "ssbm.app"], input=b"0\n", cwd=ROOT, capture_output=True, timeout=120,
                       creationflags=flags, env={**env, "SSBM_APP_UI": "terminal"})
    check("SSBM_APP_UI=terminal does the same", r.returncode == 0 and b"Main menu" in r.stdout)
    r = subprocess.run([sys.executable, "-m", "ssbm.app", "route", "how heavy is falcon"], cwd=ROOT, capture_output=True,
                       timeout=120, creationflags=flags)
    check("route still prints the prepared call", r.returncode == 0 and b'"intent": "move_list"' in r.stdout, r.stdout.decode()[:200])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--engine", action="store_true", help="also run scenes on the engine (the sim; about a minute)")
    a = ap.parse_args(argv)
    os.environ["SSBM_GUI_PICK"] = "none"             # a file dialog must never open here
    if a.engine:
        os.environ.setdefault("SSBM_ENGINE", "sim")
        os.environ.setdefault("SSBM_ENGINE_VISIBLE", "0")
    tmp = Path(tempfile.mkdtemp(prefix="gui-smoke-"))
    S.LOCK = tmp / "gui.lock"                        # its own lock: a running app is left alone
    box: dict = {}
    up = threading.Event()

    def ready(gui, srv):
        box.update(gui=gui, srv=srv)
        up.set()
    th = threading.Thread(target=lambda: box.setdefault("rc", S.serve(open_browser=False, test=True, ready=ready)), daemon=True)
    th.start()
    if not up.wait(30):
        print("the server did not start")
        return 1
    gui, srv = box["gui"], box["srv"]
    c = Client(gui.port, gui.token)
    try:
        lock = json.loads(S.LOCK.read_text(encoding="utf-8"))
        print("start")
        check("the lock file names this server", lock == {"pid": os.getpid(), "port": gui.port, "token": gui.token})
        check("a second start finds the first", S.running_instance() == S.url(gui))
        security(c, gui, srv)
        data(c, gui)
        routing(c, gui)
        answers(c, gui)
        prompts(c)
        cancelling(c, gui)
        check("picking a file is answered without a dialog here", c.call("/api/pick", {"kind": "iso"})[1] == {"path": None})
        check("an unknown kind of file is refused", c.call("/api/pick", {"kind": "exe"})[0] == 400)
        if a.engine:
            engine(c, gui)
    finally:
        print("quit")
        check("Quit is accepted", c.call("/api/quit", {})[0] == 200)
        th.join(30)
        check("the server has stopped", not th.is_alive() and box.get("rc") == 0)
        check("the lock file is gone", not S.LOCK.exists())
        try:
            c.call("/api/ping", timeout=2)
            check("nothing answers on the port any more", False)
        except OSError:
            check("nothing answers on the port any more", True)
    terminal()
    print()
    print(f"{len(FAILED)} FAILED: " + "; ".join(FAILED) if FAILED else "gui smoke: all checks passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
