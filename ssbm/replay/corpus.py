"""Columnar frame cache of the replay sets: parse every .slp once, then answer replay questions in seconds.

Why: re-parsing every replay through `slp.parse` per question costs ~0.6 s a file (a dict per field per frame), so
1,600 games take 2-10 minutes a run. Here each replay is decoded once, vectorized,
into one compressed .npz of per-port arrays, and an index holds who played what where and when.

    python -m ssbm.replay.corpus build [--sets mine,public,public_fox,public_peach,dumps] [--workers 12]
    python -m ssbm.replay.corpus build --sets ranked/SHEIK_master-master        # any folder under data/replays
    python -m ssbm.replay.corpus stats
    python -m ssbm.replay.corpus bench FILE.slp                                # cache decode vs slp.parse, checked equal

Sets: "mine" is the user's own replays (config.slippi_replay_dir: Slippi Launcher's replay folder plus data/replays/mine;
the repo's CLAUDE.md says what they may be used for), every other name is a folder under data/replays. Cache:
data/cache/frames/<set>/ (index.json + one .npz per game), rebuilt per file when its size or mtime changes.

Query (numpy arrays indexed by frame - g.f0; g.f0 is -123 on a normal game, so index 123 is frame 0):

    from ssbm.replay import corpus as C
    for g in C.games("mine", char="Sk", vs=("Fx", "Fc"), me=C.ME):     # me= picks the user's port (config.me_code)
        p, o = g.me, g.opp                                             # ports (set when char/me pin one player)
        st, ost = g.post(p, "action_state"), g.post(o, "action_state")
        hit = C.starts(C.isin(st, C.ids("Sk", "GuardSetOff")))      # frame indices where her shield is hit
        ...
    C.scan("public", fn, char="Sk", workers=12)                       # fn(g) -> list, in a process pool

Fields: every POST_FIELDS / PRE_FIELDS entry of ssbm.replay.slp (pre ones via g.pre(port, name)), leader only (no Nana),
the finalized frame when rollback repeats one. Missing frames / fields are NaN (floats) or 0. g.present(port) marks the
frames that had a post-frame event.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import struct
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..config import DATA, me_code, me_sets
from . import slp

CACHE = DATA / "cache" / "frames"
ME = me_code()                     # the user's connect code (local.toml me_code / SSBM_ME), or None
_USUAL_SETS = ("mine", "public", "public_fox", "public_peach", "dumps")   # where they exist: see default_sets()
VERSION = 1
# Slippi 2.0.0 (2019) added the post-frame fields the miners lean on (airborne, ground id, jumps left, ...): games
# recorded before it have those columns all NaN, and a miner converting them to int failed on every such game
MIN_VERSION = (2, 0, 0)


class Skip(Exception):
    """Raised by a per-game function for a game it cannot read (Game.require): scan() counts it as skipped."""

# struct code -> numpy dtype stored (big-endian read, native stored)
_NP = {">i": ">i4", ">B": "u1", ">?": "u1", ">I": ">u4", ">H": ">u2", ">f": ">f4", ">b": "i1", ">h": ">i2"}
_SKIP = {"frame", "port", "follower", "seed"}


# ---- decode ----------------------------------------------------------------------------------------------------------
def _gather(arr: np.ndarray, offs: np.ndarray, off: int, code: str) -> np.ndarray:
    dt_ = np.dtype(_NP[code])
    idx = offs[:, None] + (off + np.arange(dt_.itemsize))
    return arr[idx].copy().view(dt_).ravel().astype(dt_.newbyteorder("="))


def decode(path: str | Path) -> tuple[dict, dict[str, np.ndarray]]:
    """One replay -> (meta, arrays). Arrays: "<port>.post.<field>", "<port>.pre.<field>", "<port>.present"."""
    data = Path(path).read_bytes()
    raw, meta = slp._split_file(data)
    if raw[0] != slp.EV_PAYLOADS:
        raise ValueError("event stream does not start with Event Payloads")
    psize = raw[1]
    sizes = {raw[i]: struct.unpack_from(">H", raw, i + 1)[0] for i in range(2, 1 + psize, 3)}
    pos, n = 1 + psize, len(raw)
    pre, post, gs, ge = [], [], None, None
    get = sizes.get
    while pos < n:
        cmd = raw[pos]
        sz = get(cmd)
        if sz is None:
            raise ValueError(f"unknown event 0x{cmd:02x} at {pos}")
        end = pos + 1 + sz
        if end > n:
            break
        if cmd == 0x38:
            post.append(pos)
        elif cmd == 0x37:
            pre.append(pos)
        elif cmd == 0x36:
            gs = raw[pos:end]
        elif cmd == 0x39:
            ge = raw[pos:end]
        pos = end
    if gs is None:
        raise ValueError("no Game Start event")
    info = slp.game_start(gs)
    arr = np.frombuffer(raw, np.uint8)
    out: dict[str, np.ndarray] = {}
    P, Q = np.array(post, np.int64), np.array(pre, np.int64)
    if not len(P):
        raise ValueError("no frames")
    pf = _gather(arr, P, 1, ">i")
    f0, f1 = int(pf.min()), int(pf.max())
    L = f1 - f0 + 1
    for kind, O, fields, cmd in (("post", P, slp.POST_FIELDS, 0x38), ("pre", Q, slp.PRE_FIELDS, 0x37)):
        if not len(O):
            continue
        plen = 1 + sizes[cmd]
        fr = _gather(arr, O, 1, ">i") - f0
        port, foll = arr[O + 5], arr[O + 6]
        for p in np.unique(port[foll == 0]):
            sel = np.nonzero((port == p) & (foll == 0) & (fr >= 0) & (fr < L))[0]
            # rollback repeats frames: keep the last write of each (the finalized one)
            _, last = np.unique(fr[sel][::-1], return_index=True)
            sel = sel[::-1][last]
            Os, rows = O[sel], fr[sel]
            if kind == "post":
                pres = np.zeros(L, bool)
                pres[rows] = True
                out[f"{p}.present"] = pres
            for name, off, code in fields:
                if name in _SKIP or off + struct.calcsize(code) > plen:
                    continue
                v = _gather(arr, Os, off, code)
                col = np.full(L, np.nan, np.float32) if v.dtype.kind == "f" else np.zeros(L, v.dtype)
                col[rows] = v
                out[f"{p}.{kind}.{name}"] = col
    start = meta.get("startAt")
    m = {"version": list(info["version"]), "stage": info["stage"], "f0": f0, "frames": L, "start": start,
         "players": [{k: p.get(k) for k in ("port", "ext_character", "type", "costume", "display_name", "connect_code")}
                     for p in info["players"] if p["type"] != 3],
         "game_end": slp.game_end_info(ge) if ge else None}
    for p in m["players"]:
        p["char"] = ext_code(p["ext_character"])
    return m, out


@lru_cache(maxsize=1)
def _ext_map() -> dict[int, str]:
    from ..engine.gecko import CODE_TO_CKIND, ckind_id
    return {ckind_id(c): c for c in CODE_TO_CKIND}


def ext_code(ext: int) -> str:
    return _ext_map().get(ext, f"?{ext}")


# ---- sets and build --------------------------------------------------------------------------------------------------
def set_files(name: str) -> list[Path]:
    if name == "mine":
        from ..config import slippi_replay_dir
        return sorted(set(slippi_replay_dir().rglob("*.slp")))
    root = DATA / "replays" / name
    if not root.is_dir():
        import re
        m = re.fullmatch(r"ranked/([A-Z]+)_(\w+-\w+)", name)
        how = (f"; fetch it with python -m ssbm.replay.ranked fetch {m[1]} {m[2]} --max 300 --build" if m else
               "; put .slp files there, or fetch ranked games with python -m ssbm.replay.ranked")
        raise SystemExit(f"no replay set {name!r}: {root} is not a folder{how}")
    return sorted(root.rglob("*.slp"))


def _set_dir(name: str) -> Path:
    return CACHE / name.replace("/", "__")


def has_set(name: str) -> bool:
    return (DATA / "replays" / name).is_dir() or (_set_dir(name) / "index.json").exists()


def cached_sets() -> list[str]:
    """Every replay set with a frame cache here, "mine" left out."""
    if not CACHE.is_dir():
        return []
    return [d.name.replace("__", "/") for d in sorted(CACHE.iterdir()) if d.name != "mine" and (d / "index.json").exists()]


def default_sets() -> tuple[str, ...]:
    """What `build` builds with no --sets: "mine" and the usual reference sets that are on this PC; where none of those
    is (a fresh setup: its sets are fetched ranked games), "mine" and every cached reference set. Until 2026-12-18 the
    usual names were the default everywhere, and a setup without them failed on the first missing folder."""
    usual = tuple(s for s in _USUAL_SETS if s != "mine" and has_set(s))
    return ("mine",) + (usual or tuple(cached_sets()))


def default_set() -> str:
    """The reference set a query uses when none is named: the first of default_sets() other than "mine"."""
    ref = [s for s in default_sets() if s != "mine"]
    if not ref:
        raise SystemExit("no replay set on this PC: fetch ranked games with python -m ssbm.replay.ranked, or put .slp "
                         "files in a folder under data/replays")
    return ref[0]


def _key(path: Path) -> str:
    import hashlib
    return path.stem[:60] + "-" + hashlib.sha1(str(path).encode()).hexdigest()[:10]


RETRY = "retry: "       # prefix of an error that is not the replay's own: never written to the index


def _build_one(args):
    path, dest = args
    try:
        m, a = decode(path)
        np.savez_compressed(dest, **a)
        return str(path), m, None
    except OSError as e:    # the file or the disk, not the replay (locked, full, unplugged): tried again next time
        return str(path), None, f"{RETRY}{type(e).__name__}: {e}"
    except Exception as e:  # a corrupt or partial replay is skipped, its error kept in the index
        return str(path), None, f"{type(e).__name__}: {e}"


def load_index(name: str) -> dict:
    f = _set_dir(name) / "index.json"
    if not f.exists():
        return {}
    d = json.loads(f.read_text(encoding="utf-8"))
    return d.get("games", {}) if d.get("version") == VERSION else {}


def _save_index(name: str, games: dict) -> None:
    f = _set_dir(name) / "index.json"
    tmp = f.with_suffix(f".{os.getpid()}.tmp")         # a name of its own: the server, the app and a scan may all save
    tmp.write_text(json.dumps({"version": VERSION, "games": games}), encoding="utf-8")
    os.replace(tmp, f)


def build(name: str, workers: int = 12, quiet: bool = False) -> dict:
    d = _set_dir(name)
    files = set_files(name)                            # first: a set that does not exist leaves no cache folder
    d.mkdir(parents=True, exist_ok=True)
    games = load_index(name)
    live = {str(p) for p in files}
    away: tuple = ()
    if name == "mine":      # a replay folder that is not there now (an unplugged drive) is not "every game deleted"
        from ..config import my_replay_roots
        away = tuple(str(r) for r in my_replay_roots() if not r.is_dir())
    gone = [k for k in games if k not in live and not (away and k.startswith(away))]
    for k in gone:                                     # replay gone: drop it and its arrays
        (d / (games.pop(k).get("file") or "-")).unlink(missing_ok=True)
    todo = []
    for p in files:
        st = p.stat()
        g = games.get(str(p))
        if g and g["size"] == st.st_size and g["mtime"] == st.st_mtime and (g.get("error") or (d / g["file"]).exists()):
            continue
        todo.append((p, st))
    t0 = time.time()
    if not quiet:
        print(f"{name}: {len(files)} replays, {len(todo)} to decode", flush=True)
    if todo:
        with ProcessPoolExecutor(workers) as ex:
            jobs = [(str(p), str(d / (_key(p) + ".npz"))) for p, _ in todo]
            stat = {str(p): s for p, s in todo}
            for i, (p, m, err) in enumerate(ex.map(_build_one, jobs, chunksize=4), 1):
                s = stat[p]
                if err and err.startswith(RETRY):
                    games.pop(p, None)
                    if not quiet:
                        print(f"  {Path(p).name}: {err[len(RETRY):]} (not decoded; tried again at the next build)", flush=True)
                    continue
                games[p] = {"size": s.st_size, "mtime": s.st_mtime, "file": _key(Path(p)) + ".npz", **(m or {}),
                            **({"error": err} if err else {})}
                if i % 200 == 0:
                    _save_index(name, games)
                    if not quiet:
                        print(f"  {i}/{len(todo)}  {time.time() - t0:.0f}s", flush=True)
    if todo or gone or not (d / "index.json").exists():    # a query over a current cache writes nothing
        _save_index(name, games)
    if not quiet:
        bad = sum(1 for g in games.values() if g.get("error"))
        print(f"{name}: done in {time.time() - t0:.0f}s ({bad} unreadable)", flush=True)
    return games


def ensure(name: str, workers: int = 12) -> dict:
    """The set's index, decoding only files that are new or changed (seconds when the cache is current)."""
    return build(name, workers, quiet=True)


