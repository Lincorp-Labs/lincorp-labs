"""The console of a GUI job (ssbm.app.console): what the App says becomes events on the job's log, what it asks
becomes a prompt the page answers.

Events (each a dict with "n", its number in the job, and "type"):

    text      {text, role}            a line; role "log" = a child process's output, "" = the app's own words
    reading   {text}                  "Reading this as: ...": how a question was understood, before it runs
    table     {head, rows}            a table that was printed on its own (ssbm.app.say.table, captured)
    answer    {reading, blocks}       an answer: blocks are {"p": text} and {"table": {head, rows}} in order; put
                                      back together (tables laid out by say.table) they are the terminal's text
    seconds   {seconds}               how long the answer before it took
    prompt    {id, kind, text, ...}   a question: kind "yes" (default), "text" (default), "path" (default, pick),
                                      "choose" (title, options, back)
    reply     {id, text}              the prompt was answered
    progress  {done, total, label}    a counted step
    file      {name, text}            a page the job made (served by /api/files/NAME)
    state     {state}                 queued | running | waiting | done | error | cancelled
    error     {text, detail}

Tables: while a job runs, say.table() keeps each table and returns a marker; out() splits a text on those markers,
so a table reaches the page as rows and cells, never as aligned text.
"""
from __future__ import annotations

import re

from .. import console as C
from .. import say
from . import jobs as J

_MARK = re.compile(re.escape(say.MARK) + r"T(\d+)" + re.escape(say.MARK))
_STEP = re.compile(r"^\s*\[?(\d+)\s*/\s*(\d+)\]?\s+(.*)$")       # "[3/14] label" (packs), "  3/14  label" (the sheet)
_STAGE = re.compile(r"^== (.*)$")                                # the doctor's stage lines


class GuiConsole:
    pipe = True

    def __init__(self, job: J.Job, manager: J.JobManager):
        self.job, self.manager = job, manager
        self.tables: list[dict] = []
        self.reading: str | None = None
        self._token = None

    def __enter__(self):
        self._token = say.capture.set(self.tables)
        return self

    def __exit__(self, *exc):
        say.capture.reset(self._token)

    # ---- output ------------------------------------------------------------------------------------------------------
    def blocks(self, text: str) -> list[dict]:
        """A text with table markers as blocks in order: {"p": text} and {"table": {head, rows}}. Nothing is trimmed:
        the blocks joined, with each table laid out by say.table, are the text the terminal prints."""
        out, pos = [], 0
        for m in _MARK.finditer(text):
            if text[pos:m.start()]:
                out.append({"p": text[pos:m.start()]})
            out.append({"table": self.tables[int(m.group(1))]})
            pos = m.end()
        if text[pos:]:
            out.append({"p": text[pos:]})
        return out

    def out(self, text: str = "", role: str = "", **kw) -> None:
        self.check_cancel()
        text = str(text)
        if role == "reading":
            self.reading = text
            self.job.emit("reading", text=text)
            return
        if role == "answer":
            self.job.emit("answer", reading=self.reading, blocks=self.blocks(text))
            self.reading = None
            return
        if role == "seconds":
            m = re.search(r"\d+", text)
            self.job.emit("seconds", seconds=int(m.group(0)) if m else None)
            return
        if role.startswith("file:"):
            self.job.emit("file", name=role[5:], text=text)
            return
        st = _STAGE.match(text)
        if st and role == "log":
            self.job.emit("progress", done=None, total=None, label=st.group(1))
        m = _STEP.match(text)
        if m and int(m.group(2)) > 0 and int(m.group(1)) <= int(m.group(2)):
            self.job.emit("progress", done=int(m.group(1)), total=int(m.group(2)), label=m.group(3)[:120])
        for b in self.blocks(text) or ([{"p": ""}] if role != "log" else []):
            if "table" in b:
                self.job.emit("table", **b["table"])
            else:
                self.job.emit("text", text=b["p"], role=role)

    def progress(self, done: int, total: int, label: str = "") -> None:
        self.check_cancel()
        self.job.emit("progress", done=done, total=total, label=label)

    def check_cancel(self) -> None:
        if self.job.cancel.is_set():
            raise C.JobCancelled()

    # ---- questions ---------------------------------------------------------------------------------------------------
    def ask(self, prompt: str, default: str | None = None, kind: str = "text") -> str:
        self.check_cancel()
        path = kind in C.PATH_KINDS
        # the page shows the default in the field, so what comes back is the whole answer: an emptied field or Skip
        # means "nothing", never the default again
        v = self.job.prompt("path" if path else "text", prompt, default=default or "", **({"pick": kind} if path else {}))
        return str(v).strip() if v is not None else ""

    def yes(self, prompt: str, default: bool = False) -> bool:
        self.check_cancel()
        v = self.job.prompt("yes", prompt, default=bool(default))
        return bool(default) if v is None else bool(v)

    def choose(self, title: str | None, options: list[tuple[str, object]], back: str = "Back", once: bool = False,
               free: bool = False) -> object | None:
        self.check_cancel()
        v = self.job.prompt("choose", title or "Choose one", options=[label for label, _ in options], back=back)
        return options[v][1] if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < len(options) else None

    # ---- child processes ---------------------------------------------------------------------------------------------
    def child(self, proc, done: bool = False) -> None:
        if done:
            if proc in self.job.children:
                self.job.children.remove(proc)
        else:
            J.adopt(proc)
            self.job.children.append(proc)
            if self.job.cancel.is_set():
                J.kill_tree(proc)

    def run(self, cmd: list[str], cwd: str | None = None, env: dict | None = None, stop_at: str | None = None) -> int:
        """A child process under the manager's gate: one at a time across all jobs, cancellable while it waits."""
        gate = self.manager.gate
        if not gate.acquire(blocking=False):
            self.job.emit("text", text="(Waiting for another measuring run to finish.)", role="")
            while not gate.acquire(timeout=0.25):
                self.check_cancel()
        try:
            self.check_cancel()
            return C.run_piped(self, cmd, cwd=cwd, env=env, stop_at=stop_at)
        finally:
            gate.release()
