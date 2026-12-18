"""Edgeguards from the recovery library: "test this move against these recoveries", with the timing worked out.

Purpose: testing a move against a family of recoveries (e.g. Peach down tilt against Fox's Firefox angles) with the
scenarios ready, coordinates and frame inputs included, and the press timing worked out.

  windows   no engine: the move's hitboxes frame by frame (ssbm.analysis.reach.envelope, measured once per attacker
            from a standing Wait) placed at the attacker's spot, against the recovery's stored hurt capsules
            (ssbm.analysis.recovery_lib), for every press frame t: the closest approach (units, less both radii).
            The presses within `margin` are where the move can meet that recovery; the engine decides each one.
  test      the engine (sim): every library scenario selected, at each percent, the presses from windows; one run
            per press with both fighters as step programs (the victim's up-B from the library, the attacker waiting
            t frames then the move). A hit goes through ssbm.analysis.recovery.after_hit for every DI (each DI held
            through hitlag, then every tumble plan); "KO" = no DI and no plan gets back. Results are stored per
            scenario, percent and spacing and reused (data/analysis/edgeguard/).
  show      the stored results by family and recovery detail: how many recoveries the move hits, and KOs at each %.

Moves are named as in the follow-up lists ("down tilt", "forward smash", "sh nair", "fh fair late",
"grab", "down smash +4", ...). Peach's forward smash item: "forward smash:racket" (ssbm.mech.peach_items: the item
forced on the press frame; its hitbox timing is taken from the plain forward smash's envelope).

    python -m ssbm.analysis.edgeguard windows --attacker Pe --move "down tilt" --vs Fx --id Fx/low-wall/x2_y-80_a90
    python -m ssbm.analysis.edgeguard test --attacker Pe --move "forward smash:racket" --vs Fx [--family low-wall]
        [--outcome ledge] [--percents 40,70,100] [--dx 2] [--per-family 12] [--workers 6]
    python -m ssbm.analysis.edgeguard show --attacker Pe --move "forward smash:racket" --vs Fx [--dx 2]
    python -m ssbm.analysis.edgeguard best --attacker Pe --move "forward smash:racket" --vs Fx --dxs 0,2,5,10,15,20
        (per recovery, covered if any spacing covers it, and which spacings do)
"""
from __future__ import annotations

import argparse
import json
import queue
import threading
import time
from collections import defaultdict

from ..config import DATA
from ..engine import layout as L
from ..engine.pad import stick
from . import recovery as RV
from . import recovery_lib as RL

OUT = DATA / "analysis" / "edgeguard"
MARGIN = 6.0                    # units: a press whose hitboxes come this close (less radii) is tried in the engine


def dis(toward: float) -> dict[str, dict]:
    """The eight DIs (directions relative to the stage: toward = stick x toward it) plus none."""
    t = toward
    return {"none": {}, "in": stick(t, 0), "out": stick(-t, 0), "up": stick(0, 1), "down": stick(0, -1),
            "up-in": stick(0.71 * t, 0.71), "up-out": stick(-0.71 * t, 0.71), "down-in": stick(0.71 * t, -0.71),
            "down-out": stick(-0.71 * t, -0.71)}


def parse_move(move: str) -> tuple[str, str | None]:
    name, _, item = move.partition(":")
    return name.strip(), (item.strip() or None)


def move_steps(move: str) -> list[dict]:
    """The move's steps from a standing Wait, toward the victim (combo.follow_ups)."""
    from ..engine import followups as FU      # the follow-up search's standing follow-ups
    name, _ = parse_move(move)
    fu = dict(FU.follow_ups(1.0, True))
    if name not in fu:
        raise KeyError(f"unknown move {name!r}; e.g. {sorted(fu)[:12]}")
    return fu[name]


