# Architecture

A map for people who want to build on the project. Each module's docstring is its full reference. We answer a question
by running it in the game: place two fighters, feed inputs frame by frame, and read the result from game memory.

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

`ssbm/iso.py`, `ssbm/hsd.py` and `ssbm/dol.py` read the disc image. `ssbm/decomp.py` and `ssbm/cstruct.py` read names
and struct layouts from `external/melee-decomp`.

### 2. Ground Truth (`ssbm/gt`)

`gt.fighters`, `gt.stages` and `gt.common` export what the disc says. `gt.live*` measure frame data in the engine.
`ssbm/mech` holds decomp formulas (knockback, hitstun, DI) for estimates.

### 3. The Engine Harness (`ssbm/engine`)

Two engines share one interface. Dolphin runs through `felk.py`, with `felk_worker.py` inside the emulator. The sim
(`sim.py`) runs melee-sim-light ([SIM.md](SIM.md)); `ssbm/sim/layout.py` maps GameCube addresses onto it. Both
workers share `worker_core.py`.

`apply.py` turns a scenario into a game state. `pool.py` runs branches in parallel. `trace.py` names per-frame fields.
Start in Python with `quick.py`: `Scene("Sk", "Fx")`, `place`, `run`, `earliest`.

### 4. Replays (`ssbm/replay`)

`slp.py` reads Slippi replays. `corpus.py` decodes each set once into `data/cache/frames`, and
`corpus.scan(set, fn, ...)` runs your function on every game. `resim.py` re-simulates a replay in Dolphin. The set
`mine` is the user's own games.

### 5. Analysis And Tools (`ssbm/analysis`, `ssbm/mcp`)

`ssbm/analysis` powers the bigger tools, such as `exchange.py` and `edgeguard.py`. `ssbm/mcp/tools.py` turns functions
into tools, run over MCP (`server.py`), from the shell, or from the app. See [Tools](TOOLS.md).

### 6. The App (`ssbm/app`)

No language model is used. `lexicon.py` reads player slang. `nlu.py` matches the question to examples in
`seeds.json` and picks an intent. `intents.py` turns the intent into a tool call. `say.py` writes the answer. `ui.py`
holds the menus as data, so the terminal and the GUI (`ssbm/app/gui`) share them.

### 7. Scenario Studio (`ssbm/studio`)

A local web app (127.0.0.1:8740) for building one moment by hand. You edit a scenario (`ssbm/scenario.py`), and
`ssbm/engine/session.py` loads it into a visible Dolphin.

## Where Data Lives

| Path | What | Made By |
| --- | --- | --- |
| `local.toml` | Your settings | Setup, or by hand |
| `external/melee-decomp` | The decomp's source | Setup |
| `external/dolphin-scripting` | Felk's scripting Dolphin | `setup --dolphin` |
| `data/gt` | Ground truth; `data/gt/live` is measured frame data | Setup, `ssbm.gt.live` |
| `data/simlight` | The sim's build and layout map | `setup --sim` |
| `data/replays/<set>` | Replay sets | You, `ssbm.replay.ranked` |
| `data/cache/frames` | Replay frame cache | `ssbm.replay.corpus` |
| `data/analysis` | Tables and libraries | The packs and tools |
| `scenarios/` (tracked) | Example frozen moments (JSON) | Hand-written |
| `clips/` (tracked) | Clip specs ([CLIPS.md](CLIPS.md)) | Hand-written |

## How To Extend It

- **A Python question:** use `ssbm.engine.quick.Scene` or `ssbm.replay.corpus.scan`.
- **A new tool:** see "Adding A Tool" in [Tools](TOOLS.md).
- **A new kind of question:** an intent in `intents.py`, seeds in `seeds.json`, wording in `say.py`. Run the `dev`
  evaluation sets. Leave the held-out sets alone.
- **New slang:** one string in `lexicon.py`.
- **A studio panel:** a `ssbm/<package>/studio_<topic>.py` module using `ssbm.studio.server.route()`, plus a
  `data-feature` element in `ssbm/studio/static/index.html`. The page shows it when `/api/meta` lists its feature.
- **An engine change:** if it touches a worker, a hook or a layout, the sim check must pass. Add a case to `cases()`
  in `ssbm/sim/check.py`, built from `ssbm/engine/setups.py`.

Before a pull request, run the checks in [Contributing](../CONTRIBUTING.md).
