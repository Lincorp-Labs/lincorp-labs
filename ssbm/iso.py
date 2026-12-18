"""Read-only access to a GameCube disc image: plain .iso/.gcm or compact .ciso.

CISO layout: 0x8000-byte header = b"CISO" + u32le block_size + one byte per block
(1 = stored, 0 = absent/zero-filled); stored blocks follow in order.

GCM layout: boot.bin at 0 (game id at 0x0, revision at 0x7, magic 0xC2339F3D at 0x1C,
name at 0x20); u32be dol/fst offsets at 0x420/0x424, fst size 0x428. FST entries are
12 bytes: flags (1=dir), 24-bit name offset, then (file offset, length) for files or
(parent index, next index) for directories; entry 0 is the root and its `next` is the
entry count; the string table follows the entries.

CLI:
  python -m ssbm.iso info
  python -m ssbm.iso list [--glob 'Pl*.dat']
  python -m ssbm.iso extract --glob 'Pl*.dat' --out data/iso
  python -m ssbm.iso md5            # hash of the reconstructed full image
"""
from __future__ import annotations

import argparse
import bisect
import fnmatch
import hashlib
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

GCM_MAGIC = 0xC2339F3D
CISO_HEADER = 0x8000


@dataclass(frozen=True)
class FileEntry:
    path: str
    offset: int
    size: int


class DiscImage:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._f = self.path.open("rb")
        head = self._f.read(8)
        self.is_ciso = head[:4] == b"CISO"
        if self.is_ciso:
            self.block_size = struct.unpack("<I", head[4:8])[0]
            block_map = self._f.read(CISO_HEADER - 8)
            # physical index of every stored block, and a sorted list for lookups
            self._stored: dict[int, int] = {}
            n = 0
            for i, flag in enumerate(block_map):
                if flag == 1:
                    self._stored[i] = n
                    n += 1
                elif flag != 0:
                    raise ValueError(f"bad CISO map byte {flag:#x} at block {i}")
            self._nblocks_virtual = max(self._stored) + 1 if self._stored else 0
        try:
            self._parse_header()
        except BaseException:                    # not a disc image: the file is not kept open (Windows locks it)
            self._f.close()
            raise
        self._files: dict[str, FileEntry] | None = None

    # ---- raw access -------------------------------------------------------
    def read(self, offset: int, size: int) -> bytes:
        if not self.is_ciso:
            self._f.seek(offset)
            data = self._f.read(size)
            if len(data) != size:
                raise EOFError(f"short read at {offset:#x}")
            return data
        out = bytearray()
        bs = self.block_size
        while size > 0:
            block, within = divmod(offset, bs)
            take = min(size, bs - within)
            phys = self._stored.get(block)
            if phys is None:
                out += bytes(take)
            else:
                self._f.seek(CISO_HEADER + phys * bs + within)
                chunk = self._f.read(take)
                if len(chunk) != take:
                    raise EOFError(f"short CISO read at virtual {offset:#x}")
                out += chunk
            offset += take
            size -= take
        return bytes(out)

    @property
    def virtual_size(self) -> int:
        if self.is_ciso:
            return self._nblocks_virtual * self.block_size
        return self.path.stat().st_size

    # ---- header / filesystem ----------------------------------------------
    def _parse_header(self) -> None:
        boot = self.read(0, 0x440)
        magic = struct.unpack(">I", boot[0x1C:0x20])[0]
        if magic != GCM_MAGIC:                   # checked first: another kind of file has no ASCII game id to decode
            raise ValueError(f"not a GameCube image (magic {magic:#010x})")
        self.game_id = boot[0:6].decode("ascii")
        self.revision = boot[7]
        self.name = boot[0x20:0x60].split(b"\0", 1)[0].decode("shift_jis", "replace")
        self.dol_offset, self.fst_offset, self.fst_size = struct.unpack(">III", boot[0x420:0x42C])

    def files(self) -> dict[str, FileEntry]:
        if self._files is not None:
            return self._files
        fst = self.read(self.fst_offset, self.fst_size)
        count = struct.unpack(">I", fst[8:12])[0]
        strings = fst[count * 12:]

        def name_at(off: int) -> str:
            end = strings.index(b"\0", off)
            return strings[off:end].decode("shift_jis")

        files: dict[str, FileEntry] = {}
        stack: list[tuple[str, int]] = [("", count)]  # (dir prefix, end index)
        i = 1
        while i < count:
            while stack and i >= stack[-1][1]:
                stack.pop()
            flags_name, a, b = struct.unpack(">III", fst[i * 12:i * 12 + 12])
            is_dir = flags_name >> 24
            name = name_at(flags_name & 0xFFFFFF)
            prefix = stack[-1][0] if stack else ""
            if is_dir:
                stack.append((f"{prefix}{name}/", b))
            else:
                path = f"{prefix}{name}"
                files[path] = FileEntry(path, a, b)
            i += 1
        self._files = files
        return files

    def read_file(self, path: str) -> bytes:
        e = self.files()[path]
        return self.read(e.offset, e.size)

    def dol(self) -> bytes:
        """main.dol: header (0x100) gives section offsets/sizes; total = max(end)."""
        hdr = self.read(self.dol_offset, 0x100)
        offs = struct.unpack(">18I", hdr[0x00:0x48])
        sizes = struct.unpack(">18I", hdr[0x90:0xD8])
        end = max(o + s for o, s in zip(offs, sizes) if s)
        return self.read(self.dol_offset, end)

    def close(self) -> None:
        self._f.close()

    def __enter__(self) -> "DiscImage":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def open_default() -> DiscImage:
    from .config import iso_path

    return DiscImage(iso_path())


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.iso", description=__doc__.split("\n\n")[0])
    ap.add_argument("--iso", help="disc image path (default: config resolution)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info")
    p_list = sub.add_parser("list")
    p_list.add_argument("--glob", default="*")
    p_ex = sub.add_parser("extract")
    p_ex.add_argument("--glob", required=True)
    p_ex.add_argument("--out", required=True)
    sub.add_parser("md5")
    args = ap.parse_args(argv)

    img = DiscImage(args.iso) if args.iso else open_default()
    with img:
        if args.cmd == "info":
            files = img.files()
            print(f"path       {img.path}")
            print(f"format     {'CISO' if img.is_ciso else 'GCM'}"
                  + (f" (block {img.block_size:#x})" if img.is_ciso else ""))
            print(f"game id    {img.game_id}  revision {img.revision}  ({img.name})")
            print(f"files      {len(files)}  total {sum(e.size for e in files.values()):,} bytes")
            print(f"dol        @ {img.dol_offset:#x}   fst @ {img.fst_offset:#x} size {img.fst_size:#x}")
            print(f"virtual    {img.virtual_size:,} bytes")
        elif args.cmd == "list":
            for e in sorted(img.files().values(), key=lambda e: e.path):
                if fnmatch.fnmatch(e.path, args.glob):
                    print(f"{e.size:>10}  {e.offset:#010x}  {e.path}")
        elif args.cmd == "extract":
            out = Path(args.out)
            out.mkdir(parents=True, exist_ok=True)
            n = 0
            for e in img.files().values():
                if fnmatch.fnmatch(e.path, args.glob):
                    dst = out / e.path
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(img.read(e.offset, e.size))
                    n += 1
            print(f"extracted {n} files to {out}")
        elif args.cmd == "md5":
            h = hashlib.md5()
            # full retail GameCube disc size; CISO may end earlier (trailing zeros)
            total = 1_459_978_240
            step = 1 << 22
            for off in range(0, total, step):
                h.update(img.read(off, min(step, total - off)))
            print(h.hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(_main())
