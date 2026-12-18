"""Attach to a running Dolphin (any build, including Slippi's) and access emulated MEM1.

Dolphin maps the GameCube's main RAM as a 32 MiB file-mapping view. We find it the way
Dolphin Memory Engine does: walk the process's address space with VirtualQueryEx and
take the committed MEM_MAPPED region of size 0x2000000 whose first six bytes are the
game id. GameCube addresses 0x80000000-0x817FFFFF map to offset (addr & 0x01FFFFFF).
All values in emulated RAM are big-endian.

Writing is supported but nothing here writes unless asked; reading never disturbs the
emulator.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import struct
import sys
from dataclasses import dataclass

MEM1_SIZE = 0x2000000
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
MEM_COMMIT = 0x1000
MEM_MAPPED = 0x40000


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("PartitionId", wt.WORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
    ]


if sys.platform == "win32":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _psapi = ctypes.WinDLL("psapi", use_last_error=True)
    _k32.OpenProcess.restype = wt.HANDLE
    _k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _k32.VirtualQueryEx.restype = ctypes.c_size_t
    _k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t]
    _k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    _k32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    _k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    _k32.CloseHandle.argtypes = [wt.HANDLE]


def list_processes() -> list[tuple[int, str]]:
    """(pid, full image path) for every process we may query."""
    arr = (wt.DWORD * 4096)()
    needed = wt.DWORD()
    if not _psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(needed)):
        raise OSError(ctypes.get_last_error(), "EnumProcesses failed")
    out = []
    for pid in arr[: needed.value // ctypes.sizeof(wt.DWORD)]:
        h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(len(buf))
            if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                out.append((int(pid), buf.value))
        finally:
            _k32.CloseHandle(h)
    return out


def find_dolphins() -> list[tuple[int, str]]:
    return [(pid, path) for pid, path in list_processes() if "dolphin" in path.lower().rsplit("\\", 1)[-1]]


@dataclass
class Dolphin:
    pid: int
    exe: str
    handle: int
    mem1: int  # host address of emulated 0x80000000

    @classmethod
    def attach(cls, pid: int | None = None, write: bool = False) -> "Dolphin | None":
        cands = [(p, e) for p, e in find_dolphins() if pid is None or p == pid]
        for p, exe in cands:
            access = PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
            if write:
                access |= PROCESS_VM_WRITE | PROCESS_VM_OPERATION
            h = _k32.OpenProcess(access, False, p)
            if not h:
                continue
            base = _find_mem1(h)
            if base is not None:
                return cls(p, exe, h, base)
            _k32.CloseHandle(h)
        return None

    def close(self) -> None:
        if self.handle:
            _k32.CloseHandle(self.handle)
            self.handle = 0

    # ---- raw access ----------------------------------------------------------
    def read(self, addr: int, n: int) -> bytes:
        off = addr & 0x01FFFFFF
        if off + n > MEM1_SIZE:
            raise ValueError(f"read {addr:#010x}+{n} outside MEM1")
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_size_t()
        if not _k32.ReadProcessMemory(self.handle, ctypes.c_void_p(self.mem1 + off), buf, n, ctypes.byref(got)) or got.value != n:
            raise OSError(ctypes.get_last_error(), f"ReadProcessMemory failed at {addr:#010x}")
        return buf.raw

    def write(self, addr: int, data: bytes) -> None:
        off = addr & 0x01FFFFFF
        if off + len(data) > MEM1_SIZE:
            raise ValueError(f"write {addr:#010x}+{len(data)} outside MEM1")
        got = ctypes.c_size_t()
        if not _k32.WriteProcessMemory(self.handle, ctypes.c_void_p(self.mem1 + off), data, len(data), ctypes.byref(got)) or got.value != len(data):
            raise OSError(ctypes.get_last_error(), f"WriteProcessMemory failed at {addr:#010x}")

    # ---- typed helpers (big-endian) ----------------------------------------
    def u8(self, a: int) -> int: return self.read(a, 1)[0]
    def s8(self, a: int) -> int: return struct.unpack(">b", self.read(a, 1))[0]
    def u16(self, a: int) -> int: return struct.unpack(">H", self.read(a, 2))[0]
    def s16(self, a: int) -> int: return struct.unpack(">h", self.read(a, 2))[0]
    def u32(self, a: int) -> int: return struct.unpack(">I", self.read(a, 4))[0]
    def s32(self, a: int) -> int: return struct.unpack(">i", self.read(a, 4))[0]
    def f32(self, a: int) -> float: return struct.unpack(">f", self.read(a, 4))[0]
    def vec(self, a: int, n: int = 3) -> list[float]: return list(struct.unpack(f">{n}f", self.read(a, 4 * n)))

    def game_id(self) -> str:
        return self.read(0x80000000, 6).decode("ascii", "replace")


def _find_mem1(h: int) -> int | None:
    mbi = MEMORY_BASIC_INFORMATION()
    addr = 0
    limit = 0x7FFFFFFFFFFF
    while addr < limit:
        if not _k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        base = mbi.BaseAddress or 0
        if mbi.State == MEM_COMMIT and mbi.Type == MEM_MAPPED and mbi.RegionSize == MEM1_SIZE:
            buf = ctypes.create_string_buffer(6)
            got = ctypes.c_size_t()
            if _k32.ReadProcessMemory(h, ctypes.c_void_p(base), buf, 6, ctypes.byref(got)) and buf.raw[:3] == b"GAL":
                return base
        addr = base + mbi.RegionSize
        if mbi.RegionSize == 0:
            break
    return None
