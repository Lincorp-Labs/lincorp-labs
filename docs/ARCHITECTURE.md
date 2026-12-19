# Architecture

For people who want to build on this. It explains the layers from the disc image up to the app, what each one
promises, and where a new piece belongs. Each module's docstring is its own reference; this page is the map.

## The Idea

A question about a Melee situation is answered by running the situation, not by reasoning about frame data. Two
fighters are put into position through the game's own logic, both are fed inputs frame by frame, and the result is
read back from the game's memory. Static data (move scripts, attributes) is evidence; the running engine is the
authority.

Everything above the engine is a way to make that one act cheap: a tool call instead of a script, a plain-English
question instead of a tool call, a click instead of a question.

## The Layers

```
  GUI (ssbm/app/gui)        terminal menus (ssbm/app/ui.py)        Claude Code (.mcp.json, the melee-question skill)
          \                        |                                        |
           +---- the app (ssbm/app): question -> intent -> tool call        |
                                   |                                        |
                         the tools (ssbm/mcp/tools.py and mcp_<topic>.py files), JSON in, JSON out
                          /              |                  \
        engine scenes (ssbm/engine)   frame data (ssbm/gt)   replay frame cache (ssbm/replay/corpus.py)
           /            \                |                      |
   Dolphin (Felk)   melee-sim-light   your disc image        .slp files
                                      + the decomp's names
```

### 1. Disc And Decomp

`ssbm/iso.py`, `ssbm/hsd.py` and `ssbm/dol.py` read the disc image, its archives and the executable, read-only.
`ssbm/decomp.py` and `ssbm/cstruct.py` read enums and struct layouts out of the decompilation's source tree
(`external/melee-decomp`, fetched at a pinned commit). The rule that holds the whole project together: names and
offsets are parsed at runtime, never hand-copied, and a parser that disagrees with the data raises. A silently
shifted field is worse than no field.

### 2. Ground Truth (`ssbm/gt`)

`gt.fighters`, `gt.stages` and `gt.common` export what the disc says: attributes, move scripts, action state tables,
stage collision, the global mechanics constants. `gt.live`, `gt.live_extra` and `gt.live_specials` then measure frame
data in the running engine: every move executed once, with its live hitboxes, its first actionable frame found by
trying an action, landing lag, throws, ledge options, specials and their projectiles. Output goes to `data/gt` and
`data/gt/live`, on your machine only.

`ssbm/mech` holds formulas that mirror named decomp functions (knockback, hitstun, DI). Use them for estimates and
pruning; anything that depends on collision goes to the engine.

### 3. The Engine Harness (`ssbm/engine`)

One protocol, two backends.

- **Dolphin.** `felk.py` launches Felk's scripting Dolphin, one instance per engine with its own user folder, hidden,
  with a small worker script inside the emulator (`felk_worker.py`) that connects back on 127.0.0.1. `gecko.py`
  boots straight into a configured match; `codes.py` adds the gameplay codes (UCF by default); `ppc.py` assembles
  the few PowerPC hooks; `services.py` lets the game itself perform a state change that no input reaches;
  `padhook.py` delivers scripted inputs inside the logic frame so a line cannot slip a frame.
- **The sim.** `sim.py` is an engine with the same interface backed by melee-sim-light, a C build of the game's
  logic with no emulator and no picture. Callers keep using GameCube addresses; `ssbm/sim/memory.py` maps each one
  onto the sim's native structs through a layout map built from the compiler's own record layouts
  (`ssbm/sim/layout.py`). A read with no counterpart raises with the member's path.

The run logic exists once. `worker_core.py` is the frame machinery both workers use: a run is a plan of per-port
step programs (hold these pads for n frames, or until a condition holds), trace rows, hit reactions, stop conditions
and forks from a kept game state. The sim worker imports it and the Dolphin worker gets it embedded. That is what
makes the comparison meaningful: `python -m ssbm.sim check` runs the same cases through the same code on both
engines and compares every traced value of every frame, floats bit for bit (hurt capsule positions are reported
but not checked: the sim leaves out dynamic bones). The sim is the default engine only while every case passes.

On top of the protocol:

- `apply.py` turns a described position (a "scenario": characters, positions, percents, a state preset such as
  crouch, shield, ledge hang) into the real thing, reaching states through the game's own logic.
- `pool.py` is `EnginePool`: several engines frozen at one scenario, running branches in parallel, with step
  programs written in symbolic conditions (`who`, `field`, `op`, `value`).
- `trace.py` names the per-frame fields; `setups.py` holds standard positions and input programs.
- `quick.py` is the short form for one-off questions: `Scene("Sk", "Fx")`, `place`, `run`, `earliest`, plus helpers
  for the inputs that are easy to get wrong (out of shield options, aerials, DI). Start here when you write Python.

