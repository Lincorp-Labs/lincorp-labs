# Tools Reference

The thirteen `melee` tools take JSON and return JSON. Claude Code, the shell and the app all use them.

```bash
python -m ssbm.mcp list                  # every tool with its arguments and full description
python -m ssbm.mcp list engine_scene     # one tool
python -m ssbm.mcp call NAME '{...}'     # run one; or NAME @args.json (use the file form in PowerShell)
```

Run `list` before your first call. Characters use two-letter codes (`Fx`, `Fc`, `Ms`, `Sk`, `Pr`, `Pe`, `Ca`, ...) or
full names. Stages are `FD BF YS DL FoD PS`.

## At A Glance

| Tool | What It Answers | Needs | Status |
| --- | --- | --- | --- |
| `lookup` | What `NOTES.md` and study READMEs say about a topic | Nothing | Solid |
| `states` | Action state ids and names for a character | Ground truth | Solid |
| `frame_data` | A move's frame data, or a character's move list | Measured frame data | Solid |
| `shield` | A move's on-shield advantage, and the out-of-shield punishes | On-shield tables | Solid |
| `replay_sets` | Which replay sets you have | Replay cache | Solid |
| `replay_query` | How often a situation happens in real games, and what players did next | Replay cache | Solid |
| `engine_scene` | Place two fighters, script them, run the engine and read the frames | An engine | Solid |
| `exchange` | One move against shield, powershield, crouch cancel and DI, over spacings | An engine | Solid |
| `ledgedash` | The most GALINT from a ledgedash on each stage | An engine | Experimental |
| `tightness` | How frame tight an input is, and how often a human lands it | An engine | Experimental |
| `edgeguard` | A move against an opponent's recoveries, or the nearest real edgeguards | An engine and recovery libraries | Experimental |
| `shield_episodes` | Every hit on a shield in a replay set, and what happened next | Replay cache | Experimental |
| `ledgedash_review` | Every ledgedash in a replay set, graded against the engine's best | Replay cache; an engine for `check` and `refs` | Experimental |

"Needs" is the stage in [Setup](SETUP.md). If data is missing, the tool gives the command to build it. The engine is
the sim if built, otherwise Dolphin; `backend: "dolphin"` forces the real game. To read the numbers, see
[Findings](FINDINGS.md).

## Arguments

Required arguments come first; `?` marks an optional one. Tools live in `ssbm/mcp/tools.py` unless noted.

### `lookup`

`lookup(query, limit?)`

```bash
python -m ssbm.mcp call lookup '{"query": "crouch cancel knockback"}'
```

### `states`

`states(char, query?)`

```bash
python -m ssbm.mcp call states '{"char": "Sk", "query": "Guard"}'
```

### `frame_data`

`frame_data(char, move?)`

```bash
python -m ssbm.mcp call frame_data '{"char": "Ms", "move": "forward air"}'
```

### `shield`

`shield(attacker, defender?, move?)`

```bash
python -m ssbm.mcp call shield '{"attacker": "Fx", "defender": "Ms", "move": "nair"}'
```

