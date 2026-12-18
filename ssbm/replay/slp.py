"""Slippi replay (.slp) parser, stdlib only, following project-slippi/slippi-wiki SPEC.md.

File = UBJSON object {"raw": [$U#l <len> <event stream>], "metadata": {...}}. The event
stream starts with Event Payloads (0x35: command -> payload size, sizes exclude the command
byte), then Game Start (0x36), then per frame: Frame Start (0x3A), Pre-Frame (0x37) and
Post-Frame (0x38) per character, Item Updates (0x3B), Frame Bookend (0x3C); Game End (0x39)
last. Message Splitter (0x10) carries large messages (the Gecko List, 0x3D). Rollback
replays repeat frames; the last write for a frame wins, which is the finalized one.

Fields are decoded only when the event's payload is long enough for them, so older
replays parse with whatever their version recorded.

    rep = parse("game.slp")
    rep.frames[1234].post[0]["x"]      # port 1, post-frame x at frame 1234
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

EV_PAYLOADS, EV_GAME_START, EV_PRE, EV_POST, EV_GAME_END = 0x35, 0x36, 0x37, 0x38, 0x39
EV_FRAME_START, EV_ITEM, EV_BOOKEND, EV_GECKO, EV_SPLIT = 0x3A, 0x3B, 0x3C, 0x3D, 0x10

PRE_FIELDS = [  # (name, offset, struct code) - offsets include the command byte at 0x0
    ("frame", 0x01, ">i"), ("port", 0x05, ">B"), ("follower", 0x06, ">?"), ("seed", 0x07, ">I"),
    ("action_state", 0x0B, ">H"), ("x", 0x0D, ">f"), ("y", 0x11, ">f"), ("facing", 0x15, ">f"),
    ("joy_x", 0x19, ">f"), ("joy_y", 0x1D, ">f"), ("cstick_x", 0x21, ">f"), ("cstick_y", 0x25, ">f"),
    ("trigger", 0x29, ">f"), ("buttons", 0x2D, ">I"), ("physical_buttons", 0x31, ">H"),
    ("physical_l", 0x33, ">f"), ("physical_r", 0x37, ">f"), ("raw_x", 0x3B, ">b"),
    ("percent", 0x3C, ">f"), ("raw_y", 0x40, ">b"), ("raw_cx", 0x41, ">b"), ("raw_cy", 0x42, ">b"),
]
POST_FIELDS = [
    ("frame", 0x01, ">i"), ("port", 0x05, ">B"), ("follower", 0x06, ">?"), ("character", 0x07, ">B"),
    ("action_state", 0x08, ">H"), ("x", 0x0A, ">f"), ("y", 0x0E, ">f"), ("facing", 0x12, ">f"),
    ("percent", 0x16, ">f"), ("shield", 0x1A, ">f"), ("last_attack", 0x1E, ">B"), ("combo", 0x1F, ">B"),
    ("last_hit_by", 0x20, ">B"), ("stocks", 0x21, ">B"), ("state_frame", 0x22, ">f"),
    ("flags1", 0x26, ">B"), ("flags2", 0x27, ">B"), ("flags3", 0x28, ">B"), ("flags4", 0x29, ">B"),
    ("flags5", 0x2A, ">B"), ("misc_as", 0x2B, ">f"), ("airborne", 0x2F, ">?"), ("ground_id", 0x30, ">H"),
    ("jumps_remaining", 0x32, ">B"), ("lcancel", 0x33, ">B"), ("hurtbox_state", 0x34, ">B"),
    ("self_air_vx", 0x35, ">f"), ("self_vy", 0x39, ">f"), ("kb_vx", 0x3D, ">f"), ("kb_vy", 0x41, ">f"),
    ("self_ground_vx", 0x45, ">f"), ("hitlag", 0x49, ">f"), ("animation", 0x4D, ">I"),
    ("instance_hit_by", 0x51, ">H"), ("instance_id", 0x53, ">H"),
]


def _decode(ev: bytes, fields) -> dict:
    out = {}
    for name, off, code in fields:
        size = struct.calcsize(code)
        if off + size <= len(ev):
            out[name] = struct.unpack_from(code, ev, off)[0]
    return out


@dataclass
class Frame:
    index: int
    seed: int | None = None
    pre: dict = field(default_factory=dict)        # port index -> pre-frame dict (leader)
    post: dict = field(default_factory=dict)       # port index -> post-frame dict (leader)
    followers: dict = field(default_factory=dict)  # port index -> {"pre":..., "post":...} (Nana)
    items: list = field(default_factory=list)


@dataclass
class Replay:
    path: str | None
    version: tuple[int, int, int]
    game_info: bytes
    seed: int
    stage: int                      # external stage id
    players: list[dict]             # per port (0-3)
    pal: bool | None
    frozen_ps: bool | None
    major_scene: int | None
    ucf: list[dict]
    gecko_codes: bytes | None
    frames: dict[int, Frame]
    game_end: dict | None
    metadata: dict

    @property
    def first_frame(self) -> int:
        return min(self.frames) if self.frames else 0

    @property
    def last_frame(self) -> int:
        return max(self.frames) if self.frames else 0

    def active_ports(self) -> list[int]:
        return [p["port"] for p in self.players if p["type"] != 3]


# ---- UBJSON (enough for Slippi metadata) --------------------------------------------
class _UB:
    def __init__(self, b: bytes, pos: int = 0):
        self.b, self.p = b, pos

    def _take(self, n: int) -> bytes:
        v = self.b[self.p:self.p + n]
        self.p += n
        return v

    def _int(self, t: str) -> int:
        code = {"i": ">b", "U": ">B", "I": ">h", "l": ">i", "L": ">q"}[t]
        return struct.unpack(code, self._take(struct.calcsize(code)))[0]

    def value(self, t: str | None = None):
        t = t or chr(self._take(1)[0])
        if t in "iUIlL":
            return self._int(t)
        if t == "d":
            return struct.unpack(">f", self._take(4))[0]
        if t == "D":
            return struct.unpack(">d", self._take(8))[0]
        if t == "S" or t == "H":
            n = self._int(chr(self._take(1)[0]))
            return self._take(n).decode("utf-8", "replace")
        if t == "C":
            return chr(self._take(1)[0])
        if t in "TF":
            return t == "T"
        if t == "Z":
            return None
        if t == "{":
            out = {}
            while True:
                if chr(self.b[self.p]) == "}":
                    self.p += 1
                    return out
                k = self._int(chr(self._take(1)[0]))
                key = self._take(k).decode("utf-8", "replace")
                out[key] = self.value()
        if t == "[":
            typ, count = None, None
            if chr(self.b[self.p]) == "$":
                self.p += 1
                typ = chr(self._take(1)[0])
            if chr(self.b[self.p]) == "#":
                self.p += 1
                count = self._int(chr(self._take(1)[0]))
            if count is not None:
                if typ == "U":
                    return self._take(count)
                return [self.value(typ) for _ in range(count)]
            out = []
            while chr(self.b[self.p]) != "]":
                out.append(self.value())
            self.p += 1
            return out
        raise ValueError(f"unsupported UBJSON type {t!r} at {self.p - 1}")


def _split_file(data: bytes) -> tuple[bytes, dict]:
    head = b"{U\x03raw[$U#l"
    if not data.startswith(head):
        raise ValueError("not a .slp file (missing UBJSON raw header)")
    n = struct.unpack_from(">i", data, len(head))[0]
    start = len(head) + 4
    if n == 0:  # replay still being written: raw runs to the metadata key or EOF
        meta_at = data.find(b"U\x08metadata", start)
        raw = data[start:meta_at if meta_at >= 0 else len(data)]
        return raw, {}
    raw = data[start:start + n]
    meta: dict = {}
    rest = start + n
    if data[rest:rest + 10] == b"U\x08metadata":
        try:
            meta = _UB(data, rest + 10).value()
        except (ValueError, struct.error, IndexError):
            meta = {}
    return raw, meta


def _cstr(b: bytes, enc: str = "shift_jis") -> str:
    """Null-terminated Shift JIS -> str, with full-width ASCII (e.g. the connect code's
    full-width '#') folded to normal characters."""
    s = b.split(b"\0", 1)[0].decode(enc, "replace")
    return "".join(chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in s)


def peek_start(data: bytes) -> dict:
    """Only the Game Start event of a .slp (no frames decoded): game_start()'s dict. For filtering many files fast."""
    head = b"{U\x03raw[$U#l"
    if not data.startswith(head):
        raise ValueError("not a .slp file (missing UBJSON raw header)")
    raw = data[len(head) + 4:]
    if raw[0] != EV_PAYLOADS:
        raise ValueError("event stream does not start with Event Payloads")
    psize = raw[1]
    sizes = {raw[i]: struct.unpack_from(">H", raw, i + 1)[0] for i in range(2, 1 + psize, 3)}
    pos = 1 + psize
    if raw[pos] != EV_GAME_START:
        raise ValueError("Game Start does not follow Event Payloads")
    return game_start(raw[pos:pos + 1 + sizes[EV_GAME_START]])