def windows(entry: dict, attacker: str, move: str, attacker_dx: float, margin: float = MARGIN,
            ledge_x: float = 0.0) -> list[tuple[int, float]]:
    """[(press frame t, gap)] for every t where the move's hitboxes come within `margin` of the recovery's hurt
    capsules (frames t+j against the victim on frames t+j +-1), sorted by t. No engine (both are stored)."""
    from ..engine import followups as FU      # the follow-up search's standing follow-ups
    from .reach import envelope, min_gaps
    name, _ = parse_move(move)
    env = envelope(attacker, FU.follow_ups)
    frames = env.get(f"{name}|1")
    if not frames:
        raise KeyError(f"{attacker} {name}: no hitbox envelope (projectile or edge move?)")
    hurt = {int(j): [((a, b), (c, d), r) for a, b, c, d, r in caps] for j, caps in entry["hurt"].items()}
    if not hurt:
        return []
    x0 = -attacker_dx
    samples = []
    last = max(hurt)
    for t in range(0, last + 1):
        for j, hbs in frames:
            if t + j > last + 1:
                break
            for px, py, cx, cy, r in hbs:
                samples.append((t, t + j, x0 + px, py, x0 + cx, cy, r))
    got = min_gaps(samples, hurt, 1)
    return sorted((t, round(g, 2)) for t, g in got.items() if g is not None and g <= margin)


def spread(ws: list[tuple[int, float]], k: int) -> list[tuple[int, float]]:
    """At most k presses: the closest one plus evenly spread others (by t)."""
    if len(ws) <= k:
        return ws
    best = min(ws, key=lambda w: w[1])
    step = (len(ws) - 1) / (k - 1)
    pick = {ws[round(i * step)] for i in range(k - 1)} | {best}
    return sorted(pick)


def _where(stage_file: str = "GrNLa.dat", start: dict | None = None) -> str:
    """The file-name suffix of a stage other than Final Destination and an attacker start other than standing."""
    st = stage_file.removesuffix(".dat")
    k = (start or {}).get("kind", "stage")
    tail = "" if st == "GrNLa" else f"-{st}"
    if k == "ledge":
        tail += "-ledge"
    elif k == "air":
        tail += f"-air{float(start.get('dx', 15)):g}_{float(start.get('y', 10)):g}_f{int(start.get('facing', -1))}"
    return tail


def _path(attacker: str, move: str, victim: str, dx: float, stage_file: str = "GrNLa.dat", start: dict | None = None):
    slug = move.replace(" ", "_").replace(":", "-")
    return OUT / f"{attacker}-{slug}-vs-{victim}-dx{dx:g}{_where(stage_file, start)}.json"


def load_results(attacker: str, move: str, victim: str, dx: float, stage_file: str = "GrNLa.dat",
                 start: dict | None = None) -> dict:
    p = _path(attacker, move, victim, dx, stage_file, start)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"cells": {}}


def _merge_save(path, store: dict) -> None:
    """Write `store` merged into what the file holds now: several processes may run the same move and spacing (a
    spacing sweep beside a family run did, 2026-11-09, and the later save dropped the other's cells). A lock file
    keeps the read-merge-write whole; the write goes through a temporary file."""
    import os
    OUT.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(".lock")
    for _ in range(600):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            time.sleep(0.1)
    else:
        raise RuntimeError(f"{lock} held for a minute: remove it if no run is saving")
    try:
        if path.exists():
            cur = json.loads(path.read_text(encoding="utf-8"))
            cur["cells"].update(store["cells"])
            store["cells"] = cur["cells"]
            store.update({k: v for k, v in cur.items() if k != "cells" and k not in store})
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(store), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        os.close(fd)
        os.remove(lock)


