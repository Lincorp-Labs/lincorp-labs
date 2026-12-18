"""Your own games in the app: point it at your Slippi replay folder, another folder, or a .zip of .slp files; it builds
the replay set 'mine' (ssbm.replay.corpus), finds your connect code as the one in most of the games (you confirm it),
and keeps both in local.toml (`my_replays`, `me_code`). From then on "my ..." replay questions (what I do out of shield,
my Rests, my ledgedashes) run on your games only, on your port, next to master players of your character when that set
is loaded (Setup: download real ranked games).

    python -m ssbm.app mygames [PATH] [--yes]      # the same steps as Replays, Import my games (--yes: accept the code)

A folder is read where it is (nothing is copied); a .zip is unpacked into data/replays/mine (only its .slp files).
Your replays stay on this PC: nothing here sends anything anywhere.
"""
from __future__ import annotations

import zipfile
from collections import Counter
from pathlib import Path

from .. import config

SET = "mine"


def unpack_zip(z: Path, say=print) -> Path:
    """The .slp files of a zip, into data/replays/mine/<zip name>/ (flat; names kept, a file already there with the
    same size is skipped). Returns that folder."""
    dest = config.MY_ARCHIVE / z.stem
    dest.mkdir(parents=True, exist_ok=True)
    n = skip = 0
    with zipfile.ZipFile(z) as zf:
        for info in zf.infolist():
            name = Path(info.filename.replace("\\", "/")).name      # never a path from inside the archive
            if info.is_dir() or not name.lower().endswith(".slp"):
                continue
            out = dest / name
            if out.exists() and out.stat().st_size == info.file_size:
                skip += 1
                continue
            with zf.open(info) as src, open(out, "wb") as dst:
                while chunk := src.read(1 << 20):
                    dst.write(chunk)
            n += 1
    say(f"Unpacked {n} replays into {dest}" + (f" ({skip} were already there)" if skip else "") + ".")
    return dest


def count_slp(folder: Path) -> int:
    return sum(1 for _ in folder.rglob("*.slp"))


def codes(set_name: str = SET) -> list[dict]:
    """Connect codes in the set's games, most frequent first: {code, games, share, chars (their characters)}."""
    from ..replay import corpus as C
    idx = C.load_index(set_name)
    games, per, chars = 0, Counter(), {}
    for m in idx.values():
        if m.get("error") or "players" not in m:
            continue
        games += 1
        for p in m["players"]:
            c = p.get("connect_code")
            if p.get("type") == 0 and c:
                per[c] += 1
                chars.setdefault(c, Counter())[p.get("char")] += 1
    return [{"code": c, "games": n, "share": n / max(1, games), "chars": dict(chars[c].most_common(3))}
            for c, n in per.most_common(8)]


def mains_line(entry: dict) -> str:
    from . import lexicon as L
    return ", ".join(f"{L.char_name(c)} {n}" for c, n in entry["chars"].items())


def summary(code: str, set_name: str = SET) -> dict:
    """Games of the set where `code` played singles, per character of theirs."""
    from ..replay import corpus as C
    per = Counter()
    for m in C.load_index(set_name).values():
        if m.get("error") or "players" not in m:
            continue
        hum = [p for p in m["players"] if p.get("type") == 0]
        me = [p for p in hum if p.get("connect_code") == code]
        if me and len(hum) == 2:
            per[me[0]["char"]] += 1
    return dict(per.most_common())


def run_cli(argv: list[str]) -> int:
    """python -m ssbm.app mygames [PATH] [--yes]: the import without the menus."""
    from . import ui
    yes = "--yes" in argv
    rest = [a for a in argv if a != "--yes"]
    app = ui.App()
    app.refresh()
    ok = app.import_my_games(rest[0] if rest else None, assume_yes=yes)
    return 0 if ok else 1
