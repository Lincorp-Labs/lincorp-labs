"""ctypes bindings to melee-sim-light's C API and the melee project's hooks (runs in WSL, or on Windows itself with
the native build of ssbm.sim.native; stdlib only).

The library is the python-release build (strict -O1, -march=native) made by scripts/simlight/build.sh, with
scripts/simlight/patches (msl_hook_read and friends) and scripts/simlight/hook/msl_engine_hook.c (native pointers,
the motion service). One Sim is one batch of `n` independent matches (the worker uses one).
"""
from __future__ import annotations

import ctypes as C
import math
import struct
import os
from pathlib import Path

def _defaults() -> tuple[Path, Path]:
    """The library and the game data folder when SSBM_SIM_LIB / SSBM_SIM_DATA do not name them: the WSL build's, or on
    Windows itself the native build's (ssbm.sim.native; SimEngine sets both variables for its workers anyway)."""
    if os.name == "nt":
        from . import native
        return native.library(), native.data_dir()
    return (Path.home() / "melee-sim-light/build/melee_core/python-release/libmelee_core.so",
            Path.home() / ".cache/ssbm-sim/data")


LIB = Path(os.environ.get("SSBM_SIM_LIB") or _defaults()[0])
DATA = Path(os.environ.get("SSBM_SIM_DATA") or _defaults()[1])


def c_path(p) -> bytes:
    """A path for the library's fopen. On Windows the C runtime reads narrow paths in the ANSI code page, not UTF-8:
    a folder name outside it (C:\\Users\\<name in another script>) goes as its 8.3 short name."""
    s = str(p)
    if os.name != "nt" or s.isascii():
        return s.encode()
    try:
        return s.encode("mbcs")
    except UnicodeEncodeError:
        buf = C.create_unicode_buffer(1024)
        n = C.windll.kernel32.GetShortPathNameW(s, buf, 1024)
        if 0 < n < 1024 and buf.value.isascii():
            return buf.value.encode()
        raise RuntimeError(f"{s}: the path has characters the C runtime cannot open; move the data to a plain folder")

# our fighter codes -> MSL_CHARACTER_* (the game's internal FighterKind ids; src/api.h)
CHAR = {"Mr": 0, "Fx": 1, "Ca": 2, "Dk": 3, "Kb": 4, "Kp": 5, "Lk": 6, "Sk": 7, "Ns": 8, "Pe": 9, "Pp": 10,
        "Pk": 12, "Ss": 13, "Ys": 14, "Pr": 15, "Mt": 16, "Lg": 17, "Ms": 18, "Zd": 19, "Cl": 20, "Dr": 21,
        "Fc": 22, "Pc": 23, "Gw": 24, "Gn": 25, "Fe": 26}
# stage files -> MSL_STAGE_* (the six legal stages; the sim has no others)
STAGE = {"GrIz.dat": 2, "GrPs.dat": 3, "GrSt.dat": 8, "GrOp.dat": 28, "GrNBa.dat": 31, "GrNLa.dat": 32}
BUTTON = {"Z": 0x10, "R": 0x20, "L": 0x40, "A": 0x100, "B": 0x200, "X": 0x400, "Y": 0x800, "Start": 0x1000,
          "Down": 0x4, "Up": 0x8, "Left": 0x1, "Right": 0x2}


class PlayerConfig(C.Structure):
    _fields_ = [("character", C.c_uint8), ("team", C.c_int8), ("facing", C.c_int8), ("controller_port", C.c_int8),
                ("costume", C.c_uint8), ("handicap", C.c_uint8), ("start_percent", C.c_uint8)]


class MatchConfig(C.Structure):
    _fields_ = [("stage", C.c_uint32), ("random_seed", C.c_uint32), ("max_frame", C.c_int32),
                ("damage_ratio", C.c_float), ("num_players", C.c_uint8), ("is_teams", C.c_uint8),
                ("friendly_fire", C.c_uint8), ("stocks", C.c_uint8), ("viewpoint_player", C.c_uint8),
                ("ucf_cardinals", C.c_uint8), ("players", PlayerConfig * 4)]


