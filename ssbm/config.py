"""Locate the user's Melee disc image and project directories.

Resolution order for the ISO:
  1. env var SSBM_ISO
  2. `iso_path` in <repo>/local.toml (gitignored)
  3. Slippi Launcher's own setting (%APPDATA%/Slippi Launcher/Settings -> settings.isoPath)

Nothing here ever writes to the ISO or to Slippi's files.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import time
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "data"
EXTERNAL = REPO / "external"
DECOMP = EXTERNAL / "melee-decomp"


def _local_config() -> dict:
    p = REPO / "local.toml"
    if p.exists():
        with p.open("rb") as f:
            return tomllib.load(f)
    return {}


def local_setting(key: str, default=None):
    """One optional key of <repo>/local.toml (e.g. clip_texture_pack, moverlay_path), or `default` when it is unset."""
    return _local_config().get(key, default)


def set_local(key: str, value) -> None:
    """Set one top-level key of <repo>/local.toml to a string or a list of strings, leaving every other line as it is
    (the file is made when there is none). What setup's --iso and the app's own settings write."""
    p = REPO / "local.toml"
    line = f"{key} = {json.dumps(value, ensure_ascii=False)}"       # a JSON string or list of strings is valid TOML
    text = p.read_text(encoding="utf-8") if p.exists() else \
        "# local settings of this PC, never committed; local.toml.example lists every key\n"
    pat = re.compile(r"(?m)^[ \t]*" + re.escape(key) + r"[ \t]*=.*$")
    text = pat.sub(lambda m: line, text) if pat.search(text) else text.rstrip("\n") + "\n" + line + "\n"
    p.write_text(text, encoding="utf-8")


def _replace(src: str, dst: Path) -> None:
    """os.replace, retried for a moment on Windows, where a reader holding `dst` open makes it fail."""
    for i in range(20):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.05 * (i + 1))


@contextlib.contextmanager
def atomic_path(path):
    """A unique temporary path beside `path` that replaces `path` when the block ends without an error, and is removed
    when it raises: a cache file is then whole or absent, never half written by a stopped run or two processes writing
    at once. The name ends in .tmp (a reader globbing *.json never sees it), so numpy / PIL get an open file instead:

        with atomic_path(p) as tmp, open(tmp, "wb") as f:
            np.savez(f, **cols)"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(fd)
    try:
        yield Path(tmp)
        _replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def write_atomic(path, data: str | bytes, encoding: str = "utf-8") -> None:
    """Path.write_text / write_bytes, whole or not at all (atomic_path)."""
    with atomic_path(path) as tmp:
        if isinstance(data, bytes):
            tmp.write_bytes(data)
        else:
            tmp.write_text(data, encoding=encoding)


# User-Agent of this repo's own downloads (setup's decomp / tools / Dolphin fetches, the ranked replay dataset):
# names the tool only, no contact address
USER_AGENT = "melee-engine-tools"


def slippi_launcher_dir() -> Path | None:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    p = Path(appdata) / "Slippi Launcher"
    return p if p.exists() else None


def iso_path() -> Path:
    env = os.environ.get("SSBM_ISO")
    if env:
        return Path(env)
    local = _local_config().get("iso_path")
    if local:
        return Path(local)
    sl = slippi_launcher_dir()
    if sl and (sl / "Settings").exists():
        settings = json.loads((sl / "Settings").read_text(encoding="utf-8"))
        p = settings.get("settings", {}).get("isoPath")
        if p:
            return Path(p)
    raise FileNotFoundError(
        "No Melee ISO configured: set SSBM_ISO, add iso_path to local.toml, "
        "or set the ISO in Slippi Launcher."
    )


def me_code() -> str | None:
    """The user's own Slippi connect code (e.g. "ABCD#123"), which picks their port in their own games: env SSBM_ME,
    else `me_code` in local.toml; None when neither is set."""
    return os.environ.get("SSBM_ME") or _local_config().get("me_code") or None


def me_sets() -> set[str]:
    """Replay sets that hold the user's own games, where a tool's `me: true` picks their port by me_code: always "mine",
    plus env SSBM_ME_SETS (comma separated) or `me_sets = [...]` in local.toml, e.g. a folder of games someone handed
    over for their own analysis, studied with SSBM_ME set to their code."""
    env = os.environ.get("SSBM_ME_SETS")
    extra = env.split(",") if env else _local_config().get("me_sets", [])
    return {"mine"} | {s.strip() for s in extra if s.strip()}


# ---- the user's own replays ----------------------------------------------------------------------------------------
MY_ARCHIVE = DATA / "replays" / "mine"  # older replays moved out of the Slippi folder (searched as part of it)


class _MyReplays(type(Path())):
    """The first folder of the user's own replays, whose rglob/glob also search the other folders (my_replay_roots) and
    MY_ARCHIVE: replays moved out of Slippi's folder stay visible to every caller of slippi_replay_dir().rglob(...).
    Paths derived from it are plain Paths."""

    def with_segments(self, *segs):
        return Path(*segs)

    def _others(self) -> list[Path]:
        rest = [r for r in my_replay_roots() if r != Path(self)]
        return rest + ([MY_ARCHIVE] if MY_ARCHIVE.exists() and Path(self) != MY_ARCHIVE else [])

    def rglob(self, pattern, **kw):
        yield from Path(self).rglob(pattern, **kw)  # (3.14's rglob calls glob: a plain Path, no double search)
        for r in self._others():
            yield from r.rglob(pattern, **kw)

    def glob(self, pattern, **kw):
        yield from Path(self).glob(pattern, **kw)
        for r in self._others():
            yield from r.glob(pattern, **kw)


def my_replay_roots() -> list[Path]:
    """Folders of the user's own replays: `my_replays` in local.toml (a folder or a list of them, chosen in the app's
    Import my games; an empty list = only MY_ARCHIVE) when the key is there, else Slippi Launcher's replay folder.
    MY_ARCHIVE is searched as well (slippi_replay_dir)."""
    cfg = _local_config()
    if "my_replays" in cfg:
        v = cfg["my_replays"]
        return [Path(x) for x in ([v] if isinstance(v, str) else v) if x]
    return [_slippi_dir()]


def slippi_replay_dir() -> Path:
    """The user's own replays: my_replay_roots() (Slippi Launcher's replay folder unless local.toml names others)
    plus MY_ARCHIVE. Read only."""
    return _MyReplays((my_replay_roots() or [MY_ARCHIVE])[0])


def _slippi_dir() -> Path:
    """Slippi Launcher's replay root (its rootSlpPath setting, else Documents/Slippi). Read only."""
    try:
        s = json.loads((Path(os.environ["APPDATA"]) / "Slippi Launcher" / "Settings").read_text(encoding="utf-8"))
        p = s.get("settings", {}).get("rootSlpPath")
        if p:
            return Path(p)
    except (KeyError, OSError, ValueError):
        pass
    return Path.home() / "Documents" / "Slippi"