def test(attacker: str, move: str, victim: str, family=None, outcome=None, percents=(40.0, 70.0, 100.0),
         attacker_dx: float = 2.0, workers: int = 6, per_family: int | None = None, margin: float = MARGIN,
         max_presses: int = 8, ids: list[str] | None = None, progress=print, press_frames: list[int] | None = None,
         save_results: bool = True, stage_file: str = "GrNLa.dat", start: dict | None = None,
         steps: list[dict] | None = None, windows_fn=None) -> dict:
    """Run the move against the selected library recoveries (see the module docstring); returns the stored map.
    press_frames: these presses instead of the windows (e.g. "on frame 64"); such a run is not stored unless
    save_results. stage_file: the library and runs on that stage (each stage its own library). start: the attacker's
    start (recovery_lib.Library.scenario: standing, on the ledge, in the air). steps / windows_fn: the move's program
    and its press windows (windows_fn(entry) -> [(t, gap)]) when `move` is not a combo.follow_ups name (programs from
    the ledge or the air: ssbm.analysis.eg_moves); `move` then only names the stored file."""
    from ..engine.pool import EnginePool, resolve_steps
    from ..mech import peach_items as PI
    lib = RL.load(victim, stage_file=stage_file)
    sel = lib.select(family=family, outcome=outcome, ids=ids)
    if per_family:
        by = defaultdict(list)
        for s in sel:
            by[s["family"]].append(s)
        sel = [v[round(i * (len(v) - 1) / max(1, per_family - 1))] for v in by.values()
               for i in range(min(per_family, len(v)))]
        sel = list({s["id"]: s for s in sel}.values())
    name, item = parse_move(move)
    steps = steps if steps is not None else move_steps(move)
    st = RV.stage(lib.data["stage"])
    side = lib.data["side"]
    D = dis(st.toward(side))
    path = _path(attacker, move, victim, attacker_dx, stage_file, start)
    store = load_results(attacker, move, victim, attacker_dx, stage_file, start)
    lock = threading.Lock()
    jobs = queue.Queue()
    for s in sel:
        ws = ([(t, None) for t in press_frames] if press_frames else
              spread(windows_fn(s) if windows_fn else windows(s, attacker, move, attacker_dx, margin), max_presses))
        for p in percents:
            key = f"{s['id']}@{p:g}"
            if press_frames or key not in store["cells"]:
                jobs.put((s, p, ws))
    n = jobs.qsize()
    progress(f"{attacker} {move} vs {victim}: {len(sel)} recoveries, {n} cells to run")
    t0 = time.time()
    if not n:
        return store

    if press_frames and not save_results:
        store = {"cells": {}}

    def save() -> None:
        if press_frames and not save_results:
            return
        _merge_save(path, store)

    errs: list = []
    with EnginePool(lib.scenario(sel[0], attacker, attacker_dx, percents[0], start), workers, backend="sim") as pool:
        def work(eng) -> None:
            try:
                _work(eng)
            except BaseException as e:  # noqa: BLE001 - raised below: an engine's failure is not a finished run
                errs.append(e)

        def _work(eng) -> None:
            while True:
                try:
                    s, p, ws = jobs.get_nowait()
                except queue.Empty:
                    return
                eng.load("boot")
                pool._apply(eng, lib.scenario(s, attacker, attacker_dx, p, start))
                ap, vp = eng.fighter_ptrs()[:2]
                # the victim's inputs: an up-B press then the aim held (Firefox library), or every frame's pad (a
                # replay-built library: "seq")
                seq = s.get("seq")
                first, hold = (s["pads"]["first"], s["pads"]["hold"]) if not seq else (seq[0], None)
                watch = [("f32", ap + L.fighter_offset("x1830_percent"))]
                presses = []
                for t, gap in ws:
                    res = {"t": t, "gap": gap}
                    vpad = hold if not seq else seq                # what the victim holds from the run's start
                    if item:
                        eng.load("root")
                        vin = [seq[i] if i < len(seq) else {} for i in range(t + 1)] if seq else [first] + [hold] * t
                        if t:
                            eng.run([{1: p_} for p_ in vin[:t]])
                        seed = PI.press(eng, ap, item, {"CStickX": 1.0}, port=0, other_pads={1: vin[t]})
                        if seed is None:
                            res["result"] = "beaten"
                            presses.append(res)
                            continue
                        eng.save("_hit")
                        run = dict(slot="_hit", prefix=None, other_steps=[{"pad": {}, "frames": 400}])
                        vpad = hold if not seq else seq[t + 1:]
                    else:
                        # the move's steps name fields symbolically (["self", "motion", ...]): resolved to this
                        # engine's addresses, as the follow-up search does
                        mv = resolve_steps([ap, vp], steps, 0, 1)
                        run = dict(slot="root", prefix=None if seq else [{"pad": first, "frames": 1}],
                                   other_steps=[{"pad": {}, "frames": t}] + mv if t else mv)
                    by_di = {}
                    for dname, di in D.items():
                        # the horizon counts from the run's start: a late press (a slow Jigglypuff recovery is hit
                        # 150+ frames in) still leaves the victim 300 frames to get back
                        r = RV.after_hit(eng, run["slot"], 1, vp, victim, vpad, di, st, side, horizon=max(320, t + 300), other=0,
                                         other_steps=run["other_steps"], prefix=run["prefix"], watch=watch)
                        if r["end"] == "no hit":
                            res["result"] = "beaten" if r["watch"][0] > 0 else "whiff"
                            res["victim_end"] = r["outcome"]
                            break
                        by_di[dname] = {k: r.get(k) for k in ("end", "frames", "plan", "immediate", "plans_tried")}
                        if r["watch"][0] > 0:
                            by_di[dname]["traded"] = True
                    if item:
                        eng.drop("_hit")
                    if by_di:
                        # a hit needs the victim in hitlag in a damage state: the 1% magnifier ticks a victim takes
                        # off screen are not hits (the first edgeguard study's scan counted them, 2026-11-09)
                        alive = [d for d, v in by_di.items() if v["end"] in ("ledge", "stage")]
                        traded = any(v.get("traded") for v in by_di.values())
                        res.update({"result": "trade" if traded else "hit", "by_di": by_di, "survives_with": alive,
                                    "ko": not alive})
                    presses.append(res)
                cell = {"family": s["family"], "detail": s["detail"], "outcome": s["outcome"], "percent": p,
                        "presses": presses, "hit": any(x["result"] in ("hit", "trade") for x in presses),
                        "ko": any(x.get("ko") for x in presses)}
                with lock:
                    store["cells"][f"{s['id']}@{p:g}"] = cell
                    if len(store["cells"]) % 20 == 0:
                        save()
        ths = [threading.Thread(target=work, args=(e,)) for e in pool.engines]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
    store.update({"attacker": attacker, "move": move, "victim": victim, "dx": attacker_dx, "margin": margin})
    save()
    if errs:
        # until 2026-12-18 an engine's failure ended its thread alone and the run reported itself done; the cells
        # finished before it are whole and kept (saved above), the rest are missing and a rerun fills them in
        raise RuntimeError(f"{len(errs)} of {len(ths)} engines failed; {len(store['cells'])} cells stored, rerun to "
                           f"fill in the rest") from errs[0]
    progress(f"-> {path} ({time.time() - t0:.0f}s)")
    return store


