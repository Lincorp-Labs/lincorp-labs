# Getting Started

You need Windows, 1 GB of disk and your own Melee disc image (NTSC 1.02). The disc image is only read. Files made from
it go in `data/`, downloads in `external/`.

## The One-File App

Get `melee.exe` from a release, or build it with `python scripts/app/build.py` (output: `dist/app/melee.exe`). Open it
in its own folder, pick your character and disc image, and it sets itself up. It may ask to install Microsoft's Visual
C++ runtime. Its files go in `melee-files` (`MELEE_HOME` changes this).

## Working On The Code Without Python

1. Download the repository (on GitHub: Code, then Download ZIP) and unpack it.
2. Put `melee.exe` in the top folder, next to `pyproject.toml`.
3. Use `melee.exe` wherever these pages say `python`:

```
melee.exe -m ssbm.doctor setup --iso "D:/path/to/Melee.iso" --dolphin --sim
melee.exe -m ssbm.app
```

Your edits work at once. A new package needs a real Python install.

## From Source

Follow the [Quickstart](../README.md#quickstart). `setup` only does what is missing:

1. Saves your disc path in `local.toml`. Skip `--iso` if Slippi Launcher knows it.
2. Downloads the decomp source to `external/` (5 MB).
3. Reads game data from your disc into `data/gt`.
4. `--dolphin`: downloads Felk's scripting Dolphin (24 MB).
5. `--sim`: builds the fast engine. About 5 minutes, 550 MB, no admin rights. Check it as in [SIM.md](SIM.md).

`python -m ssbm.doctor` alone changes nothing. It shows what works and how to fix the rest. Run setup again if it
stops halfway: it skips the steps that are done.

## What Works At Each Stage

| Stage | What It Takes | What You Get |
| --- | --- | --- |
| Ground Truth | `setup` (needed by all others) | `python -m ssbm.iso info`, tools `states` and `lookup` |
| Dolphin | `setup --dolphin` | `engine_scene`, `python -m ssbm.replay.resim game.slp` |
| Sim | `setup --sim`, then its check | `engine_scene` in milliseconds |
| Frame Data | An engine, then `python -m ssbm.gt.live --sections moves,landing,throws,ledge --workers 4` | The tool `frame_data` |
| Replays | `.slp` files in `data/replays/<name>`, then `python -m ssbm.replay.corpus build --sets <name>` | The replay tools |

Add `--only Fx` to `ssbm.gt.live` for one character. Special moves need Dolphin, about 8 minutes a character:
`SSBM_ENGINE=dolphin python -m ssbm.gt.live_specials --only Fx`.

## Replays

Your own games: `python -m ssbm.app mygames [PATH]`, with a folder or a zip. Public ranked games of one character
(it asks before downloading):

```bash
python -m ssbm.replay.ranked list FOX
python -m ssbm.replay.ranked fetch FOX master-master --max 300 --build
```

UCF on Dolphin reads its codes from any Slippi online replay. Set `codes_replay`, or fetch a ranked game as above.
`SSBM_CODES=none` plays plain 1.02 instead. The sim does not need this.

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
| `main` | Your character (`Fx`, `Ms`, `Pr`, ...); "I" and "my" mean this |
| `me_code` | Your connect code, like `ABCD#123` |
| `my_replays` | Your replay folder(s) |
| `progress_focus` | The two habits My Progress charts |

Environment variables: `SSBM_ENGINE=sim|dolphin` picks the engine. `SSBM_SIM_NATIVE=1` picks the Windows sim over
WSL. `SSBM_CODES=none` turns codes off. `SSBM_ENGINE_VISIBLE=0` hides the engine window.

Long runs without a window flashing: `python scripts/run_hidden.py --wait -- CMD`. Menus in the terminal instead of
the browser: `python -m ssbm.app --terminal`. If something breaks, see the [FAQ](FAQ.md).