class InputPlayer(C.Structure):
    _fields_ = [("buttons", C.c_uint16), ("main_x", C.c_int8), ("main_y", C.c_int8), ("c_x", C.c_int8),
                ("c_y", C.c_int8), ("l", C.c_uint8), ("r", C.c_uint8)]


class Input(C.Structure):
    _fields_ = [("players", InputPlayer * 4)]


OBS_BYTES = 4096


def _stick(x: float, y: float) -> tuple[int, int]:
    """Felk floats -> the game's clamped raw stick (ssbm.engine.pad.ingame times 80): what a GameCube makes of the
    bytes Dolphin's Felk API writes, and what the sim's input row holds. Halves round up like Dolphin's lround of
    128 + 127 x (ssbm.engine.pad.raw_offset): -0.5 is -63."""
    rx = math.floor(127 * max(-1.0, min(1.0, x)) + 0.5)
    ry = math.floor(127 * max(-1.0, min(1.0, y)) + 0.5)
    r = math.hypot(rx, ry)
    if r > 80:
        rx, ry = int(rx * 80 / r), int(ry * 80 / r)
    return rx, ry


def to_raw(pad: dict | None, out: InputPlayer) -> None:
    pad = pad or {}
    b = 0
    for k, bit in BUTTON.items():
        if pad.get(k):
            b |= bit
    out.buttons = b
    out.main_x, out.main_y = _stick(pad.get("StickX", 0.0) or 0.0, pad.get("StickY", 0.0) or 0.0)
    out.c_x, out.c_y = _stick(pad.get("CStickX", 0.0) or 0.0, pad.get("CStickY", 0.0) or 0.0)
    out.l = _trigger(pad.get("TriggerLeft", 0.0) or 0.0)
    out.r = _trigger(pad.get("TriggerRight", 0.0) or 0.0)


# The game clamps the analog triggers before scaling them (HSD_PadClampCheck1 with gmmain.c's
# HSD_PadLibData.clamp_analogLRMin 0 / Max 140, then nml_analog = raw / scale_analogLR 140), so a trigger never reads
# above 1.0. Dolphin goes through that code; the sim takes the value as given, so without this an analog press above
# 140/255 (~0.549) reached the game as more than 1.0: stored light shield 1.13 at 0.6, 2.17 at 1.0 (Dolphin: 1.0),
# less shieldstun than a real full shield (found 2026-11-13, Peach float aerials on light shield).
TRIGGER_CLAMP_MAX = 140


def _trigger(v: float) -> int:
    return min(TRIGGER_CLAMP_MAX, math.floor(255 * max(0.0, min(1.0, v)) + 0.5))


def load(path: Path = LIB) -> C.CDLL:
    lib = C.CDLL(str(path))
    P, u32 = C.c_void_p, C.c_uint32
    lib.msl_match_config_default.restype = MatchConfig
    lib.msl_batch_create.argtypes = [C.c_char_p, u32, C.POINTER(P)]
    lib.msl_batch_reset.argtypes = [P, P, P, P]
    lib.msl_batch_step.argtypes = [P, P, P, P]
    lib.msl_batch_save_size.argtypes = [P, u32, C.POINTER(C.c_size_t)]
    lib.msl_batch_save.argtypes = [P, u32, P, C.c_size_t, C.POINTER(C.c_size_t)]
    lib.msl_batch_restore.argtypes = [P, u32, P, C.c_size_t]
    lib.msl_batch_destroy.argtypes = [P]
    for fn in ("msl_hook_fighter_ptr", "msl_hook_gobj_ptr", "msl_hook_static_player_ptr"):
        getattr(lib, fn).argtypes = [P, u32, C.c_int]
        getattr(lib, fn).restype = C.c_void_p
    lib.msl_hook_seed_ptr.argtypes = [P, u32]
    lib.msl_hook_seed_ptr.restype = C.c_void_p
    lib.msl_hook_request_motion.argtypes = [P, u32, C.c_int, C.c_int32, u32, C.c_float, C.c_float, C.c_float]
    lib.msl_hook_motion_served.argtypes = [P, u32, C.c_int]
    lib.msl_hook_motion_served.restype = u32
    lib.msl_hook_sizes.argtypes = [C.POINTER(u32), u32]
    lib.msl_hook_sizes.restype = u32
    lib.msl_hook_read.argtypes = [P, u32, C.c_int, C.POINTER(C.c_double)]
    lib.msl_hook_hurt_world.argtypes = [P, u32, C.c_int, C.c_int, C.POINTER(C.c_float)]
    if hasattr(lib, "msl_hook_stage_hold"):
        lib.msl_hook_stage_hold.argtypes = [P, u32, C.c_int, C.POINTER(C.c_float), C.c_int, C.c_int,
                                            C.POINTER(C.c_float)]
    if hasattr(lib, "msl_hook_blast_zone"):
        lib.msl_hook_blast_zone.argtypes = [P, u32, C.POINTER(C.c_float), C.POINTER(C.c_float)]
    return lib


