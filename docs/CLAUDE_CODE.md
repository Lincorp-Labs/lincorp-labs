# Working In Claude Code

The repo works without any assistant: the app (`python -m ssbm.app`) and the command-line tools cover everything
below. This page is for people who like to ask questions in a Claude Code session opened at the repo root.

## What Is Wired Up

`.mcp.json` registers the MCP server `melee` (`python -m ssbm.mcp.server`, over stdio, with the repo root on
`PYTHONPATH`). Claude Code asks once whether to trust it. Its tools are the same functions the app and the shell use:

```
python -m ssbm.mcp list                 # every tool with its arguments
python -m ssbm.mcp list engine_scene    # one tool's full description
python -m ssbm.mcp call frame_data '{"char": "Fx", "move": "nair"}'
```

The skill `.claude/skills/melee-question` tells a session how to answer a situation question with those tools:
which tool fits which question, what each one needs set up first, the replay and engine APIs for what no tool
expresses, and the traps that have produced wrong numbers before. Claude Code picks it up by itself on questions like
"is Marth's down tilt safe on Fox's shield" or "how often do master Sheiks tech in place after a down throw".

## Before The First Question

Run `python -m ssbm.doctor`. The tools answer only from what is set up on your PC: `states` needs the disc ground
truth, `frame_data` the measured frame data, the engine tools the sim or Dolphin, and the replay tools at
least one replay set (docs/SETUP.md). The doctor names the step for each missing piece.

## Good To Know

- Python is the command `python` on your PATH (3.12 or newer). If yours is named differently, edit `command` in
  `.mcp.json`.
- The server keeps engine scenes open between calls and closes them when the session ends. Keep to at most 8
  engines at once on one PC.
- Nothing the tools do writes to your disc image or to Slippi Launcher's files.
- The tools are extended in `ssbm/mcp/tools.py`, or in a file `ssbm/<package>/mcp_<topic>.py` next to the code it
  wraps (found by file name). `python scripts/mcp_smoke.py` must pass after a change.
