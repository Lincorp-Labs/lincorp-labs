"""Extract stage geometry from the disc image, the way the engine loads it.

  - collision:  public root `coll_data` (mp/types.h MapCollData): Vec2 vertices, MapLine
                lines (v0, v1, neighbours, hi_flags, lo_flags), the five line-group ranges
                (floor, ceiling, right wall, left wall, dynamic) and MapJoints. Vertices
                (x and y) are scaled by GroundParam.y as mpLibLoad does (Ground_801C0498).
                In the file, the halfword at +0xC holds the kind (1 floor, 2 ceiling,
                4 right wall, 8 left wall) and the halfword at +0xE holds 0x100 platform
                (drop-through), 0x200 grabbable ledge and the surface material in its low
                byte (verified on Battlefield: ledge bits on the two edge floors, platform
                bits on the three platforms).
  - points:     `map_head`.unk0 entries {HSD_Joint* root, s16 (*pairs)[2], int count};
                pair = (depth-first joint index, point id), walked exactly like
                Ground_801C36F4 (children skipped under JOBJ_INSTANCE). Point ids used by
                the engine: 0-3 spawns, 4-7 respawns, 0x94-0x96 camera (Ground_801C39C0),
                0x97/0x98 blast-zone corners (Ground_801C3BB4), 0x99-0xB2 item spawns.
                Point positions are scaled by the same GroundParam.y; this reproduces the
                known blast zones exactly (BF 224/200/-108.8 from raw 280/250/-136 x 0.8).
Moving geometry (Randall, Fountain platforms, Stadium transformations) is reported at its
rest pose; live positions come from the engine.

CLI: python -m ssbm.gt.stages export [--out data/gt/stages]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from ..config import DATA
from ..hsd import Archive
from ..iso import DiscImage, open_default

JOBJ_INSTANCE = 1 << 12
GROUPS = ["floor", "ceiling", "right_wall", "left_wall", "dynamic"]

# competitive and notable stages: file -> display name
STAGES = {
    "GrNBa.dat": "Battlefield", "GrNLa.dat": "Final Destination", "GrOp.dat": "Dream Land N64",
    "GrSt.dat": "Yoshi's Story", "GrIz.dat": "Fountain of Dreams", "GrPs.dat": "Pokemon Stadium",
    "GrOy.dat": "Yoshi's Island N64", "GrKg.dat": "Kongo Jungle N64", "GrZe.dat": "Brinstar",
    "GrCn.dat": "Corneria", "GrRc.dat": "Rainbow Cruise", "GrMc.dat": "Mute City",
    "GrNPo.dat": "Pokemon Stadium (alt)", "GrYt.dat": "Yoshi's Island", "GrPu.dat": "Princess Peach's Castle",
    "GrGr.dat": "Great Bay", "GrCs.dat": "Princess Peach's Castle (Castle)", "GrFs.dat": "Fourside",
    "GrFz.dat": "Flat Zone", "GrGd.dat": "Kongo Jungle", "GrIm.dat": "Icicle Mountain",
    "GrKr.dat": "Kongo Jungle (Kr)", "GrOt.dat": "Onett", "GrSh.dat": "Hyrule Temple",
    "GrVe.dat": "Venom", "GrBb.dat": "Big Blue", "GrHe.dat": "All-Star Rest Area",
    "GrI1.dat": "Mushroom Kingdom", "GrI2.dat": "Mushroom Kingdom II", "GrGb.dat": "Green Greens",
    "GrPs1.dat": "Pokemon Stadium Fire", "GrPs2.dat": "Pokemon Stadium Grass",
    "GrPs3.dat": "Pokemon Stadium Rock", "GrPs4.dat": "Pokemon Stadium Water",
}


def _rot(rx: float, ry: float, rz: float) -> list[list[float]]:
    # HSD composes Euler rotations as Rz * Ry * Rx (applied X first)
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    return [
        [cy * cz, sx * sy * cz - cx * sz, cx * sy * cz + sx * sz],
        [cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - sx * cz],
        [-sy, sx * cy, cx * cy],
    ]


def _mat(joint: dict) -> list[list[float]]:
    r = _rot(*joint["rotation"])
    s = joint["scale"]
    t = joint["position"]
    return [[r[i][0] * s[0], r[i][1] * s[1], r[i][2] * s[2], t[i]] for i in range(3)]


def _mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    out = []
    for i in range(3):
        row = [sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)]
        row.append(sum(a[i][k] * b[k][3] for k in range(3)) + a[i][3])
        out.append(row)
    return out


def _joint(ar: Archive, off: int) -> dict:
    return {"off": off, "flags": ar.u32(off + 4), "child": ar.ptr(off + 8), "next": ar.ptr(off + 0xC),
            "rotation": ar.floats(off + 0x14, 3), "scale": ar.floats(off + 0x20, 3),
            "position": ar.floats(off + 0x2C, 3)}


def joint_world_positions(ar: Archive, root_off: int) -> list[list[float]]:
    """World positions of every joint in Ground_801C36F4's depth-first order."""
    out: list[list[float]] = []

    def walk(off: int | None, parent_m: list[list[float]]) -> None:
        while off is not None:
            j = _joint(ar, off)
            m = _mul(parent_m, _mat(j))
            out.append([m[0][3], m[1][3], m[2][3]])
            if not (j["flags"] & JOBJ_INSTANCE) and j["child"] is not None:
                walk(j["child"], m)
            off = j["next"]

    ident = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
    walk(root_off, ident)
    return out


