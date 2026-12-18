"""Write a Slippi replay (.slp): the counterpart of ssbm.replay.slp, stdlib only.

    python -m ssbm.replay.slpwrite roundtrip game.slp [out.slp]     # parse, write, parse again, compare every field

The file is the layout Slippi 2.0.1 records (the public 2019-2021 sets): Event Payloads, Game Start (418 bytes: the
312-byte game info block, the seed, the UCF toggles, nametags, PAL, frozen Stadium), then per frame a Pre-Frame (63
bytes) and a Post-Frame (51 bytes) row per port, Game End, and the UBJSON metadata. Every tool that reads that
version reads these (ssbm.replay.slp, slippi-js, peppi); fields later versions added (Frame Start, items, raw
C-stick bytes, hurtbox state and velocities) are not written.

    write(path, game_start, frames, game_end=(2, -1), metadata={...})

`game_start` is the whole Game Start event as bytes. `game_start_from(template, stage=, players=)` makes one from a
real replay's (the block has dozens of fields a match needs right, so it is copied and only the stage, each port's
character, costume, type and stocks, and the seed are set). `frames` is a list of {"f", "pre": {port: row}, "post":
{port: row}} with the field names of ssbm.replay.slp.PRE_FIELDS / POST_FIELDS; a missing field is written as 0.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from . import slp

SIZES = {slp.EV_GAME_START: 418, slp.EV_PRE: 63, slp.EV_POST: 51, slp.EV_GAME_END: 2}
# external (character select) ids by internal FighterKind (Sheik and Zelda are their own picks; Popo is the Climbers)
EXTERNAL = {0: 8, 1: 2, 2: 0, 3: 1, 4: 4, 5: 5, 6: 6, 7: 19, 8: 11, 9: 12, 10: 14, 12: 13, 13: 16, 14: 17, 15: 15,
            16: 10, 17: 7, 18: 9, 19: 18, 20: 21, 21: 22, 22: 20, 23: 24, 24: 3, 25: 25, 26: 23}


def _pack(cmd: int, fields, row: dict) -> bytes:
    ev = bytearray(1 + SIZES[cmd])
    ev[0] = cmd
    for name, off, code in fields:
        size = struct.calcsize(code)
        if off + size <= len(ev):
            v = row.get(name, 0)
            if code in (">f",):
                v = float(v or 0.0)
            elif code == ">?":
                v = bool(v)
            else:
                v = int(v or 0)
            struct.pack_into(code, ev, off, v)
    return bytes(ev)


def _ub(v) -> bytes:
    if isinstance(v, bool):
        return b"T" if v else b"F"
    if isinstance(v, int):
        return b"l" + struct.pack(">i", v)
    if isinstance(v, float):
        return b"D" + struct.pack(">d", v)
    if isinstance(v, str):
        b = v.encode("utf-8")
        return b"SU" + bytes([len(b)]) + b if len(b) < 256 else b"Sl" + struct.pack(">i", len(b)) + b
    if isinstance(v, dict):
        out = b"{"
        for k, x in v.items():
            kb = str(k).encode("utf-8")
            out += b"U" + bytes([len(kb)]) + kb + _ub(x)
        return out + b"}"
    if isinstance(v, (list, tuple)):
        return b"[" + b"".join(_ub(x) for x in v) + b"]"
    raise TypeError(f"no UBJSON for {type(v).__name__}")


def game_start_from(template: bytes | str | Path, stage: int | None = None, players: list | None = None,
                    seed: int | None = None) -> bytes:
    """A Game Start event from a real replay's (bytes of the event, or a .slp path), with the stage (Slippi's
    external id), the seed and each port set: players = [{"port", "char" (internal FighterKind), "costume",
    "stocks"}]; ports not named become empty."""
    if not isinstance(template, bytes):
        raw, _ = slp._split_file(Path(template).read_bytes())
        psize = raw[1]
        pos = 1 + psize
        if raw[pos] != slp.EV_GAME_START:
            raise ValueError("the template's first event is not Game Start")
        size = next(struct.unpack_from(">H", raw, i + 1)[0] for i in range(2, 1 + psize, 3)
                    if raw[i] == slp.EV_GAME_START)
        template = raw[pos:pos + 1 + size]
    gs = bytearray(template[:1 + SIZES[slp.EV_GAME_START]].ljust(1 + SIZES[slp.EV_GAME_START], b"\0"))
    gs[1:5] = bytes([2, 0, 1, 0])
    gi = 5
    if stage is not None:
        struct.pack_into(">H", gs, gi + 0xE, stage)
    if seed is not None:
        struct.pack_into(">I", gs, 0x13D, seed & 0xFFFFFFFF)
    if players is not None:
        named = {p["port"]: p for p in players}
        for i in range(4):
            b = gi + 0x60 + 0x24 * i
            p = named.get(i)
            if p is None:
                gs[b + 1] = 3                              # empty
                continue
            gs[b] = EXTERNAL[p["char"]]
            gs[b + 1] = 0                                  # human
            gs[b + 2] = p.get("stocks", 4)
            gs[b + 3] = p.get("costume", 0)
    return bytes(gs)


def write(path: str | Path, game_start: bytes, frames: list, game_end: tuple = (2, -1),
          metadata: dict | None = None) -> int:
    """Returns the number of bytes written."""
    if len(game_start) != 1 + SIZES[slp.EV_GAME_START] or game_start[0] != slp.EV_GAME_START:
        raise ValueError(f"game_start must be the {1 + SIZES[slp.EV_GAME_START]}-byte event (game_start_from)")
    raw = bytearray([slp.EV_PAYLOADS, 1 + 3 * len(SIZES)])
    for cmd, size in SIZES.items():
        raw += bytes([cmd]) + struct.pack(">H", size)
    raw += game_start
    last = 0
    for fr in frames:
        f = fr["f"]
        last = f
        for port in sorted(fr.get("pre", {})):
            raw += _pack(slp.EV_PRE, slp.PRE_FIELDS, dict(fr["pre"][port], frame=f, port=port))
        for port in sorted(fr.get("post", {})):
            raw += _pack(slp.EV_POST, slp.POST_FIELDS, dict(fr["post"][port], frame=f, port=port))
    raw += bytes([slp.EV_GAME_END, game_end[0], game_end[1] & 0xFF])
    meta = dict(metadata or {})
    meta.setdefault("lastFrame", last)
    meta.setdefault("players", {})
    data = b"{U\x03raw[$U#l" + struct.pack(">i", len(raw)) + bytes(raw) + b"U\x08metadata" + _ub(meta) + b"}"
    Path(path).write_bytes(data)
    return len(data)


def frames_of(rep) -> list:
    """A parsed replay's frames in the form `write` takes."""
    return [{"f": f, "pre": dict(rep.frames[f].pre), "post": dict(rep.frames[f].post)} for f in sorted(rep.frames)]