# ---- query -----------------------------------------------------------------------------------------------------------
class Game:
    def __init__(self, set_name: str, path: str, meta: dict):
        self.set, self.path, self.meta = set_name, path, meta
        self.f0, self.n, self.stage = meta["f0"], meta["frames"], meta["stage"]
        self.players = meta["players"]
        self.me: int | None = None
        self.opp: int | None = None
        self._z = None

    @property
    def date(self) -> dt.datetime | None:
        s = self.meta.get("start")
        if not s:
            return None
        try:
            return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None

    @property
    def old(self) -> bool:
        """Recorded before Slippi 2.0.0 (MIN_VERSION): no airborne, ground, jumps or hitlag fields (all NaN here)."""
        return tuple(self.meta.get("version") or (0, 0, 0)) < MIN_VERSION

    def require(self, version: tuple = None) -> None:
        """Raise Skip when this game predates `version` (default MIN_VERSION): a miner that needs the 2.0 fields
        calls it first, and scan() then counts the game as skipped instead of failing on its NaN columns."""
        v = tuple(self.meta.get("version") or (0, 0, 0))
        if v < (version or MIN_VERSION):
            raise Skip(f"pre-{'.'.join(map(str, version or MIN_VERSION))} replay (Slippi {'.'.join(map(str, v))})")

    @property
    def humans(self) -> list[int]:
        return [p["port"] for p in self.players if p["type"] == 0]

    def char(self, port: int) -> str:
        return next(p["char"] for p in self.players if p["port"] == port)

    def code(self, port: int) -> str | None:
        return next(p.get("connect_code") for p in self.players if p["port"] == port)

    def _arrays(self):
        if self._z is None:
            self._z = np.load(_set_dir(self.set) / self.meta["file"])
        return self._z

    def close(self):
        if self._z is not None:
            self._z.close()
            self._z = None

    def _get(self, key: str, name: str) -> np.ndarray:
        z = self._arrays()
        if key in z.files:
            return z[key]
        if key.split(".", 1)[0] + ".present" not in z.files:
            raise KeyError(f"{self!r}: no port {key.split('.', 1)[0]}")
        known = {n for n, _, _ in slp.POST_FIELDS + slp.PRE_FIELDS}
        if name not in known:
            raise KeyError(f"unknown field {name!r}")
        return np.full(self.n, np.nan, np.float32)   # the replay's version predates this field

    def post(self, port: int, name: str) -> np.ndarray:
        """Post-frame field (state after the frame); all NaN when this replay's version did not record it."""
        return self._get(f"{port}.post.{name}", name)

    def pre(self, port: int, name: str) -> np.ndarray:
        """Pre-frame field (inputs, and state before the frame); all NaN when not recorded."""
        return self._get(f"{port}.pre.{name}", name)

    def present(self, port: int) -> np.ndarray:
        return self._arrays()[f"{port}.present"]

    def frame(self, i) -> int:
        """Array index -> game frame number (frame 0 = the first actionable frame after the countdown)."""
        return int(i) + self.f0

    def clock(self, i) -> str:
        """Array index -> in-game timer stamp (8:00 games), for pointing the user at a moment."""
        s = max(0.0, 480 - max(0, self.frame(i)) / 60)
        return f"{int(s // 60)}:{s % 60:05.2f}"

    def __repr__(self):
        return f"Game({Path(self.path).name}, {'-'.join(self.char(p) for p in self.humans)}, stage {self.stage})"


