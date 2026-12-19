"""Lincorp Labs, this repo's terminal app (see ssbm.app's docstring).

    python -m ssbm.app                       # the clickable app in your browser (ssbm.app.gui); also: gui [--no-browser]
    python -m ssbm.app --terminal            # numbered menus and the Ask prompt in this window (or SSBM_APP_UI=terminal)
    python -m ssbm.app ask "how fast is marth's fair" [--yes]   # --yes: say yes to its offers (measure a character, ...)
    python -m ssbm.app route "..."           # the prepared call a question maps to, without running it
    python -m ssbm.app mygames [PATH] [--yes]  # your own replays as the set 'mine' (folder or .zip; finds your code)
    python -m ssbm.app packs [build NAME]    # analysis data for your character: shield tables, edgeguard libraries
    python -m ssbm.app progress [--by session|month] [--claude]   # two focus habits over time vs master level
    python -m ssbm.app eval [...]            # routing accuracy on the held-out questions (ssbm.app.evaluate)
    python -m ssbm.app intents               # the prepared intents and their slots
"""
from __future__ import annotations

import os
import sys


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not argv and os.environ.get("SSBM_APP_UI", "").lower() != "terminal" or argv[:1] == ["gui"]:
        from .gui import server
        return server.main(argv[1:])
    if not argv or argv == ["--terminal"]:
        from . import ui
        return ui.run()
    cmd, rest = argv[0], argv[1:]
    rest = [a for a in rest if a != "--fallback"]       # accepted from older scripts; the rules are the only router
    if cmd in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if cmd == "ask" and "--yes" in rest:
        rest = [a for a in rest if a != "--yes"]
        os.environ["SSBM_APP_YES"] = "1"
    if cmd == "ask" and rest:
        from . import ui
        return ui.one_shot(" ".join(rest))
    if cmd == "route" and rest:
        from . import ui
        return ui.show_route(" ".join(rest))
    if cmd == "mygames":
        from . import mygames
        return mygames.run_cli(rest)
    if cmd == "progress":
        from . import progress
        return progress.main(rest)
    if cmd == "packs":
        from . import packs
        return packs.main(rest)
    if cmd == "eval":
        from . import evaluate
        return evaluate.main(rest)
    if cmd == "intents":
        from . import intents
        print(intents.spec_text())
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
