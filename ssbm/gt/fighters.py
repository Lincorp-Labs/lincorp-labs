"""Extract every fighter's ground truth from the disc image, labelled with decomp names.

Per fighter (FighterKind order from the decomp):
  - attributes:          ftCo_DatAttrs (field names parsed from ft/types.h)
  - special_attributes:  the fighter's ft*_DatAttrs struct when the decomp defines one cleanly,
                         else raw words up to the next object in the archive
  - motions:             ftData.xC table (count from ftData_Table_Unk0 in ft/ftdata.c):
                         name, figatree frame count, decoded script, timed events
  - states:              motion-state id -> name, anim_id (motion index), flags, move_id,
                         read from the DOL tables ftData_MotionStateList and ft*_Init_MotionStateTable

CLI:
  python -m ssbm.gt.fighters export [--only Fx,Sk] [--out data/gt/fighters]
  python -m ssbm.gt.fighters show Fx AttackAirN
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .. import decomp
from ..config import DATA, DECOMP
from ..cstruct import StructReader
from ..dol import Dol, load_symbols
from ..hsd import Archive
from ..iso import DiscImage, open_default
from . import script as sc
from .entry import timing_for_state

FT = DECOMP / "src" / "melee" / "ft"


@dataclass(frozen=True)
class Roster:
    kind: int
    code: str          # two-letter code, e.g. "Fx"
    kind_name: str     # decomp enum name without prefix, e.g. "Fox"
    kind_dir: str      # kinds/<dir>, e.g. "ftFox"
    dat: str           # "PlFx.dat"
    root: str          # "ftDataFox"
    anim_dat: str      # "PlFxAJ.dat"
    motion_count: int


@lru_cache(maxsize=None)
def _init_strings() -> dict[str, tuple[str, str]]:
    """Every `char ftXx_Init_<DatFilename | DataName | AnimDatFilename>[] = "...";` under ft/kinds, read in one pass:
    {variable: (value, kind_dir)}, the first definition in file order. (Until 2026-12-18 each of the 99 names was
    searched for on its own, re-reading all 374 files every time: 3.6 s at the start of every process that named a
    state.)"""
    pat = re.compile(r"char\s+(ft\w\w_Init_(?:DatFilename|DataName|AnimDatFilename))\[\]\s*=\s*\"([^\"]*)\"")
    out: dict[str, tuple[str, str]] = {}
    for p in (FT / "kinds").rglob("*.c"):
        for m in pat.finditer(p.read_text(encoding="utf-8", errors="replace")):
            out.setdefault(m[1], (m[2], p.parent.name))
    return out


def _grep_string(var: str) -> tuple[str, str] | None:
    """Find `char <var>[] = "...";` under ft/kinds -> (value, kind_dir)."""
    return _init_strings().get(var)


@lru_cache(maxsize=None)
def roster() -> list[Roster]:
    ftdata = (FT / "ftdata.c").read_text(encoding="utf-8")
    pairs = re.search(r"ftData_803C1F40\[Ft_Kind_Max\]\s*=\s*\{(.*?)\};", ftdata, re.S)[1]
    codes = re.findall(r"\{\s*ft(\w\w)_Init_DatFilename\s*,", pairs)
    counts_blk = re.search(r"ftData_Table_Unk0\[Ft_Kind_Max\]\s*=\s*\{(.*?)\};", ftdata, re.S)[1]
    counts = [int(c) for c in re.findall(r"\{\s*0\s*,\s*(\d+)\s*\}", counts_blk)]
    kinds = decomp.invert(decomp.fighter_kinds())
    if len(codes) != len(counts):
        raise ValueError(f"roster mismatch: {len(codes)} codes vs {len(counts)} counts")
    out = []
    for kind, (code, count) in enumerate(zip(codes, counts)):
        dat = _grep_string(f"ft{code}_Init_DatFilename")
        root = _grep_string(f"ft{code}_Init_DataName")
        anim = _grep_string(f"ft{code}_Init_AnimDatFilename")
        if not (dat and root and anim):
            raise LookupError(f"names for ft{code} not found in decomp")
        out.append(Roster(kind, code, kinds[kind].removeprefix("Ft_Kind_"), dat[1],
                          dat[0], root[0], anim[0], count))
    return out


@lru_cache(maxsize=None)
def _types_text() -> str:
    return (FT / "types.h").read_text(encoding="utf-8")


def common_attrs(ar: Archive, off: int) -> dict:
    return StructReader(_types_text()).read(ar.data, off, "ftCo_DatAttrs")


def _object_starts(ar: Archive) -> list[int]:
    starts = {ar.u32(r) for r in ar.relocs} | set(ar.public.values())
    return sorted(s for s in starts if s < len(ar.data))


def special_attrs(ar: Archive, off: int, kind_dir: str) -> dict:
    starts = _object_starts(ar)
    nxt = next((s for s in starts if s > off), len(ar.data))
    extent = nxt - off
    result: dict = {"offset": off, "extent_bytes": extent}
    tpath = FT / "kinds" / kind_dir / "types.h"
    if tpath.exists():
        text = tpath.read_text(encoding="utf-8")
        names = re.findall(r"struct\s+(ft\w+_DatAttrs)\s*\{", text)
        for name in names:
            try:
                sr = StructReader(text)
                size = sr.size(name)
                result.update(decomp_struct=name, decomp_size=size,
                              fields=sr.read(ar.data, off, name))
                if size != extent:
                    result["size_note"] = f"decomp struct {size:#x} vs archive extent {extent:#x}"
                break
            except (ValueError, LookupError, struct.error) as e:
                result.setdefault("decomp_errors", []).append(f"{name}: {e}")
    words = [ar.u32(off + i) for i in range(0, extent - extent % 4, 4)]
    result["raw_f32"] = [round(struct.unpack(">f", w.to_bytes(4, "big"))[0], 6) for w in words]
    return result


def figatree_frames(aj: bytes, off: int, size: int) -> float | None:
    if size == 0:
        return None
    sub = Archive(aj[off:off + size], "figatree")
    (root,) = sub.public.values() if len(sub.public) == 1 else (next(iter(sub.public.values())),)
    return sub.f32(root + 8)  # lb/lbanim.h FigaTree.frames


def summarize(events: list[dict], anim_frames: float | None) -> dict:
    """Hitbox windows, IASA, auto-cancel and body-state windows from timed events."""
    active: dict[int, int] = {}  # hitbox id -> start frame
    windows: list[dict] = []
    iasa = None
    cmd_var0: list[tuple[int, int]] = []
    body: list[tuple[int, int]] = []
    hurt: list[tuple[int, int | str, int]] = []  # (frame, bone or "all", HurtCapsuleState 0/1/2)
    for e in events:
        f, name, d = e["frame"], e["cmd"], e.get("fields", {})
        if name == "hitbox":
            if d["id"] not in active:
                active[d["id"]] = f
            windows.append({"id": d["id"], "start": f, "end": None, **{k: d[k] for k in (
                "damage", "angle", "kbg", "wkb", "bkb", "size", "bone", "element",
                "shield_damage", "hit_grounded", "hit_aerial", "offset")}})
        elif name in ("hitbox_remove", "hitbox_clear"):
            ids = [d["id"]] if name == "hitbox_remove" else list(active)
            for i in ids:
                for w in windows:
                    if w["id"] == i and w["end"] is None:
                        w["end"] = f - 1
                active.pop(i, None)
        elif name == "allow_interrupt" and iasa is None:
            iasa = f
        elif name == "set_cmd_var" and d.get("idx") == 0:
            cmd_var0.append((f, d["value"]))
        elif name == "body_state":
            body.append((f, d["state"]))
        elif name == "hurtbox_state":  # per-bone (ftColl_8007B128), e.g. Sheik dsmash f5 legs intangible
            hurt.append((f, d["bone"], d["state"]))
        elif name == "hurtbox_state_all":  # every capsule (ftColl_8007B0C0)
            hurt.append((f, "all", d["state"]))
    # a hitbox superseded by a re-issue of the same id ends the frame before
    for i, w in enumerate(windows):
        if w["end"] is None:
            later = next((x for x in windows[i + 1:] if x["id"] == w["id"]), None)
            if later is not None:
                w["end"] = later["start"] - 1
    out = {"hitboxes": windows, "iasa_frame": iasa}
    if cmd_var0:
        out["cmd_var0_changes"] = cmd_var0
    if body:
        out["body_state_changes"] = body
    if hurt:
        out["hurtbox_state_changes"] = hurt
    if anim_frames is not None:
        out["anim_frames"] = anim_frames
    return out


MOTION_STATE_SIZE = 0x20  # ft/types.h struct MotionState


def motion_states(dol: Dol, syms: dict, r: Roster) -> list[dict]:
    co = decomp.invert(decomp.common_motion_states())
    sp = decomp.invert(decomp.fighter_motion_states(r.kind_dir))
    rows = []
    tables = [("common", syms["ftData_MotionStateList"], 0)]
    own = syms.get(f"ft{r.code}_Init_MotionStateTable")
    if own:
        tables.append(("special", own, decomp.common_motion_states()["ftCo_MS_Count"]))
    for scope, sym, base in tables:
        for i in range(sym.size // MOTION_STATE_SIZE):
            a = sym.address + i * MOTION_STATE_SIZE
            anim_id, flags, x8 = struct.unpack(">iII", dol.read(a, 12))
            sid = base + i
            name = (co if scope == "common" else sp).get(sid)
            rows.append({"id": sid, "name": name, "scope": scope, "anim_id": anim_id,
                         "flags": flags, "move_id": x8 >> 24})
    return rows


def camera_box(ar: Archive, root: int) -> dict | None:
    """ftData.x3C (struct UnkFloat6_Camera, ft/types.h): the fighter's camera-subject extents as
    ftCamera_UpdateCameraBox reads them. x0 = (anchor y offset, forward, back) horizontal, xC = (up, down,
    forward-for-shadows) vertical, each scaled by the fighter's x34_scale (Player_GetModelScale) at run time."""
    off = ar.ptr(root + 0x3C)
    if off is None:
        return None
    v = ar.floats(off, 6)
    return {"x0": v[:3], "xC": v[3:], "decomp": "ftData.x3C UnkFloat6_Camera (ft/types.h)"}


