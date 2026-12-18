---
name: melee-question
description: Use FIRST whenever the user asks about a specific Super Smash Bros. Melee situation or mechanic in this repo and wants an answer back, from the engine, from replays, or both. Triggers include "what happens if", "can X beat / punish / escape Y", "how many frames", "is X safe on shield", "does X hit / trade / reach", "earliest I can act after", "how often do players do X", "what do top players do here", "best ledgedash on this stage", "is this edgeguard true", a pasted tip to verify, or a follow-up tweak of an earlier scenario. It is the fast path, the melee MCP tools (lookup, frame_data, shield, states, replay_sets, replay_query, engine_scene, ledgedash, exchange, edgeguard, tightness, shield_episodes, ledgedash_review), with the Python APIs under them (ssbm.replay.corpus, ssbm.engine.quick) only when a tool cannot express it. NOT for changing the tools themselves, setting the repo up (docs/SETUP.md), or long studies the user asked to be run as such.
---

# Answering A Melee Question Fast

The tools below answer most situation questions in seconds to a few minutes. Use them before reading other code or
writing a script. Lead the final message with the number or the verdict, then say how it was measured (engine or
replays, which backend, sample size), in player terms: the line a player would actually go for, not grid cell counts.

## 0. Is The Repo Ready?

`python -m ssbm.doctor` lists what works on this PC and the exact fix for each missing piece (it changes nothing).
What each tool needs:

| Needs | Tools | Set up with |
|---|---|---|
| ground truth from the user's own disc image (`data/gt`) | `states` | `python -m ssbm.doctor setup --iso PATH` |
| measured frame data (`data/gt/live`) | `frame_data` | `python -m ssbm.gt.live --sections moves,landing,throws,ledge --workers 4 [--only Fx]`; specials: `python -m ssbm.gt.live_specials` with `SSBM_ENGINE=dolphin` |
| an engine: the sim (fast) or Felk's Dolphin | `engine_scene`, `exchange`, `edgeguard`, `ledgedash`, `tightness` | `python -m ssbm.doctor setup --sim` or `--dolphin` |
| on-shield tables | `shield` | `python -m ssbm.app packs build shield --char Fx` |
| recovery libraries | `edgeguard` (mode test / similar) | `python -m ssbm.app packs build edgeguard` / `similar` |
| replay sets in the frame cache | `replay_sets`, `replay_query`, `shield_episodes`, `ledgedash_review` | see section 2 |

If a tool answers with a setup gap, say which step is missing and how long it takes; do not work around it with a
hand-written measurement.

## 1. The Tools

MCP server `melee` (`.mcp.json`). The same functions from a shell: `python -m ssbm.mcp call NAME '{...}'`, and
`python -m ssbm.mcp list NAME` for one tool's arguments and full description. Read that description before the first
call of a tool in a session: it lists the accepted values and the traps.

| Tool | For |
|---|---|
| `lookup` | findings already written down (NOTES.md, docs/FINDINGS.md): always first |
| `frame_data` | engine-measured move data: first active frame, actionable frame, hitboxes, landing lag, throws, ledge, specials |
| `shield` | on-shield advantage and the out-of-shield punishes, from the tables built on this PC |
| `states` | action state names and ids for a character |
| `replay_sets`, `replay_query` | which sets are cached; count and measure a situation over real games, `compare` two sets |
| `engine_scene` | place two fighters, script both, read the frames; `vary`, `earliest`, `race`, `coach` in one call |
| `ledgedash` | best GALINT per stage by ledge grab or ECB bottom, the inputs, and how forgiving they are |
| `exchange` | a move against shield, powershield, crouch cancel, standing or DI at any spacing, stage or platform |
| `edgeguard` | a move against recoveries per percent and DI; mode `similar` finds the nearest real edgeguards |
| `tightness` | how frame tight an action is, and the chance a human hits it |
| `shield_episodes` | every hit on a shield in a set: the way out, the delay, who got hit first after; compare sets |
| `ledgedash_review` | real ledgedashes in a replay set: GALINT, consistency, checked against the engine's best |

Experimental (say so when an answer rests on one): `ledgedash` and `tightness` (narrow coverage, estimated human odds);
Pokemon Stadium transformations run on Dolphin only; `edgeguard` has engine-built recovery families for Fox and Falco only, other characters need replay sets
with enough of their recoveries; the replay detectors behind `shield_episodes` and `ledgedash_review` are heuristics.

Pass specs inline, never through scratch files. `engine_scene` answers in one call (`watch`, `values`, `compare`,
`require`, `vary`, `earliest`, `race`, and `compact` with `show_runs: 0` for just the tally). Needing to save its output
to post-process it usually means a field is missing from the tool: extend the tool instead (`ssbm/mcp/tools.py`, then
`python scripts/mcp_smoke.py`) when the gap will recur, and say so.

"Does A beat B": use `coach` (with `race` when both sides pick their best timing), sweep the attacker's knobs and let
coach drop the runs that were not an exchange (success in `race.ok`, `require` first contact). Report its `demo`, its
`tipper` (the one-frame change that flips the result, and why) and the top `decided_by` rule. Never report "7 of 20
setups".

