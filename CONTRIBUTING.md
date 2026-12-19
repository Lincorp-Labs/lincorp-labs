# Contributing

Thanks for helping. Fixes, tools, questions and docs are all welcome. Reviews may be slow.

## Ground Rules

- Never commit game data: `data/`, `external/`, disc images, game files, savestates or replays.
- Never write to the disc image or Slippi Launcher's files.
- Names and offsets come from the decomp at runtime (`ssbm.decomp`, `ssbm.cstruct`, `ssbm.engine.layout`). Never
  hand-copy one. A parser that disagrees with the data should raise.
- The engine is the authority. Say which rule or run made each number. To see if a fighter can act, try the action.
- Servers bind to 127.0.0.1 only. The network is used only for setup downloads and the ranked dataset, after a yes.
- No names, connect codes, local paths or replay names. Use `ABCD#123` as a connect code.
- Hide engine windows in automated runs. At most 8 engines at once.

## Style

Python 3.12+, standard library first, NumPy the one dependency. Commands are `python -m <module>`; keep each docstring
true. Engine logic names its decomp function. The GUI is plain JavaScript, no build step, no CDN. User text: short
sentences, Title Case headings, no em dashes.

## Checks Before A Pull Request

Run what you touched. CI runs the ones that need no disc (`.github/workflows/ci.yml`).

| You Changed | Run |
| --- | --- |
| An MCP tool | `python scripts/mcp_smoke.py` |
| Engine workers, hooks, layouts | `python -m ssbm.sim check` (and `--native`) |
| App routing | `python -m ssbm.app eval --set dev` and `--set puff-dev` |
| GUI or menus | `python scripts/app/gui_smoke.py` |
| Scenario Studio | `python scripts/studio_smoke.py --engine` and `python scripts/studio_exact_smoke.py --replay PATH.slp` |
| One-file build | `python scripts/app/build.py --check` |

Tune routing on `dev` and `puff-dev` only. Only report `test` and `puff-test`.

Two pins: `DECOMP_REV` in `ssbm/doctor.py`, and melee-sim-light's `REV` in `scripts/simlight/build.sh` with `MSL_REV`
and `MSL_TREE` in `ssbm/sim/native.py` (move both together). Move a pin only with a passing `python -m ssbm.sim check`
(and `--native`).

## Where Things Go

- App question: `ssbm/app/intents.py`, `ssbm/app/seeds.json`, `ssbm/app/say.py`. Nickname: `ssbm/app/lexicon.py`.
- MCP tool: `@tool` in `ssbm/mcp/tools.py` or `ssbm/<package>/mcp_<topic>.py`, plus a check in
  `scripts/mcp_smoke.py` (or `smoke(check)`) and a line in `docs/TOOLS.md`.
- Engine test case: `cases()` in `ssbm/sim/check.py`, from `ssbm/engine/setups.py`.
- Example: `examples/catalog.json`, then `python examples/capture.py --only NN`.
- Finding: a section in `NOTES.md`.

Start with `docs/ARCHITECTURE.md`.

## Reporting A Bug

Send the output of `python -m ssbm.doctor`, the exact command or question, and what you expected. For an engine
result, send the tool call as JSON. No replays or personal files.

## License

Your contribution uses the project's license (`LICENSE`).
