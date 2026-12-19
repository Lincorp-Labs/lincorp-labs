"""Where the app's words go and where its questions come from: one App (ssbm.app.ui), two ways to show it.

    from ssbm.app import console
    con = console.current.get()        # the console of the running thread: the terminal unless a job set another
    con.out("text")                    # a line (role: "reading" / "answer" / "seconds" / "log", a hint for the GUI)
    con.ask("Path", kind="iso")        # one line typed by the user ("" = nothing given)
    con.yes("Measure it now?", True)
    con.choose("Setup and status", [(label, value), ...])     # value of the chosen entry, None = back
    con.progress(3, 14, "their grab")  # a counted step of a longer job
    con.check_cancel()                 # raises JobCancelled once the user has stopped the job

TerminalConsole is the numbered-menu terminal app, unchanged. The clickable GUI (ssbm.app.gui) runs each App call as
a job on its own thread with a GuiConsole in `current`, which turns the same calls into events for the page and waits
for the page's replies. `pipe` says whether a child process's output must be read line by line and forwarded
(run_piped) because there is no terminal for it to print on.
"""
from __future__ import annotations

import contextvars
import os
import subprocess
import sys

PATH_KINDS = ("iso", "zip", "folder", "replays", "slp")     # ask(kind=...): the answer is a file or folder on this PC


class JobCancelled(BaseException):
    """The user stopped the running job; raised at the job's next out / ask / progress."""


class TerminalConsole:
    pipe = False

    def out(self, text: str = "", role: str = "", **kw) -> None:
        print(text, **kw)
        sys.stdout.flush()

    def ask(self, prompt: str, default: str | None = None, kind: str = "text") -> str:
        """One line from the keyboard; '' at end of input. Ctrl+C / end of input at a menu quits cleanly."""
        try:
            s = input(prompt + (f" [{default}]" if default else "") + ": ").strip()
        except EOFError:
            raise KeyboardInterrupt from None
        return s or (default or "")

    def yes(self, prompt: str, default: bool = False) -> bool:
        if os.environ.get("SSBM_APP_YES") == "1":      # `ask --yes`: scripts and agents, nobody at the keyboard
            self.out(f"{prompt} yes (--yes)")
            return True
        s = self.ask(prompt + (" (Y/n)" if default else " (y/N)")).lower()
        return default if not s else s.startswith("y")

    def choose(self, title: str | None, options: list[tuple[str, object]], back: str = "Back", once: bool = False,
               free: bool = False) -> object | None:
        """A numbered list; the chosen entry's value, None for 0 / Enter. once: anything but a listed number is
        "back" (no second try). free: a longer line typed instead of a number comes back as ("ask", line)."""
        if title is not None:
            self.out()
            self.out(title)
        for n, (label, _) in enumerate(options, 1):
            self.out(f"  {n}  {label}")
        self.out(f"  0  {back}")
        while True:
            s = self.ask("Choose a number")
            if s.isdigit() and 1 <= int(s) <= len(options):
                return options[int(s) - 1][1]
            if once or s in ("0", "", "q", "quit", "exit", "back"):
                return None
            if free and len(s) > 3:
                return ("ask", s)
            self.out("  Type one of the numbers shown.")

    def progress(self, done: int, total: int, label: str = "") -> None:
        pass

    def check_cancel(self) -> None:
        pass

    def child(self, proc, done: bool = False) -> None:
        pass


TERMINAL = TerminalConsole()
current: contextvars.ContextVar = contextvars.ContextVar("ssbm_app_console", default=TERMINAL)


def run_piped(con, cmd: list[str], cwd: str | None = None, env: dict | None = None, stop_at: str | None = None) -> int:
    """Run a child process with no terminal of its own: every line it prints goes to con.out(role="log"), the process
    is registered with con.child so a cancelled job can end it (and whatever it started), and its exit code comes
    back. stop_at: lines from the first one containing this text on are read but not shown."""
    env = {**os.environ, **(env or {}), "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    flags, si = 0, None
    if os.name == "nt":
        # a console of its own with its window hidden: the helpers the child starts in turn (git, the compiler, the
        # unpacker) share that console, so none of them opens a window (with no console at all, each would)
        flags = subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=flags, startupinfo=si)
    con.child(proc)
    shown = True
    try:
        for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if "\r" in line:                       # a progress line redrawn in place: its last state
                line = line.rsplit("\r", 1)[-1]
            if stop_at and stop_at in line:
                shown = False
            if shown:
                try:
                    con.out(line, role="log")
                except JobCancelled:               # the child is being ended by the cancel; keep draining its pipe
                    shown = False
        return proc.wait()
    finally:
        try:
            proc.stdout.close()
        except OSError:
            pass
        con.child(proc, done=True)
        con.check_cancel()
