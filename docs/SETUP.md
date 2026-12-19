# Getting Started

Everything runs on your own PC. You need Windows, about 1 GB of disk, and your own Super Smash Bros. Melee disc image,
NTSC 1.02. The disc image is only ever read. Nothing from it is in this repository: what is derived from it is
generated on your machine under `data/`, and downloads go to `external/`.

## The One-File App

`melee.exe` is the whole project as one file, for someone with no Python and no Git. Build it with
`python scripts/app/build.py` (result: `dist/app/melee.exe`), or take it from a release if one is offered. Put it in a
folder of its own and open it. It keeps everything in `melee-files` next to itself (set `MELEE_HOME` to choose another
place) and installs nothing anywhere else.

The first run asks two things: which character you play, and where your disc image is. Then it does the same setup as
the source install below, step by step, and tells you in plain words if a step did not work. Run it again at any time:
finished steps are skipped.

## Working On The Code Without Python

melee.exe can stand in for Python in a copy of this repository, so you can change the code with nothing installed.
Download the repository (Code, then Download ZIP on GitHub, and unpack it; or clone it if you have Git), put
`melee.exe` from a release in its top folder, next to `pyproject.toml`, and use it wherever these pages say `python`:

```
melee.exe -m ssbm.doctor setup --iso "D:/path/to/Melee.iso" --dolphin --sim
melee.exe scripts/mcp_smoke.py
melee.exe -m ssbm.app
```

In that folder the .exe runs the folder's own code, so your edits take effect at once; it unpacks nothing and changes
no file of the repository. Claude Code started there uses it for the `melee` tools too (`scripts/mcp.cmd`). The one
limit: its Python carries NumPy and the standard-library modules the code already uses, so a change that needs another
package (or a standard module nothing imported before) needs a real Python install.

## From Source

You need Python 3.12 or newer, and Git or the repository's ZIP.

```bash
git clone <this repo> lincorp-labs
cd lincorp-labs
pip install -e .
python -m ssbm.doctor setup --iso "D:/path/to/Melee.iso" --dolphin --sim
python scripts/mcp_smoke.py
```

What `setup` does, and only for the parts that are missing:

1. Writes `local.toml` with your disc image path. Leave out `--iso` if Slippi Launcher already knows where it is.
2. Fetches the decompilation's source at the tested commit into `external/` (about 5 MB). It is used for names and
   struct offsets only.
3. Reads the game data from your disc into `data/gt`.
4. With `--dolphin`: downloads Felk's scripting Dolphin (24 MB, checksum verified) into `external/`. The archive is a
   `.7z`; setup unpacks it with 7-Zip if you have it and fetches a small unpacker if you do not.
5. With `--sim`: builds the fast engine on Windows itself. A portable compiler (78 MB, checksum verified) and the
   engine's source (3 MB) are downloaded; about 5 minutes, 550 MB on disk, no admin rights, no WSL.

`python -m ssbm.doctor` on its own changes nothing. It lists every piece, what works now, and the exact command for
whatever is missing. The smoke test skips the checks your setup cannot run yet and says why.

## What Works At Each Stage

The first stage is needed by all the others. The others are independent of each other.

| Stage | What It Takes | What You Get |
| --- | --- | --- |
| Ground truth | `setup` (disc image and decomp) | `python -m ssbm.iso info`, `python -m ssbm.gt.fighters show Fx AttackAirN`, the tools `states` and `lookup` |
| Dolphin engine | `setup --dolphin`, and any Slippi online replay for UCF (see below) | `engine_scene` on the real game, exact replay re-simulation (`python -m ssbm.replay.resim game.slp`), the special moves' details in the frame data |
| Sim engine | `setup --sim`, then `python -m ssbm.sim check --native` | `engine_scene` in milliseconds; the default engine once built |
| Frame data | An engine, then `python -m ssbm.gt.live --sections moves,landing,throws,ledge --workers 4` (add `--only Fx,Sk` to start small), and on Dolphin `python -m ssbm.gt.live_specials` | The tool `frame_data` |
| Replays | `.slp` files in `data/replays/<name>`, then `python -m ssbm.replay.corpus build --sets <name>` | `replay_sets`, `replay_query`, `shield_episodes`, `ledgedash_review` |

Notes on four of them:

- **UCF.** Dolphin runs use UCF, the way the game is played online, and read the codes from any Slippi online replay.
  Any one works: one of yours named by `codes_replay` in `local.toml`, or a ranked game fetched with
  `ssbm.replay.ranked` (used by itself when `codes_replay` is not set). `SSBM_CODES=none` runs vanilla 1.02 instead.
