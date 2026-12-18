# FAQ

Run `python -m ssbm.doctor` before anything else. It changes nothing, lists every piece of the setup, and gives the
exact command for whatever is missing. Most questions below are one of its lines.

## The Basics

### What Do I Need?

Windows, about 1 GB of free disk, and your own Super Smash Bros. Melee disc image, NTSC 1.02. For the source install,
Python 3.12 or newer and Git. For `melee.exe`, nothing else.

### Does It Change My Disc Image Or My Slippi Setup?

No. The disc image is only read, and nothing writes to Slippi Launcher's files. Everything the project makes goes
into `data/`, `external/` and `local.toml` inside its own folder (or `melee-files` next to `melee.exe`).

### Does It Send Anything Anywhere?

No. Your questions, your replays and your results stay on your PC. The network is used only for downloads you agree
to: the decompilation's source, Felk's scripting Dolphin, a small unpacker, the sim's compiler and source (all pinned
and verified), and the public ranked replay dataset if you ask for it. The app's web page is served from 127.0.0.1
and is not reachable from other machines.

### Is A Language Model Answering?

Not in the app. A question is matched to a prewritten call by a seed library and rules, the engine runs it, and the
wording is templated. Claude Code is an optional second way in, through the MCP tools.

### Which Game Versions Work?

NTSC 1.02 only. The doctor tells you if your image is another revision. PAL and 1.00 or 1.01 are not supported.

### Does It Work On Linux Or macOS?

Not as a whole. Dolphin control, hidden windows and file dialogs use Windows calls. The parsers, the replay code and
the mechanics formulas are plain Python and run anywhere.

## Setup

### The "Best" And "Frames Lost To" Columns Show A Dash

This is a first-run gap in the ledgedash tables. A review of real ledgedashes compares every attempt with the best
ledgedash the engine can find on that stage, and a fresh PC has not measured those references yet. The app now says
so and offers to measure them once (about a minute a stage on the sim), and the setup wizard lists it as an optional
extra. From the shell, add `"refs": true` to the `ledgedash_review` call. After that the columns fill in and the
references are kept.

### "There Is No Frame Data For This Character Yet"

Frame data is measured from your own disc, once per character. Say yes when the app offers, or run
`python -m ssbm.gt.live --sections moves,landing,throws,ledge --only Fx --workers 4`. On the sim this takes seconds
to a minute. Only the special moves' details need Dolphin: `python -m ssbm.gt.live_specials --only Fx` with
`SSBM_ENGINE=dolphin`, about 8 minutes a character.

### The Doctor Says There Is No Replay To Read UCF Codes From

Dolphin runs use UCF and read the codes from any Slippi online replay: one of yours named by `codes_replay` in
`local.toml`, or any ranked game fetched with `python -m ssbm.replay.ranked fetch ...`. Or set `SSBM_CODES=none` to
run vanilla 1.02. The sim has UCF built in and needs no replay.

### The Sim Build Failed

Everything still works on Dolphin: same answers, more waiting. Run `python -m ssbm.doctor` to see the failing step.
The native build needs a processor with FMA (most from the last ten years) and about 550 MB. The WSL build
(`python -m ssbm.sim build` in Ubuntu 24.04) is the alternative. Either way, trust the sim only after
`python -m ssbm.sim check` says all cases match.

### Setup Stopped Halfway

Run it again. Finished steps are skipped, and the same goes for the analysis packs and the frame data measurement.

### Dolphin's Archive Will Not Unpack

It is a `.7z`. Setup uses 7-Zip if you have it and otherwise fetches a small verified unpacker. If both fail, setup
tells you where the verified archive is, and you can unpack it into `external/dolphin-scripting` yourself.

### Windows Warns About melee.exe

The file is not signed, so Windows may say the publisher is unknown. If you would rather not trust a download, build
it yourself with `python scripts/app/build.py`, or run from source.

### How Do I Update Or Remove It?

Source: `git pull`, then `python -m ssbm.doctor`. The exe: run the newer `melee.exe` from the same folder; it
replaces the code in `melee-files` and keeps your settings, data and notes. To remove everything, delete the folder.
Nothing is installed elsewhere, with one exception: if the exe's folder was not writable, its files are under
`%LOCALAPPDATA%/MeleeLab`.

## Asking Questions

### The App Read My Question Wrong

Every answer starts with "Reading this as: ...". If it is wrong, rephrase with the characters and the move named
outright, or use the tiles and forms, which ask for each piece. `python -m ssbm.app route "..."` shows the reading
without running anything. If a phrasing should work and does not, a seed in `ssbm/app/seeds.json` or a nickname in
`ssbm/app/lexicon.py` fixes it for everyone.