def peek_gecko(data: bytes) -> bytes | None:
    """Only the Gecko List of a .slp (what parse() returns as Replay.gecko_codes), without decoding a frame: the list
    is recorded before the first frame, so the walk stops at the first frame event (milliseconds instead of the second
    or two a whole game takes). None when the replay carries no list ahead of its frames."""
    head = b"{U\x03raw[$U#l"
    if not data.startswith(head):
        raise ValueError("not a .slp file (missing UBJSON raw header)")
    raw = memoryview(data)[len(head) + 4:]
    if raw[0] != EV_PAYLOADS:
        raise ValueError("event stream does not start with Event Payloads")
    psize = raw[1]
    sizes = {raw[i]: struct.unpack_from(">H", raw, i + 1)[0] for i in range(2, 1 + psize, 3)}
    pos, parts = 1 + psize, bytearray()
    while pos < len(raw):
        cmd = raw[pos]
        if cmd not in sizes or cmd not in (EV_GAME_START, EV_SPLIT, EV_GECKO):
            return None                              # the frames start (or an event this parser does not know)
        end = pos + 1 + sizes[cmd]
        if end > len(raw):
            return None                              # cut off inside the list
        if cmd == EV_GECKO:
            return bytes(raw[pos + 1:end])
        if cmd == EV_SPLIT and raw[pos + 0x203] == EV_GECKO:
            parts += raw[pos + 1:pos + 1 + struct.unpack_from(">H", raw, pos + 0x201)[0]]
            if raw[pos + 0x204]:
                return bytes(parts)
        pos = end
    return None


