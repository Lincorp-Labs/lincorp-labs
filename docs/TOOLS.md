# Tools Reference

The `melee` tools are plain functions with JSON in and JSON out. The same thirteen are served to Claude Code over MCP
(`.mcp.json`), callable from a shell, and used by the app.

```bash
python -m ssbm.mcp list                  # every tool with its arguments and full description
python -m ssbm.mcp list engine_scene     # one tool
python -m ssbm.mcp call NAME '{...}'     # run one; or NAME @args.json (use the file form in PowerShell)
```

This page is the one-line version. The full description of each tool, with every accepted value and the traps, is
in its registration (the `@tool(...)` call in the file named below) and is what `list` prints. Read it before the
first call. Character codes are the game's two-letter ones (`Fx`, `Fc`, `Ms`, `Sk`, `Pr`, `Pe`, `Ca`, ...); full
names work too. Stages are `FD BF YS DL FoD PS`.

## At A Glance

| Tool | What It Answers | Needs | Status |
| --- | --- | --- | --- |
| `lookup` | What the notes already say about a topic: the best-matching paragraphs of `NOTES.md` and of any study README | Nothing | Solid |
| `states` | Action state ids and decomp names for a character, filtered by a substring | Ground truth | Solid |
| `frame_data` | Engine-measured frame data of a move: first active frame, actionable frame, hitboxes, landing lag, throws, ledge options, specials and projectiles. Without a move: the move list and attributes | Measured frame data | Solid |
| `shield` | On-shield frame advantage of an attacker's moves and, with a defender, the out-of-shield options that punish whatever the attacker does next | On-shield tables | Solid |
| `replay_sets` | Which replay sets are in the frame cache, with game counts and dates | Replay cache | Solid |
| `replay_query` | Count and measure a situation across real games: an anchor event, filters around it, what each player did next and who was hit first; `compare` runs a second set, `coach` ranks what decided the outcome | Replay cache | Solid |
| `engine_scene` | Place two fighters, script both, run it in the engine and read the frames: `watch` conditions, `vary` sweeps, `earliest` and `race` searches, `coach` summaries, all in one call | An engine | Solid |
| `exchange` | One move against a defender who shields, powershields, crouch cancels, stands or uses DI, over spacings and aerial timings: frame advantage, shield pokes, and which defender options really punish. Platforms and all six legal stages | An engine | Solid |
| `ledgedash` | The most GALINT a character gets from a plain ledgedash on each legal stage, with the inputs and how forgiving they are | An engine | Experimental |
| `tightness` | How frame tight an input is in a constructed scene: the working window per timing and stick angle, the latest timing that works, the one-frame-later miss, and an estimate of the chance a human lands it | An engine | Experimental |
| `edgeguard` | Mode `test`: a move from the stage, the ledge or the air against a library of an opponent's recoveries, per percent and DI, with press windows. Mode `similar`: the nearest real edgeguards to a game state and what won | An engine and recovery libraries | Experimental |
| `shield_episodes` | Every hit on a shield in a replay set: what hit it, how the shielder left shield, the delay, and who was hit first after; grouped any way, compared across sets | Replay cache | Experimental |
| `ledgedash_review` | Every plain ledgedash in a replay set: the GALINT it got or how it failed, its input timings, the engine's best from the same hang, and the smallest input change that fixes a failed one | Replay cache; an engine for `check` and `refs` | Experimental |

"Needs" names the setup stage from `docs/SETUP.md`. A tool whose data is missing answers with the command that
builds it. An engine is the sim when it is built, otherwise Dolphin; `backend: "dolphin"` forces the real game.

## Arguments

Required arguments first; a trailing `?` marks an optional one.

### `lookup`

`lookup(query, limit?)`, registered in `ssbm/mcp/tools.py`.

```bash
python -m ssbm.mcp call lookup '{"query": "crouch cancel knockback"}'
```

### `states`

`states(char, query?)`, registered in `ssbm/mcp/tools.py`.

```bash
python -m ssbm.mcp call states '{"char": "Sk", "query": "Guard"}'
```

### `frame_data`

`frame_data(char, move?)`, registered in `ssbm/mcp/tools.py`.

```bash
python -m ssbm.mcp call frame_data '{"char": "Ms", "move": "forward air"}'
```

### `shield`

`shield(attacker, defender?, move?)`, registered in `ssbm/mcp/tools.py`.

```bash
python -m ssbm.mcp call shield '{"attacker": "Fx", "defender": "Ms", "move": "nair"}'
```

