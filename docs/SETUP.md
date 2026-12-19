# Getting Started

You need Windows, 1 GB of disk and your own Melee disc image (NTSC 1.02). The disc image is only read. Files made from
it go in `data/`. Downloads go in `external/`.

## The One-File App

`melee.exe` is the whole project in one file, with no Python needed. Get it from a release, or build it with
`python scripts/app/build.py` (output: `dist/app/melee.exe`). Open it in its own folder, pick your character and disc
image, and it sets itself up. Its files go in `melee-files` (`MELEE_HOME` changes this).

## Working On The Code Without Python

1. Download the repository (on GitHub: Code, then Download ZIP) and unpack it.
2. Put `melee.exe` in the top folder, next to `pyproject.toml`.
3. Use `melee.exe` wherever these pages say `python`:

```
melee.exe -m ssbm.doctor setup --iso "D:/path/to/Melee.iso" --dolphin --sim
melee.exe scripts/mcp_smoke.py
melee.exe -m ssbm.app
```

Your edits work at once. One limit: a change that needs a new package needs a real Python install.

## From Source

You need Python 3.12 or newer.

```bash
git clone <this repo> lincorp-labs
cd lincorp-labs
pip install -e .
python -m ssbm.doctor setup --iso "D:/path/to/Melee.iso" --dolphin --sim
python scripts/mcp_smoke.py
```

`setup` only does what is missing:

1. Saves your disc path in `local.toml`. Skip `--iso` if Slippi Launcher knows it.
2. Downloads the decomp source to `external/` (5 MB).
3. Reads game data from your disc into `data/gt`.
4. `--dolphin`: downloads Felk's scripting Dolphin (24 MB).
5. `--sim`: builds the fast engine. About 5 minutes, 550 MB, no admin rights.

`python -m ssbm.doctor` alone changes nothing. It shows what works and how to fix the rest.

## What Works At Each Stage

| Stage | What It Takes | What You Get |
| --- | --- | --- |
| Ground Truth | `setup` (needed by all others) | `python -m ssbm.iso info`, tools `states` and `lookup` |
| Dolphin | `setup --dolphin` | `engine_scene`, `python -m ssbm.replay.resim game.slp` |
| Sim | `setup --sim`, then `python -m ssbm.sim check --native` | `engine_scene` in milliseconds |
| Frame Data | An engine, then `python -m ssbm.gt.live --sections moves,landing,throws,ledge --workers 4` | The tool `frame_data` |
| Replays | `.slp` files in `data/replays/<name>`, then `python -m ssbm.replay.corpus build --sets <name>` | `replay_query` and the other replay tools |

Good to know:

- Dolphin reads UCF codes from any Slippi online replay (`codes_replay`). Without one it fetches a ranked game.
- Trust the sim only after its check passes. See [SIM.md](SIM.md).
- Special move frame data needs Dolphin: `SSBM_ENGINE=dolphin python -m ssbm.gt.live_specials --only Fx` (about 8
  minutes a character).
- Your own replays: `python -m ssbm.app mygames [PATH]`. Ranked games of one character:
  `python -m ssbm.replay.ranked list FOX`, then `fetch FOX master-master --max 300 --build`.

## Optional Extras

The app offers these and shows the time first.

| Extra | Command | Time |
| --- | --- | --- |
| On-Shield Tables | `python -m ssbm.app packs build shield` | About 20 minutes |
| Edgeguard Libraries | `python -m ssbm.app packs build edgeguard` | About 2 minutes a stage |
| Real-Edgeguard Index | `python -m ssbm.app packs build similar` | Uses your replays |
| Ledgedash References | `"refs": true` in `ledgedash_review` | About a minute a stage |

## Settings

All optional, in `local.toml` (see `local.toml.example`).

| Key | Meaning |
| --- | --- |
| `iso_path` | Your disc image (else `SSBM_ISO`, else Slippi Launcher's) |
| `codes_replay` | A Slippi online replay, for UCF codes |
| `main` | Your character (`Fx`, `Ms`, `Pr`, ...) |
| `me_code` | Your connect code, like `ABCD#123` |
| `my_replays` | Your replay folder(s) |
| `progress_focus` | The two habits My Progress charts |

Environment variables: `SSBM_ENGINE=sim|dolphin` picks the engine. `SSBM_SIM_NATIVE=1` picks the Windows sim over
WSL. `SSBM_CODES=none` turns codes off. `SSBM_ENGINE_VISIBLE=0` hides the engine window.

## Using It

```bash
python -m ssbm.app                 # the app in your browser (127.0.0.1 only)
python -m ssbm.app --terminal      # menus in the terminal
python -m ssbm.app ask "can i crouch under falcon's grab"
python -m ssbm.mcp call engine_scene @scene.json   # run one tool (use a JSON file in PowerShell)
```

If an answer's "Reading this as: ..." is wrong, rephrase. For more tools and Claude Code, see `docs/CLAUDE_CODE.md`.

## If Something Does Not Work

Run `python -m ssbm.doctor`, then read `docs/FAQ.md`.