What only Dolphin does: pictures, a human on a controller, replay re-simulation, Pokemon Stadium transformations.
What the sim does: everything else, in a small fraction of the time (one run of an exchange takes about a
millisecond). [SIM.md](SIM.md) has the details and the limits.

### 4. Replays (`ssbm/replay`)

`slp.py` parses a Slippi replay with the standard library only, and `slpwrite.py` writes one. `corpus.py` decodes
every replay of a set once into a columnar frame cache (`data/cache/frames`), after which a question over thousands
of games takes seconds: `corpus.scan(set, fn, ...)` calls your function on each cached game. `resim.py` re-simulates
a replay exactly in Dolphin, the way Slippi's own playback does. `ranked.py` downloads public ranked games of one
character as a set. `shield_episodes.py` and `ledgedashes.py` are detectors over the cache (heuristic: they read
intent off state sequences).

A replay set is a folder under `data/replays/`. The set `mine` is the user's own games and is used only for questions
about their own play.

### 5. Engine-Level Analysis (`ssbm/analysis`)

The pieces behind the bigger tools: on-shield frame advantage and punish tables (`shield_safety.py`), one exchange
over spacings and timings (`exchange.py`), stage collision lines and frozen stage conditions (`stagegeo.py`,
`stagecond.py`), hitbox reach (`reach.py`), recoveries and edgeguards (`recovery*.py`, `eg_moves.py`, `edgeguard.py`,
`eglib.py`). Their outputs are stored under `data/analysis` and reused.

### 6. The Tools (`ssbm/mcp`)

`tools.py` is a registry: a function with the `@tool(schema, description)` decorator becomes a tool, JSON in and JSON
out. The same functions are served three ways: over MCP on stdio (`server.py`, what `.mcp.json` starts), from the
shell (`python -m ssbm.mcp call NAME '{...}'`), and by direct call from the app. A tool error comes back as a message
the caller can act on, never a silent fallback.

Tools that wrap code outside `ssbm/mcp` live next to that code in files named `ssbm/<package>/mcp_<topic>.py` and are
found by file name, so `tools.py` imports nothing it does not need and a checkout without a file simply has fewer
tools. A module may define `smoke(check)` to add itself to `scripts/mcp_smoke.py`.

`engine_scene` keeps its engines up between calls, so the first call boots and later ones take milliseconds.
`docs/TOOLS.md` lists every tool.

### 7. The App (`ssbm/app`)

No language model is involved. A question becomes an answer in four prewritten steps, and nothing leaves the PC:

1. `lexicon.py` finds the characters, moves, numbers and topics in player language ("shiek", "knee", "upsmash",
   "cc grab", "OOS").
2. `nlu.py` finds the nearest prewritten questions in the seed library (`seeds.json`). The nearest seeds vote for an
   intent and the best one's slots are refilled from the question by rule.
3. `intents.py` expands the intent into one exact tool call, or a short prepared search of several engine scenes
   (a KO percent, the matchup sheet).
4. `say.py` words the result: short sentences and small tables.

`evaluate.py` measures the routing on questions the seeds have never seen. `packs.py` builds the optional data
(on-shield tables, edgeguard libraries). `mygames.py` and `progress.py` are the user's own replays as a set and two
habits charted over time.

`ui.py` holds the app itself: first-run setup, the menus, the forms. It talks to the user through a small console
interface (print a line, ask a question, choose from a list, show progress), and the menus are described as data.
That is what lets one app have two faces.

### 8. The GUI (`ssbm/app/gui`)

The clickable app is a second input and output backend of the same app, not a second app. A local web server
(standard library, bound to 127.0.0.1 on a random port, every request checked against a per-launch token) serves a
page of plain JavaScript with no build step and no CDN. Each thing you start is a job: the same app call the
terminal would make, on a worker thread, with its prints, tables, prompts and progress turned into events the page
shows. The tiles and forms are drawn from the same menu tree and intent slots the terminal uses, so a new intent
appears in both without extra work.

Jobs run in lanes that keep the machine usable: light lookups in parallel, engine scenes one at a time, and long
builds one at a time as child processes that can be cancelled. Engines are never paused, only finished or closed.

`scripts/app/build.py` packs all of it, with Python and NumPy, into the one `melee.exe`.

### 9. Scenario Studio (`ssbm/studio`)