def points(ar: Archive, scale: float = 1.0) -> dict[int, list[float]]:
    mh = ar.public.get("map_head")
    if mh is None:
        return {}
    arr, count = ar.ptr(mh), ar.s32(mh + 4)
    out: dict[int, list[float]] = {}
    if arr is None:
        return out
    for i in range(count):
        e = arr + i * 0xC
        root, pairs, n = ar.ptr(e), ar.ptr(e + 4), ar.s32(e + 8)
        if root is None or pairs is None:
            continue
        world = joint_world_positions(ar, root)
        for k in range(n):
            idx, pid = ar.s16(pairs + 4 * k), ar.s16(pairs + 4 * k + 2)
            if 0 <= idx < len(world):
                out[pid] = [round(v * scale, 4) for v in world[idx]]
    return out


def collision(ar: Archive) -> dict:
    cd = ar.public["coll_data"]
    scale = 1.0
    gp = ar.public.get("grGroundParam")
    if gp is not None:
        scale = ar.f32(gp)
    vptr, vcount = ar.ptr(cd), ar.s32(cd + 4)
    lptr, lcount = ar.ptr(cd + 8), ar.s32(cd + 0xC)
    ranges = [(ar.s16(cd + 0x10 + 4 * g), ar.s16(cd + 0x12 + 4 * g)) for g in range(5)]
    jptr, jcount = ar.ptr(cd + 0x24), ar.s32(cd + 0x28)
    verts = [[ar.f32(vptr + 8 * i) * scale, ar.f32(vptr + 8 * i + 4) * scale] for i in range(vcount)]
    group_of = {}
    for g, (start, cnt) in enumerate(ranges):
        for i in range(start, start + cnt):
            group_of[i] = GROUPS[g]
    lines = []
    for i in range(lcount):
        o = lptr + 0x10 * i
        hi, lo = ar.u16(o + 0xC), ar.u16(o + 0xE)
        lines.append({
            "id": i, "v": [ar.u16(o), ar.u16(o + 2)],
            "prev": ar.s16(o + 4), "next": ar.s16(o + 6),
            "group": group_of.get(i), "kind": hi & 0xF, "flags_c": hi, "flags_e": lo,
            "material": lo & 0xFF, "platform": bool(lo & 0x100), "ledge": bool(lo & 0x200),
            "empty": bool(hi & 0x80),
        })
    joints = []
    for i in range(jcount or 0):
        o = jptr + 0x28 * i
        joints.append({
            "ranges": {GROUPS[g]: [ar.s16(o + 4 * g), ar.s16(o + 4 * g + 2)] for g in range(5)},
            "bounds": {"left": ar.f32(o + 0x14), "bottom": ar.f32(o + 0x18),
                       "right": ar.f32(o + 0x1C), "top": ar.f32(o + 0x20)},
            "vtx": [ar.s16(o + 0x24), ar.s16(o + 0x26)],
        })
    return {"scale": scale, "vertices": verts, "lines": lines, "joints": joints}