def extract(img: DiscImage, r: Roster, dol: Dol, syms: dict) -> dict:
    ar = Archive(img.read_file(r.dat), r.dat)
    aj = img.read_file(r.anim_dat)
    root = ar.public[r.root]
    attrs_off = ar.ptr(root + 0x0)
    ext_off = ar.ptr(root + 0x4)
    table = ar.ptr(root + 0xC)
    out: dict = {
        "kind": r.kind, "code": r.code, "name": r.kind_name, "dat": r.dat,
        "attributes": common_attrs(ar, attrs_off),
        "special_attributes": special_attrs(ar, ext_off, r.kind_dir) if ext_off is not None else None,
        "camera_box": camera_box(ar, root),
    }
    states = motion_states(dol, syms, r)
    by_anim: dict[int, list[str]] = {}
    for st in states:
        if st["anim_id"] >= 0 and st["name"]:
            by_anim.setdefault(st["anim_id"], []).append(st["name"])
    motions = []
    for i in range(r.motion_count):
        e = table + i * 0x18
        name_ptr = ar.ptr(e)
        script_ptr = ar.ptr(e + 0xC)
        name = ar.cstr(name_ptr) if name_ptr is not None else None
        short = None
        if name:
            m = re.search(r"_ACTION_(.+?)_figatree$", name)
            short = m[1] if m else name
        row: dict = {"index": i, "name": short, "symbol": name,
                     "anim_offset": ar.u32(e + 4), "anim_size": ar.u32(e + 8),
                     "flags": ar.u32(e + 0x10)}
        row["anim_frames"] = figatree_frames(aj, row["anim_offset"], row["anim_size"])
        row["states"] = by_anim.get(i, [])
        if script_ptr is not None:
            timings = {timing_for_state(n)[0] for n in row["states"]} - {"unknown"}
            entry = timings.pop() if len(timings) == 1 else ("mixed" if timings else "unknown")
            tl = sc.time_script(ar, script_ptr, row["anim_frames"])
            if tl.wrapped:
                row["looping"] = True
            if tl.runaway:
                row["runaway"] = True
            events = []
            for f in tl.fired:
                if f.cmd.op in (1, 2, 3, 4, 5, 6, 7, 0):
                    continue
                ev = {"tick": f.tick, "frame": sc.tick_to_frame(f.tick, "catchup" if entry == "catchup" else "normal"),
                      "cmd": f.cmd.name}
                if f.cmd.fields:
                    ev["fields"] = f.cmd.fields
                events.append(ev)
            row["entry_timing"] = entry
            row["events"] = events
            row["summary"] = summarize(events, row["anim_frames"])
        motions.append(row)
    out["motions"] = motions
    out["states"] = states
    return out


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.gt.fighters")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_ex = sub.add_parser("export")
    p_ex.add_argument("--only", help="comma-separated codes, e.g. Fx,Sk")
    p_ex.add_argument("--out", default=str(DATA / "gt" / "fighters"))
    p_sh = sub.add_parser("show")
    p_sh.add_argument("code")
    p_sh.add_argument("motion")
    args = ap.parse_args(argv)

    syms = load_symbols()
    with open_default() as img:
        dol = Dol(img.dol())
        ros = roster()
        if args.cmd == "export":
            only = set(args.only.split(",")) if args.only else None
            out = Path(args.out)
            out.mkdir(parents=True, exist_ok=True)
            index = []
            for r in ros:
                if only and r.code not in only:
                    continue
                if r.code in ("Mh", "Ch", "Bo", "Gl", "Gk", "Sb") and not only:
                    pass  # bosses/wireframes/sandbag are extracted too; they are cheap
                try:
                    data = extract(img, r, dol, syms)
                except Exception as e:  # report and continue: one bad file must not hide the rest
                    print(f"FAIL {r.code} {r.kind_name}: {type(e).__name__}: {e}", file=sys.stderr)
                    continue
                (out / f"{r.code}.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
                n_hit = sum(len(m.get("summary", {}).get("hitboxes", [])) for m in data["motions"])
                index.append({"kind": r.kind, "code": r.code, "name": r.kind_name,
                              "motions": len(data["motions"]), "states": len(data["states"]),
                              "hitbox_windows": n_hit})
                print(f"ok   {r.code} {r.kind_name:<10} motions={len(data['motions'])} "
                      f"states={len(data['states'])} hitbox_windows={n_hit}")
            (out / "index.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
        else:
            r = next(x for x in ros if x.code == args.code)
            data = extract(img, r, dol, syms)
            for m in data["motions"]:
                if m["name"] == args.motion:
                    print(json.dumps(m, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
