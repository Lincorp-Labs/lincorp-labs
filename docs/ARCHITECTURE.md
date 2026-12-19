# Architecture

This is a map for people who want to build on the project. Each module's docstring is its full reference.

## The Idea

We answer a Melee question by running it in the game. Two fighters are placed, get inputs frame by frame, and we
read the result from game memory. Static data is evidence. The running engine is the authority. Each layer above the
engine makes a question easier to ask.

## The Layers

```
  GUI (ssbm/app/gui)    terminal (ssbm/app/ui.py)    Claude Code (.mcp.json)
           \                    |                          |
            the app (ssbm/app): question -> tool call      |
                                |                          |
                 the tools (ssbm/mcp), JSON in, JSON out
               /                |                    \
  engine (ssbm/engine)    frame data (ssbm/gt)    replays (ssbm/replay/corpus.py)
     /          \               |                      |
  Dolphin   melee-sim-light   disc image + decomp    .slp files
```

### 1. Disc And Decomp

`ssbm/iso.py`, `ssbm/hsd.py` and `ssbm/dol.py` read the disc image, read-only. `ssbm/decomp.py` and
`ssbm/cstruct.py` read names and struct layouts from `external/melee-decomp`. Names and offsets are parsed at runtime,
never copied by hand. If a parser disagrees with the data, it raises an error.

### 2. Ground Truth (`ssbm/gt`)

`gt.fighters`, `gt.stages` and `gt.common` export what the disc says. `gt.live`, `gt.live_extra` and
`gt.live_specials` measure frame data in the running engine. Output goes to `data/gt` and `data/gt/live`.
`ssbm/mech` holds decomp formulas (knockback, hitstun, DI) for estimates. Collision questions go to the engine.

### 3. The Engine Harness (`ssbm/engine`)

Two engines share one interface. Dolphin runs through `felk.py`, with `felk_worker.py` inside the emulator. The sim
(`sim.py`) runs melee-sim-light, a C build of the game's logic with no picture. `ssbm/sim/memory.py` and
`ssbm/sim/layout.py` map GameCube addresses onto the sim. Both workers share `worker_core.py`.

`python -m ssbm.sim check` runs the same cases on both engines and compares every frame. The sim is the default only
while every case passes.

On top: `apply.py` turns a scenario into a real game state. `pool.py` (`EnginePool`) runs branches in parallel.
`trace.py` names per-frame fields. `quick.py` is the place to start in Python: `Scene("Sk", "Fx")`, `place`, `run`,
`earliest`.

Only Dolphin does pictures, human controllers, replay re-simulation and Pokemon Stadium transformations. The sim is
much faster. See [SIM.md](SIM.md).

### 4. Replays (`ssbm/replay`)

`slp.py` reads Slippi replays. `corpus.py` decodes each set once into `data/cache/frames`, and
`corpus.scan(set, fn, ...)` runs your function on every game. `resim.py` re-simulates a replay in Dolphin.
`ranked.py` downloads public ranked games. A replay set is a folder under `data/replays/`. The set `mine` is the
user's own games, used only for questions about their own play.

### 5. Engine-Level Analysis (`ssbm/analysis`)

These files power the bigger tools, such as `shield_safety.py`, `exchange.py`, `reach.py` and `edgeguard.py`.
Results are saved under `data/analysis`.

### 6. The Tools (`ssbm/mcp`)

The `@tool(schema, description)` decorator in `tools.py` turns a function into a tool, JSON in and JSON out. Tools
run over MCP (`server.py`), from the shell (`python -m ssbm.mcp call NAME '{...}'`), or from the app. Tools for other
packages live in `ssbm/<package>/mcp_<topic>.py`. A module can define `smoke(check)` to join
`scripts/mcp_smoke.py`. `docs/TOOLS.md` lists every tool.

### 7. The App (`ssbm/app`)

No language model is used, and nothing leaves the PC. `lexicon.py` reads player slang. `nlu.py` matches the question
to examples in `seeds.json` and picks an intent. `intents.py` turns the intent into a tool call. `say.py` writes the
answer. `ui.py` holds the menus, stored as data so the terminal and the GUI share them.

### 8. The GUI (`ssbm/app/gui`)

The GUI is the same app with a web page as its face, served on 127.0.0.1. A new intent shows up in both the GUI and
the terminal. `scripts/app/build.py` packs it all into one `melee.exe`.

### 9. Scenario Studio (`ssbm/studio`)

A local web app (`python -m ssbm.studio`, 127.0.0.1:8740) for building one moment by hand. You edit a scenario
(`ssbm/scenario.py`), and `ssbm/engine/session.py` loads it into a visible Dolphin. To add a panel, write
`ssbm/<package>/studio_<topic>.py` that calls `route()`. The page shows it when `/api/meta` lists its feature.

## Where Data Lives

| Path | What | Made By |
| --- | --- | --- |
| `local.toml` | Your settings | Setup, or by hand |
| `external/melee-decomp` | The decomp's source | Setup |
| `external/dolphin-scripting` | Felk's scripting Dolphin | `setup --dolphin` |
| `data/gt` | Ground truth; `data/gt/live` is measured frame data | Setup, `ssbm.gt.live` |
| `data/simlight` | The sim's build and layout map | `setup --sim` |
| `data/engine/users` | One Dolphin user folder per engine | The engine |
| `data/replays/<set>` | Replay sets | You, `ssbm.replay.ranked` |
| `data/cache/frames` | Replay frame cache | `ssbm.replay.corpus` |
| `data/analysis` | Tables and libraries | The packs and tools |
| `scenarios/` (tracked) | Example frozen moments (JSON) | Hand-written |
| `clips/` (tracked) | Clip specs for `python -m ssbm.clips` | Hand-written |

Never commit `data/`, `external/` or `local.toml`.

## How To Extend It

- **A Python question:** use `ssbm.engine.quick.Scene` or `ssbm.replay.corpus.scan`. Read `quick.py`'s docstring
  first.
- **A new tool:** add a function with `@tool`, a smoke check, and a line in `docs/TOOLS.md`.
- **A new kind of question:** an intent in `intents.py`, seeds in `seeds.json`, wording in `say.py`. Run the `dev`
  evaluation sets. Leave the held-out sets alone.
- **New slang:** one string in `lexicon.py`.
- **A studio panel:** a `ssbm/<package>/studio_<topic>.py` module using `ssbm.studio.server.route()`, plus a
  `data-feature` element in `ssbm/studio/static/index.html`.
- **An engine change:** if it touches a worker, a hook or a layout, `python -m ssbm.sim check` must pass. Add a case
  to `ssbm/sim/check.py`.

## What Is Still Experimental

The GUI is new: if it disagrees with the terminal menus, trust the menus. The ledgedash search covers plain
ledgedashes only. The replay detectors can miss rare events. Edgeguard libraries are engine-built for Fox and Falco
only. The native Windows sim is newer: after changing its flags, run `python -m ssbm.sim check --native` and
`scripts/studies/sim_native/equal.py`. Clips render on Dolphin only and need Pillow.