def me_for(set_name: str, me) -> str | None:
    """The connect code a tool's `me` flag pins as the focus player in set_name: the user's own code (read live, so a
    code saved during this run counts) when set_name holds their games (config.me_sets: "mine" and any listed);
    None otherwise. Raises when their games are asked for and no code is set, instead of mixing both players."""
    if not me or set_name not in me_sets():
        return None
    c = me_code()
    if not c:
        raise ValueError("no me_code set: add your connect code to local.toml (me_code = \"ABCD#123\") or import your "
                         "games from the app's My Games menu")
    return c


def _as_set(x):
    return None if x is None else {x} if isinstance(x, str) else set(x)


def games(set_name: str | None = None, char=None, vs=None, me: str | None = None, stage=None, since=None, until=None,
          singles: bool = True, update: bool = True):
    """Games of a set. char / vs: fighter codes (str or several) of the focus player and the opponent; me: a connect
    code that must be the focus player (their own games: ME). Sets g.me / g.opp to the focus and opponent ports; a game
    where both players match (a ditto) is yielded once per player. since / until: 'YYYY-MM-DD' on the game's start time. update=True decodes new files first.
    set_name None: default_set()."""
    set_name = set_name or default_set()
    idx = ensure(set_name) if update else load_index(set_name)
    char, vs, stage = _as_set(char), _as_set(vs), _as_set(stage)
    for path, m in idx.items():
        if m.get("error") or "players" not in m:
            continue
        if stage and m["stage"] not in stage:
            continue
        hum = [p for p in m["players"] if p["type"] == 0]
        if singles and len(hum) != 2:
            continue
        if since or until:
            s = (m.get("start") or "")[:10]
            if not s or (since and s < since) or (until and s > until):
                continue
        if me or char or vs:
            cand = [p for p in hum if (not me or p.get("connect_code") == me) and (not char or p["char"] in char)
                    and (not vs or any(q["char"] in vs for q in hum if q is not p))]
        else:
            cand = hum[:1]
        for c in cand:              # a ditto matching both players comes once per player, each as the focus
            g = Game(set_name, path, m)
            g.me = c["port"]
            g.opp = next((q["port"] for q in hum if q is not c), None)
            try:
                yield g
            finally:
                g.close()


