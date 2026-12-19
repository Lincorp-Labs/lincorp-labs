# FAQ

Run `python -m ssbm.doctor` first. It gives the command for anything missing.

## The Basics

### Is My Stuff Safe?

Yes. It only reads your disc image and never writes to Slippi Launcher's files. Your questions, replays and results
stay on your PC. It goes online only for downloads you agree to.

### Is An AI Answering?

Not in the app. Your question is matched to a fixed tool call and the engine runs it.

## Setup

### The "Best" And "Frames Lost To" Columns Show A Dash

A new PC has not measured the best ledgedash per stage yet. Let the app measure it once (about a minute a stage).

### "There Is No Frame Data For This Character Yet"

Say yes when the app offers, or see Frame Data in [Setup](SETUP.md#what-works-at-each-stage).

### The Doctor Says There Is No Replay To Read UCF Codes From

See [Replays](SETUP.md#replays) in Setup. The sim does not need this.

### Dolphin's Archive Will Not Unpack

Setup tells you where the `.7z` file is. Unpack it into `external/dolphin-scripting` yourself.

### Windows Warns About melee.exe

The file is not signed. Build it yourself, or run from source.

### How Do I Update Or Remove It?

Source: `git pull`, then `python -m ssbm.doctor`. The exe: run the newer `melee.exe` from the same folder. To remove
it, delete the folder (and `%LOCALAPPDATA%/MeleeLab` if the exe put its files there).

## Asking Questions

### The App Read My Question Wrong

If "Reading this as: ..." is wrong, name the characters and the move plainly, or use the forms.
`python -m ssbm.app route "..."` shows the reading without running it.

### A Question Says It Needs A Pack

Build the named pack from Setup in the app, or see [Optional Extras](SETUP.md#optional-extras).

### Can I Trust The Answers?

Engine answers are the game itself, so check the "Reading this as" line, spacing, percent and DI. See
[Findings](FINDINGS.md) for known traps.

### Is The Sim The Same As The Game?

Almost. See [SIM.md](SIM.md).

### Replay Questions Return Nothing

A folder under `data/replays/` becomes a set only after the build step in [Setup](SETUP.md#what-works-at-each-stage).

### PowerShell Breaks My JSON

Put the arguments in a file and pass `@args.json`, or use Git Bash.

## Glossary

- **Decomp**: Melee's code rebuilt in C by the community (doldecomp/melee).
- **Dolphin**: the GameCube emulator; this uses Felk's scripting version.
- **The sim**: melee-sim-light, the game's logic running fast without an emulator.
- **MCP**: Model Context Protocol, how Claude Code calls these tools.
- **Claude Code**: Anthropic's command-line coding assistant; optional here.
- **UCF**: Universal Controller Fix, the codes used online.
- **GALINT**: invincible frames left on stage after a ledgedash.
- **ECB**: environmental collision box, the diamond the game uses to touch the stage.
- **DI / ASDI**: DI tilts a hit's launch angle; ASDI shifts you a little at the end of hitlag.
- **Jumpsquat**: the frames between pressing jump and leaving the ground.
- **OOS**: out of shield, an action taken from shield.
- **Logic frame**: one step of the game's logic (60 a second).