class Sim:
    """One match (env 0 of a batch of one)."""

    def __init__(self, lib: C.CDLL | None = None, data_dir: Path = DATA):
        self.lib = lib or load()
        self.h = C.c_void_p()
        r = self.lib.msl_batch_create(c_path(data_dir), 1, C.byref(self.h))
        if r:
            raise RuntimeError(f"msl_batch_create({data_dir}): {r}")
        self.obs = C.create_string_buffer(OBS_BYTES)
        self.term = C.create_string_buffer(64)
        self.inputs = Input()
        self.frames = 0
        self._raw: dict = {}
        self._last: dict = {}                       # port -> the pad object its input row was last set from
        self._hurt = (C.c_float * 6)()
        # savestate hash (patch 0004): off for states kept in this process (about 1 ms per save and per restore),
        # on around files (verified()); SSBM_SIM_VERIFY=1 keeps it on everywhere. A library built before the patch
        # has no switch and always hashes.
        try:
            self._verify = C.c_int.in_dll(self.lib, "msl_savestate_verify")
        except ValueError:
            self._verify = None
        if self._verify is not None:
            self._verify.value = 1 if os.environ.get("SSBM_SIM_VERIFY") == "1" else 0

    def close(self) -> None:
        if self.h:
            self.lib.msl_batch_destroy(self.h)
            self.h = C.c_void_p()

    def reset(self, chars: list[str], stage: str, costumes: list[int] | None = None, seed: int = 0,
              ucf_cardinals: bool = False) -> None:
        c = self.lib.msl_match_config_default()
        c.stage, c.random_seed, c.num_players, c.ucf_cardinals = STAGE[stage], seed, len(chars), int(ucf_cardinals)
        for p, ch in enumerate(chars):
            c.players[p].character = CHAR[ch]
            c.players[p].costume = (costumes or [0] * 4)[p]
        cfgs = (MatchConfig * 1)(c)
        r = self.lib.msl_batch_reset(self.h, cfgs, None, self.obs)
        if r:
            raise RuntimeError(f"msl_batch_reset: {r}")
        self.frames = 0

    def set_pads(self, pads: dict) -> None:
        """pads: {port: Felk pad dict}; ports not named keep their row. Conversions are cached per distinct pad, and
        a port given the same pad object as last time is left as it is (pads are never mutated once built; the row
        it wrote is still there: set_pads is the only writer of self.inputs)."""
        last = self._last
        for p, pad in pads.items():
            if p in last and last[p] is pad:
                continue
            last[p] = pad
            key = tuple(sorted(pad.items())) if pad else ()
            raw = self._raw.get(key)
            if raw is None:
                raw = InputPlayer()
                to_raw(pad, raw)
                if len(self._raw) < 4096:
                    self._raw[key] = raw
            self.inputs.players[int(p)] = raw

    def step(self) -> None:
        r = self.lib.msl_batch_step(self.h, C.byref(self.inputs), self.obs, self.term)
        if r:
            raise RuntimeError(f"msl_batch_step: {r}")
        self.frames += 1

    def verified(self):
        """with sim.verified(): saves write the integrity hash and restores check it (savestate files)."""
        import contextlib

        @contextlib.contextmanager
        def cm():
            if self._verify is None:
                yield
                return
            was = self._verify.value
            self._verify.value = 1
            try:
                yield
            finally:
                self._verify.value = was
        return cm()

    def save(self) -> bytes:
        size = C.c_size_t()
        self.lib.msl_batch_save_size(self.h, 0, C.byref(size))
        # one copy of the ~1.7 MB state, not two (create_string_buffer + .raw[:n]; 2026-11-10 profile)
        ba = bytearray(size.value)
        buf = (C.c_char * size.value).from_buffer(ba)
        written = C.c_size_t()
        r = self.lib.msl_batch_save(self.h, 0, buf, size.value, C.byref(written))
        del buf
        if r:
            raise RuntimeError(f"msl_batch_save: {r}")
        return bytes(memoryview(ba)[:written.value])

    def restore(self, blob: bytes) -> None:
        # the bytes object's own buffer (read only by the library), not a copy
        buf = C.c_char_p(blob) if isinstance(blob, bytes) else (C.c_char * len(blob)).from_buffer(bytearray(blob))
        r = self.lib.msl_batch_restore(self.h, 0, buf, len(blob))
        if r:
            raise RuntimeError(f"msl_batch_restore: {r}")

    # native addresses (0 when absent)
    def fighter(self, player: int) -> int:
        return self.lib.msl_hook_fighter_ptr(self.h, 0, player) or 0

    def gobj(self, player: int) -> int:
        return self.lib.msl_hook_gobj_ptr(self.h, 0, player) or 0

    def static_player(self, slot: int) -> int:
        return self.lib.msl_hook_static_player_ptr(self.h, 0, slot) or 0

    def seed(self) -> int:
        return self.lib.msl_hook_seed_ptr(self.h, 0) or 0

    def request_motion(self, player: int, msid: int, flags: int, start: float, speed: float, blend: float) -> None:
        if self.lib.msl_hook_request_motion(self.h, 0, player, msid, flags, start, speed, blend):
            raise RuntimeError("msl_hook_request_motion failed")

    def motion_served(self, player: int) -> int:
        return self.lib.msl_hook_motion_served(self.h, 0, player)

    def blast_zone(self, zones: list | None = None) -> list[float]:
        """The match's blast zones [left, right, top, bottom, cam_x_offset, cam_y_offset] (Stage_GetBlastZone*Offset add
        the offsets), after writing the four zones `zones` if given (msl_hook_blast_zone)."""
        out = (C.c_float * 6)()
        src = (C.c_float * 4)(*zones) if zones is not None else None
        if self.lib.msl_hook_blast_zone(self.h, 0, src, out):
            raise RuntimeError("msl_hook_blast_zone: no match")
        return list(out)

    def stage_hold(self, streams: int = 0, fod: list | None = None, fod_mask: int = 0, whispy: int = -1) -> list:
        """Hold stage conditions through the sim's replay stage-event path (msl_hook_stage_hold): streams bit 0 FoD
        platforms, bit 1 Whispy; fod [right, left] heights (<= -1 sunk) where fod_mask has the bit; whispy 0 none,
        1 left, 2 right. Returns [streams, height 0, height 1, known mask, whispy, 0]."""
        out = (C.c_float * 6)()
        src = (C.c_float * 2)(*fod) if fod is not None else None
        if self.lib.msl_hook_stage_hold(self.h, 0, streams, src, fod_mask, whispy, out):
            raise RuntimeError("msl_hook_stage_hold: no match")
        return list(out)

    def hurt_world(self, player: int, idx: int) -> bytes:
        """Hurt capsule idx's world a and b positions as GameCube bytes (6 big-endian f32), computed on demand."""
        buf = self._hurt
        r = self.lib.msl_hook_hurt_world(self.h, 0, player, idx, buf)
        if r == -2:                               # no bone: an unused capsule, its stored values stand
            return bytes(24)
        if r:
            raise RuntimeError(f"msl_hook_hurt_world({player}, {idx}): {r}")
        return struct.pack(">6f", *buf)

    def sizes(self) -> dict:
        buf = (C.c_uint32 * 3)()
        self.lib.msl_hook_sizes(buf, 3)
        return {"Fighter": buf[0], "StaticPlayer": buf[1], "HSD_GObj": buf[2]}
