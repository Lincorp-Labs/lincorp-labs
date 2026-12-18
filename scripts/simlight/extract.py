"""Give melee-sim-light its game data without letting it touch the real disc image.

melee-sim-light's extractor (external/melee-sim-light/tools/data/extract.py) wants a plain GALE01 rev 2 .iso; ours
resolves (ssbm.config.iso_path) to a .ciso. This expands the image, read-only, into data/simlight/SSBM.iso, then runs
their extractor on that copy with --out-dir data/simlight, so it writes data/simlight/raw/ and nothing else. Their
extractor opens the ISO "rb" and deletes stray files only inside <out-dir>/raw (read 2026-10-10, commit 45bae15).

    python scripts/simlight/extract.py [--keep-iso]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ssbm.config import iso_path  # noqa: E402
from ssbm.iso import DiscImage  # noqa: E402

OUT = ROOT / "data" / "simlight"
SIM = ROOT / "external" / "melee-sim-light"
CHUNK = 8 << 20


def expand(src: Path, dst: Path) -> None:
    with DiscImage(src) as disc:
        if disc.game_id != "GALE01" or disc.revision != 2:
            raise SystemExit(f"need GALE01 rev 2, got {disc.game_id} rev {disc.revision}")
        size = disc.virtual_size
        tmp = dst.with_suffix(".tmp")
        with tmp.open("wb") as out:
            for off in range(0, size, CHUNK):
                out.write(disc.read(off, min(CHUNK, size - off)))
        tmp.replace(dst)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep-iso", action="store_true", help="keep data/simlight/SSBM.iso after extraction")
    args = ap.parse_args()
    if not (SIM / "tools" / "data" / "extract.py").exists():
        raise SystemExit(f"{SIM} has no clone of melee-sim-light (its extractor is used): python -m ssbm.sim build "
                         "clones it, or MSL_SRC names another clone for the build")
    OUT.mkdir(parents=True, exist_ok=True)
    copy = OUT / "SSBM.iso"
    src = iso_path()
    if src.resolve() == copy.resolve():
        raise SystemExit("refusing: the source image is the copy")
    if not copy.exists():
        expand(src, copy)
    sys.path.insert(0, str(SIM))
    from tools.data.extract import extract  # their code, read before running

    extract(copy, OUT)
    if not args.keep_iso:
        copy.unlink()
    print(f"extracted to {OUT / 'raw'}")


if __name__ == "__main__":
    main()
