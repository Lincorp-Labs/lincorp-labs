"""python -m ssbm.clips list | render NAME [--force] [--no-overlay] [--mp4] | gif NAME [--no-overlay] | mp4 NAME [--width W] [--crf N]

render = check the outcome in the render setup, capture, make the GIF; gif = re-make the GIF from the
last capture (e.g. after changing "range" or "width" in the spec... re-render for anything else)."""
from __future__ import annotations

import argparse
import json
import sys

from .render import OUT, SPECS, capture, gif, video


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["list", "render", "gif", "mp4"])
    ap.add_argument("name", nargs="?")
    ap.add_argument("--force", action="store_true", help="render even if the spec's check fails")
    ap.add_argument("--no-overlay", action="store_true")
    ap.add_argument("--mp4", action="store_true", help="render: make the MP4 (60 fps) instead of the GIF")
    ap.add_argument("--width", type=int, help="mp4: frame width in px instead of the spec's")
    ap.add_argument("--crf", type=int, default=26, help="mp4: x264 quality (lower = sharper; default 26)")
    ap.add_argument("--drop-capture", action="store_true", help="delete the raw frames afterwards (they are large)")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        for p in sorted(SPECS.glob("*.py")):
            if p.name.startswith("_"):
                continue
            g = OUT / p.stem / f"{p.stem}.gif"
            doc = (p.read_text(encoding="utf-8").split('"""')[1].strip().splitlines() or [""])[0] if '"""' in p.read_text(encoding="utf-8") else ""
            print(f"{p.stem:28s} {'rendered' if g.exists() else '-':9s} {doc}")
        return 0
    if not a.name:
        ap.error("name required")
    if a.cmd == "render":
        capture(a.name, force=a.force)
    elif a.cmd in ("gif", "mp4") and not (OUT / a.name / "capture.json").exists():
        ap.error(f"no capture for {a.name}: render it first")
    if a.cmd == "mp4" or a.mp4:
        video(a.name, overlay=not a.no_overlay, crf=a.crf, width=a.width)
    else:
        gif(a.name, overlay=not a.no_overlay)
    if a.drop_capture:
        import shutil
        shutil.rmtree(OUT / a.name / "cap", ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