def parse(source: str | Path | bytes) -> Replay:
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    raw, meta = _split_file(data)
    if raw[0] != EV_PAYLOADS:
        raise ValueError("event stream does not start with Event Payloads")
    psize = raw[1]
    sizes = {}
    for i in range(2, 1 + psize, 3):
        sizes[raw[i]] = struct.unpack_from(">H", raw, i + 1)[0]
    pos = 1 + psize
    frames: dict[int, Frame] = {}
    gs: bytes | None = None
    game_end = None
    split_buf: dict[int, bytearray] = {}
    gecko: bytes | None = None
    while pos < len(raw):
        cmd = raw[pos]
        if cmd not in sizes:
            raise ValueError(f"unknown event 0x{cmd:02x} at {pos}")
        ev = raw[pos:pos + 1 + sizes[cmd]]
        if len(ev) < 1 + sizes[cmd]:
            break   # truncated tail: a replay still being written, or cut off by a crash
        pos += 1 + sizes[cmd]
        if cmd == EV_POST or cmd == EV_PRE:
            d = _decode(ev, POST_FIELDS if cmd == EV_POST else PRE_FIELDS)
            fr = frames.setdefault(d["frame"], Frame(d["frame"]))
            kind = "post" if cmd == EV_POST else "pre"
            if d.get("follower"):
                fr.followers.setdefault(d["port"], {})[kind] = d
            else:
                getattr(fr, kind)[d["port"]] = d
        elif cmd == EV_FRAME_START:
            f, seed = struct.unpack_from(">iI", ev, 1)
            frames.setdefault(f, Frame(f)).seed = seed
        elif cmd == EV_ITEM:
            f = struct.unpack_from(">i", ev, 1)[0]
            frames.setdefault(f, Frame(f)).items.append(ev)
        elif cmd == EV_GAME_START:
            gs = ev
        elif cmd == EV_GAME_END:
            game_end = game_end_info(ev)
        elif cmd == EV_SPLIT:
            block, actual, inner, last = ev[1:513], struct.unpack_from(">H", ev, 0x201)[0], ev[0x203], ev[0x204]
            split_buf.setdefault(inner, bytearray()).extend(block[:actual])
            if last and inner == EV_GECKO:
                gecko = bytes(split_buf.pop(inner))
        elif cmd == EV_GECKO:
            gecko = ev[1:]
    if gs is None:
        raise ValueError("no Game Start event")
    return Replay(path=None if isinstance(source, bytes) else str(source), gecko_codes=gecko, frames=frames,
                  game_end=game_end, metadata=meta, **game_start(gs))