def _scan_one(args):
    set_name, path, meta, me, opp, fn = args
    g = Game(set_name, path, meta)
    g.me, g.opp = me, opp
    try:
        return fn(g)
    except Skip as e:       # an "error" too, so callers that only drop errors keep working; "skipped" to count apart
        return [{"error": f"{Path(path).name}: skipped, {e}", "skipped": str(e)}]
    except Exception as e:
        return [{"error": f"{Path(path).name}: {type(e).__name__}: {e}"}]
    finally:
        g.close()


def scan(set_name: str, fn, workers: int = 12, **filters) -> list:
    """fn(g) -> list of records for every matching game, in a process pool (fn must be a module-level function, and a
    script calling scan needs an `if __name__ == "__main__":` guard: the pool re-imports it).
    Returns the concatenated records; a game whose fn raised contributes one {"error": ...} record, one that fn
    declined (raised Skip, e.g. through g.require()) one {"error": ..., "skipped": reason} record."""
    gs = list(games(set_name, **filters))
    out = []
    with ProcessPoolExecutor(workers) as ex:
        for r in ex.map(_scan_one, [(g.set, g.path, g.meta, g.me, g.opp, fn) for g in gs], chunksize=8):
            out.extend(r or [])
    return out


# ---- helpers ---------------------------------------------------------------------------------------------------------
@lru_cache(maxsize=None)
def state_names(code: str) -> dict[int, str]:
    """Action state id -> short decomp name (common states, then the fighter's own; clones handled)."""
    from ..gt.live import motion_names
    return {k: v.replace("ftCo_MS_", "") for k, v in motion_names(code).items()}


