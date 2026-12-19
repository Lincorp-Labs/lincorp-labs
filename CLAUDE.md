# Lincorp Labs: Notes For Claude Code

Melee's real engine, scripted: frame data measured from the user's own disc image, an engine harness on Dolphin and on
melee-sim-light, a Slippi replay parser and frame cache, the `melee` MCP server (`.mcp.json`) and the app
(`python -m ssbm.app`, a browser GUI; `--terminal` for the menus). Start with `README.md`, then `docs/ARCHITECTURE.md`.

A question about an in-game situation goes through the `melee-question` skill (`.claude/skills/melee-question`) and the
MCP tools first; Python only for what a tool cannot express, on `ssbm.replay.corpus` and `ssbm.engine.quick`. When `python` is not
installed and `melee.exe` sits in the repo root, run `melee.exe ARGS` wherever a doc says `python ARGS`. Nothing
works before setup: `python -m ssbm.doctor` says what is missing, `docs/SETUP.md` how to fix it.

## Rules

- Never write to the disc image or to Slippi Launcher's files; never commit `data/` (derived from the disc image),
  `external/` (downloaded at setup), `local.toml` or any replay.
- Names and offsets come from the decomp, parsed at runtime (`ssbm.decomp`, `ssbm.cstruct`, `ssbm.engine.layout`),
  never hand-copied. A parser that disagrees with the data raises.
- The engine is the authority; static frame timing is evidence. Say which rule produced a number.
- At most 8 engines at once, and never suspend one. Long engine runs go through `python scripts/run_hidden.py --wait --
  CMD` so no window flashes on Windows.
- Servers bind 127.0.0.1 only.
- Python 3.12, stdlib first (numpy is the one dependency, Pillow only for `ssbm/clips`). CLIs via `python -m`, each
  with a module docstring that is its documentation. A module that reimplements engine logic names the decomp
  function it mirrors.
- Mark experimental parts as such in their docstring and in the README's maturity table.

## Checks

Run what your change touches (`CONTRIBUTING.md` has the full table):

```bash
python scripts/mcp_smoke.py                  # MCP tools; skips what setup has not built yet
python -m ssbm.sim check                     # after any change to the workers, hooks or layouts
python -m ssbm.app eval --set dev            # after changing the app's seeds or routing rules
python scripts/app/gui_smoke.py              # the GUI's server, jobs and pages
python scripts/studio_smoke.py --engine     # the scenario studio (python -m ssbm.studio), Playwright
python scripts/app/build.py --check          # what melee.exe would bundle
```

More on using this repo from Claude Code: `docs/CLAUDE_CODE.md`.