### What Do "I" And "My" Mean?

Your character, chosen on the first run and changed in Setup (`main` in `local.toml`). A move with no owner is also
read as yours.

### A Question Says It Needs A Pack

Some answers come from tables built once on your PC: on-shield safety, edgeguard libraries, the real-edgeguard index.
The message names the pack and its time. Build it from Setup or with `python -m ssbm.app packs build NAME`.

### Why Does The First Engine Question Take Longer?

The first one boots an engine. It stays up, so the next ones take milliseconds on the sim.

### Can I Trust The Answers?

An engine answer is the game itself running your situation, so it is as right as the situation is described: check
the "Reading this as" line, the spacing, the percent and the DI. Replay answers describe what players did, not what
is best. The parts marked experimental in the README deserve a second look, and `docs/FINDINGS.md` lists the known
traps.

### Is The Sim Really The Same As The Game?

It is a C build of the game's own logic, and `python -m ssbm.sim check` runs the same cases on Dolphin and on the sim
and compares every traced value of every frame. One exception: hurt capsule positions are reported but not part of
pass or fail, because the sim leaves out dynamic bones (Fox's tail, for one) and can differ by several units. Run a
close hit-or-whiff call again with `backend: "dolphin"`. Pictures, replay re-simulation and Pokemon Stadium
transformations exist on Dolphin only. [SIM.md](SIM.md) has the details.

## Replays

### Can I Use My Own Games?

Yes: Replays, Import My Games in the app, or `python -m ssbm.app mygames [PATH]` with a folder or a zip. A folder is
read where it is. The app finds your connect code and asks you to confirm it. Your replays stay on your PC.

### Where Do Real Players' Games Come From?

`python -m ssbm.replay.ranked` downloads games of one character and rank from a public, anonymized dataset of Slippi
ranked games. Sizes and a time estimate are shown before anything is downloaded, and nothing is fetched without a yes.

### Replay Questions Return Nothing

Check `python -m ssbm.mcp call replay_sets '{}'`. A folder under `data/replays/` becomes a set after
`python -m ssbm.replay.corpus build --sets NAME`.

## Building On It

### PowerShell Breaks My JSON

PowerShell strips the quotes inside inline JSON. Put the arguments in a file and pass `@args.json`, or use Git Bash.

### A Window Flashes Or Steals Focus During A Long Run

Engine windows are hidden, but a long queue can still let one show for a moment. Run it on a separate desktop:
`python scripts/run_hidden.py --wait -- python -m ssbm.gt.live --workers 4`.

### How Many Engines Can I Run?

Keep to 8 at once on one PC. Let engines finish or close them; do not suspend their processes.

### Where Do I Start Reading The Code?

`docs/ARCHITECTURE.md` for the map, then `ssbm/engine/quick.py` (a scene in ten lines), `ssbm/mcp/tools.py` (how a
tool is made) and `ssbm/app/intents.py` (how a question becomes a tool call). Every module's docstring is its
reference.

### Can I Add My Own Findings?

Yes. `NOTES.md` is yours to add to, in the format its header describes, and the `lookup` tool and the app's notes
search read it.

### Is This Affiliated With Nintendo?

No. It contains no code, assets or data from the game. See `NOTICE`.

## Glossary

- **Decomp**: the community decompilation of Melee into C (doldecomp/melee). This project reads names and struct
  offsets from it at runtime.
- **Dolphin**: the GameCube emulator. This project drives Felk's scripting fork of it, which runs Python inside the
  emulator.
- **The sim**: melee-sim-light, a C build of the game's own logic from the decomp that runs without an emulator, much
  faster. See [SIM.md](SIM.md).
- **MCP**: Model Context Protocol, the way Claude Code calls this project's tools (`.mcp.json` registers them).
- **Claude Code**: Anthropic's command-line coding assistant; optional here.
- **UCF**: Universal Controller Fix, the gameplay codes used online (dashback and shield drop).
- **GALINT**: ledge intangibility frames left after a ledgedash: how many frames you stay invincible on stage.
- **ECB**: environmental collision box, the diamond the game uses for a fighter's contact with the stage.
- **DI / ASDI**: directional influence (the stick bends a hit's launch angle) and automatic smash DI (a small shift
  from the held stick at the end of hitlag).
- **Jumpsquat**: the frames between pressing jump and leaving the ground.
- **OOS**: out of shield, an action taken from shield.
- **Logic frame**: one step of the game's logic (60 a second).