The replay examples below use the set `ranked/FOX_master-master`. Fetch it first (or any other character's):
`python -m ssbm.replay.ranked fetch FOX master-master --max 300 --build`. It shows the size and asks before
downloading.

### `replay_sets`

`replay_sets()`, registered in `ssbm/mcp/tools.py`.

```bash
python -m ssbm.mcp call replay_sets '{}'
```

### `replay_query`

`replay_query(set, event, char?, vs?, me?, stage?, since?, until?, where?, measure?, group_by?, examples?, compare?, coach?)`, registered in `ssbm/mcp/tools.py`.

```bash
python -m ssbm.mcp call replay_query '{"set": "ranked/FOX_master-master", "char": "Fx", "event": {"who": "me", "enters": ["GuardSetOff"]}, "measure": {"act": {"who": "me", "next_state": true, "skip": ["Guard*"]}}, "group_by": ["act"]}'
```

### `engine_scene`

`engine_scene(chars, stage?, place?, inputs?, frames?, watch?, values?, compare?, require?, vary?, earliest?, race?, coach?, compact?, show_runs?, rows?, every?, backend?)`, registered in `ssbm/mcp/tools.py`.

```bash
python -m ssbm.mcp call engine_scene '{"chars": ["Fx", "Ms"], "place": [{"x": -6}, {"x": 6, "percent": 40}], "inputs": [[{"hold": {"A": true}, "frames": 1}], []], "frames": 40, "watch": {"hit": ["p2", "hitlag", ">", 0]}, "compact": true}'
```

### `exchange`

`exchange(attacker, defender, move, how?, timing?, fastfall?, lcancel?, drift?, then?, responses?, spacing?, percent?, stage?, options?, backend?, demo?, platform?, x?)`, registered in `ssbm/analysis/mcp_exchange.py`.

```bash
python -m ssbm.mcp call exchange '{"attacker": "Fx", "defender": "Sk", "move": "nair", "responses": ["shield", "cc"], "percent": 30}'
```

### `ledgedash`

`ledgedash(char, stages?, grabs?, bottoms?, side?, backend?, steps?)`, registered in `ssbm/mcp/tools.py`.

```bash
python -m ssbm.mcp call ledgedash '{"char": "Fx", "stages": ["BF", "YS"]}'
```

### `tightness`

`tightness(action, chars?, stage?, place?, before?, opp?, situation?, success?, game?, frame?, clock?, set?, port?, char?, free?, delays?, gap_range?, angle_range?, angle_step?, within?, backend?, real?, facing?, toward?, drift?)`, registered in `ssbm/engine/mcp_tightness.py`.

```bash
python -m ssbm.mcp call tightness '{"action": "jc nair", "chars": ["Sk", "Fx"], "opp": [{"hold": {"A": true}, "frames": 1}]}'
```

### `edgeguard`

`edgeguard(mode, attacker?, victim?, move?, inputs?, like?, families?, outcome?, percents?, dx?, per_family?, presses?, recovery?, facing?, detail?, backend?, stage?, start?, state?, slp?, frame?, port?, k?)`, registered in `ssbm/analysis/mcp_edgeguard.py`.

```bash
python -m ssbm.mcp call edgeguard '{"mode": "test", "attacker": "Ms", "victim": "Fx", "move": "down tilt", "stage": "FD"}'
```

### `shield_episodes`

`shield_episodes(set, compare?, char?, vs?, side?, me?, stage?, since?, until?, on_platform?, move?, prev_move?, exit?, hit?, per?, within?, group_by?, min_n?, coach?, list?)`, registered in `ssbm/replay/mcp_shield.py`.

```bash
python -m ssbm.mcp call shield_episodes '{"set": "ranked/FOX_master-master", "char": "Fx", "vs": "Ms", "group_by": ["move"]}'
```

### `ledgedash_review`

`ledgedash_review(source, char?, vs?, stage?, since?, until?, me?, rep?, last?, group_by?, good_galint?, consistent?, check?, check_max?, grab?, bottom?, refs?, list?, backend?)`, registered in `ssbm/replay/mcp_ledgedash.py`.

```bash
python -m ssbm.mcp call ledgedash_review '{"source": "ranked/FOX_master-master", "char": "Fx", "refs": true}'
```

## Conventions In The Output

- In frame data, frame 1 is the frame whose input started the move. In engine scenes, frame 0 is the first frame
  after the fighters are placed.
- Spacing `d` is the centre-to-centre distance in game units at the start.
- Frame advantage on shield is the defender's first jump-out-of-shield frame minus the attacker's first free frame;
  aerials are short-hopped, fast-fallen and L-cancelled unless you say otherwise.
- A KO means the victim is carried into a blast zone by the hit. Drifting off and falling is not a KO.
- Replay numbers say what those players did and how it went for them, not what the best play is.

## Notes On The Experimental Tools

- `ledgedash` covers a plain ledgedash only: regrabs, bonks and other routes onto the stage are not searched.
- `tightness` gives exact windows; its human-difficulty percentages are estimates from measured timing spreads.
  A real replay moment as its source needs an optional plugin that is not part of this repository.
- `edgeguard` has engine-built recovery families for Fox and Falco. Other characters' recoveries come from the
  replay sets on your PC, and mode `similar` refuses to answer from fewer than 200 real edgeguards.
- `shield_episodes` and `ledgedash_review` rest on detectors that read intent off state sequences. Check a few of
  the example games they return before leaning on a small count. `ledgedash_review` compares attempts with the
  engine's best per stage, which a fresh PC has not measured yet: pass `refs: true` once (about a minute a stage).
- `engine_scene` with a Pokemon Stadium transformation (`PS-fire`, `PS-grass`, `PS-rock`, `PS-water`) runs on
  Dolphin only.

## Adding A Tool

A function with the `@tool(schema, description)` decorator in `ssbm/mcp/tools.py`, or in a file named
`ssbm/<package>/mcp_<topic>.py` next to the code it wraps (found by file name, no registration list to edit).
Give it one job, a schema with `additionalProperties: false`, and a description that lists accepted values. Add a
check to `scripts/mcp_smoke.py` or a `smoke(check)` function in your module, and a row here.