def derive(col: dict, pts: dict[int, list[float]]) -> dict:
    v = col["vertices"]
    floors = [l for l in col["lines"] if l["group"] == "floor" and not l["empty"]]
    platforms, main_floors, ledges = [], [], []
    for l in floors:
        a, b = v[l["v"][0]], v[l["v"][1]]
        seg = {"line": l["id"], "x0": round(min(a[0], b[0]), 4), "x1": round(max(a[0], b[0]), 4),
               "y0": round(a[1] if a[0] <= b[0] else b[1], 4), "y1": round(b[1] if a[0] <= b[0] else a[1], 4)}
        (platforms if l["platform"] else main_floors).append(seg)
        if l["ledge"]:
            # a ledge sits at a floor endpoint with no floor neighbour on that side
            for end, nb in (("v0", l["prev"]), ("v1", l["next"])):
                p = a if end == "v0" else b
                if nb == -1 or col["lines"][nb]["group"] != "floor":
                    ledges.append({"line": l["id"], "x": round(p[0], 4), "y": round(p[1], 4),
                                   "side": "left" if p[0] < 0 else "right"})
    out: dict = {"main_floors": main_floors, "platforms": platforms, "ledges": ledges}
    if 0x97 in pts and 0x98 in pts:
        a, b = pts[0x97], pts[0x98]
        out["blast_zone"] = {"left": min(a[0], b[0]), "right": max(a[0], b[0]),
                             "bottom": min(a[1], b[1]), "top": max(a[1], b[1])}
    if 0x95 in pts and 0x96 in pts:
        a, b = pts[0x95], pts[0x96]
        out["camera_bounds"] = {"left": min(a[0], b[0]), "right": max(a[0], b[0]),
                                "bottom": min(a[1], b[1]), "top": max(a[1], b[1])}
    out["spawns"] = [pts[i] for i in range(4) if i in pts]
    out["respawns"] = [pts[i] for i in range(4, 8) if i in pts]
    return out


def extract(img: DiscImage, fname: str) -> dict:
    ar = Archive(img.read_file(fname), fname)
    col = collision(ar)
    pts = points(ar, col["scale"])
    return {"file": fname, "name": STAGES.get(fname, fname), "public": sorted(ar.public),
            "collision": col, "points": {str(k): v for k, v in sorted(pts.items())},
            "derived": derive(col, pts)}


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.gt.stages")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("export")
    p.add_argument("--out", default=str(DATA / "gt" / "stages"))
    p.add_argument("--only", help="comma-separated file names, e.g. GrNBa.dat")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    only = set(args.only.split(",")) if args.only else None
    index = []
    with open_default() as img:
        for fname in STAGES:
            if only and fname not in only:
                continue
            try:
                d = extract(img, fname)
            except Exception as e:
                print(f"FAIL {fname}: {type(e).__name__}: {e}", file=sys.stderr)
                continue
            (out / f"{fname.removesuffix('.dat')}.json").write_text(json.dumps(d, indent=1), encoding="utf-8")
            der = d["derived"]
            index.append({"file": fname, "name": d["name"], "ledges": der["ledges"],
                          "blast_zone": der.get("blast_zone"), "platforms": der["platforms"]})
            print(f"ok   {fname:<10} {d['name']:<24} ledges={[(l['x'], l['y']) for l in der['ledges']]} "
                  f"blast={der.get('blast_zone')}")
    (out / "index.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
