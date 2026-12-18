"""Real ranked games to ask replay questions about: shards of the public dataset erickfm/melee-ranked-replays
(anonymized Slippi ranked games, MIT licence, huggingface.co), streamed straight to .slp files.

    python -m ssbm.replay.ranked list JIGGLYPUFF                      # the shards of one character, with sizes
    python -m ssbm.replay.ranked fetch JIGGLYPUFF master-master --max 300     # asks before downloading
    python -m ssbm.replay.ranked fetch JIGGLYPUFF master-master --archives 1,2 --yes --build

For one matchup, fetch only one side with --vs (FOX ... --vs Ms or MARTH ... --vs Fx): a game sits in the folder of
each character in it under the same file name, so the other side holds the same games (checked 2026-12-13: all 498
Fox vs Marth games of FOX a1 were in the MARTH archives). Pick the smaller side; MARTH master-master is 16 GB, FOX 41.

The dataset is one folder per character (the character every game in it has), split by the two players' ranks
(master-master, master-diamond, ...) into six archives each, a1..a6, of 1 to 5 GB. A fetch writes the games to
data/replays/ranked/<CHAR>_<ranks>/ (the replay set `ranked/<CHAR>_<ranks>`); `--build` then decodes them into the
frame cache (python -m ssbm.replay.corpus build --sets ranked/<CHAR>_<ranks>), which is what replay questions read.

What is checked: every request names one pinned revision of the dataset (REV). A whole archive is hashed while it
streams and must have the SHA-256 the dataset records for it (pinned below for Jigglypuff's master-master archives,
read from the dataset's own file list at REV for the others); on a mismatch its games are deleted again. With
`--max N` the download stops after N games, so there is no whole file to hash: such a part is covered only by the
pinned revision and the HTTPS connection, and the fetch says so. No tarball is kept. Before anything is downloaded
the size on the wire, the size on disk and a time estimate (from a 2 MB speed sample) are shown.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from ..config import DATA, USER_AGENT

REPO_ID = "erickfm/melee-ranked-replays"
REV = "ef54ddc230e01373ff2a179b49a7e559af788081"          # the dataset's commit of 2026-06-15
UA = USER_AGENT
DEST = DATA / "replays" / "ranked"
MB_PER_GAME = (1.0, 4.4)                                  # on the wire (gzip) and on disk (.slp), measured on a1
# name -> (bytes, SHA-256), from the dataset's file list at REV
PINNED = {
    "JIGGLYPUFF_master-master_a1": (2440381419, "613e2df2a64d7355fef386d07d495e5ad4013608297f069649c6b7ec3bea5ea2"),
    "JIGGLYPUFF_master-master_a2": (1617817739, "3e078978dc48b9f835700a9f2aa40594c4b26661f1ab1a784b690ff2f0e8cbb8"),
    "JIGGLYPUFF_master-master_a3": (2334002372, "a95b3395abbfce525f60cf8b520a9a2426054b55f61261880fd7d02dedd412f4"),
    "JIGGLYPUFF_master-master_a4": (2873205579, "418ec8355c4531628c8babc0bfc704e61a180e108f30ffcefeedc7e99f321ca8"),
    "JIGGLYPUFF_master-master_a5": (2767659638, "a9042971d4870460e42a4bfbcc8dc4f1577aee2f73a574991211a745af10b458"),
    "JIGGLYPUFF_master-master_a6": (2197356513, "7fd274360f876d498e0cc953472c73229100099fca9ad3e2a4ee394f72b5fe64"),
}
# the app's character codes -> the dataset's folder names
FOLDER = {"Fx": "FOX", "Fc": "FALCO", "Ms": "MARTH", "Sk": "SHEIK", "Ca": "CPTFALCON", "Pr": "JIGGLYPUFF", "Pe": "PEACH",
          "Pp": "ICE_CLIMBERS", "Pk": "PIKACHU", "Ss": "SAMUS", "Dr": "DOC", "Ys": "YOSHI", "Lg": "LUIGI",
          "Gn": "GANONDORF", "Mr": "MARIO", "Dk": "DK", "Cl": "YLINK", "Lk": "LINK", "Zd": "ZELDA", "Fe": "ROY",
          "Mt": "MEWTWO", "Gw": "GAMEANDWATCH", "Ns": "NESS", "Kp": "BOWSER", "Kb": "KIRBY", "Pc": "PICHU"}
_ALIAS = {"CAPTAIN_FALCON": "CPTFALCON", "CAPTAINFALCON": "CPTFALCON", "FALCON": "CPTFALCON", "PUFF": "JIGGLYPUFF",
          "ICIES": "ICE_CLIMBERS", "ICS": "ICE_CLIMBERS", "ICECLIMBERS": "ICE_CLIMBERS", "DR_MARIO": "DOC",
          "DRMARIO": "DOC", "DONKEY_KONG": "DK", "YOUNG_LINK": "YLINK", "YOUNGLINK": "YLINK", "GANON": "GANONDORF",
          "GAME_AND_WATCH": "GAMEANDWATCH", "GNW": "GAMEANDWATCH", "GW": "GAMEANDWATCH", "PIKA": "PIKACHU"}


def folder(name: str) -> str:
    """The dataset's folder for a character given as a folder name (CPTFALCON), an app code (Ca) or a common name
    (captain falcon, falcon, puff, ics). ValueError names the valid folders when nothing matches."""
    s = name.strip()
    if s in FOLDER:
        return FOLDER[s]
    u = s.upper().replace(" ", "_").replace("-", "_").replace(".", "").replace("&", "AND")
    if u in FOLDER.values():
        return u
    if u in _ALIAS:
        return _ALIAS[u]
    raise ValueError(f"no character folder '{name}' in the dataset; use one of: {', '.join(sorted(FOLDER.values()))} "
                     f"(or an app code such as {', '.join(sorted(FOLDER)[:4])}, ...)")


def _open(url: str, headers: dict | None = None, timeout: float = 120):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})}),
                                  timeout=timeout)


def _url(char: str, name: str) -> str:
    return f"https://huggingface.co/datasets/{REPO_ID}/resolve/{REV}/{char}/{name}.tar.gz"


def set_name(char: str, ranks: str) -> str:
    return f"ranked/{char}_{ranks}"


def shards(char: str, ranks: str | None = None) -> list[dict]:
    """The archives of one character (one rank pair when given): name, bytes, sha256. Pinned ones need no request."""
    pinned = [{"name": n, "size": s, "sha256": h} for n, (s, h) in PINNED.items()
              if n.startswith(f"{char}_{ranks}_a" if ranks else f"{char}_")]
    if ranks and len(pinned) == 6:
        return pinned
    with _open(f"https://huggingface.co/api/datasets/{REPO_ID}/tree/{REV}/{char}") as r:
        rows = json.loads(r.read())
    out = []
    for x in rows:
        n = x["path"].split("/")[-1]
        if not n.endswith(".tar.gz") or (ranks and not n.startswith(f"{char}_{ranks}_a")):
            continue
        out.append({"name": n[:-7], "size": x["size"], "sha256": (x.get("lfs") or {}).get("oid")})
    return sorted(out, key=lambda d: d["name"])


def speed(url: str) -> float | None:
    """Bytes per second over a 2 MB sample of one archive (None when the sample fails)."""
    try:
        t0 = time.time()
        with _open(url, {"Range": "bytes=0-2097151"}, timeout=30) as r:
            n = len(r.read())
        return n / max(time.time() - t0, 0.05)
    except (OSError, urllib.error.URLError):
        return None


def _have(mark: Path, max_games: int) -> bool:
    """Whether an archive's marker (.done_aN, written after a fetch) covers a request. It holds the games kept: "412"
    after the whole archive, "partial 300" after a capped fetch, which covers only a request for no more games than
    that. (Until 2026-12-18 a capped fetch left the same marker as a whole one, so 300 games could never be topped up
    to 1000 or to the whole archive.)"""
    try:
        text = mark.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if not text.startswith("partial"):
        return True
    try:
        return bool(max_games) and max_games <= int(text.split()[1])
    except (IndexError, ValueError):
        return False


def plan(char: str, ranks: str, archives: list[int], max_games: int = 0, probe: bool = True, vs: str | None = None) -> dict:
    """What a fetch would download: per archive the bytes (the whole file, or about 1 MB a game with max_games),
    the games already here, the space on disk and a time estimate."""
    all_ = {int(s["name"].rsplit("_a", 1)[1]): s for s in shards(char, ranks)}
    todo, wire, games = [], 0.0, 0
    for n in archives:
        if n not in all_:
            raise ValueError(f"{char}_{ranks} has no archive a{n} (it has: {', '.join('a%d' % k for k in sorted(all_))})")
        if _have(DEST / f"{char}_{ranks}{'_vs_' + vs if vs else ''}" / f".done_a{n}", max_games):
            continue
        s = all_[n]
        part = min(s["size"], max_games * MB_PER_GAME[0] * 1e6) if max_games else s["size"]
        wire += part
        games += max_games if max_games else round(s["size"] / (MB_PER_GAME[0] * 1e6))
        todo.append(s)
    out = {"set": set_name(char, ranks + (f"_vs_{vs}" if vs else "")), "vs": vs, "archives": [s["name"] for s in todo], "download_bytes": int(wire),
           "games": games, "disk_bytes": int(games * MB_PER_GAME[1] * 1e6), "whole": not max_games, "seconds": None}
    if todo and probe:
        bps = speed(_url(char, todo[0]["name"]))
        if bps:
            out["seconds"] = round(wire / bps)
            out["mbit"] = round(bps * 8 / 1e6, 1)
    return out


def plan_text(p: dict) -> str:
    if not p["archives"]:
        return f"{p['set']}: everything asked for is already here."
    m = max(1, round((p.get("seconds") or 0) / 60))
    t = (f"about {m} minute{'s' if m > 1 else ''} at this connection's {p['mbit']} Mbit/s" if p.get("seconds")
         else "time unknown (the speed sample failed)")
    kept = f" (only games against {p['vs']} are kept, a fraction of these)" if p.get("vs") else ""
    return (f"{p['set']}: about {p['games']} games{kept} from {len(p['archives'])} archive(s). Download "
            f"{p['download_bytes'] / 1e9:.2f} GB ({t}); {p['disk_bytes'] / 1e9:.1f} GB on disk as .slp files. "
            + ("Each archive's SHA-256 is checked." if p["whole"] else
               "A capped download is a part of an archive, so it cannot be hash-checked (pinned revision and HTTPS only)."))


class _Hashing:
    """A read-only stream that hashes and counts what passes through it."""

    def __init__(self, raw):
        self.raw, self.h, self.n = raw, hashlib.sha256(), 0

    def read(self, size: int = -1) -> bytes:
        b = self.raw.read(size)
        self.h.update(b)
        self.n += len(b)
        return b


def _vs_ok(data: bytes, ext_ids: set[int]) -> bool:
    """True when some player in the game (port type human or CPU) is one of these external character ids."""
    from .slp import peek_start
    try:
        ps = peek_start(data)["players"]
    except (ValueError, IndexError, KeyError, struct.error):
        return False
    return any(p["type"] in (0, 1) and p["ext_character"] in ext_ids for p in ps)


def fetch(char: str, ranks: str, archives: list[int] | None = None, max_games: int = 0, say=print,
          vs: str | None = None) -> dict:
    """Download the archives into data/replays/ranked/<char>_<ranks>. An archive already done (marker file) is
    skipped. With vs (a character code, e.g. "Ms"), only games where another player is that character are kept, in
    data/replays/ranked/<char>_<ranks>_vs_<code> (the whole archive still streams and is hash-checked).
    Returns {"set", "games", "bytes", "verified": [names], "partial": [names]}."""
    archives = archives or [1]
    keep = None
    if vs:
        from ..engine.gecko import ckind_id     # code -> external (CSS) character id
        keep = {ckind_id(vs)}
        ranks_dir = f"{ranks}_vs_{vs}"
    else:
        ranks_dir = ranks
    dest = DEST / f"{char}_{ranks_dir}"
    dest.mkdir(parents=True, exist_ok=True)
    all_ = {int(s["name"].rsplit("_a", 1)[1]): s for s in shards(char, ranks)}
    res = {"set": set_name(char, ranks_dir), "games": 0, "bytes": 0, "verified": [], "partial": []}
    for n in archives:
        s = all_.get(n)
        if s is None:
            raise ValueError(f"{char}_{ranks} has no archive a{n}")
        mark = dest / f".done_a{n}"
        if _have(mark, max_games):
            say(f"{s['name']}: already here ({mark.read_text(encoding='utf-8').strip()} games)")
            continue
        t0, last, k, written, seen = time.time(), 0.0, 0, [], 0
        capped = False
        with _open(_url(char, s["name"])) as r:
            src = _Hashing(r)
            with tarfile.open(fileobj=src, mode="r|gz") as tf:
                for m in tf:
                    if not m.isfile() or not m.name.endswith(".slp"):
                        continue
                    data = tf.extractfile(m).read()
                    seen += 1
                    if keep is not None and not _vs_ok(data, keep):
                        continue
                    out = dest / f"a{n}-{Path(m.name).name}"
                    out.write_bytes(data)
                    written.append(out)
                    k += 1
                    if time.time() - last > 2:
                        last = time.time()
                        say(f"  {s['name']}: {k} kept of {seen}, {src.n / 1e6:.0f} of "
                            f"{(max_games * MB_PER_GAME[0] * 1e6 if max_games else s['size']) / 1e6:.0f} MB", end="\r")
                    if max_games and k >= max_games:
                        capped = True
                        break
            if not capped:
                while src.read(1 << 20):          # the archive's tail, so the hash covers the whole file
                    pass
        res["bytes"] += src.n
        if not capped:
            if s.get("sha256") and (src.h.hexdigest() != s["sha256"] or src.n != s["size"]):
                for f in written:
                    f.unlink(missing_ok=True)
                raise RuntimeError(f"{s['name']}: the download does not have the recorded SHA-256 ({s['sha256']}); "
                                   "its games were deleted again")
            res["verified"].append(s["name"])
        else:
            res["partial"].append(s["name"])
        mark.write_text(f"partial {k}" if capped else str(k), encoding="utf-8")
        res["games"] += k
        say(f"{s['name']}: {k} games" + (f" kept of {seen}" if keep is not None else "") + f", {src.n / 1e9:.2f} GB in {time.time() - t0:.0f} s"
            + (" (SHA-256 verified)" if not capped else " (a part of the archive: not hash-checked)") + " " * 12)
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.replay.ranked", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list")
    ls.add_argument("char", help="a folder name, app code or common name (CPTFALCON, Ca, falcon): " + ", ".join(sorted(FOLDER.values())))
    f = sub.add_parser("fetch")
    f.add_argument("char")
    f.add_argument("ranks", help="e.g. master-master, master-diamond, diamond-diamond")
    f.add_argument("--archives", default="1", help="which of a1..a6, comma separated (default 1)")
    f.add_argument("--max", type=int, default=0, help="stop each archive after this many games (0 = the whole archive)")
    f.add_argument("--yes", action="store_true", help="do not ask before downloading")
    f.add_argument("--build", action="store_true", help="then decode the set into the frame cache")
    f.add_argument("--vs", help="keep only games against this character code (e.g. Ms); set ranked/<CHAR>_<ranks>_vs_<code>")
    a = ap.parse_args(argv)
    try:
        a.char = folder(a.char)
    except ValueError as e:
        print(e)
        return 2
    try:                                        # no connection, a mistyped rank or archive: said in a line
        if a.cmd == "list":
            for s in shards(a.char):
                print(f"{s['name']:<44} {s['size'] / 1e9:6.2f} GB")
            return 0
        archives = [int(x.lower().removeprefix("a")) for x in a.archives.split(",") if x]
        p = plan(a.char, a.ranks, archives, a.max, vs=a.vs)
    except (OSError, ValueError, KeyError) as e:
        print(f"The dataset's file list could not be read, or has no such archive: {type(e).__name__}: {e}")
        return 1
    print(plan_text(p))
    if not p["archives"]:
        return 0
    if not a.yes:
        try:
            if not input("Download now? (y/N): ").strip().lower().startswith("y"):
                return 1
        except EOFError:
            return 1
    try:
        res = fetch(a.char, a.ranks, archives, a.max, vs=a.vs)
    except (OSError, RuntimeError, tarfile.TarError) as e:
        print(f"The download did not finish: {e}")
        return 1
    print(f"{res['games']} games in data/replays/{res['set']}")
    if a.build:
        from . import corpus
        return corpus.main(["build", "--sets", res["set"]])
    print(f"Next: python -m ssbm.replay.corpus build --sets {res['set']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