def roundtrip(src: str, out: str | None = None) -> dict:
    """Parse a replay, write it, parse the result and compare: every field this layout carries, every frame. out: where
    the written copy is kept; without one it goes to a temporary folder and is removed after the compare (it used to
    land beside the source, inside a replay set, where the frame cache then took it for another game)."""
    import shutil
    import tempfile
    a = slp.parse(src)
    tmpdir = None
    if not out:
        tmpdir = tempfile.mkdtemp(prefix="slpwrite-")
        out = str(Path(tmpdir) / (Path(src).stem + ".roundtrip.slp"))
    try:
        res = _roundtrip(src, out, a)
        if tmpdir:
            res["out"] = None                    # compared and removed
        return res
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


def _roundtrip(src: str, out: str, a) -> dict:
    gs = game_start_from(src)
    end = a.game_end or {}
    lras = end.get("lras")
    n = write(out, gs, frames_of(a), (end.get("method", 2), -1 if lras is None else lras),
              {k: v for k, v in a.metadata.items() if isinstance(v, (str, int, float, dict))})
    b = slp.parse(out)
    bad = []
    keep = {name for name, off, code in slp.PRE_FIELDS if off + struct.calcsize(code) <= 1 + SIZES[slp.EV_PRE]}
    keep_post = {name for name, off, code in slp.POST_FIELDS if off + struct.calcsize(code) <= 1 + SIZES[slp.EV_POST]}
    for f in sorted(a.frames):
        for kind, names in (("pre", keep), ("post", keep_post)):
            for port, row in getattr(a.frames[f], kind).items():
                other = getattr(b.frames[f], kind).get(port)
                for name in names:
                    if name in row:
                        x, y = row[name], None if other is None else other.get(name)
                        if x != y and not (isinstance(x, float) and x != x and y != y):
                            bad.append((f, kind, port, name, x, y))
    res = {"frames": len(a.frames), "bytes": n, "differences": len(bad), "first": bad[:3], "stage": (a.stage, b.stage),
           "players": [(p["ext_character"], p["type"], p["costume"]) for p in b.players], "seed": (a.seed, b.seed),
           "out": out}
    return res


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "roundtrip":
        import json
        print(json.dumps(roundtrip(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)))
    else:
        print(__doc__)