@lru_cache(maxsize=None)
def _by_name(code: str) -> dict[str, int]:
    return {v: k for k, v in state_names(code).items()}


def ids(code: str, *names: str, prefix: bool = False) -> list[int]:
    """State ids by short name for a fighter; prefix=True matches every state starting with a name
    (ids("Sk", "Guard", prefix=True) -> GuardOn, Guard, GuardOff, GuardSetOff, GuardReflect)."""
    by = _by_name(code)
    if prefix:
        return sorted(i for n, i in by.items() if n.startswith(names))
    missing = [n for n in names if n not in by]
    if missing:
        raise KeyError(f"{code}: no state {missing}")
    return [by[n] for n in names]


def isin(states: np.ndarray, id_list) -> np.ndarray:
    return np.isin(states, np.asarray(list(id_list)))


def starts(mask: np.ndarray) -> np.ndarray:
    """Indices where a boolean mask turns on (a state entered, a condition becoming true)."""
    m = np.asarray(mask, bool)
    return np.nonzero(m & ~np.concatenate(([False], m[:-1])))[0]


def ends(mask: np.ndarray) -> np.ndarray:
    """Indices of the last frame of each run of a boolean mask."""
    m = np.asarray(mask, bool)
    return np.nonzero(m & ~np.concatenate((m[1:], [False])))[0]