The replay examples below use the set `ranked/FOX_master-master`. Fetch it first ([Setup](SETUP.md#replays)).

### `replay_sets`

`replay_sets()`

```bash
python -m ssbm.mcp call replay_sets '{}'
```

### `replay_query`

`replay_query(set, event, char?, vs?, me?, stage?, since?, until?, where?, measure?, group_by?, examples?, compare?, coach?)`

```bash
python -m ssbm.mcp call replay_query '{"set": "ranked/FOX_master-master", "char": "Fx", "event": {"who": "me", "enters": ["GuardSetOff"]}, "measure": {"act": {"who": "me", "next_state": true, "skip": ["Guard*"]}}, "group_by": ["act"]}'
```

### `engine_scene`

`engine_scene(chars, stage?, place?, inputs?, frames?, watch?, values?, compare?, require?, vary?, earliest?, race?, coach?, compact?, show_runs?, rows?, every?, backend?)`

```bash
python -m ssbm.mcp call engine_scene '{"chars": ["Fx", "Ms"], "place": [{"x": -6}, {"x": 6, "percent": 40}], "inputs": [[{"hold": {"A": true}, "frames": 1}], []], "frames": 40, "watch": {"hit": ["p2", "hitlag", ">", 0]}, "compact": true}'
```

### `exchange`

`exchange(attacker, defender, move, how?, timing?, fastfall?, lcancel?, drift?, then?, responses?, spacing?, percent?, stage?, options?, backend?, demo?, platform?, x?)` In `ssbm/analysis/mcp_exchange.py`.

```bash
python -m ssbm.mcp call exchange '{"attacker": "Fx", "defender": "Sk", "move": "nair", "responses": ["shield", "cc"], "percent": 30}'
```

### `ledgedash`

`ledgedash(char, stages?, grabs?, bottoms?, side?, backend?, steps?)`

```bash
python -m ssbm.mcp call ledgedash '{"char": "Fx", "stages": ["BF", "YS"]}'
```

### `tightness`

`tightness(action, chars?, stage?, place?, before?, opp?, situation?, success?, game?, frame?, clock?, set?, port?, char?, free?, delays?, gap_range?, angle_range?, angle_step?, within?, backend?, real?, facing?, toward?, drift?)` In `ssbm/engine/mcp_tightness.py`.

```bash
python -m ssbm.mcp call tightness '{"action": "jc nair", "chars": ["Sk", "Fx"], "opp": [{"hold": {"A": true}, "frames": 1}]}'
```

### `edgeguard`

`edgeguard(mode, attacker?, victim?, move?, inputs?, like?, families?, outcome?, percents?, dx?, per_family?, presses?, recovery?, facing?, detail?, backend?, stage?, start?, state?, slp?, frame?, port?, k?)` In `ssbm/analysis/mcp_edgeguard.py`.

Mode is `test` or `similar`.

```bash
python -m ssbm.mcp call edgeguard '{"mode": "test", "attacker": "Ms", "victim": "Fx", "move": "down tilt", "stage": "FD"}'
```

### `shield_episodes`

`shield_episodes(set, compare?, char?, vs?, side?, me?, stage?, since?, until?, on_platform?, move?, prev_move?, exit?, hit?, per?, within?, group_by?, min_n?, coach?, list?)` In `ssbm/replay/mcp_shield.py`.

```bash
python -m ssbm.mcp call shield_episodes '{"set": "ranked/FOX_master-master", "char": "Fx", "vs": "Ms", "group_by": ["move"]}'
```

### `ledgedash_review`

`ledgedash_review(source, char?, vs?, stage?, since?, until?, me?, rep?, last?, group_by?, good_galint?, consistent?, check?, check_max?, grab?, bottom?, refs?, list?, backend?)` In `ssbm/replay/mcp_ledgedash.py`.

```bash
python -m ssbm.mcp call ledgedash_review '{"source": "ranked/FOX_master-master", "char": "Fx", "refs": true}'
```

## Experimental Tool Notes

- `ledgedash` only covers a plain ledgedash.
- `tightness` windows are exact; the human odds are estimates.
- `edgeguard` has engine-built recoveries for Fox and Falco only. Others come from your replay sets. Mode `similar`
  needs at least 200 real edgeguards.
- `shield_episodes` and `ledgedash_review` guess intent from replays, so check a few games behind a small count.
- `engine_scene` with a Pokemon Stadium form (`PS-fire`, `PS-grass`, `PS-rock`, `PS-water`) needs Dolphin.

## Adding A Tool

Write a function with the `@tool(schema, description)` decorator in `ssbm/mcp/tools.py`, or in a file named
`ssbm/<package>/mcp_<topic>.py` (found by file name). Give it one job, a schema with `additionalProperties: false`,
and a description that lists accepted values. Add a check to `scripts/mcp_smoke.py` or a `smoke(check)` function in
your module, and a row here.
