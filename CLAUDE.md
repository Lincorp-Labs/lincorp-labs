# Lincorp Labs: Notes For Claude Code

Read `docs/ARCHITECTURE.md` first. In-game questions: use the `melee-question` skill and the MCP tools first. Write
Python only when no tool can, on `ssbm.replay.corpus` and `ssbm.engine.quick`. No `python`? Use `melee.exe` in the
repo root. If nothing works, run `python -m ssbm.doctor`.

## Rules

- Never write to the disc image or Slippi Launcher's files. Never commit `data/`, `external/`, `local.toml` or replays.
- The engine is the authority; static timing is evidence. Say which rule made a number.
- At most 8 engines, never suspended. Long runs: `python scripts/run_hidden.py --wait -- CMD`.
- The other ground rules and style: `CONTRIBUTING.md`. Mark experimental parts in the docstring and the README table.

## Checks

Run what you touched (full table: `CONTRIBUTING.md`):

```bash
python scripts/mcp_smoke.py              # MCP tools
python -m ssbm.sim check                 # workers, hooks, layouts
python -m ssbm.app eval --set dev        # app seeds, routing
python scripts/app/gui_smoke.py          # GUI
python scripts/studio_smoke.py --engine  # scenario studio
python scripts/app/build.py --check      # melee.exe contents
```
