# Lincorp Labs

[![CI](https://github.com/Lincorp-Labs/lincorp-labs/actions/workflows/ci.yml/badge.svg)](https://github.com/Lincorp-Labs/lincorp-labs/actions/workflows/ci.yml)

Ask Melee questions in plain English. The real game engine runs on your PC and answers. New to the terms? See the
[Glossary](docs/FAQ.md#glossary).

![The app answering a question in the browser](docs/media/app.png)

## Quickstart

You need Windows and your own NTSC 1.02 disc image. First setup takes about 10 minutes and 1 GB.

The easy way: put `melee.exe` from a release in its own folder and open it. No Python needed. If Windows says it
protected your PC, choose More info, then Run anyway.

From source, with Python 3.12+ and Git:

```bash
git clone <this repo> lincorp-labs
cd lincorp-labs
pip install -e .
python -m ssbm.doctor setup --iso "D:/path/to/Melee.iso" --dolphin --sim
python -m ssbm.app
python -m ssbm.app ask "can i crouch under falcon's grab"
```

Setup only reads your disc. Then the app opens in your browser, and the last line asks one question. To work without
Python, see [here](docs/SETUP.md#working-on-the-code-without-python). Not sure what to ask? See the
[examples](examples/README.md). Use Claude Code? Open this folder in it and ask ([more](docs/CLAUDE_CODE.md)).

## Scenario Studio

```bash
python -m ssbm.studio --open
```

Drag characters onto a stage, then load that moment in the real game and step it frame by frame.

![Scenario Studio: Fox on the ledge, Marth on stage, sent to the engine with its live hurtboxes](docs/media/studio.png)

## What Is Experimental

Everything not listed here is solid. NTSC 1.02 only, Windows first.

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

## Read More

[Examples](examples/README.md), [Setup](docs/SETUP.md), [Tools](docs/TOOLS.md), [Findings](docs/FINDINGS.md),
[FAQ](docs/FAQ.md), [Claude Code](docs/CLAUDE_CODE.md), [Architecture](docs/ARCHITECTURE.md),
[The Sim](docs/SIM.md), [Clips](docs/CLIPS.md), [Contributing](CONTRIBUTING.md).

## License

MIT. See [LICENSE](LICENSE), [NOTICE](NOTICE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md). This repo holds
no disc image, game files or replays. Not affiliated with Nintendo or HAL Laboratory.