A separate local web app (`python -m ssbm.studio`, 127.0.0.1:8740) for building one moment by hand. The page draws
the stage's collision lines and each fighter's size from the ground truth, snaps a dropped fighter to floors,
platforms and ledges, and edits a scenario (`ssbm/scenario.py`: stage, players, state presets, percents, velocities,
timers). To engine hands it to `ssbm/engine/session.py`, one visible Dolphin kept between applies: it boots the match
once, keeps a base savestate, and writes each scenario in with `ssbm/engine/apply.py`, frozen. Step, play and reset
work on that session. Replays come in through `ssbm/replay/convert.py` (any frame as a scenario) and
`ssbm/replay/resim.py` (Exact in engine: the replay re-simulated to that frame, verified against the recording, and
the session parked on it).

The server has an extension point: a module named `ssbm/<package>/studio_<topic>.py` is found by file name and adds
routes and a feature name with `route()`; the page shows a panel (Analyze, an option search, a replay's moments, a
knowledge panel) only when `/api/meta` lists its feature. The studio in this repository ships the editor, replays
and the engine session, with none of those panels.

## Where Data Lives

| Path | What | Made By |
| --- | --- | --- |
| `local.toml` | Your settings | Setup, or by hand |
| `external/melee-decomp` | The decomp's source, pinned | Setup |
| `external/dolphin-scripting` | Felk's scripting Dolphin | `setup --dolphin` |
| `data/gt` | Ground truth from your disc; `data/gt/live` is measured frame data | Setup, `ssbm.gt.live` |
| `data/simlight` | The sim's build, game files and layout map | `setup --sim` |
| `data/engine/users` | One Dolphin user folder per engine instance | The engine |
| `data/replays/<set>` | Replay sets | You, `ssbm.replay.ranked` |
| `data/cache/frames` | The replay frame cache | `ssbm.replay.corpus` |
| `data/analysis` | On-shield tables, recovery libraries, ledgedash references | The packs and tools |
| `scenarios/` (tracked) | Example frozen moments (JSON) that `recovery_lib`, `recovery_replays` and your own scripts can start from | Hand-written |
| `clips/` (tracked) | Clip specs for `python -m ssbm.clips`; one example | Hand-written |

None of `data/`, `external/` or `local.toml` is ever committed.

## How To Extend It

- **A one-off question in Python.** `ssbm.engine.quick.Scene` for the engine, `ssbm.replay.corpus.scan` for
  replays. Read the trap list in `quick.py`'s docstring first.
- **A new tool.** Write the function, decorate it with `@tool`, give it a schema and a description that lists the
  accepted values. Keep it one job with a JSON answer. Add a smoke check and a line in `docs/TOOLS.md`.
- **A new kind of question in the app.** An intent in `intents.py` (typed slots, and the exact tool call it expands
  to), seeds in `seeds.json`, wording in `say.py`. It shows up in the Ask box, the terminal menus and the GUI forms.
  Run the `dev` evaluation sets, and leave the held-out sets alone.
- **A new character nickname or piece of slang.** One string in `lexicon.py`.
- **A studio panel.** A `ssbm/<package>/studio_<topic>.py` module that calls `ssbm.studio.server.route()` for its
  routes (long work through `start_job`), plus an element with `data-feature` in `ssbm/studio/static/index.html`.
- **A new engine capability.** If it changes a worker, a hook or a layout, it is not done until
  `python -m ssbm.sim check` passes. Add a case to `ssbm/sim/check.py` that exercises it on both engines.
- **Another platform.** The code is Windows first: Dolphin control, hidden windows and the file dialogs use Win32
  calls. The parsers, the replay code, `ssbm/mech` and the sim's worker are plain Python and should travel.

## What Is Proven And What Is Not

The README's table is the short form. In more detail, the experimental parts and why:

- **The GUI** is a first release. The terminal menus are the reference when they disagree.
- **The ledgedash search** covers a plain ledgedash only. Regrabs, bonks and other routes onto the stage are not
  covered. **Tightness** gives exact frame and angle windows, but its "chance a human lands it" rests on timing
  spreads measured from ranked players' ledgedashes, so read those percentages as estimates.
- **Pokemon Stadium transformations** exist on Dolphin only, because the sim is built as Frozen Stadium.
- **The replay detectors** read intent off state sequences. They are right most of the time and wrong in ways that
  matter for rare events, so watch a few of the example games a tool returns before trusting a small count.
- **The edgeguard libraries** have engine-built recovery families for Fox and Falco. Every other character's
  recoveries come from the replay sets on your PC, so they are only as wide as those sets.
- **The routing evaluation sets** include a Jigglypuff-focused question set. Routing for other characters works
  by the same rules but is measured less.
- **My Progress** has master-level targets for two characters. `python -m ssbm.app progress targets SET CHAR`
  computes them for another from a replay set.
- **The native Windows sim** is newer than the WSL build. `python -m ssbm.sim check --native` and
  `scripts/studies/sim_native/equal.py` are its proofs; run them after changing its flags.
- **Clips**, where the package ships, render on Dolphin only and need Pillow.
