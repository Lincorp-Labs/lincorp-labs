# Lincorp Labs

[![CI](https://github.com/Lincorp-Labs/lincorp-labs/actions/workflows/ci.yml/badge.svg)](https://github.com/Lincorp-Labs/lincorp-labs/actions/workflows/ci.yml)

Ask Melee questions in plain English. The real game engine runs on your PC and answers. New to the terms? See the
[Glossary](docs/FAQ.md#glossary).

![The app answering a question in the browser](docs/media/app.png)

## Download And Run

If a release has `melee.exe`, put it in its own folder and open it. No Python or Git needed. If Windows says it
protected your PC, choose More info, then Run anyway. Setup may ask to install Microsoft's Visual C++ runtime.

No release? Build it with `python scripts/app/build.py` (makes `dist/app/melee.exe`). To work on the code without
Python, see [here](docs/SETUP.md#working-on-the-code-without-python).

You need your own NTSC 1.02 disc image. First setup takes about 10 minutes and 1 GB.

## Install From Source

You need Windows, Python 3.12 or newer, and Git.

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

Line 1 sets up from your disc (it never writes to it). Line 2 opens the app in your browser (`--terminal` for menus).
Line 3 asks one question. `python -m ssbm.doctor` alone shows what works and how to fix the rest.

Not sure what to ask? See the [examples](examples/README.md).

## Scenario Studio

```bash
python -m ssbm.studio --open
```

Drag characters onto a stage and set their state. Press To engine to load that moment in the real game, then step it
frame by frame. You can also turn any replay frame into a scenario. Scenarios save under `scenarios/`.

![Scenario Studio: Fox on the ledge, Marth on stage, sent to the engine with its live hurtboxes](docs/media/studio.png)

## Claude Code

Open the folder in Claude Code and ask. `.mcp.json` adds the `melee` tools. The `melee-question` skill tells Claude
how to use them.

## What Is Solid And What Is Experimental

Solid: setup doctor, frame data from your disc, the engine on Dolphin and the sim (`python -m ssbm.sim check`),
mechanics formulas, the MCP server (`python scripts/mcp_smoke.py`), replays, on-shield tables, the app menus and the
one-file build.

| Experimental Part | Notes |
| --- | --- |
| The browser app | First release |
| Scenario Studio | Dolphin only |
| Ledgedash search, input tightness | Narrow coverage |
| Pokemon Stadium transformations | Dolphin only |
| Ranked games, replay detectors | Detectors are guesses |
| Edgeguard and recovery libraries | Engine-built for Fox and Falco only |
| Question routing tests | Mostly Jigglypuff |
| My Games, My Progress | Two characters so far |
| Engine clips (GIFs) | Dolphin only, optional |
| Native Windows sim | WSL build is proven |

Limits: NTSC 1.02 only, Windows first. UCF on Dolphin needs a Slippi online replay: set `codes_replay` in
`local.toml`, or fetch one with `ssbm.replay.ranked`.

## No Game Data Here

No disc image, game files or replays are in this repo. Your disc's files go in `data/`, downloads in `external/`.
Neither is committed. Not affiliated with Nintendo or HAL Laboratory. See [NOTICE](NOTICE).

## Read More

[Examples](examples/README.md), [Getting Started](docs/SETUP.md), [Architecture](docs/ARCHITECTURE.md),
[Tools Reference](docs/TOOLS.md), [Findings](docs/FINDINGS.md), [Working In Claude Code](docs/CLAUDE_CODE.md),
[FAQ](docs/FAQ.md), [Contributing](CONTRIBUTING.md), [SIM.md](docs/SIM.md), [CLIPS.md](docs/CLIPS.md).

## License

MIT. See [LICENSE](LICENSE), [NOTICE](NOTICE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
