"""python -m ssbm.studio [--open] [--port 8740]: the scenario studio on http://127.0.0.1:8740/ (ssbm.studio.server)."""
import argparse

from .server import serve


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.studio", description="Scenario studio (local web app)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8740)
    ap.add_argument("--open", action="store_true", help="open the default browser")
    args = ap.parse_args(argv)
    serve(args.host, args.port, args.open)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