- **The sim.** melee-sim-light runs the game's own logic without an emulator. Trust it only after
  `python -m ssbm.sim check` (the same cases on Dolphin and on the sim, every frame compared) says all cases match.
  If its build fails, everything still runs on Dolphin, with the same answers and more waiting. The WSL build
  (`python -m ssbm.sim build` in Ubuntu 24.04) is the older, longer-proven route. See [SIM.md](SIM.md).
- **Frame data.** It is measured once per character. On the sim, moves, landing lag, throws and ledge options take
  seconds to a minute. Only the special moves' details need Dolphin (`SSBM_ENGINE=dolphin python -m
  ssbm.gt.live_specials --only Fx`, about 8 minutes a character); on the sim that command says so and writes nothing.
  The app also measures a character the first time you ask about it.
- **Replays.** Your own games are the set `mine`: `python -m ssbm.app mygames [PATH]` points it at a folder or a zip
  and finds your connect code. Real ranked games of one character come from a public anonymized dataset:
  `python -m ssbm.replay.ranked list FOX`, then `fetch FOX master-master --max 300 --build` (sizes and a time estimate
  are shown before anything is downloaded).

## Optional Extras

Each is offered by the app's Setup with its time shown first, and each can be skipped.

- **On-shield tables** for your character: `python -m ssbm.app packs build shield`. About 20 minutes on the sim.
  The `shield` tool and the "is it safe on shield" questions read them.
- **Edgeguard libraries**: `python -m ssbm.app packs build edgeguard`. Fox's and Falco's Firefox families are built
  in the engine (about 2 minutes a stage); every other character's recoveries come from your replay sets.
- **Real-edgeguard index** from your replay sets: `python -m ssbm.app packs build similar`.
- **Ledgedash reference tables.** A review of real ledgedashes compares each attempt with the engine's best on that
  stage. On a fresh PC those references are not measured yet, and without them the "best" and "frames lost to"
  columns stay empty. The app offers to measure them the first time they are needed (about a minute a stage on the
  sim); from the shell, pass `"refs": true` to `ledgedash_review`.

## Settings

`local.toml` in the repo root (never committed; `local.toml.example` shows the keys). Every key is optional.

| Key | Meaning |
| --- | --- |
| `iso_path` | Your NTSC 1.02 disc image. Otherwise `SSBM_ISO`, otherwise Slippi Launcher's own setting |
| `codes_replay` | Any Slippi online replay: Dolphin reads the UCF codes from it. Otherwise a fetched ranked game |
| `main` | Your character's code (`Fx`, `Ms`, `Pr`, ...): what "I" and "my" mean in the app |
| `me_code` | Your Slippi connect code, for example `ABCD#123`: picks your port in the set `mine` |
| `my_replays` | The folder, or list of folders, of your own replays. Otherwise Slippi Launcher's replay folder |
| `progress_focus` | The two habits My Progress charts |

Environment variables that matter day to day: `SSBM_ENGINE=sim|dolphin` picks the engine, `SSBM_SIM_NATIVE=1` picks
the Windows build of the sim over the WSL one, `SSBM_CODES=none` turns the gameplay codes off, and
`SSBM_ENGINE_VISIBLE=0` keeps an engine window hidden where it would otherwise show.

## Using It

The app:

```bash
python -m ssbm.app                 # the clickable app, in your browser, on 127.0.0.1 only
python -m ssbm.app --terminal      # numbered menus and an Ask prompt instead
python -m ssbm.app ask "can i crouch under falcon's grab"
python -m ssbm.app route "..."     # only show how a question is read, without running it
```

Every answer starts with "Reading this as: ...", so a wrong reading is visible at once. Rephrase, or use the menus
and forms, which ask for each piece.

From a shell:

```bash
python -m ssbm.mcp list                            # the tools and their arguments
python -m ssbm.mcp call frame_data '{"char": "Sk", "move": "nair"}'
python -m ssbm.mcp call engine_scene @scene.json   # arguments from a file
```

PowerShell strips the quotes inside inline JSON, so use the `@file.json` form there. Git Bash takes it inline.

In Claude Code: open the folder and ask. See `docs/CLAUDE_CODE.md`.

## If Something Does Not Work

Run `python -m ssbm.doctor` first, then look in `docs/FAQ.md`.
