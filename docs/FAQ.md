# FAQ

Run `python -m ssbm.doctor` first. It changes nothing, and it gives the command for anything missing.

## The Basics

### Is My Stuff Safe?

Yes. It only reads your disc image and never writes to Slippi Launcher's files. Your questions, replays and results
stay on your PC. It goes online only for downloads you agree to, and its page is served from 127.0.0.1.

### Is An AI Answering?

Not in the app. Your question is matched to a fixed tool call and the engine runs it. Claude Code is an optional extra.

## Setup

### The "Best" And "Frames Lost To" Columns Show A Dash

A new PC has not measured the best ledgedash per stage yet. Let the app measure it once (about a minute a stage), or
add `"refs": true` to the `ledgedash_review` call.

### "There Is No Frame Data For This Character Yet"

Say yes when the app offers, or run
`python -m ssbm.gt.live --sections moves,landing,throws,ledge --only Fx --workers 4`. Special moves need Dolphin:
`python -m ssbm.gt.live_specials --only Fx` with `SSBM_ENGINE=dolphin`, about 8 minutes a character.

### The Doctor Says There Is No Replay To Read UCF Codes From

Set `codes_replay` in `local.toml` to one of your online replays, or fetch one with
`python -m ssbm.replay.ranked fetch ...`. Or set `SSBM_CODES=none` for plain 1.02. The sim does not need this.

### The Sim Build Failed

Everything still works on Dolphin, just slower. Run `python -m ssbm.doctor` to see the failed step. The native build
needs a CPU with FMA and about 550 MB. You can also build in WSL (`python -m ssbm.sim build` in Ubuntu 24.04). Trust
the sim only after `python -m ssbm.sim check` passes.

### Setup Stopped Halfway

Run it again. It skips the steps that are done.

### Dolphin's Archive Will Not Unpack

Setup tells you where the `.7z` file is. Unpack it into `external/dolphin-scripting` yourself.

### Windows Warns About melee.exe

The file is not signed. Build it yourself with `python scripts/app/build.py`, or run from source.

### How Do I Update Or Remove It?

Source: `git pull`, then `python -m ssbm.doctor`. The exe: run the newer `melee.exe` from the same folder. To remove
it, delete the folder (and `%LOCALAPPDATA%/MeleeLab` if the exe put its files there).

## Asking Questions

### The App Read My Question Wrong

Each answer starts with "Reading this as: ...". If it is wrong, name the characters and the move plainly, or use the
forms. `python -m ssbm.app route "..."` shows the reading without running it. Fix a phrasing for everyone with a seed
in `ssbm/app/seeds.json` or a nickname in `ssbm/app/lexicon.py`.

### What Do "I" And "My" Mean?

Your character, set in Setup (`main` in `local.toml`).

### A Question Says It Needs A Pack

Build the named pack from Setup or with `python -m ssbm.app packs build NAME`.

### Can I Trust The Answers?

Engine answers are the game itself, so check the "Reading this as" line, spacing, percent and DI. Replay answers show
what players did, not what is best. See `docs/FINDINGS.md` for known traps.

### Is The Sim The Same As The Game?

`python -m ssbm.sim check` compares both frame by frame. Hurtboxes can differ a little, so check close calls with
`backend: "dolphin"`. Pictures, replay re-simulation and Pokemon Stadium changes need Dolphin. See [SIM.md](SIM.md).

## Replays

### Can I Use My Own Games?

Yes: Replays, Import My Games in the app, or `python -m ssbm.app mygames [PATH]` with a folder or a zip.

### Where Do Other Players' Games Come From?

`python -m ssbm.replay.ranked` downloads games from a public, anonymized set of Slippi ranked games. It asks first.

### Replay Questions Return Nothing

Check `python -m ssbm.mcp call replay_sets '{}'`. A folder under `data/replays/` becomes a set after
`python -m ssbm.replay.corpus build --sets NAME`.

## Building On It

### PowerShell Breaks My JSON

Put the arguments in a file and pass `@args.json`, or use Git Bash.

### A Window Flashes During A Long Run

Use `python scripts/run_hidden.py --wait -- python -m ssbm.gt.live --workers 4`.

### How Many Engines Can I Run?

Up to 8 at once. Do not suspend them.

### Can I Add My Own Findings?

Yes. Add them to `NOTES.md` in the format its header shows.

## Glossary

- **Decomp**: Melee's code rebuilt in C by the community (doldecomp/melee).
- **Dolphin**: the GameCube emulator; this uses Felk's scripting version.
- **The sim**: melee-sim-light, the game's logic running fast without an emulator. See [SIM.md](SIM.md).
- **MCP**: Model Context Protocol, how Claude Code calls these tools (`.mcp.json`).
- **Claude Code**: Anthropic's command-line coding assistant; optional here.
- **UCF**: Universal Controller Fix, the codes used online.
- **GALINT**: invincible frames left on stage after a ledgedash.
- **ECB**: environmental collision box, the diamond the game uses to touch the stage.
- **DI / ASDI**: DI tilts a hit's launch angle; ASDI shifts you a little at the end of hitlag.
- **Jumpsquat**: the frames between pressing jump and leaving the ground.
- **OOS**: out of shield, an action taken from shield.
- **Logic frame**: one step of the game's logic (60 a second).