Replay questions: `replay_query` with `coach` (`outcome`, `drop` non-exchanges, `show`). Report the top `decided_by` in
player terms, the base rate once, `no_effect` when it answers a hunch, and `demo` / `counter` games with their clocks.

## 2. Replays Beyond replay_query: ssbm.replay.corpus (seconds)

Replay sets are folders under `data/replays/`, decoded once into the frame cache under `data/cache/frames/`:

- `python -m ssbm.replay.ranked list FOX` then `python -m ssbm.replay.ranked fetch FOX master-master --max 300 --build`:
  real ranked games from a public anonymized dataset, as the set `ranked/FOX_master-master` (it shows the size and asks
  before downloading).
- `python -m ssbm.app mygames [PATH]`: the user's own Slippi replays as the set `mine`. Use `mine` only when the user
  asks about their own games.
- Any other folder: `python -m ssbm.replay.corpus build --sets <folder>`. `python -m ssbm.replay.corpus stats` lists
  what is cached; `games()` picks up new replays by itself.

When no tool expresses the question, scan the cache:

```python
from ssbm.replay import corpus as C

def fn(g):                                   # module-level: C.scan runs it in a process pool
    me, op = g.me, g.opp
    st, ost = g.post(me, "action_state"), g.post(op, "action_state")
    out = []
    for i in C.entered(st, C.ids("Sk", "GuardSetOff")):          # each time her shield is hit
        j = C.next_true(~C.isin(st, C.ids("Sk", "Guard", prefix=True)), i, 60)
        out.append(dict(game=g.path, clock=g.clock(i), opp=g.char(op), move=C.state_names(g.char(op)).get(int(ost[i])),
                        wait=None if j is None else int(j - i)))
    return out

if __name__ == "__main__":                   # required on Windows: the pool's workers re-import this file
    ref = C.scan("ranked/SHEIK_master-master", fn, char="Sk", vs=("Fx", "Fc"))
```

API: `g.post / g.pre(port, field)` (NaN where unrecorded), `g.present`, index i = frame - g.f0 (`g.frame(i)`,
`g.clock(i)`), `g.char`, `g.code`, `g.date`, `g.stage`. Helpers `ids`, `state_names`, `isin`, `entered`, `starts`,
`ends`, `next_true`, `hit_frames`. Filters `char`, `vs`, `me`, `stage`, `since` / `until`. The module docstring has the
rest. Dittos come once per player; for Zelda / Sheik read `g.post(port, "character")`.

Traps that have produced wrong numbers, check before reporting:
- `g.meta["start"]` is UTC; filter sessions on local time.
- `stocks` and other u1 fields are unsigned: cast to int before `np.diff`.
- Throws and multi-hit moves raise percent more than once: group hits (`ssbm.engine.quick.hit_groups`) before calling
  the second one a follow-up.
- One action can enter two states (L+A is GuardOn, then Catch: a grab): look a few frames past the first new state.
- Filter a share to the situation asked about and state the filter (every offstage recovery and only the ones after a
  hit can differ fivefold).
- Ranked sets carry no dates: `since` / `until` drop them. Label any replay finding with its source and size, never as
  how everyone plays today.

## 3. Engine Beyond engine_scene: ssbm.engine.quick (launch about 8 s, a run about 5 ms on the sim)

```python
from ssbm.engine.quick import Scene, hold, until, cond, seq, CAPTURED
with Scene("Sk", "Fx", stage="FD") as s:
    k = s.place(p1=dict(x=-8, state="crouch"), p2=dict(x=8, percent=40))
    rows = s.run(k, p1=[hold({"StickY": -1.0}, 60)], p2=[hold({"A": True}, 1), hold({}, 40)], n=60)
    print(seq(rows, "p1"), "|", seq(rows, "p2"))
    k_grab, _ = s.earliest(lambda k_: dict(
        p1=[until({"StickY": -1.0}, cond("self", "hitlag", "gt", 0), max=60), hold({"StickY": -1.0}, k_),
            hold({"Z": True}, 1), hold({}, 40)],
        p2=[hold({"A": True}, 1), hold({}, 60)]),
        lambda rows: s.first(rows, lambda r: r["p2"]["motion"] in CAPTURED) is not None, key=k)
```

A fighter with no program gets no input from the first frame: hold what its preset needs (a crouch stands up, a shield
drops). The module docstring has the step syntax, pads, fields, presets and the input helpers (`oos`, `aerial`,
`tilt_special`, `ko`, `follow_up`) together with the input traps they exist for: read it before writing a scene.
Sweeps are plain loops (hundreds of runs in seconds). Use `backend="dolphin"` only where docs/SIM.md says the sim does
not cover it. Check a result against something known (a frame data value, a well-known interaction) before reporting;
when the engine disagrees with common lore, say which and how it was measured.

Engine etiquette: at most 8 engines at once on one PC, and never suspend a running engine. Long runs (frame data,
packs) are better started by the user, or in the background through `python scripts/run_hidden.py -- CMD` so no
window takes focus.

## 4. Keep The Turn Short

Answer first. No Dolphin when the sim covers it, no new subsystem for a one-off, no subagents for a single question.
For anything long, say so with an estimate, run it in the background, and answer what is already known meanwhile.
A result worth keeping goes into NOTES.md (a `## ` section, so `lookup` finds it) only when the user wants it kept.
