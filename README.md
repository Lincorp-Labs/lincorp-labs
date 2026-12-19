# Lincorp Labs

[![CI](https://github.com/Lincorp-Labs/lincorp-labs/actions/workflows/ci.yml/badge.svg)](https://github.com/Lincorp-Labs/lincorp-labs/actions/workflows/ci.yml)

Ask Super Smash Bros. Melee questions in plain English and get answers from the real game engine, running on your own
PC. "What percent does Puff's Rest kill Fox", "can I crouch under Falcon's grab", "is my back air safe on Marth's shield":
each one is set up in the game, run frame by frame, and read back as a short answer.

Under the app is a toolkit you can build on: a scripted engine harness (Dolphin and a fast emulator-free build of the
game's own logic), frame data measured from your own disc, a Slippi replay parser and frame cache, and an MCP server
that hands all of it to Claude Code as one-line tool calls. New to the terms? See the [Glossary](docs/FAQ.md#glossary).

![The app answering a question in the browser](docs/media/app.png)

## Download And Run

The repository holds source only. If a release offers `melee.exe`, put it in a folder of its own and open it: it needs
no Python and no Git, keeps everything in a `melee-files` folder next to itself, and installs nothing anywhere else.
The file is not code-signed, so Windows may say it protected your PC: choose More info, then Run anyway. The one thing
setup may add to Windows is Microsoft's Visual C++ runtime, which Dolphin needs; most PCs already have it, and if yours
does not, Windows asks your permission before Microsoft's installer runs.
Without a release, build the same file yourself with `python scripts/app/build.py` (about a minute, result in
`dist/app/melee.exe`), or run from source as below. To change the code without installing Python, put melee.exe in a
copy of this repository and use it in place of `python` ([how](docs/SETUP.md#working-on-the-code-without-python)).

You bring your own NTSC 1.02 disc image. First-run setup takes about 10 minutes and 1 GB.

## Install From Source

Windows, Python 3.12 or newer, Git.

```bash
git clone <this repo> lincorp-labs
cd lincorp-labs
pip install -e .
```

## Quickstart

```bash
python -m ssbm.doctor setup --iso "D:/path/to/Melee.iso" --dolphin --sim
python -m ssbm.app
python -m ssbm.app ask "can i crouch under falcon's grab"
```

The first line reads your disc image (it is never written to), fetches the pinned pieces it needs and builds the fast
engine. The second opens the clickable app in your browser, on your own machine only; add `--terminal` for the
numbered menus instead. The third asks one question from the shell. `python -m ssbm.doctor` on its own changes
nothing and lists what works and the exact fix for anything missing.

Not sure what to ask, or what it can do? The [examples](examples/README.md) folder has questions of every kind, sorted
by what you want to know, each with the real answer it gets.

## Scenario Studio

```bash
python -m ssbm.studio --open
```

Build a moment by hand: drag characters onto a stage, where they snap to floors, platforms and ledges, then set
percent, state, facing, velocities and timers. Press To engine and the real game boots with that exact moment, frozen.
From there you can step it a frame at a time, play it, and reset to the start. Open a Slippi replay to scrub through it
and turn any frame into a scenario, or use Exact in engine to re-simulate the replay up to that frame for the precise
game state. Scenarios save as JSON under `scenarios/`.

![Scenario Studio: Fox on the ledge, Marth on stage, sent to the engine with its live hurtboxes](docs/media/studio.png)

## Claude Code

In Claude Code, open the folder and ask: `.mcp.json` registers the `melee` tools and the `melee-question` skill tells
Claude how to use them.

## What Is Solid And What Is Experimental

This started as one person's experiments and is released as is. Parts of it have been checked hard and parts are a
first attempt. The table says which is which.

| Part | Status | Notes |
| --- | --- | --- |
| Setup doctor, disc and decomp parsing | Solid | `python -m ssbm.doctor`, `ssbm/iso.py`, `ssbm/decomp.py` |
| Ground truth and measured frame data (`ssbm/gt`) | Solid | Generated from your disc into `data/`, never shipped |
| Engine harness on Dolphin and on the sim (`ssbm/engine`, `ssbm/sim`) | Solid | `python -m ssbm.sim check` compares the two every frame |
| Mechanics formulas (`ssbm/mech`) | Solid | Each mirrors a named decomp function |
| MCP server and its smoke test (`ssbm/mcp`) | Solid | `python scripts/mcp_smoke.py` |
| Replay parser, writer, frame cache, exact re-simulation | Solid | `ssbm/replay` |
| On-shield tables, the exchange tool, stage geometry | Solid | `ssbm/analysis` |
| The app's menus and plain-English router, the one-file build | Solid | `ssbm/app`, `scripts/app` |
| The clickable GUI | Experimental | First release |
| Scenario Studio | Experimental | Dolphin only; `python scripts/studio_smoke.py` |
| Ledgedash search and input tightness | Experimental | Narrow coverage, see the tool notes |
| Pokemon Stadium transformations | Experimental | Dolphin only |
| Ranked game download and the replay detectors | Experimental | The detectors are heuristics |
| Edgeguard and recovery libraries | Experimental | Engine-built recoveries for Fox and Falco only; others come from your replay sets |
| Routing evaluation sets | Experimental | Include a Jigglypuff-focused question set; other characters are measured less |
| My Games and My Progress | Experimental | Master-level targets for two characters so far |
| Engine clips (GIF renders) | Experimental | Dolphin only, optional extra; one example spec in `clips/` |
| Native Windows build of the sim | Experimental | The WSL build is the long-proven one |

Known limits: NTSC 1.02 only, Windows first, and UCF on Dolphin reads its codes from any Slippi online replay: one
of yours via `codes_replay` in `local.toml`, or a ranked game fetched with `ssbm.replay.ranked`.

## No Game Data Here

Nothing from the game is in this repository: no disc image, no extracted files, no replays. Everything derived from
your disc is generated on your machine under `data/`, and downloads go to `external/`; neither folder is ever
committed. This project is not affiliated with Nintendo or HAL Laboratory. See [NOTICE](NOTICE).

## Read More

- [Examples](examples/README.md): what it can do and what to ask first, with real answers
- [Getting Started](docs/SETUP.md): setup stage by stage, and what works at each one
- [Architecture](docs/ARCHITECTURE.md): how the engine, the sim, the tools, the app and the GUI fit, for builders
- [Tools Reference](docs/TOOLS.md): every MCP tool in one line, with its arguments
- [Findings](docs/FINDINGS.md): engine facts and caveats worth knowing before you measure anything
- [Working In Claude Code](docs/CLAUDE_CODE.md): the MCP server and the skill
- [FAQ](docs/FAQ.md)
- [Contributing](CONTRIBUTING.md)

Also in `docs/`: [SIM.md](docs/SIM.md) (the fast engine and its limits) and [CLIPS.md](docs/CLIPS.md) (GIF renders).

## License

MIT for this project's own code. See [LICENSE](LICENSE), [NOTICE](NOTICE) and
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