def entered(states: np.ndarray, id_list) -> np.ndarray:
    """Indices where the state becomes one of id_list from a state outside it."""
    return starts(isin(states, id_list))


def next_true(mask: np.ndarray, i: int, limit: int | None = None) -> int | None:
    """First index >= i where mask is true (within limit frames), else None."""
    hi = len(mask) if limit is None else min(len(mask), i + limit)
    w = np.nonzero(mask[i:hi])[0]
    return int(i + w[0]) if len(w) else None


def hit_frames(g: Game, port: int) -> np.ndarray:
    """Indices where port takes damage (percent rises), stock changes excluded."""
    pc = g.post(port, "percent")
    d = np.diff(pc, prepend=pc[:1])
    return np.nonzero(d > 0.01)[0]


# ---- CLI -------------------------------------------------------------------------------------------------------------
def _stats():
    if not CACHE.exists():
        print("no cache yet: python -m ssbm.replay.corpus build")
        return
    for d in sorted(CACHE.iterdir()):
        f = d / "index.json"
        if not f.exists():
            continue
        g = json.loads(f.read_text(encoding="utf-8")).get("games", {})
        ok = [m for m in g.values() if not m.get("error")]
        mb = sum(p.stat().st_size for p in d.glob("*.npz")) / 1e6
        dates = sorted((m.get("start") or "")[:10] for m in ok if m.get("start"))
        print(f"{d.name:32s} {len(ok):6d} games ({len(g) - len(ok)} unreadable)  {mb:8.0f} MB  "
              f"{dates[0] if dates else '-'} .. {dates[-1] if dates else '-'}")


def _bench(path: str):
    t = time.time()
    r = slp.parse(path)
    t_parse = time.time() - t
    t = time.time()
    m, a = decode(path)
    t_dec = time.time() - t
    bad = 0
    for i, f in r.frames.items():
        for p, d in f.post.items():
            for k, v in d.items():
                if k in _SKIP:
                    continue
                c = a[f"{p}.post.{k}"][i - m["f0"]]
                if not (c == v or (isinstance(v, float) and abs(float(c) - v) <= 1e-6 * max(1.0, abs(v)))):
                    bad += 1
        for p, d in f.pre.items():
            for k, v in d.items():
                if k in _SKIP:
                    continue
                c = a[f"{p}.pre.{k}"][i - m["f0"]]
                if not (c == v or (isinstance(v, float) and abs(float(c) - v) <= 1e-6 * max(1.0, abs(v)))):
                    bad += 1
    dest = CACHE / "_bench.npz"
    CACHE.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(dest, **a)
    t = time.time()
    with np.load(dest) as z:
        _ = [z[k] for k in z.files if k.endswith(("action_state", ".x", ".y", "percent"))]
    t_load = time.time() - t
    dest.unlink()
    print(f"slp.parse {t_parse:.3f}s  decode {t_dec:.3f}s  cache load (4 fields x ports) {t_load:.4f}s  "
          f"mismatched values: {bad}")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--sets", default=None, help="comma list (default: default_sets(), the sets on this PC)")
    b.add_argument("--workers", type=int, default=max(2, (os.cpu_count() or 4) - 4))
    sub.add_parser("stats")
    be = sub.add_parser("bench")
    be.add_argument("file")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        for s in (a.sets.split(",") if a.sets else default_sets()):
            build(s.strip(), a.workers)
        return 0
    if a.cmd == "stats":
        _stats()
        return 0
    return 1 if _bench(a.file) else 0


if __name__ == "__main__":
    sys.exit(main())
