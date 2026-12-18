"""Analysis packs: the data some tools answer from, generated on this PC for the user's own character, each optional
and each with its time shown before it starts. A pack is a list of steps (one `python -m` command each); a step whose
result already exists is skipped, so a stopped pack continues where it was.

    python -m ssbm.app packs                          # what each pack would do here, and how long
    python -m ssbm.app packs build shield [--char Pr] [--opponents top|all]
    python -m ssbm.app packs build edgeguard [--char Pr] [--opponents top|all] [--stages FD,BF]
    python -m ssbm.app packs build similar [--char Pr]

  shield     the on-shield tables (MCP tool `shield`, ssbm.analysis.shield_safety): every character's moves measured
             on a shield once (advantage), then the character's moves on each opponent's shield and each opponent's
             moves on the character's shield with the out-of-shield punishes (punish), both directions.
  edgeguard  recovery libraries for the tool `edgeguard` (mode test), per opponent and legal stage: Fox and Falco get
             their Firefox / Fire Bird families (ssbm.analysis.recovery_lib), everyone else their real recoveries from
             the replay sets on this PC (ssbm.analysis.recovery_replays; an opponent with too few knock-offs in them is
             left out). Also the stages' collision lines (ssbm.analysis.stagegeo, for platform scenes).
  similar    the real-edgeguard index of the character (the tool `edgeguard`, mode similar; ssbm.analysis.eglib) from
             the replay sets on this PC that have the character in them.

Times: measured on the sim (native Windows build, 4 engines) on an 8-core desktop that was busy with other work
(2026-12-04); an idle PC is faster, a laptop slower. Every step uses at most 4 engines.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass

from .. import config

WORKERS = "4"
TOP = ["Fx", "Fc", "Ms", "Ca", "Pe", "Sk", "Pr"]     # the opponents most played against
STAGES = ["FD", "BF", "YS", "DL", "FOD", "PS"]
# seconds per step, measured (module docstring)
# (an exported copy on 600 ranked Puff games: advantage Pr 15 s, Fx 16 s; punish Fx on Pr 15 s; Firefox library FD 126 s;
# real recoveries Pr FD 39 s and Ms FD 31 s with the mining, Ms BF 20 s; stage lines 36 s; edgeguard samples 195 s for
# 600 games, their index 13 s)
SEC = {"geometry": 36, "advantage": 16, "punish": 15, "firefox": 130, "replay_lib": 25, "mine_per_game": 0.02,
       "eglib_per_game": 0.33, "eglib_index": 15}
MIN_EPISODES = 20            # knock-offs of an opponent in the replay sets below which no library is built


@dataclass
class Step:
    label: str
    module: str
    args: list
    seconds: float


def _ss():
    from ..analysis import shield_safety as SS
    return SS


def _adv_current(c: str) -> bool:
    SS = _ss()
    f = SS.OUT / f"advantage-{c}.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("grid") == json.loads(json.dumps(SS.GRID))
    except (OSError, ValueError):
        return False


def _pun_current(a: str, d: str) -> bool:
    SS = _ss()
    p, f = SS.OUT / f"punish-{a}-on-{d}.json", SS.OUT / f"advantage-{a}.json"
    return p.exists() and f.exists() and p.stat().st_mtime > f.stat().st_mtime


def opponents(which: str, char: str) -> list[str]:
    cast = _ss().CAST
    return [c for c in (TOP if which == "top" else cast) if c in cast]


def shield_steps(char: str, which: str = "all") -> list[Step]:
    opps = opponents(which, char)
    m = "ssbm.analysis.shield_safety"
    out = [Step(f"{c}: moves on a shield (advantage table)", m, ["advantage", "--attacker", c, "--workers", WORKERS],
                SEC["advantage"]) for c in dict.fromkeys([char] + opps) if not _adv_current(c)]
    for d in opps:
        for a, b in ((char, d), (d, char)):
            if (a, b) == (d, char) and a == char:
                continue                        # the ditto once
            if not _pun_current(a, b):
                out.append(Step(f"{a} on {b}'s shield: out-of-shield punishes", m,
                                ["punish", "--attacker", a, "--defender", b, "--workers", WORKERS], SEC["punish"]))
    return out


def _episodes() -> dict:
    """Knock-offs per character in the mined episode files (recovery_replays), {} before the first mine."""
    from ..analysis import recovery_lib as RL
    out = {}
    for f in RL.OUT.glob("*-episodes.json"):
        try:
            out[f.name.split("-")[0]] = len(json.loads(f.read_text(encoding="utf-8")).get("episodes", []))
        except (OSError, ValueError):
            pass
    return out


def _sets_with(char: str) -> list[str]:
    from ..replay import corpus as C
    from .. import doctor
    out = []
    for s in doctor.replay_sets():
        if s == "mine":
            continue
        try:
            if any(True for _ in C.games(s, char=char, update=False)):
                out.append(s)
        except Exception:  # noqa: BLE001 - a set that cannot be read is no source
            pass
    return out


def _games_with(char: str, sets: list[str]) -> int:
    from ..replay import corpus as C
    return sum(sum(1 for _ in C.games(s, char=char, update=False)) for s in sets)


def edgeguard_steps(char: str, which: str = "all", stages=None) -> list[Step]:
    from ..analysis import recovery as RV
    from ..analysis import recovery_lib as RL
    from ..analysis import stagegeo
    out = []
    if not stagegeo.GEO_FILE.exists():
        out.append(Step("stage collision lines (platform scenes)", "ssbm.analysis.stagegeo", ["build"], SEC["geometry"]))
    eps = _episodes()
    for v in opponents(which, char):
        firefox = v in RL.FAMILIES
        if not firefox:
            sets = _sets_with(v)
            if not sets or (v in eps and eps[v] < MIN_EPISODES):
                continue
        for st in stages or STAGES:
            sf = RV.STAGE_FILES[st.upper()]
            p = RL.lib_path(v, sf)
            try:
                ok = p.exists() and json.loads(p.read_text(encoding="utf-8")).get("version") == RL.VERSION
            except (OSError, ValueError):
                ok = False
            if ok:
                continue
            if firefox:
                out.append(Step(f"{v} recoveries (Firefox families) on {st}", "ssbm.analysis.recovery_lib",
                                ["build", "--victim", v, "--stage", st, "--workers", WORKERS], SEC["firefox"]))
            else:
                first = v not in eps and not any(s.module.endswith("recovery_replays") and s.args[2] == v for s in out)
                secs = SEC["replay_lib"] + (SEC["mine_per_game"] * _games_with(v, _sets_with(v)) if first else 0)
                out.append(Step(f"{v} recoveries (real ones, from replays) on {st}", "ssbm.analysis.recovery_replays",
                                ["build", "--victim", v, "--stage", st, "--workers", WORKERS, "--sets", ",".join(sets)],
                                secs))
    return out


def similar_note(char: str) -> str:
    """Why the pack `similar` has nothing to build for this character ('' = it has): the edgeguard tool's mode
    `similar` answers only for the attackers it names. The pack used to build an index for any character, which the
    tool then refused."""
    try:
        from ..analysis.mcp_edgeguard import BUILD
    except Exception:  # noqa: BLE001 - a copy without the tool
        return "this copy has no edgeguard tool"
    return "" if char in BUILD else f"real-edgeguard search covers {' and '.join(sorted(BUILD))} only so far"


def similar_steps(char: str) -> list[Step]:
    from ..analysis import eglib as E
    if similar_note(char) or (E.OUT / char / "index" / "meta.json").exists():
        return []
    sets = _sets_with(char)
    if not sets:
        return []
    srcs = ",".join(f"corpus:{s}" for s in sets)
    names = ",".join(f"corpus_{s}".replace("/", "_").replace("\\", "_")[:40] for s in sets)
    n = _games_with(char, sets)
    return [Step(f"{char}'s real edgeguards from {n} games ({', '.join(sets)})", "ssbm.analysis.eglib",
                 ["build", "--attacker", char, "--source", srcs, "--workers", WORKERS], SEC["eglib_per_game"] * n),
            Step(f"{char}'s edgeguard index", "ssbm.analysis.eglib", ["index", "--attacker", char, "--sources", names],
                 SEC["eglib_index"])]


PACKS = {"shield": ("On-shield tables, both directions", shield_steps),
         "edgeguard": ("Edgeguard recovery libraries on the legal stages", edgeguard_steps),
         "similar": ("Real edgeguards from the replay sets (similar situations)", similar_steps)}


def steps(name: str, char: str, which: str = "all", stages=None) -> list[Step]:
    fn = PACKS[name][1]
    if name == "edgeguard":
        return fn(char, which, stages)
    if name == "shield":
        return fn(char, which)
    return fn(char)


def minutes(st: list[Step]) -> int:
    return max(1, round(sum(s.seconds for s in st) / 60)) if st else 0


def run(st: list[Step], runner, say=print) -> int:
    """runner(module, *args) -> exit code (the app's run_module). Stops at the first failing step."""
    for n, s in enumerate(st, 1):
        say(f"[{n}/{len(st)}] {s.label} (about {max(1, round(s.seconds / 60))} min)")
        rc = runner(s.module, *s.args)
        if rc:
            say(f"  that step failed (exit {rc}); the steps done so far are kept, run the pack again to continue")
            return rc
    return 0


def main(argv: list[str]) -> int:
    import argparse
    import subprocess
    ap = argparse.ArgumentParser(prog="python -m ssbm.app packs", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="list", choices=["list", "build"])
    ap.add_argument("name", nargs="?", choices=list(PACKS))
    ap.add_argument("--char", default=None, help="default: main in local.toml, else Pr")
    ap.add_argument("--opponents", default="all", choices=["top", "all"])
    ap.add_argument("--stages", default=None, help="edgeguard: comma list (default all six)")
    a = ap.parse_args(argv)
    if not (config.DECOMP / "src" / "melee" / "ft").exists():
        print("The game data is not set up yet (the decomp and your disc image): run the app's Setup, or "
              "python -m ssbm.doctor setup --sim, first.")
        return 1
    char = a.char or config._local_config().get("main") or "Pr"
    stages = a.stages.split(",") if a.stages else None
    names = [a.name] if a.name else list(PACKS)
    if a.cmd == "list":
        for nm in names:
            st = steps(nm, char, a.opponents, stages)
            none = (similar_note(char) if nm == "similar" else "") or "done"
            print(f"{nm}: {PACKS[nm][0]} for {char}: " + (f"{len(st)} steps, about {minutes(st)} min" if st else none))
            for s in st[:6]:
                print(f"   {s.label}")
            if len(st) > 6:
                print(f"   ... {len(st) - 6} more")
        return 0
    if not a.name:
        ap.error("build needs a pack name")
    st = steps(a.name, char, a.opponents, stages)

    def runner(mod, *args):
        return subprocess.call([sys.executable, "-m", mod, *args], cwd=str(config.REPO))
    return run(st, runner)
