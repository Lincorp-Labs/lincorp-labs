"""Smoke test for the melee MCP tools (ssbm.mcp): every tool once, checked against known facts, plus the stdio protocol.

    python scripts/mcp_smoke.py            # ~70 s (sim engines, a public-replay scan)
    python scripts/mcp_smoke.py --strict   # a skipped check counts as a failure (for a checkout that has everything)

A check whose data or engine this checkout does not have yet is skipped, with the reason and the fix
(`python -m ssbm.doctor` shows the whole setup). Every check that can run must pass.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ssbm import doctor  # noqa: E402
from ssbm.mcp import tools as T  # noqa: E402

fails, skips, passed = [], [], []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({info})" if info and not cond else ""))
    (passed if cond else fails).append(name)


def group(name, missing, fn):
    """Run fn (a few checks) unless something it needs is missing; a tool that raises fails the group, not the run."""
    if missing:
        print(f"skip {name}: {missing}")
        skips.append(name)
        return
    try:
        fn()
    except Exception as e:  # noqa: BLE001 - reported as the failure
        check(name, False, f"{type(e).__name__}: {e}")


def _live(c, section="moves"):
    f = T.DATA / "gt" / "live" / f"{c}.json"
    if not (T.DATA / "gt" / "fighters" / f"{c}.json").exists():
        return f"no data/gt/fighters/{c}.json -> python -m ssbm.doctor setup"
    if not f.exists() or section not in json.loads(f.read_text(encoding="utf-8")):
        return (f"data/gt/live/{c}.json has no {section} yet -> python -m ssbm.gt.live --only {c} "
                "--sections moves,landing,throws,ledge (needs an engine)")
    return ""


def frame_data():
    fd = T.call("frame_data", {"char": "sheik", "move": "jab"})
    check("frame_data Sheik jab first active 2", fd["move_data"]["first_active"] == 2, fd)
    fx = T.call("frame_data", {"char": "Fox", "move": "shine"})
    check("frame_data Fox shine active frame 1", fx["move_data"]["first_active"] == 1, fx)


def landing():
    check("frame_data nair landing lag", T.call("frame_data", {"char": "Fx", "move": "nair"})["landing"]["lag"]["lag"] > 0)


def states():
    st = T.call("states", {"char": "Sk", "query": "GuardSetOff"})["states"]
    check("states GuardSetOff", list(st.values()) == ["GuardSetOff"], st)


def lookup(title):
    lk = T.call("lookup", {"query": title})["results"]
    check("lookup finds a NOTES section by its title", lk and lk[0]["title"] == title, lk[:1])


def shield():
    sh = T.call("shield", {"attacker": "Fc", "defender": "Sk", "move": "nair"})
    check("shield Falco nair on Sheik", sh["moves"] and sh["punish"], sh)


def replays():
    rs = T.call("replay_sets", {})
    check("replay sets cached", rs.get("public", {}).get("games", 0) > 500, rs)
    q = T.call("replay_query", {"set": "public", "char": "Sk", "vs": "Fx", "event": {"who": "opp", "enters": ["AttackAirN"]},
                                "where": [{"who": "me", "field": "dist", "op": "<", "value": 25, "at": 0}],
                                "measure": {"out": {"race": True, "within": 40}}, "examples": 1})["public"]
    out = q["overall"]["out"]
    check("replay_query Fox nair near Sheik: she is hit first more often than Fox",
          int(out.get("me hit", "0").split()[0]) > int(out.get("opp hit", "0").split()[0]), out)
    cq = T.call("replay_query", {"set": "public", "char": "Sk", "vs": "Fx", "event": {"who": "opp", "enters": ["AttackAirN"]},
                                 "where": [{"who": "me", "field": "dist", "op": "<", "value": 25, "at": 0}],
                                 "measure": {"out": {"race": True, "within": 40}, "dist": {"field": "dist", "at": 0},
                                             "sheik_state": {"who": "me", "state_at": 0}},
                                 "coach": {"outcome": "out", "drop": ["neither"], "show": "opp hit"}})["public"]
    check("replay_query coach: neither dropped, demo is a show event with a clock, counter differs",
          "neither" in cq["dropped"] and "neither" not in cq["outcomes"] and cq["demo"]["out"] == "opp hit"
          and cq["demo"]["_clock"] and cq["counter"]["out"] != "opp hit", cq)


def replays_any(name):
    """Any cached set (a new PC has only what it fetched, e.g. a ranked set): the tools answer on it at all."""
    rs = T.call("replay_sets", {})
    check(f"replay set {name} cached", rs.get(name, {}).get("games", 0) > 0, rs)
    q = T.call("replay_query", {"set": name, "event": {"who": "opp", "hit": True},
                                "measure": {"out": {"race": True, "within": 40}}, "examples": 0})[name]
    out = q["overall"]["out"]
    check("replay_query counts hits and their outcomes", q["overall"]["n"] > 0 and "opp hit" in out, out)


def engine(eng):
    """eng: {} for the default backend, {"backend": "dolphin"} where only Dolphin is set up (same game, same frames)."""
    e = T.call("engine_scene", {"chars": ["Sk", "Fx"], "place": [{"x": 0}, {"x": "$b"}], "vary": {"b": [10, 30]},
                                "inputs": [[{"hold": {"A": True}}], []], "frames": 25, **eng})["runs"]
    check("engine_scene Sheik jab hits at 10 on frame 2", e[0]["p2"]["damaged_at"] == [2], e[0])
    check("engine_scene Sheik jab misses at 30", e[1]["p2"]["damaged_at"] == [], e[1])
    c = T.call("engine_scene", {"chars": ["Sk", "Fx"], "place": [{"x": 0}, {"x": "$b"}],
                                "vary": {"b": list(range(6, 32, 2))}, "inputs": [[{"hold": {"A": True}}], []],
                                "frames": 25, "watch": {"hit": ["p2", "percent", ">", 0]},
                                "coach": {"outcomes": {"hit": "hit"}}, **eng})["coach"]
    check("engine_scene coach: whiffs dropped as not real, demo inside the hit range",
          c["dropped"].get("no exchange: no outcome fired", 0) > 0 and c["demo"]["neighbours_that_also_work"] == "100%"
          and c["demo"]["vars"]["b"] < max(c["works_region"]["b"]), c)
    k = T.call("engine_scene", {"chars": ["Sk", "Fx"], "place": [{"x": -8, "state": "crouch"}, {"x": 8}],
                                "inputs": [[{"hold": {"StickY": -1}, "until": [["self", "hitlag", ">", 0]], "max": 60},
                                            {"hold": {"StickY": -1}, "frames": "$k"}, {"hold": {"Z": True}},
                                            {"hold": {}, "frames": 40}],
                                           [{"hold": {"A": True}}, {"hold": {}, "frames": 60}]],
                                "frames": 70, "earliest": {"param": "k", "range": [0, 30],
                                                           "ok": ["p2", "motion", "in", ["Capture*"]]}, **eng})["runs"][0]
    check("engine_scene earliest crouch-cancel grab after Fox jab", k["k"] is not None and "Catch" in k["p1"]["seq"], k)


def ledgedash(eng):
    """Puff on Battlefield: 9 GALINT, airdodge 8 frames after a jump on the frame after the drop (measured 2026-12-04)."""
    r = T.call("ledgedash", {"char": "puff", "stages": ["BF"], **eng})
    b = r["detail"]["BF"]["fall"]
    check("ledgedash Puff BF 9 GALINT (jump 1 after the drop, airdodge 8 after the jump)",
          b["galint"] == 9 and b["best"]["jump_after_drop"] == 1 and b["best"]["airdodge_after_jump"] == 8, b)


def main(argv=None):  # the guard matters: replay scans use a spawn process pool that re-imports this file
    strict = "--strict" in (sys.argv[1:] if argv is None else argv)
    items = doctor.check()
    rd = doctor.ready(items)                      # stage -> "" when usable, else what is missing and its fix
    decomp = next((f"{i.detail} -> {i.fix}" for i in items if i.name == "decomp" and not i.ok), "")
    try:
        group("frame_data (2 checks)", _live("Sk") or _live("Fx"), frame_data)
        group("frame_data nair landing lag", _live("Fx", "landing"), landing)
        group("states GuardSetOff", decomp, states)
        notes = "".join((T.ROOT / n).read_text(encoding="utf-8") for n in T.NOTES_FILES if (T.ROOT / n).exists())
        title = next((ln[3:] for ln in notes.splitlines() if ln.startswith("## ") and not ln.startswith("## Index")), "")
        group("lookup", "" if title else "NOTES.md has no sections yet", lambda: lookup(title))
        base = T.DATA / "analysis" / "shield"
        group("shield Falco nair on Sheik", "" if (base / "advantage-Fc.json").exists() and (base / "punish-Fc-on-Sk.json").exists()
              else "data/analysis/shield (the on-shield tables) is not in this checkout", shield)
        cached = {k: v for k, v in doctor.replay_sets().items() if k != "mine" and v}
        if "public" in cached:
            group("replay_sets / replay_query (3 checks)", decomp, replays)
        else:                                    # the smallest other set: these checks are about the tools, not the set
            small = min(cached, key=cached.get) if cached else None
            group("replay_sets / replay_query (2 checks)", decomp or ("" if small else
                  "no replay set in the frame cache -> python -m ssbm.replay.ranked fetch MARTH master-master --max 50 "
                  "--build"), lambda: replays_any(small))
        backend = next((b for b in ("sim", "dolphin") if not rd[b]), None)
        if backend:
            print(f"     engine checks on {backend}")
        group("engine_scene (4 checks)", "" if backend else "no engine set up: " + rd["dolphin"],
              lambda: engine({} if backend == T.default_backend() else {"backend": backend}))
        group("ledgedash (1 check, ~40 s)", "" if backend else "no engine set up: " + rd["dolphin"],
              lambda: ledgedash({} if backend == T.default_backend() else {"backend": backend}))
        for name in T.PRIVATE_TOOL_MODULES:       # optional plugin modules (ssbm/<pkg>/mcp_*.py) bring their own checks
            mod = __import__(name, fromlist=["smoke"])
            if hasattr(mod, "smoke"):        # SMOKE_NEEDS: doctor stages its smoke cannot run without ("sim", ...)
                need = next((f"{n} not set up: {rd[n]}" for n in getattr(mod, "SMOKE_NEEDS", ()) if rd.get(n)), "")
                group(f"{name} smoke", need, lambda m=mod: m.smoke(check))
    finally:
        T.close_engines()

    # the protocol itself needs no data; the call goes to a tool this checkout can answer
    call = {"name": "replay_sets", "arguments": {}} if decomp else {"name": "states", "arguments": {"char": "Fx", "query": "Catch"}}
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": call}]
    p = subprocess.run([sys.executable, "-m", "ssbm.mcp.server"], input="\n".join(json.dumps(m) for m in msgs) + "\n",
                       capture_output=True, text=True, cwd=ROOT, timeout=120)
    resp = [json.loads(line) for line in p.stdout.splitlines() if line.strip()]
    check("stdio: three replies, nothing else on stdout", [r["id"] for r in resp] == [1, 2, 3], p.stdout[:300])
    check("stdio: tools listed", len(resp) > 1 and len(resp[1]["result"]["tools"]) == len(T.TOOLS))
    check(f"stdio: call answered ({call['name']})", len(resp) > 2 and not resp[2]["result"].get("isError"),
          resp[2]["result"] if len(resp) > 2 else "")
    if fails or (strict and skips):
        print(f"\n{len(fails)} failed" + (f", {len(skips)} skipped (--strict)" if strict and skips else ""))
        return 1
    print("\nall passed" if not skips else f"\n{len(passed)} passed, {len(skips)} skipped for missing setup, none failed "
                                           "(python -m ssbm.doctor shows what to set up)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
