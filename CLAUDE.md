# Lincorp Labs: Notes For Claude Code

Read `README.md`, then `docs/ARCHITECTURE.md`. In-game questions: use the `melee-question` skill and the MCP tools
first; Python only when no tool can, on `ssbm.replay.corpus` and `ssbm.engine.quick`. No `python`? Use `melee.exe`
in the repo root in its place. Before setup nothing works: run `python -m ssbm.doctor` (fixes in `docs/SETUP.md`).

## Rules

- Never write to the disc image or Slippi Launcher's files. Never commit `data/`, `external/`, `local.toml` or replays.
- Names and offsets come from the decomp at runtime (`ssbm.decomp`, `ssbm.cstruct`, `ssbm.engine.layout`), never
  hand-copied. A parser that disagrees with the data raises.
- The engine is the authority; static timing is evidence. Say which rule made a number.
- At most 8 engines, never suspended. Long runs: `python scripts/run_hidden.py --wait -- CMD`.
- Servers bind to 127.0.0.1 only.
- Python 3.12, stdlib first (numpy; Pillow only for `ssbm/clips`). CLIs via `python -m`, docstring as doc. Engine
  logic names its decomp function.
- Mark experimental parts in the docstring and the README table.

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

More: `docs/CLAUDE_CODE.md`.
