# Contributing

Thanks for wanting to build on this. The project is released as is by a hobbyist: some parts are checked hard, others
are a first attempt (the README table says which). Fixes, new tools, new questions for the app and better docs are all
welcome. Reviews may be slow.

## Ground Rules

- No game data, ever. Do not commit or attach anything under `data/` (derived from a disc image) or `external/`
  (downloads), and no disc images, extracted game files, savestates or replays. `.gitignore` already covers them;
  do not force them in.
- Nothing writes to the disc image or to Slippi Launcher's files.
- Names and offsets come from the decomp, parsed at runtime (`ssbm.decomp`, `ssbm.cstruct`, `ssbm.engine.layout`).
  Do not hand-copy an offset. If a parser disagrees with the data, it should raise.
- The engine is the authority. A number in a tool's output says which rule or run produced it. A status bit is not
  proof that a fighter can act: try the action against a baseline run instead.
- Servers bind to 127.0.0.1 only. Nothing phones home. The only network use is the pinned, checksummed downloads of
  setup and the public ranked dataset, each after the user says yes.
- Keep personal details out: no names, connect codes, local paths or replay file names in code, docs or test data.
  The placeholder connect code is `ABCD#123`.
- Engine windows stay hidden in automated runs, and at most 8 engines run at once on one PC.

## Style

Python 3.12 or newer, standard library first (NumPy is the one dependency; Pillow is an optional extra for clips).
Command lines are `python -m <module>`, and each module's docstring is its documentation, so keep it true. A module
that reimplements engine logic names the decomp function it mirrors. The GUI is plain JavaScript with no build step
and no CDN.

In text meant for users: plain sentences, title case headings and labels, no em dashes.

## Checks Before A Pull Request

Run what your change touches. Each check skips what your setup cannot run and says why. GitHub runs the checks that
need no disc image on every push and pull request (`.github/workflows/ci.yml`: lint, `python scripts/ci/imports.py`,
the router sets and the GUI smoke).

| You changed | Run |
| --- | --- |
| An MCP tool, or anything a tool calls | `python scripts/mcp_smoke.py` |
| Engine workers, hooks (comments in the C files included), struct layouts | `python -m ssbm.sim check` (and `--native` for the Windows build) |
| The app's seeds, lexicon or routing rules | `python -m ssbm.app eval --set dev` and `--set puff-dev` |
| The GUI or the app's menus | `python scripts/app/gui_smoke.py` |
| The scenario studio | `python scripts/studio_smoke.py --engine` and `python scripts/studio_exact_smoke.py --replay PATH.slp` (Playwright) |
| The one-file build or what goes into it | `python scripts/app/build.py --check` |

Two rules about the routing sets: tune on `dev` and `puff-dev` only. `test` and `puff-test` are held out, so report
their numbers and never adjust seeds or rules to raise them.

Two revisions are pinned because the code is proven on them: the decomp (`DECOMP_REV` in `ssbm/doctor.py`) and
melee-sim-light (`REV` in `scripts/simlight/build.sh` for the WSL build, and `MSL_REV` with `MSL_TREE` in
`ssbm/sim/native.py` for the Windows build: move both together). Move a pin only together with a passing
`python -m ssbm.sim check` (and `--native`).

## Where Things Go

- A new kind of question for the app: an intent in `ssbm/app/intents.py`, a few seeds in `ssbm/app/seeds.json`, its
  wording in `ssbm/app/say.py`. A nickname or slang term is one string in `ssbm/app/lexicon.py`.
- A new MCP tool: a function with the `@tool` decorator in `ssbm/mcp/tools.py`, or in a file named
  `ssbm/<package>/mcp_<topic>.py` next to the code it wraps (found by file name). Add a check to
  `scripts/mcp_smoke.py`, or a `smoke(check)` function in your module, and a line in `docs/TOOLS.md`.
- A new engine case for the Dolphin versus sim comparison: `cases()` in `ssbm/sim/check.py`, built from
  `ssbm/engine/setups.py`.
- A new example: a question in `examples/catalog.json`, then `python examples/capture.py --only NN` to capture
  its real answer into the page.
- A finding you measured: a section in `NOTES.md`, in the format its header describes. The `lookup` tool reads it.

`docs/ARCHITECTURE.md` explains how the layers fit before you start.

## Reporting A Bug

Include the output of `python -m ssbm.doctor`, the exact command or question, and what you expected. For an engine
result you doubt, the tool call as JSON is the best report: anyone can run it again. Leave out replay files and
anything else personal.

## License

By contributing you agree that your contribution is released under the project's license (see `LICENSE`).
