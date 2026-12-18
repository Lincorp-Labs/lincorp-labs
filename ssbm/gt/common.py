"""Global mechanics constants: PlCo.dat `ftLoadCommonData`.common -> ftCommonData.

Field names come from the decomp's ft/types.h (unnamed fields keep their xNNN offset
names). The values are what p_ftCommonData points at in a real match.

CLI: python -m ssbm.gt.common [--out data/gt/common.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..config import DATA, DECOMP
from ..cstruct import StructReader
from ..hsd import Archive
from ..iso import DiscImage, open_default


def extract(img: DiscImage) -> dict:
    ar = Archive(img.read_file("PlCo.dat"), "PlCo.dat")
    root = ar.public["ftLoadCommonData"]
    common = ar.ptr(root)
    src = DECOMP / "src" / "melee"
    headers = ("ft/types.h", "lb/types.h", "mp/types.h", "it/types.h")
    text = "\n".join((src / h).read_text(encoding="utf-8") for h in headers)
    sr = StructReader(text, lenient=True)
    fields = sr.read(ar.data, common, "ftCommonData")
    size = sr.size("ftCommonData")
    return {"source": "PlCo.dat ftLoadCommonData.common", "offset": common, "size": size,
            "fields": fields, "layout_warnings": sr.warnings,
            "offsets": {f.name: f.offset for f in sr.fields("ftCommonData")}}


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.gt.common")
    ap.add_argument("--out", default=str(DATA / "gt" / "common.json"))
    args = ap.parse_args(argv)
    with open_default() as img:
        d = extract(img)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(d, indent=1), encoding="utf-8")
    print(f"ftCommonData: {len(d['fields'])} fields, size {d['size']:#x} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