def game_end_info(ev: bytes) -> dict:
    return {"method": ev[1], "lras": struct.unpack_from(">b", ev, 2)[0] if len(ev) > 2 else None,
            "placements": list(struct.unpack_from(">4b", ev, 3)) if len(ev) >= 7 else None}


def game_start(gs: bytes) -> dict:
    """The Game Start event (command byte included) -> version, players, stage, seed, ... (Replay's fields)."""
    version = (gs[1], gs[2], gs[3])
    gi = gs[5:5 + 312]
    players = []
    for i in range(4):
        b = 0x60 + 0x24 * i
        p = {"port": i, "ext_character": gi[b], "type": gi[b + 1], "stocks": gi[b + 2], "costume": gi[b + 3],
             "team_shade": gi[b + 7], "handicap": gi[b + 8], "team": gi[b + 9], "cpu_level": gi[b + 0xF],
             "damage_start": struct.unpack_from(">H", gi, b + 0x10)[0],
             "damage_spawn": struct.unpack_from(">H", gi, b + 0x12)[0]}
        if len(gs) > 0x1A5 + 0x1F * i + 0x1F:
            p["display_name"] = _cstr(gs[0x1A5 + 0x1F * i:0x1A5 + 0x1F * (i + 1)])
        if len(gs) > 0x221 + 0xA * i + 0xA:
            p["connect_code"] = _cstr(gs[0x221 + 0xA * i:0x221 + 0xA * (i + 1)])
        players.append(p)
    ucf = []
    for i in range(4):
        if len(gs) >= 0x149 + 0x8 * i:
            ucf.append({"dashback": struct.unpack_from(">I", gs, 0x141 + 0x8 * i)[0],
                        "shield_drop": struct.unpack_from(">I", gs, 0x145 + 0x8 * i)[0]})
    return dict(
        version=version, game_info=bytes(gi),
        seed=struct.unpack_from(">I", gs, 0x13D)[0], stage=struct.unpack_from(">H", gi, 0xE)[0],
        players=players, pal=bool(gs[0x1A1]) if len(gs) > 0x1A1 else None,
        frozen_ps=bool(gs[0x1A2]) if len(gs) > 0x1A2 else None,
        major_scene=gs[0x1A4] if len(gs) > 0x1A4 else None, ucf=ucf)