def show(attacker: str, move: str, victim: str, dx: float) -> None:
    d = load_results(attacker, move, victim, dx)
    tab = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    for key, c in d["cells"].items():
        row = tab[(c["family"], c["detail"])][c["percent"]]
        row[0] += 1
        row[1] += c["hit"]
        row[2] += c["ko"]
    pcts = sorted({c["percent"] for c in d["cells"].values()})
    print(f"{attacker} {move} vs {victim}, attacker {dx:g} units from the ledge: recoveries hit / KO'd of n, by percent")
    print(f"  {'family / detail':34}" + "".join(f"{p:>14g}%" for p in pcts))
    for (fam, det), byp in sorted(tab.items()):
        print(f"  {fam + ' / ' + det:34}" + "".join(
            f"{f'{byp[p][1]}/{byp[p][2]} of {byp[p][0]}':>15}" if p in byp else f"{'-':>15}" for p in pcts))


def best(attacker: str, move: str, victim: str, dxs: list[float]) -> None:
    """Across spacings: per family / detail and percent, the recoveries some spacing hits / KOs, and the spacings
    that do it (a recovery counts once: covered if any stored spacing covers it)."""
    cells = defaultdict(dict)                            # (scenario id, percent) -> {dx: cell}
    for dx in dxs:
        for key, c in load_results(attacker, move, victim, dx)["cells"].items():
            cells[key][dx] = c
    tab = defaultdict(lambda: defaultdict(lambda: {"n": 0, "hit": 0, "ko": 0, "ko_dx": defaultdict(int)}))
    for key, by in cells.items():
        if len(by) < len(dxs):
            continue                                     # not run at every spacing yet
        c0 = next(iter(by.values()))
        r = tab[(c0["family"], c0["detail"])][c0["percent"]]
        r["n"] += 1
        r["hit"] += any(c["hit"] for c in by.values())
        if any(c["ko"] for c in by.values()):
            r["ko"] += 1
            for dx, c in by.items():
                if c["ko"]:
                    r["ko_dx"][dx] += 1
    pcts = sorted({p for byp in tab.values() for p in byp})
    print(f"{attacker} {move} vs {victim}, best of spacings {', '.join(f'{d:g}' for d in dxs)}: hit / KO'd of n "
          f"[spacings that KO: count]")
    for (fam, det), byp in sorted(tab.items()):
        print(f"  {fam + ' / ' + det:30}" + "  ".join(
            f"{p:g}%: {byp[p]['hit']}/{byp[p]['ko']} of {byp[p]['n']}"
            + (f" [{', '.join(f'{d:g}:{k}' for d, k in sorted(byp[p]['ko_dx'].items()))}]" if byp[p]['ko_dx'] else "")
            for p in pcts if p in byp))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["windows", "test", "show", "best"])
    ap.add_argument("--attacker", default="Pe")
    ap.add_argument("--move", required=True)
    ap.add_argument("--vs", default="Fx")
    ap.add_argument("--id", default=None)
    ap.add_argument("--family", default=None)
    ap.add_argument("--outcome", default=None)
    ap.add_argument("--percents", default="40,70,100")
    ap.add_argument("--dx", type=float, default=2.0)
    ap.add_argument("--dxs", default="0,2,5,10,15,20", help="best: the spacings to combine")
    ap.add_argument("--per-family", type=int, default=None)
    ap.add_argument("--margin", type=float, default=MARGIN)
    ap.add_argument("--max-presses", type=int, default=8)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    if a.cmd == "windows":
        lib = RL.load(a.vs, build_if_missing=False)
        for s in ([lib.get(a.id)] if a.id else lib.select(family=a.family, outcome=a.outcome)[:20]):
            ws = windows(s, a.attacker, a.move, a.dx, a.margin)
            print(f"{s['id']:34} {s['detail']:12} t={s['t']}  presses {ws[:1] and (ws[0][0], ws[-1][0])} "
                  f"({len(ws)}), closest {min(ws, key=lambda w: w[1]) if ws else None}")
    elif a.cmd == "test":
        test(a.attacker, a.move, a.vs, a.family.split(",") if a.family else None,
             a.outcome.split(",") if a.outcome else None, [float(p) for p in a.percents.split(",")], a.dx, a.workers,
             a.per_family, a.margin, a.max_presses, [a.id] if a.id else None)
        show(a.attacker, a.move, a.vs, a.dx)
    elif a.cmd == "best":
        best(a.attacker, a.move, a.vs, [float(v) for v in a.dxs.split(",")])
    else:
        show(a.attacker, a.move, a.vs, a.dx)


if __name__ == "__main__":
    main()
