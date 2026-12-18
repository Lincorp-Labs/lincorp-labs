"""The terminal app: numbered menus, an Ask prompt, first-run setup. Everything it prints is plain text.

App is the app itself and is shown two ways: here, on the terminal, and by the clickable GUI (ssbm.app.gui), which
runs the same methods with another console (ssbm.app.console) and draws the same menu tree (ssbm.app.menus).

The app never writes to the disc image and contacts no server except the pinned downloads of ssbm.doctor (the decomp
commit, Felk's Dolphin, 7-Zip's unpacker, the sim's compiler and source) and the public ranked replay dataset, each
only when the user says yes.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .. import config
from . import NAME, VERSION
from . import console as C
from . import intents as I
from . import lexicon as L
from . import menus, nlu, say
from .direct import release_placed

FROZEN = bool(getattr(sys, "frozen", False))
EXE = Path(sys.executable).name if FROZEN else "python"
STARTERS = ["Fx", "Fc", "Ms", "Sk"]
MAIN_DEFAULT = "Pr"              # suggested at the first run; the user's answer is kept in local.toml (main = "..")
DOLPHIN_WORKERS = 2              # Dolphins measuring frame data side by side on an ordinary PC
REPORT_HEAD = "doctor: "         # how the first line of the doctor's technical report is known ("[name ]doctor: <folder>")
SIM_WORKERS = 4                  # sims measuring frame data side by side (named, so a run never takes gt.live's own 6)
MINUTES_PER_CHAR = {"sim": 1, "dolphin": 20}      # frame data, one engine (Dolphin: 21 min for two characters side
#                                                   by side on a busy 8-core desktop, 2026-12-04)
DOLPHIN_PART_MINUTES = 8         # throws and special-move details of one character in Dolphin (the sim cannot yet)

EXAMPLES = """Things you can type at the Ask prompt (your own words work; these are only examples):
  how many frames is rest                         (frame data of a move; your own character when none is named)
  how heavy is falcon                             (a character's attributes and move list)
  what percent does rest kill fox                 (the engine finds the lowest percent that KOs, with and without DI)
  when does marth's fsmash kill me
  can i crouch under falcon's grab                (runs it in the engine)
  does marth's dtilt shield poke me
  how far does my bair reach on marth
  does my bair beat marth's fair                  (both press on the same frame)
  can i cc fox's dash attack and rest at 20%      (crouch cancel, then a punish)
  can i rest fox's up smash out of shield         (out of shield punish)
  is my bair safe on fox's shield                 (on-shield tables: Setup, Analysis packs)
  can i shield drop rest after fox's uair on bf top plat   (platform shield drop, in the engine)
  can i ledgehop bair fox's firefox on battlefield (edgeguards: which recoveries it reaches, when it kills)
  how much galint does my ledgedash get           (the engine's best ledgedash on each stage)
  how often do real puffs ledgedash well          (real ledgedashes from your replay sets)
  what do puffs do out of shield vs fox           (real games, if you have loaded replays)
  what is the state id for shield stun            (action states)
  what do the notes say about crouch cancel       (the notes file)
  is everything installed                         (setup check)
"I", "my" and a move with no owner mean your own character (Setup changes it).
The line "Reading this as: ..." shows how your question was understood. If it is wrong, rephrase or use the menus."""


def out(text: str = "", **kw) -> None:
    """A line to the user, through the running thread's console (ssbm.app.console: the terminal, or a GUI job)."""
    C.current.get().out(text, **kw)


def ask(prompt: str, default: str | None = None, kind: str = "text") -> str:
    """One line from the user; '' when nothing is given. kind: "iso" / "replays" / "folder" / "zip" when the answer
    is a path (the GUI then offers a file dialog)."""
    return C.current.get().ask(prompt, default, kind)


def yes(prompt: str, default: bool = False) -> bool:
    return C.current.get().yes(prompt, default)


def run_module(mod: str, *args: str, env: dict | None = None, stop_at: str | None = None) -> int:
    """python -m MOD in a child process (the .exe runs itself with -m; see scripts/app/launcher.py). On a console
    without a terminal (the GUI) its output is read line by line and the child is registered, so a cancelled job
    ends it; stop_at then hides the lines from the first one containing that text."""
    con = C.current.get()
    cmd = [sys.executable, "-m", mod, *args]
    if not con.pipe:
        return subprocess.call(cmd, cwd=str(config.REPO), env={**os.environ, **env} if env else None)
    return con.run(cmd, cwd=str(config.REPO), env=env, stop_at=stop_at)


def set_local(key: str, value) -> None:
    """key = "value" (or a list of strings) in local.toml (the app's own settings file next to its data; never committed
    anywhere)."""
    config.set_local(key, value)


# ---- parsing what the user types at a prompt ------------------------------------------------------------------------
def parse_char(s: str) -> str | None:
    _, ents = L.find(s)
    c = [e.value for e in ents if e.kind == "CHAR"]
    if c:
        return c[0]
    return s if s in L.CHARS else None


def parse_move(s: str, char: str | None = None) -> str | None:
    _, ents = L.find((L.char_name(char) + " " if char else "") + s)
    m = [e.value for e in ents if e.kind == "MOVE"]
    return m[0] if m else (s.lower() if s.lower() in L.MOVES else None)


def move_owner(slot: str, args: dict) -> str | None:
    """Whose move a MOVE slot names: a punish (crouch cancel, out of shield, shield drop) and the second move of a
    trade are the defender's, so "rest" reads as Jigglypuff's down special when she is the one pressing it; any other
    move is the attacker's (or char's)."""
    if slot in ("punish", "move2"):
        return args.get("defender") or args.get("char")
    return args.get("char") or args.get("attacker")


def minutes(n) -> str:
    """'1 minute', '6 minutes'."""
    return f"{n} minute" + ("" if n == 1 else "s")


def parse_num(s: str) -> float | int | None:
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    v = float(m.group(0))
    return int(v) if v.is_integer() else v


class _UntilReport:
    """While active, what Python prints is shown up to the doctor's technical report ("... doctor: <folder>") and
    dropped from there on (Setup, Full technical report shows it on request)."""

    def __enter__(self):
        self.real, self.off = sys.stdout, False
        sys.stdout = self
        return self

    def __exit__(self, *exc):
        sys.stdout = self.real

    def write(self, text: str) -> int:
        if not self.off and REPORT_HEAD in text:
            self.off = True
        if not self.off:
            self.real.write(text)
        return len(text)

    def flush(self) -> None:
        self.real.flush()


class App:
    def __init__(self):
        self.items = None
        self.ready: dict = {}
        self.sets: list[str] = []
        m = os.environ.get("MELEE_APP_MAIN") or config._local_config().get("main")
        self.main: str | None = m if m in L.CHARS else None
        nlu.set_main(self.main)

    def set_main(self, code: str) -> None:
        self.main = code
        nlu.set_main(code)
        set_local("main", code)

    def choose_main(self) -> None:
        cur = self.main or MAIN_DEFAULT
        for _ in range(3):
            s = ask(f"Which character do you play? Enter for {L.char_name(cur)}")
            c = parse_char(s) if s else cur
            if c:
                self.set_main(c)
                out(f"Your character is {L.char_name(c)}: \"I\", \"my\" and a move with no owner mean {L.char_name(c)}, "
                    "and the menus ask only for the opponent. (Setup changes it.)")
                return
            out("  I did not recognise that. Characters: " + ", ".join(v[0] for v in L.CHARS.values()))

    # ---- state of this PC ------------------------------------------------------------------------------------------
    def refresh(self, wsl: bool = False) -> None:
        from .. import doctor
        self.ensure_codes()
        self.items = doctor.check(wsl=wsl)
        self.ready = doctor.ready(self.items)
        self.sets = list(doctor.replay_sets())

    def engine(self) -> str:
        """The engine a scene will run on: what ssbm.engine.sim.backend_default picks (the sim where one is built,
        in WSL or on Windows itself, else Dolphin), or '' when that one is not set up."""
        try:
            from ..engine.sim import backend_default
            pick = backend_default()
        except Exception:  # noqa: BLE001 - nothing set up yet: judged by the doctor's stages alone
            pick = "sim" if not self.ready.get("sim") else "dolphin"
        if pick == "sim":
            return "sim"
        return "dolphin" if not self.ready.get("dolphin") else ""

    def live_chars(self) -> list[str]:
        return sorted(p.stem for p in (config.DATA / "gt" / "live").glob("*.json"))

    def ensure_codes(self) -> None:
        """Dolphin runs use UCF, read from any Slippi online replay. With none configured: look for one of the user's
        own Slippi games (only its code list is read), else run without UCF and say so. Run on every refresh: once a
        reference turns up after that (a ranked game fetched in Setup), UCF comes back without a restart."""
        env = os.environ.get("SSBM_CODES")
        fallback = env == "green,vsync"              # what this method sets while no replay is known
        if env and not fallback or not (config.DECOMP / "src").exists():
            return
        from ..engine import codes
        if not Path(codes.REFERENCE).is_file():
            codes.refresh_reference()                # resolved at import: a game fetched since then is seen now
        if Path(codes.REFERENCE).is_file():
            if fallback:
                try:
                    codes.patches("ucf")
                except Exception:  # noqa: BLE001 - not a game with UCF: stays without, as said before
                    return
                del os.environ["SSBM_CODES"]
                codes.DEFAULT = "ucf,green,vsync"
                self.close()                         # engines kept from before were started without UCF
                out(f"(UCF codes are now read from {Path(codes.REFERENCE).name}.)")
            return
        if fallback:                                 # already searched the user's games and said so
            return
        try:
            games = sorted(config._slippi_dir().rglob("*.slp"), key=lambda p: p.stat().st_mtime, reverse=True)[:6]
        except OSError:
            games = []
        old = codes.REFERENCE
        for g in games:
            codes.REFERENCE = g
            codes._cache.clear()
            try:
                codes.patches("ucf")
            except Exception:  # noqa: BLE001 - not an online game with UCF: try the next one
                continue
            set_local("codes_replay", g.as_posix())
            out(f"(UCF codes are read from your Slippi game {g.name}.)")
            return
        codes.REFERENCE = old                    # none of them: not left pointing at the last game tried
        codes._cache.clear()
        os.environ["SSBM_CODES"] = codes.DEFAULT = "green,vsync"
        out("(No Slippi online replay found to read the UCF codes from: the engine runs without UCF, which only "
            "changes dashback and shield drop. To use UCF, play one Slippi online game or set codes_replay in "
            "local.toml.)")

    def status_line(self) -> str:
        eng = {"sim": "sim (fast)", "dolphin": "Dolphin", "": "not set up"}[self.engine()]
        you = f"You: {L.char_name(self.main)}   " if self.main else ""
        return (f"{you}Engine: {eng}   Frame data: {len(self.live_chars())} of {len(L.CHARS)} characters   "
                f"Replay sets: {len(self.sets)}")

    # ---- answering ---------------------------------------------------------------------------------------------------
    def blocked(self, intent: str, a: dict) -> str:
        """Why this cannot run yet ('' = it can), in words, with what to do about it."""
        need = I.INTENTS[intent].needs
        if need.startswith("tool:"):
            from ..mcp import tools as T
            name = need[5:]
            if name not in T.TOOLS:
                return (f"This kind of question is answered by the '{name}' tool, which this copy of the app does not "
                        "have yet. Nothing was run.")
            if self.ready.get("gt"):
                return "The game data is not set up yet. Choose Setup in the menu."
            if self.engine() != "sim":
                return (f"The '{name}' tool needs the fast engine (the sim), which is not built on this PC; Dolphin "
                        "alone is too slow for it. Nothing was run.")
            return ""
        if need in ("gt", "frame_data", "engine", "replays") and self.ready.get("gt"):
            return ("The game data is not set up yet (the disc image and the decomp are needed first). Choose Setup "
                    "in the menu.")
        if need == "frame_data":
            c = a.get("char")
            if c and c not in self.live_chars():
                return f"FRAME_DATA:{c}"
        if need == "engine" and not self.engine():
            return "No engine is set up yet. Choose Setup in the menu: it downloads Dolphin (24 MB) for you."
        if need == "replays" and a.get("set") == "mine" and ("mine" not in self.sets or not config.me_code()):
            return ("Your own games are not imported yet (or your connect code is not set). Choose Replays, Import my "
                    "games: point it at your Slippi replay folder, or a folder or .zip of .slp files.")
        if need == "replays" and not self.sets:
            return ("No replays are loaded yet. Setup can download real ranked games of your character; or put your "
                    f"own .slp files in a folder data/replays/<name> inside {config.REPO} and choose Setup, Build a "
                    "replay set.")
        if need == "shield" and not any((config.DATA / "analysis" / "shield").glob("advantage-*.json")):
            return ("On-shield questions without a named punish are answered from measured tables that are not built "
                    "on this PC yet: Setup, Analysis packs, On-shield tables (about 20 minutes in the fast engine). "
                    "Or ask with the punish, which runs in the engine now: \"can i shield grab fox's up smash\".")
        if need == "replays" and a.get("set") not in self.sets:
            return f"There is no replay set called {a.get('set')!r}. Loaded: {', '.join(self.sets)}."
        return ""

    def live_state(self, c: str) -> str:
        """A character's frame data file: "none", "quick" (moves, landing lag, ledge options: what the sim
        measures) or "full" (throws and the special moves' details too, which need Dolphin)."""
        f = config.DATA / "gt" / "live" / f"{c}.json"
        if not f.exists():
            return "none"
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "none"
        sp = (d.get("specials") or {}).get("moves") or {}
        ok = d.get("throws") and "error" not in d["throws"] and sp and not any("error" in v for v in sp.values())
        return "full" if ok else "quick"

    def ledgedash_refs(self, T, tool: str, targs: dict, res: dict) -> dict:
        """The 'best' column of a ledgedash table is the engine's best plain ledgedash per stage, read from a cache
        that a fresh PC does not have yet (without it, 'best' and 'frames lost to' are all '-' on a first run).
        Offer to measure the missing stages once, then ask again with them."""
        legal = ("BF", "FD", "YS", "DL", "FOD", "PS")
        missing = sorted({k.split()[-1] for k, v in (res.get("by") or {}).items()
                          if not v.get("best_possible") and k.split()[-1] in legal})
        if not missing:
            return res
        if not self.engine():
            out(f"(The 'best' and 'frames lost to' columns need the engine's best ledgedash on {', '.join(missing)}, "
                "measured once on this PC: choose Setup to set the engine up, then ask again.)")
            return res
        mins = max(1, -(-len(missing) // 4)) * (1 if self.engine() == "sim" else 3)
        out(f"(The engine's best ledgedash on {', '.join(missing)} is not measured on this PC yet; "
            f"without it the 'best' and 'frames lost to' columns stay empty.)")
        if not yes(f"Measure it now? About {mins} minute{'s' if mins > 1 else ''}, once", True):
            return res
        try:
            return T.call(tool, {**targs, "refs": True})
        except Exception as e:  # noqa: BLE001
            out(f"(Measuring did not work: {type(e).__name__}: {e}; showing the table without it.)")
            return res

    def ledgedash_missing(self, char: str) -> list[str]:
        """The legal stages on which the engine's best ledgedash of a character is not measured on this PC yet."""
        ref = config.DATA / "analysis" / "ledgedash_review"       # ssbm.replay.ledgedashes.REF_DIR
        return [s for s in ("BF", "FD", "YS", "DL", "FOD", "PS") if not (ref / f"best_{char}_{s}_fall_left.json").exists()]

    def ledgedash_tables(self, char: str | None = None) -> bool:
        """Measure the ledgedash reference tables of one character (the user's own by default) ahead of time: the
        engine's best plain ledgedash on each legal stage, kept on this PC. A ledgedash review of real games is read
        against them; ledgedash_refs offers the same at the moment a review finds them missing."""
        char = char or self.you()
        name = L.char_name(char)
        if self.ready.get("gt") or not self.engine():
            out("The ledgedash reference tables are measured in the engine. Choose Setup first.")
            return False
        try:
            from ..replay import ledgedashes as LD
        except ImportError:
            out("This copy of the app has no ledgedash review.")
            return False
        todo = self.ledgedash_missing(char)
        if not todo:
            out(f"The ledgedash reference tables for {name} are measured on all six legal stages.")
            return True
        from concurrent.futures import ThreadPoolExecutor
        from ..mcp import tools as T
        mins = max(1, -(-len(todo) // 4)) * (1 if self.engine() == "sim" else 3)
        out(f"Measuring {name}'s best ledgedash on {', '.join(todo)} in the engine (about {mins} "
            f"minute{'s' if mins > 1 else ''}, once).")
        backend = T.default_backend()
        try:
            with ThreadPoolExecutor(min(4, len(todo))) as ex:
                for n, (s, r) in enumerate(zip(todo, ex.map(lambda s_: LD.best_reference(char, s_, "fall", backend=backend),
                                                            todo)), 1):
                    out(f"  {n}/{len(todo)}  {s}: {r.get('galint')} intangible frames at best")
        except Exception as e:  # noqa: BLE001
            out(f"Measuring did not work: {type(e).__name__}: {e}")
            return False
        out("Done. Ledgedash reviews now fill their 'best' and 'frames lost to' columns.")
        return True

    def choose_codes_replay(self, path: str | None = None) -> bool:
        """Name one of the user's own Slippi online replays as the source of the UCF codes (codes_replay in
        local.toml). Only the replay's code list is read."""
        from ..engine import codes
        if self.ready.get("gt"):
            out("Set up the game data first (Setup): the codes are checked against it.")
            return False
        cur = Path(codes.REFERENCE)
        if cur.is_file() and "ucf" in codes.DEFAULT:
            out(f"UCF codes are read from {cur.name}.")
        else:
            out("The engine runs without UCF, which only changes dashback and shield drop: no Slippi online replay "
                "is named to read the codes from.")
        s = (path or ask("A Slippi online replay of yours (.slp) to read the UCF codes from", kind="slp")).strip().strip('"')
        if not s:
            out("Nothing changed.")
            return False
        p = Path(s).expanduser()
        if not p.is_file():
            out(f"There is no file at {p}. Nothing changed.")
            return False
        old = codes.REFERENCE
        codes.REFERENCE = p
        codes._cache.clear()
        try:
            codes.patches("ucf")
        except Exception as e:  # noqa: BLE001 - not an online game with UCF on
            codes.REFERENCE = old
            codes._cache.clear()
            out(f"That replay does not carry the UCF codes ({type(e).__name__}: {e}). Use a game played online on "
                "Slippi with UCF on. Nothing changed.")
            return False
        set_local("codes_replay", p.as_posix())
        if os.environ.get("SSBM_CODES") == "green,vsync":      # what ensure_codes set while no replay was known
            del os.environ["SSBM_CODES"]
            codes.DEFAULT = "ucf,green,vsync"
        self.close()                             # engines kept from before were started without these codes
        out(f"UCF codes are now read from {p.name}. Engine scenes started from now on use them.")
        return True

    def measure_minutes(self, n: int, part: str = "all") -> int:
        """A rough time for n characters' frame data. The sim does the quick part of one in about a minute, several
        at once; throws and special-move details need Dolphin (DOLPHIN_PART_MINUTES each, DOLPHIN_WORKERS side by
        side). With Dolphin alone, everything is about 20 minutes a character."""
        pairs = -(-n // DOLPHIN_WORKERS)
        if self.engine() != "sim":
            return pairs * MINUTES_PER_CHAR["dolphin"]
        quick = max(1, n * MINUTES_PER_CHAR["sim"] // 4)
        slow = pairs * DOLPHIN_PART_MINUTES if not self.ready.get("dolphin") else 0
        return quick if part == "quick" else slow if part == "slow" else quick + slow

    def measure(self, chars: list[str], part: str = "all") -> bool:
        """part: "all", or on a PC with the sim "quick" (its part only) / "slow" (the Dolphin part only)."""
        if not self.engine():
            out("Measuring frame data needs an engine. Choose Setup first.")
            return False
        only = ",".join(chars)
        names = ", ".join(L.char_name(c) for c in chars) if len(chars) <= 6 else f"{len(chars)} characters"
        dolphin = ["--workers", str(DOLPHIN_WORKERS)]
        if self.engine() != "sim":
            out(f"Measuring {names} in Dolphin (about {minutes(self.measure_minutes(len(chars)))} in all). "
                "The engine window stays hidden; a character that is done stays done if you stop.")
            rc = run_module("ssbm.gt.live", "--only", only, "--sections", "moves,landing,throws,ledge", *dolphin)
            return (rc or run_module("ssbm.gt.live_specials", "--only", only, *dolphin)) == 0
        rc = 0
        if part != "slow":
            out(f"Measuring {names} in the fast engine: moves, landing lag, ledge options (about "
                f"{minutes(self.measure_minutes(len(chars), 'quick'))}).")
            rc = run_module("ssbm.gt.live", "--only", only, "--sections", "moves,landing,ledge",
                            "--workers", str(SIM_WORKERS))
        if part != "quick":
            if self.ready.get("dolphin"):
                out("(Throws and the special moves' details are measured in Dolphin, which is not set up here.)")
                return rc == 0
            out(f"Measuring {names} in Dolphin: throws and the special moves' details, which the fast engine cannot "
                f"measure yet (about {minutes(self.measure_minutes(len(chars), 'slow'))}; the window stays hidden; a "
                "character that is done stays done if you stop).")
            env = {"SSBM_ENGINE": "dolphin"}
            rc = rc or run_module("ssbm.gt.live", "--only", only, "--sections", "throws", *dolphin, env=env)
            rc = rc or run_module("ssbm.gt.live_specials", "--only", only, *dolphin, env=env)
        return rc == 0

    def measure_menu(self, first_run: bool = False) -> None:
        state = {c: self.live_state(c) for c in L.CHARS}
        sim = self.engine() == "sim"
        todo_all = [c for c in L.CHARS if state[c] != "full"]
        todo_quick = [c for c in L.CHARS if state[c] == "none"]
        core = [c for c in dict.fromkeys(([self.main] if self.main else []) + STARTERS) if state[c] != "full"]
        whole = "complete"
        if self.engine() == "sim" and self.ready.get("dolphin"):
            # throws and special-move details need Dolphin: without it a "quick" character has nothing left to measure
            todo_all = todo_quick
            core = [c for c in core if state[c] == "none"]
            whole = "the quick part"
            if not todo_all:
                out("Frame data is measured for all 26 characters as far as the fast engine goes; throws and "
                    "special-move details need the Dolphin engine (Setup, Game data and engine).")
                return
        if not todo_all:
            out("Frame data is measured for all 26 characters.")
            return
        if not self.engine():
            out("Measuring frame data needs an engine. Choose Setup first.")
            return
        out()
        n_full = sum(v == "full" for v in state.values())
        out(f"Frame data is measured from your own disc image, once per character ({n_full} of {len(L.CHARS)} complete"
            + (f", {sum(v == 'quick' for v in state.values())} more without throws and special-move details" if sim else "")
            + ").")
        opts = []
        if sim and todo_quick:
            opts.append((f"All {len(todo_quick)} that have none, the quick part: moves, landing lag, ledge options (about "
                         f"{minutes(self.measure_minutes(len(todo_quick), 'quick'))})", (todo_quick, "quick")))
        if core:
            opts.append((f"{', '.join(L.char_name(c) for c in core)}, {whole} (about "
                         f"{minutes(self.measure_minutes(len(core)))})", (core, "all")))
        if whole == "complete":                   # else the same as the quick part above
            opts.append((f"All {len(todo_all)} that are not complete (about "
                         f"{minutes(self.measure_minutes(len(todo_all)))}; it can run while you do something else)",
                         (todo_all, "all")))
        opts.append((f"Characters I name, {whole}", ("pick", "all")))
        pick = C.current.get().choose(None, opts, once=True, back="Later (a character is also measured the first time "
                                      "you ask about it)" if first_run else "Back")
        if pick is None:
            return
        chars, part = pick
        if chars == "pick":
            s = ask("Which characters (names separated by commas)")
            chars = [c for c in (parse_char(x) for x in s.split(",")) if c]
        if sim and part == "all":                 # the quick part only where it is missing
            quick = [c for c in chars if state.get(c) == "none"]
            ok = (not quick or self.measure(quick, "quick")) and self.measure(chars, "slow")
        else:
            ok = bool(chars) and self.measure(chars, part)
        if chars and ok:
            out("Done.")
        self.refresh()

    def answer(self, intent: str, args: dict, question: str = "", show_reading: bool = True) -> None:
        from ..mcp import tools as T
        if intent == "help":
            out(EXAMPLES)
            return
        if intent == "doctor":
            self.setup_status(full=False)
            return
        try:
            a = I.fill(intent, args, question, self.sets)
        except ValueError as e:
            out(f"That needs one more thing: {e}.")
            return
        if show_reading:
            sweep = intent == "scene_hit" and a.get("posture") != "standing" and args.get("distance") is None
            out("Reading this as: " + say.reading("scene_hit_sweep" if sweep else intent, a) + ".", role="reading")
        why = self.blocked(intent, a)
        if why.startswith("FRAME_DATA:"):
            c = why.split(":")[1]
            out(f"There is no frame data for {L.char_name(c)} on this PC yet. It is measured from your own disc image.")
            if not yes("Measure it now?", True) or not self.measure([c]):
                return
        elif why:
            out(why)
            return
        tool, targs = I.expand(intent, a, question, self.sets)
        t0 = time.time()
        if tool == "engine_scene" and not T._SCENES:
            out("(Starting the engine; the first scene takes a little longer.)")
        if intent == "scene_kill" and self.engine() == "dolphin":
            out("(A KO search is 30 to 50 short engine runs: a minute or two in Dolphin.)")
        try:
            res = I.RUNNERS[intent](T.call, a, args, tools=T) if intent in I.RUNNERS else None
            if res is None:
                res = T.call(tool, targs)
            if tool == "ledgedash_review":
                res = self.ledgedash_refs(T, tool, targs, res)
            if tool == "ledgedash_review" and a.get("set") == "mine":
                ref = I.reference_set(a.get("char"), self.sets)     # their own ledgedashes next to master players'
                if ref:
                    res = {"mine": res, "compare": T.call(tool, {"source": ref, "char": a["char"]}), "compare_set": ref}
            if tool == "engine_scene":
                release_placed(T)                # Dolphin keeps every placed state in memory otherwise
        except FileNotFoundError as e:
            out(f"Some data this needs is not on this PC yet: {e}")
            return
        except Exception as e:  # noqa: BLE001 - shown in words; the app keeps running
            out(f"That did not work: {type(e).__name__}: {e}")
            return
        out()
        out(say.say(intent, a, res), role="answer")
        if time.time() - t0 > 3:
            out(f"({time.time() - t0:.0f} s)", role="seconds")
        if intent == "lookup" and self.main and question:
            # an advice question about one opponent: the notes cannot measure, the engine can
            _, ents = L.find(question, self.main)
            opps = list(dict.fromkeys(e.value for e in ents if e.kind == "CHAR" and e.value != self.main))
            if len(opps) == 1:
                if not self.matchup_sheet(opps[0], show_only=True):
                    out(f"(What the engine can measure about {L.char_name(self.main)} against {L.char_name(opps[0])} is "
                        "in the main menu: Matchup sheet.)")

    def ask_question(self, q: str) -> None:
        r = nlu.route(q, self.sets)
        if r.note:
            out(r.note)
        args = dict(r.args)
        for name in r.missing:
            slot = next(s for s in I.INTENTS[r.intent].slots if s.name == name)
            v = self.prompt_slot(slot, args)
            if v is None:
                out("Left that question; nothing was run.")
                return
            args[name] = v
        self.answer(r.intent, args, q)

    def prompt_slot(self, slot: I.Slot, args: dict, prompt: str | None = None, default=None):
        for _ in range(3):
            s = ask(prompt or slot.ask or slot.name)
            if not s:
                if default is not None:
                    return default
                return None if slot.required else slot.default
            if slot.kind == "CHAR":
                v = parse_char(s)
            elif slot.kind == "MOVE":
                v = parse_move(s, move_owner(slot.name, args))
            elif slot.kind in ("PCT", "DIST"):
                v = parse_num(s)
            elif slot.kind == "TOPIC":
                _, ents = L.find(s)
                t = [e for e in ents if e.kind in ("STATE", "MOVE")]
                v = L.state_fragment(t[0].value) if t else s
            elif slot.kind == "POSTURE":
                v = next((p for p in I.POSTURES if s.lower().startswith(p[:2])), None)
            elif slot.kind == "STAGE":
                _, ents = L.find(s)
                v = next((e.value for e in ents if e.kind == "STAGE"), s.upper() if s.upper() in I.STAGE_NAMES else None)
            elif slot.kind == "START":
                v = next((p for p in I.STARTS if s.lower().startswith(p[:2])), None)
            elif slot.kind == "PLAT":
                v = next((p for p in I.PLATFORMS if s.lower().startswith(p[:1])), None)
            else:
                v = s
            if v is not None:
                return v
            out("  I did not recognise that. " + ("Characters: " + ", ".join(v[0] for v in L.CHARS.values()) if slot.kind == "CHAR"
                                                 else "Moves: " + ", ".join(L.MOVES) if slot.kind == "MOVE" else "Try again."))
        return None

    def form(self, intent: str, preset: dict | None = None) -> None:
        """A menu action: ask for each slot of the intent, then answer."""
        args = I.form_preset(intent, preset, self.main)          # real games: what players of my character do
        chars = [s for s in I.INTENTS[intent].slots if s.kind == "CHAR"]
        mine = bool(self.main) and self.main in args.values()    # a menu entry about the user's own character
        for slot in I.INTENTS[intent].slots:
            if slot.name in args or slot.kind == "TEXT" and False:
                continue
            if slot.kind == "SET":
                if len(self.sets) > 1:
                    s = ask(f"Which replay set ({', '.join(self.sets)})?", I.default_set(self.sets))
                    args[slot.name] = s
                continue
            if slot.kind == "CHAR" and self.main and len(chars) == 1:
                v = self.prompt_slot(slot, args, f"Which character? Enter for {L.char_name(self.main)}", self.main)
            elif slot.kind == "CHAR" and mine:
                v = self.prompt_slot(slot, args, "Against which character?" + ("" if slot.required else " Enter for any"))
            elif slot.kind == "MOVE" and mine and len(chars) == 2:
                owner = args.get("attacker", args.get("char")) if slot.name == "move" else args.get("defender")
                what = {"punish": "punish", "move2": "move"}.get(slot.name, "move")
                v = self.prompt_slot(slot, args, f"{'Your' if owner == self.main else 'Their'} {what}?"
                                     + ("" if slot.required else " Enter for all"))
            else:
                v = self.prompt_slot(slot, args)
            if v is None and slot.required:
                out("Cancelled.")
                return
            if v is not None and not (v == slot.default and not slot.required and slot.kind in ("DIST", "PCT")):
                args[slot.name] = v              # a number left at its default stays "not given" (fill applies it)
        self.answer(intent, args, args.get("query", "") if intent == "lookup" else "")

    # ---- menus -------------------------------------------------------------------------------------------------------
    def menu(self, title: str, options: list[tuple[str, object]]) -> object | None:
        top = title == "Main menu"               # there, a question typed instead of a number is a question
        return C.current.get().choose(title, options, back="Quit" if top else "Back", free=top)

    def you(self) -> str:
        """The character the menus speak about: the user's own, or the suggestion while none is chosen."""
        return self.main or MAIN_DEFAULT

    def run_menu(self, node_id: str) -> None:
        """One node of ssbm.app.menus as a numbered menu, until Back. The same tree is the GUI's tiles."""
        while True:
            node = menus.node(self, node_id)     # rebuilt each time: its words follow the character and the sets
            if node.guard:
                out(node.guard)
                return
            if node_id == "main":
                out()
                out(self.status_line())
            pick = self.menu(node.title, [(it.label, it) for it in node.items])
            if pick is None:
                return
            if isinstance(pick, tuple):          # ("ask", the line typed at the main menu)
                self.ask_question(pick[1])
            elif pick.needs == "mine" and menus.mine_blocked(self.sets):
                out(menus.mine_blocked(self.sets))
            else:
                self.do(pick.action)

    def do(self, action: tuple) -> None:
        """Run one menu action (see ssbm.app.menus)."""
        kind = action[0]
        if kind == "menu":
            self.run_menu(action[1])
        elif kind == "intent":
            self.form(action[1], action[2])
        elif kind == "ask":
            self.ask_question(action[1])
        else:
            getattr(self, action[1])(**action[2])

    def show_examples(self) -> None:
        out(EXAMPLES)

    def ask_loop(self) -> None:
        out()
        out("Ask in your own words. An empty line goes back to the menu; 'examples' shows some.")
        while True:
            q = ask("\nAsk")
            if not q:
                return
            self.ask_question(q)

    def free_scene(self) -> None:
        from ..mcp import tools as T
        if self.ready.get("gt") or not self.engine():
            out("No engine is set up yet. Choose Setup in the menu.")
            return
        p1 = parse_char(ask("Left character (faces right)", "Fox"))
        p2 = parse_char(ask("Right character (faces left)", "Marth"))
        if not p1 or not p2:
            out("I did not recognise a character. Cancelled.")
            return
        dist = parse_num(ask("Distance between them in units", "12")) or 12
        pct1 = parse_num(ask(f"{L.char_name(p1)}'s percent", "0")) or 0
        pct2 = parse_num(ask(f"{L.char_name(p2)}'s percent", "0")) or 0
        acts = []
        for c, face in ((p1, 1), (p2, -1)):
            who = L.char_name(c)
            s = ask(f"What does {who} do? A move ({', '.join(I.SCENE_MOVES[:6])}, ...), or: nothing, crouch, shield", "nothing")
            mv = parse_move(s, c)
            if s.lower().startswith(("crouch", "shield")):
                acts.append((s.lower()[:6].strip(), None, 0))
            elif mv in I.SCENE_MOVES:
                delay = int(parse_num(ask(f"On which frame does {who} press it (0 = at once)", "0")) or 0)
                acts.append(("standing", mv, delay))
            else:
                if s.lower() not in ("nothing", ""):
                    out(f"  ({s!r} is not a move the scenes can press; {who} does nothing.)")
                acts.append(("standing", None, 0))
        self.free_scene_run(p1, p2, dist, pct1, pct2, acts)

    def free_scene_run(self, p1: str, p2: str, dist, pct1, pct2, acts: list) -> None:
        """The free scene itself. acts: for each fighter (posture "standing" | "crouch" | "shield", move or None, the
        frame it is pressed)."""
        from ..mcp import tools as T
        spec = I.scene_free(p1, p2, dist, pct1, pct2, acts[0], acts[1])
        out("(Starting the engine; the first scene takes a little longer.)" if not T._SCENES else "")
        try:
            res = T.call("engine_scene", spec)
        except Exception as e:  # noqa: BLE001
            out(f"That did not work: {type(e).__name__}: {e}")
            return
        out(say.scene_free(p1, p2, dist, pct1, pct2, acts, res), role="answer")

    def matchup_sheet(self, opp: str | None = None, show_only: bool = False) -> bool:
        """The engine-measured sheet of the user's character against one opponent: KO percents both ways and what
        can be crouched under. Each line is kept in data/app/matchup as it is measured, so a sheet is computed once
        and a stopped one continues where it was. show_only: print it only if it is complete already."""
        from ..mcp import tools as T
        if not self.main:
            self.choose_main()
        if opp is None:
            opp = parse_char(ask("Against which character?"))
        if not opp or opp == self.main:
            out("I did not recognise an opponent. Cancelled.")
            return False
        f = config.DATA / "app" / "matchup" / f"{self.main}_{opp}.json"
        try:
            done = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        except ValueError:                           # cut off while it was being written: measured again
            done = {}
        tasks = I.matchup_tasks(self.main, opp)
        todo = [t for t in tasks if f"{t[0]}/{t[1]}" not in done]
        if show_only and todo:
            return False
        if todo:
            if self.ready.get("gt") or not self.engine():
                out("No engine is set up yet. Choose Setup in the menu.")
                return False
            per = 0.1 if self.engine() == "sim" else 2.0
            out(f"Measuring {L.char_name(self.main)} against {L.char_name(opp)}: {len(todo)} short searches in the engine, "
                f"about {max(1, round(len(todo) * per))} minutes. Each line is kept, so this is done once.")
            for n, (sec, key, a) in enumerate(todo, 1):
                C.current.get().progress(n - 1, len(todo), key)
                try:
                    r = I.run_task(T.call, sec, a, tools=T)
                    release_placed(T)
                except Exception as e:  # noqa: BLE001 - one move the scenes cannot press must not stop the sheet
                    out(f"  ({key}: {type(e).__name__}: {e})")
                    continue
                done[f"{sec}/{key}"] = {"a": a, "r": json.loads(json.dumps(r, default=str))}
                f.parent.mkdir(parents=True, exist_ok=True)
                tmp = f.with_suffix(".json.part")        # whole or not at all: the window can be closed at any moment
                tmp.write_text(json.dumps(done), encoding="utf-8")
                tmp.replace(f)
                who = "your" if a["attacker"] == self.main else "their"
                out(f"  {n}/{len(todo)}  {who} {key}: " + ", ".join(str(x) for x in say.matchup_row(sec, a, r)[1:] if x))
        for v in done.values():                       # JSON turned the sweep's distances into strings
            for k in ("standing", "crouch"):
                if isinstance(v["r"].get(k), dict):
                    v["r"][k] = {int(d): x for d, x in v["r"][k].items()}
        out()
        out(say.matchup(self.main, opp, {k: done[k] for k in (f"{t[0]}/{t[1]}" for t in tasks) if k in done}),
            role="answer")
        return True

    def progress_run(self, by: str = "month", claude: bool = False) -> None:
        from . import progress as P
        con = C.current.get()
        if P.run(by=by, open_page=not claude and not con.pipe, claude=claude, say=out) == 0 and con.pipe:
            out("The charts are ready.", role="file:progress.html")

    def progress_focus(self) -> None:
        from . import progress as P
        keys = list(P.METRICS)
        for n, k in enumerate(keys, 1):
            out(f"  {n}. {P.METRICS[k]['label']}: {P.METRICS[k]['what']}")
        got = [keys[int(x) - 1] for x in re.findall(r"\d+", ask("Pick two numbers (e.g. 1 2)")) if 0 < int(x) <= len(keys)][:2]
        if len(got) == 2:
            set_local("progress_focus", got)
            out("Focus set: " + " and ".join(P.METRICS[k]["label"] for k in got) + ".")
        else:
            out("  Two numbers from the list, please.")

    # ---- setup -------------------------------------------------------------------------------------------------------
    def setup_status(self, full: bool = True) -> None:
        from .. import doctor
        self.refresh(wsl=full)
        r = self.ready
        out()
        out(f"This PC (files in {config.REPO}):")
        rows = [
            ("Game data from your disc image", not r["gt"], "needed by everything; Setup does it from your ISO"),
            ("Dolphin engine (the real game)", not r["dolphin"], "Setup downloads it (24 MB)"),
            ("Sim engine (fast, optional)", not r["sim"] or self.engine() == "sim",
             "Setup builds it on this PC (78 MB download, about 5 minutes); Dolphin answers the same, more slowly"),
            ("Frame data", bool(self.live_chars()), "measured per character in the engine, on request"),
            ("Replays (optional)", bool(self.sets), "your own .slp files, if you want replay questions"),
        ]
        out(say.table([[name, "ready" if ok else "not yet", "" if ok else hint] for name, ok, hint in rows]))
        if self.live_chars():
            out("  Frame data for: " + ", ".join(L.char_name(c) for c in self.live_chars()))
        first = next((r[s] for s in ("gt", "dolphin") if r[s]), "")
        if first:
            out("  First gap: " + first.split(" -> ")[0])
        if full:
            out()
            out(doctor.report(self.items).replace("python -m ", f"{EXE} -m ") if FROZEN else doctor.report(self.items))

    def first_setup(self, iso_path: str | None = None) -> bool:
        """ISO, decomp, ground truth, Dolphin: the automatic part. Asks only for the ISO (not even that when iso_path
        names it)."""
        from .. import doctor
        iso = None
        try:
            cur = config.iso_path()
        except Exception:  # noqa: BLE001
            cur = None
        if iso_path:
            given = Path(iso_path.strip().strip('"')).expanduser()
            if not given.is_file():
                out(f"There is no file at {given}; setup stopped.")
                return False
            if not (cur and Path(cur).is_file() and Path(cur).resolve() == given.resolve()):
                iso = str(given)
                if (config.REPO / "local.toml").exists():
                    set_local("iso_path", given.as_posix())
                    iso = None
            cur = given
        elif cur and Path(cur).is_file():
            out(f"Disc image: {cur}")
            if not yes("Use this one?", True):
                cur = None
        if not cur or not Path(cur).is_file():
            out("The app needs your own Melee disc image (NTSC 1.02, a .iso, .gcm or .ciso file). It is only read, "
                "never changed.")
            s = ask("Path to the disc image (you can drag the file into this window)", kind="iso").strip('"')
            if not s:
                out("No path given; setup stopped.")
                return False
            if not Path(s).is_file():
                out(f"There is no file at {s}; setup stopped.")
                return False
            iso = s
            if (config.REPO / "local.toml").exists():
                set_local("iso_path", Path(s).as_posix())
                iso = None
        fast = self.can_build_sim()
        out("Setting up: the decompilation's names (5 MB download), game data from your disc, and the Dolphin engine "
            "(24 MB download)" + (", then the fast engine, built on this PC (a portable compiler, 78 MB, and the "
                                  "engine's source, 3 MB; about 550 MB on disk). About 10 minutes in all, most of it "
                                  "the build." if fast else ". This takes a few minutes."))
        if C.current.get().pipe:             # no terminal: the doctor prints and starts children, so it is one itself
            run_module("ssbm.doctor", "setup", *(["--iso", iso] if iso else []), "--dolphin",
                       *(["--sim"] if fast else []), stop_at=REPORT_HEAD)
        else:
            with _UntilReport():             # the setup's own progress lines, without the technical report after them
                if fast:
                    doctor.setup(iso, dolphin=True, sim=True)
                else:
                    doctor.setup(iso, dolphin=True)
        self.refresh()
        ok = not self.ready["gt"]
        out("\nThe game data is ready." if ok else "\nSetup is not complete yet; see the lines above.")
        return ok

    def packs_menu(self) -> None:
        """The analysis packs of ssbm.app.packs for the user's character, each with its steps counted and timed first."""
        from . import packs as P
        if self.ready.get("gt") or self.engine() != "sim":
            out("The analysis packs need the game data and the fast engine (Setup).")
            return
        code = self.main or MAIN_DEFAULT
        which = "all"
        if not yes("Against every character? (No: only Fox, Falco, Marth, Falcon, Peach, Sheik, Jigglypuff)", True):
            which = "top"
        opts = []
        for name, (label, _) in P.PACKS.items():
            st = P.steps(name, code, which)
            more = "" if st else ", already built"
            if name == "similar" and not st and not P.similar_steps(code) and not self.sets:
                more = ", needs a replay set first (Setup: download ranked games)"
            note = P.similar_note(code) if name == "similar" else ""
            opts.append((f"{label}: " + (f"not for {L.char_name(code)} yet ({note})" if note else
                                         (f"{len(st)} steps, about {P.minutes(st)} min" if st else "done") + more),
                         (name, st)))
        pick = self.menu(f"Analysis packs for {L.char_name(code)}", opts)
        if pick is None:
            return
        name, st = pick
        if not st:
            out("Nothing to do for that pack.")
            return
        if not yes(f"Run {len(st)} steps now (about {P.minutes(st)} minutes; engine windows stay hidden; a step that is "
                   "done stays done if you stop)?", True):
            return
        P.run(st, run_module, say=out)
        self.refresh()

    def replay_pack(self) -> None:
        """Real ranked games of the user's character from the public dataset (ssbm.replay.ranked), then the frame
        cache. Sizes and a time estimate are shown before anything is downloaded."""
        try:
            from ..replay import ranked
        except ImportError:
            out("This copy of the app has no replay downloader.")
            return
        if self.ready.get("gt"):
            out("Set up the game data first (Setup, second entry): the replays are decoded with it.")
            return
        code = self.main or MAIN_DEFAULT
        char, ranks = ranked.FOLDER[code], "master-master"
        name = ranked.set_name(char, ranks)
        out()
        out(f"Real ranked games with {L.char_name(code)} between master-rank players, from the public dataset "
            f"{ranked.REPO_ID} (anonymized, MIT licence). They answer questions like \"what do puffs do out of shield "
            "vs fox\". About 1 MB to download and 4.4 MB on disk per game; rarely played opponents have few games.")
        sizes = [("300 games", 300, [1]), ("1000 games", 1000, [1]), ("The whole first archive (hash-checked)", 0, [1])]
        try:
            plans = [ranked.plan(char, ranks, arch, mx, probe=(n == 0)) for n, (_, mx, arch) in enumerate(sizes)]
        except Exception as e:  # noqa: BLE001 - no connection, or the dataset moved
            out(f"The dataset's file list could not be read ({type(e).__name__}: {e}). Nothing was downloaded.")
            return
        todo = [(size, p) for size, p in zip(sizes, plans) if p["archives"]]     # a size that is here already is not offered
        if not todo:
            out(f"The first archive of {name} is already on this PC.")
        else:
            if len(todo) < len(sizes):
                out("Some of these games are here already. A larger download reads the archive again from its start "
                    "and keeps the games you have.")
            bps = plans[0]["download_bytes"] / plans[0]["seconds"] if plans[0].get("seconds") else None
            opts = []
            for size, p in todo:
                t = f", about {max(1, round(p['download_bytes'] / bps / 60))} min" if bps else ""
                opts.append((f"{size[0]}: {p['download_bytes'] / 1e9:.1f} GB to download{t}, "
                             f"{p['disk_bytes'] / 1e9:.1f} GB on disk", size))
            pick = C.current.get().choose(None, opts, once=True)
            if pick is None:
                return
            _, mx, arch = pick
            try:
                res = ranked.fetch(char, ranks, arch, mx, say=lambda *a, **k: out(*a, **k))
            except Exception as e:  # noqa: BLE001
                out(f"The download did not finish ({type(e).__name__}: {e}). Choose this entry again to retry.")
                return
            out(f"{res['games']} games downloaded.")
        out("Decoding the games (a few seconds per hundred) ...")
        run_module("ssbm.replay.corpus", "build", "--sets", name)
        self.refresh()
        out(f"Replay set {name}: {dict(self.sets_count()).get(name, 0)} games ready." if name in self.sets
            else "The set was not built; see the lines above.")

    def import_my_games(self, path: str | None = None, assume_yes: bool = False) -> bool:
        """Your own replays as the set 'mine' (ssbm.app.mygames): a folder read in place or a .zip unpacked, the frame
        cache built, your connect code found (the most frequent one; you confirm it) and saved as me_code."""
        from . import mygames as G
        if self.ready.get("gt"):
            out("Set up the game data first (Setup, second entry): the replays are decoded with it.")
            return False
        slip = config._slippi_dir()
        out("Your own games make \"my ...\" questions possible: what you do out of shield, your Rests, your ledgedashes, "
            "next to master players of your character. They are read on this PC only.")
        s = path or ask("Your Slippi replay folder, another folder of .slp files, or a .zip of them (you can drag it "
                        "into this window)", str(slip) if slip.exists() else None, kind="replays")
        s = (s or "").strip().strip('"')
        if not s:
            out("Nothing imported.")
            return False
        p = Path(s).expanduser()
        cfg = config._local_config()
        roots = [str(x) for x in (cfg.get("my_replays") or [])] if not isinstance(cfg.get("my_replays"), str) \
            else [cfg["my_replays"]]
        if p.is_file() and p.suffix.lower() == ".zip":
            G.unpack_zip(p, say=out)
            if "my_replays" not in cfg:
                set_local("my_replays", [])      # the unpacked games only (data/replays/mine), until a folder is added
        elif p.is_dir():
            n = G.count_slp(p)
            if not n:
                out(f"There are no .slp files in {p}. Nothing imported.")
                return False
            out(f"{n} replays in {p}.")
            if p.resolve().as_posix() not in [Path(r).resolve().as_posix() for r in roots]:
                set_local("my_replays", roots + [p.resolve().as_posix()])
        else:
            out(f"{p} is not a folder or a .zip file. Nothing imported.")
            return False
        out("Decoding your games (a few seconds per hundred) ...")
        run_module("ssbm.replay.corpus", "build", "--sets", G.SET)
        cs = G.codes()
        if not cs:
            out("None of these games carries a connect code (games played offline or on console have none), so your "
                "port cannot be found. Add me_code = \"ABCD#123\" to local.toml by hand if you know which you are.")
            self.refresh()
            return False
        top = cs[0]
        total = max(1, round(top["games"] / max(top["share"], 1e-9)))
        out(f"The connect code in most of these games: {top['code']} ({top['games']} of {total} games; played as "
            f"{G.mains_line(top)}).")
        code = top["code"] if assume_yes or yes("Is that you?", True) else None
        if code is None:
            for n, c in enumerate(cs[1:6], 1):
                out(f"  {n}  {c['code']}: {c['games']} games ({G.mains_line(c)})")
            v = ask("Your number from the list, or type your code (like ABCD#123)")
            code = cs[int(v)]["code"] if v.isdigit() and 1 <= int(v) < len(cs[:6]) else (v.upper() if "#" in v else None)
            if not code:
                out("No code chosen; the games are imported, but \"my\" questions need your code (choose this again).")
                self.refresh()
                return False
        set_local("me_code", code)
        self.refresh()
        per = G.summary(code)
        out("Your games are in: " + (", ".join(f"{L.char_name(c)} {n}" for c, n in per.items()) or "no singles games")
            + " (singles games). Ask about them in plain English, for example:")
        out("  what do i do out of shield in my games\n  how often does my rest hit in my games\n"
            "  how are my ledgedashes in my games\n  what do i do on the ledge in my games")
        me = self.main or (next(iter(per)) if per else MAIN_DEFAULT)
        if not I.reference_set(me, self.sets):
            out(f"(To see master {L.char_name(me)} players next to you, Setup: download real ranked games of "
                f"{L.char_name(me)}.)")
        return True

    def sets_count(self):
        from .. import doctor
        return doctor.replay_sets().items()

    def can_build_sim(self) -> bool:
        """This copy's doctor can build the sim on Windows itself (ssbm.doctor setup --sim)."""
        import inspect
        from .. import doctor
        return os.name == "nt" and "sim" in inspect.signature(doctor.setup).parameters

    def sim_setup(self) -> None:
        """The sim built on Windows itself, where this copy's doctor can do that (ssbm.doctor setup --sim)."""
        from .. import doctor
        if self.engine() == "sim":
            out("The fast engine is already built on this PC.")
            return
        if not self.can_build_sim():
            out("This copy of the app cannot build the fast engine by itself; it runs everything in Dolphin, which "
                "gives the same answers more slowly.")
            return
        if self.ready.get("gt"):
            out("Set up the game data first (Setup, second entry).")
            return
        out("The fast engine (melee-sim-light) runs the game's own logic without an emulator: answers come in "
            "seconds and frame data for all characters takes minutes. Building it downloads a portable compiler "
            "(78 MB) and the engine's source (3 MB), takes about 5 minutes and 550 MB of disk. Nothing is installed "
            "outside this folder.")
        if yes("Build it now?"):
            if C.current.get().pipe:
                run_module("ssbm.doctor", "setup", "--sim", stop_at=REPORT_HEAD)
            else:
                with _UntilReport():
                    doctor.setup(None, sim=True)
            self.refresh()
            out("The fast engine is ready." if self.engine() == "sim" else "The fast engine was not built; see the lines above.")

    def build_set(self) -> None:
        folder = config.DATA / "replays"
        names = sorted(p.name for p in folder.iterdir() if p.is_dir()) if folder.exists() else []
        out(f"Replay folders in {folder}: {', '.join(names) or 'none yet'}. Put your .slp files in a folder "
            "there (any name) first.")
        s = ask("Folder name to build (or 'mine' for your Slippi Launcher games)")
        if s:
            run_module("ssbm.replay.corpus", "build", "--sets", s)
            self.refresh()

    def main_menu(self) -> None:
        self.run_menu("main")

    def close(self) -> None:
        try:
            from ..mcp import tools as T
            T.close_engines()
        except Exception:  # noqa: BLE001
            pass


def run() -> int:
    app = App()
    if os.name == "nt":
        os.system(f"title {NAME}")
    out(f"{NAME} {VERSION}: frame data, engine scenes and replay statistics from your own copy of the game.")
    try:
        app.refresh()
        if not app.main:
            out()
            app.choose_main()
        if app.ready.get("gt"):
            out("\nFirst run: the game data is not set up yet.")
            size = "110 MB and builds the fast engine, about 10 minutes" if app.can_build_sim() else "30 MB"
            if yes(f"Set it up now? (asks for your disc image, then downloads about {size})", True):
                if app.first_setup() and app.engine():
                    app.measure_menu(first_run=True)
                    if app.engine() == "sim":
                        from . import packs as P
                        me = app.main or MAIN_DEFAULT
                        st = P.steps("shield", me, "all")
                        if st and yes(f"\nBuild the on-shield tables for {L.char_name(me)} against every character now "
                                      f"(both directions, about {P.minutes(st)} minutes)?", False):
                            P.run(st, run_module, say=out)
                    if yes("\nDo you have your own Slippi replays? Import them now (for questions about your own "
                           "games)?", False):
                        app.import_my_games()
                    out("\nMore in Setup when you want it: real ranked games for the replay questions, the analysis "
                        "packs (on-shield tables, edgeguard libraries; each shows its time first), and your own "
                        "replay folders.")
        app.main_menu()
    except KeyboardInterrupt:
        out()
    finally:
        app.close()
    out("Bye.")
    return 0


def one_shot(question: str) -> int:
    app = App()
    try:
        app.refresh()
        app.ask_question(question)
    except KeyboardInterrupt:
        out()
    finally:
        app.close()
    return 0


def show_route(question: str) -> int:
    App()                                    # reads the user's own character (main) for "I" / "my"
    r = nlu.route(question, None)
    out(json.dumps({"intent": r.intent, "args": r.args, "how": r.how, "missing": r.missing,
                    "nearest_seed": r.near[0].q if r.near else None, "similarity": round(r.score, 3)}, indent=1))
    try:
        tool, targs = I.expand(r.intent, r.args, question)
        out(json.dumps({"tool": tool, "arguments": targs}, indent=1))
    except ValueError as e:
        out(f"(not complete: {e})")
    return 0
