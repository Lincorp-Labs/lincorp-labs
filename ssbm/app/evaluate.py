"""How well questions are routed, measured on questions the seed library has never seen.

    python -m ssbm.app eval                              # the held-out test set
    python -m ssbm.app eval --set dev --show             # the tuning set, every miss printed
    python -m ssbm.app eval --set puff-dev | --set puff-test    # the Jigglypuff-focused question set (tune / report)

Sets: test = evalset.json (160 questions written by someone who never saw the seeds; never tuned on), dev =
devset.json (the questions the seeds and rules were tuned on). A routing counts as exact when the intent and every
slot equal the gold call (ssbm.app.intents.canon: defaults applied; the notes query is the question's own words by
rule, so for lookup only the choice of intent is scored). "intent" counts the right intent with any slots.
"""
from __future__ import annotations

import json
import statistics as st
import time
from collections import defaultdict
from pathlib import Path

from . import intents as I
from . import nlu

HERE = Path(__file__).resolve().parent
SETS = ["public", "mine"]            # the replay sets assumed while scoring (the default set is "public")
FILES = {"test": "evalset.json", "dev": "devset.json", "puff-test": "evalset_puff.json", "puff-dev": "devset_puff.json"}
MAIN = "Pr"                          # the main character assumed while scoring ("I", "my", ownerless moves)


def run(which: str = "test", show: bool = False, out: Path | None = None) -> dict:
    items = json.loads((HERE / FILES[which]).read_text(encoding="utf-8"))
    nlu.set_main(MAIN)
    rows, ms = [], []
    per = defaultdict(lambda: [0, 0, 0])
    for it in items:
        gold = I.canon(it["intent"], it["args"], it["q"], SETS)
        t0 = time.time()
        try:
            r = nlu.route(it["q"], SETS)
            got = I.canon(r.intent, r.args, it["q"], SETS)
        except Exception as e:  # noqa: BLE001 - a routing that cannot be expanded is a wrong routing
            got = {"intent": getattr(locals().get("r"), "intent", None), "error": f"{type(e).__name__}: {e}"}
        ms.append(1000 * (time.time() - t0))
        ok, ok_i = got == gold, got.get("intent") == gold["intent"]
        p = per[it["intent"]]
        p[0] += 1
        p[1] += ok_i
        p[2] += ok
        rows.append({"q": it["q"], "gold": gold, "got": got, "exact": ok, "intent_ok": ok_i,
                     "hard": bool(it.get("hard"))})
        if show and not ok:
            print(f"MISS  {it['q']}\n      gold {json.dumps(gold)}\n      got  {json.dumps(got)}")
    n = len(rows)
    hard = [r for r in rows if r["hard"]]
    res = {"set": which, "n": n,
           "exact": sum(r["exact"] for r in rows) / n, "intent": sum(r["intent_ok"] for r in rows) / n,
           "exact_hard": (sum(r["exact"] for r in hard) / len(hard)) if hard else None, "n_hard": len(hard),
           "ms_median": st.median(ms), "ms_p90": sorted(ms)[int(0.9 * (n - 1))],
           "per_intent": {k: {"n": v[0], "intent": v[1], "exact": v[2]} for k, v in sorted(per.items())}}
    if out:
        out.write_text(json.dumps({"summary": res, "rows": rows}, indent=1), encoding="utf-8")
    return res


def report(res: dict) -> str:
    lines = [f"{res['set']} set, {res['n']} questions",
             f"  exact call (intent + every slot): {100 * res['exact']:.1f}%",
             f"  right intent:                     {100 * res['intent']:.1f}%"]
    if res["exact_hard"] is not None:
        lines.append(f"  exact on the {res['n_hard']} marked hard:      {100 * res['exact_hard']:.1f}%")
    lines.append(f"  time per question: median {res['ms_median']:.0f} ms, 90th percentile {res['ms_p90']:.0f} ms")
    lines.append("  per intent (exact / n): " + ", ".join(f"{k} {v['exact']}/{v['n']}" for k, v in res["per_intent"].items()))
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m ssbm.app eval", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set", default="test", choices=list(FILES))
    ap.add_argument("--show", action="store_true", help="print every miss")
    ap.add_argument("--out", type=Path, help="write every row as JSON")
    a = ap.parse_args(argv)
    res = run(a.set, a.show, a.out)
    print(report(res))
    return 0
