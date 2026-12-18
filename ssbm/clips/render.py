"""Render an engine clip from a spec: check the outcome, capture the frames, make the GIF.

A spec is a Python file clips/<name>.py (repo root, versioned) defining

    SPEC = {
        "stage": "GrSt.dat",
        "players": [{"port": 1, "character": "Ca", "costume": 3, "x": 0.0, "y": 0.0, "facing": 1,
                     "percent": 0, "state": {"preset": "standing"}}, {...port 2...}],   # scenario players
        "programs": {0: [...step program...], 1: [...]},   # per slot (ssbm.engine.pool.resolve_steps)
        "frames": 110,                     # frames run (and captured)
        "range": [8, 90], "every": 2,      # GIF frames: rows a..b, every 2nd (33 ms = game speed)
        "ms": 33, "hold_ms": 700,          # frame duration, how long the last frame stays
        "width": 480,                      # GIF width in px
        "overlay": None,                   # slot whose controller m-overlay draws in the corner, or None
        "overlay_corner": "tr",            # tr / tl / br / bl
        "crop": None,                      # [x0, y0, x1, y1] fractions of the frame, applied before the resize
        "input_hold": 0,                   # frames each button / C-stick press stays lit on the overlay (display only)
        "auto_captions": False,            # label jumps and L-cancels under the overlay
        "overlay_scale": 0.40,             # overlay width as a fraction of the GIF's
        "keyframes": [],                   # [{"row": j, "ms": 2000, "text": "...", "ring": "stick" | "cstick" | None}]:
                                           # the GIF pauses on row j for ms with the text in a bar at the bottom, and a
                                           # ring around that stick on the overlay (rows must be on the range/every grid)
        "frame_counter": False,            # "frame N" (rows from the range start) in the bottom-left corner
        "counter_from": None,              # row the counter counts from (None = the range start): a trimmed range keeps
                                           # the numbers of the cut it was trimmed from
        "texture_pack": None,              # data/texture_packs/<name>, or None (default: clip_texture_pack in local.toml)
        "internal_res": 2, "seed": None,   # render scale; the game's RNG seed (u32) written before each run
        "codes": None,                     # engine gameplay codes (None = the default, "ucf,green,vsync")
        "react": None,                     # {slot: felk_worker hit reaction}, e.g. a DI held through hitlag
        "rng": None,                       # "sim": the game's RNG seed set before every frame to the sim's (below),
                                           # or that schedule itself (a list, one seed per frame)
        "fighter_writes": [],              # [[slot, type, Fighter offset, value]] written into the start state, e.g.
                                           # Sheik's stored needles
        "hitboxes": None,                  # True (every fighter) or [slots]: the game's own hitbox display drawn
        "collision": None,                 # True: the game's own collision display (stage lines and every fighter's
                                           # ECB): game_camera.x399_b3, read by Camera_80030A78 before mpLib_8005A2DC
                                           # draws it (cm/camera.c); TM-CE's "Environment Collision" sets the same bit
        "camera": None,                    # "fixed": the game's own fixed camera (game_camera.mode = CAMERA_FIXED, the
                                           # stage-wide view, cm/camera.c Camera_8002DDC4), eased into place before the
                                           # root is saved, so every frame is drawn from the same viewpoint (use "crop")
        "settle": 150,                     # idle frames run after the match starts, before the scenario is applied
                                           # and the root saved: the "Go!" banner is gone by then (no
                                           # clip shows it); 0 = the old start, inside the banner
        "ps_form": None,                   # "fire" / "grass" / "rock" / "water": Pokemon Stadium (GrPs.dat) held in that
                                           # transformation (ssbm.engine.stadium) after the settle, before placing
    }
    def check(rows):                       # optional: rows[j]["p0"]["motion"], ... -> (ok, message)
        ...

The check runs in the exact render setup (same engine, video, texture pack, seed), because the
renderer, a nametag and a texture pack all consume RNG (clip pipeline 2026-10-06: a KO seed picked
headless did not KO in the render). The captured run is then compared with the checked one frame by
frame. "rng": "sim" (a line found by a search on the sim): the spec is first run on the sim, its RNG seed recorded
per frame, and Dolphin is given that seed before every frame. Dolphin draws Pokemon Stadium's background from the
game's one generator and the sim does not, so without it a random choice (a tumble's DamageFlyRoll against
DamageFlyN, 2026-10-12) differed and a 10-hit line missed its 6th hit. Outputs go to data/clips/<name>/ (never committed): cap/ (raw frames), capture.json (trace),
<name>.gif, <name>_peek.png.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ModuleNotFoundError as e:       # Pillow is an optional extra: say how to get it rather than a bare traceback
    raise ModuleNotFoundError("the clip renderer needs Pillow: pip install Pillow (or pip install -e \".[clips]\")",
                              name="PIL") from e

from ..config import DATA, DECOMP, REPO, atomic_path, local_setting, write_atomic
from ..engine import trace as T
from ..engine.apply import Applier
from ..engine.felk import Engine
from ..engine.gecko import MatchSpec, Slot
from ..engine.pool import resolve_steps
from .. import scenario as scn
from . import overlay as OV

SPECS = REPO / "clips"
OUT = DATA / "clips"
SEED_ADDR = 0x804D5F90
FIELDS = ["motion", "frame", "x", "y", "airborne", "percent", "hitlag", "hitstun"]
INPUTS = ["buttons", "stick_x", "stick_y", "cstick_x", "cstick_y", "trigger"]
DEFAULTS = {"every": 2, "ms": 33, "hold_ms": 700, "width": 480, "overlay": None, "overlay_corner": "tr", "crop": None, "input_hold": 0, "texture_pack": local_setting("clip_texture_pack"),
            "internal_res": 2, "seed": None, "codes": None, "rng": None, "fighter_writes": [], "settle": 150, "camera": None, "hitboxes": None, "collision": None,
            "ps_form": None}
# m-overlay's own colours, kept exact in the GIF palette (quantizing otherwise dulls them)
KEEP = [(0, 225, 150), (255, 255, 255), (255, 235, 0), (230, 0, 0), (165, 75, 165)]


def load_spec(name: str):
    path = SPECS / f"{name}.py"
    if not path.is_file():
        raise SystemExit(f"no clip spec {path} (python -m ssbm.clips list shows the specs there)")
    spec = importlib.util.spec_from_file_location(f"clips.{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    s = {**DEFAULTS, **mod.SPEC}
    s.setdefault("range", [0, s["frames"]])
    return s, getattr(mod, "check", None)


def sim_seeds(s: dict) -> list[int]:
    """The spec run on the sim: the game's RNG seed at the start of every frame (trace row j)."""
    from ..engine.pool import EnginePool, Program
    from ..engine import layout as L
    sc = scn.normalize({"name": "clip", "stage": s["stage"], "players": [{k: v for k, v in p.items() if k != "costume"} for p in s["players"]]})
    with EnginePool(sc, 1, backend="sim") as pool:
        eng = pool.engines[0]
        if s["seed"] is not None or s.get("fighter_writes"):
            eng.load("root")
            if s["seed"] is not None:
                eng.mem(writes=[("u32", SEED_ADDR, int(s["seed"]))])
            fp = pool.fps[id(eng)]
            if s.get("fighter_writes"):
                eng.mem(writes=[(t, fp[int(slot)] + int(off), val) for slot, t, off, val in s["fighter_writes"]])
            eng.save("root")
        progs = {int(k): Program(f"p{k}", "clip", {}, steps=v) for k, v in s["programs"].items()}
        react = {int(k): v for k, v in (s.get("react") or {}).items()}
        rows = pool.run([("clip", progs) + ((react,) if react else ())], s["frames"],
                        [("u32", L.symbols()["seed"].address)])[0][1]
    return [int(r[1]) for r in rows]


def camera_bit(field: str) -> tuple[int, int]:
    """(address, mask) of a one-bit Camera field (e.g. "x399_b3"), from its /* 0xOFF:BIT */ comment in cm/types.h
    (MSB-first bit numbering, as the decomp's bitfields) and game_camera's address in symbols.txt."""
    import re
    from ..engine import layout as L
    types = (DECOMP / "src" / "melee" / "cm" / "types.h").read_text(encoding="utf-8")
    body = types[types.index("struct Camera {"):]
    body = body[:body.index("\n};")]
    m = re.search(r"/\*\s*0x([0-9A-Fa-f]+):(\d)\s*\*/\s*u8\s+" + re.escape(field) + r"\s*:\s*1\s*;", body)
    if not m:
        raise LookupError(f"Camera.{field} not annotated as a one-bit field in cm/types.h")
    return L.symbols()["game_camera"].address + int(m.group(1), 16), 0x80 >> int(m.group(2))


def camera_mode_write(mode: str) -> tuple[str, int, int]:
    """(type, address, value) that sets game_camera.mode: the address from symbols.txt, the offset from the
    /* 0x... */ comment on Camera.mode in cm/types.h, the value from enum CameraType in cm/forward.h."""
    import re
    from ..engine import layout as L
    cm = DECOMP / "src" / "melee" / "cm"
    types = (cm / "types.h").read_text(encoding="utf-8")
    body = types[types.index("struct Camera {"):]
    m = re.search(r"/\*\s*0x([0-9A-Fa-f]+)\s*\*/\s*CameraType\s+mode\s*;", body[:body.index("\n};")])
    if not m:
        raise LookupError("Camera.mode offset not annotated in cm/types.h")
    e = re.search(r"CAMERA_" + mode.upper() + r"\s*=\s*(\d+)", (cm / "forward.h").read_text(encoding="utf-8"))
    if not e:
        raise LookupError(f"CAMERA_{mode.upper()} not in enum CameraType (cm/forward.h)")
    return ("u32", L.symbols()["game_camera"].address + int(m.group(1), 16), int(e.group(1)))


def capture(name: str, force: bool = False) -> dict:
    s, check = load_spec(name)
    seeds = sim_seeds(s) if s.get("rng") == "sim" else (s["rng"] if isinstance(s.get("rng"), list) else None)
    out = OUT / name
    cap = out / "cap"
    shutil.rmtree(cap, ignore_errors=True)
    cap.mkdir(parents=True)
    slots = [Slot(p["character"], color=p.get("costume", 0), team=p.get("team", 0), stocks=p.get("stocks", 4))
             for p in s["players"]]
    pack = DATA / "texture_packs" / s["texture_pack"] if s.get("texture_pack") else None
    # presets such as "tumble" and "lying" are put in place by game-side services (ssbm.engine.apply SERVICE_PRESETS);
    # without them the victim starts in a plain Fall (a Raptor Boost clip once airdodged instead of teching)
    from ..engine.apply import SERVICE_PRESETS
    services = any(p.get("state", {}).get("preset") in SERVICE_PRESETS for p in s["players"])
    with Engine.launch(MatchSpec(s["stage"], slots, stock=bool(s.get("stock")), teams=bool(s.get("teams")),
                                       friendly_fire=s.get("friendly_fire", True)), name=f"clip_{name}", speed=0.0, video="D3D11", capture_dir=cap,
                       internal_res=s["internal_res"], textures=pack, codes=s["codes"], services=services) as eng:
        eng.wait_for_match(settle_frames=s["settle"])
        if s.get("ps_form"):                             # Pokemon Stadium held in a transformation before placing
            from ..engine import stadium
            print(f"stadium: {stadium.transform(eng, s['ps_form'])}")
        Applier(eng,scn.normalize({"name": name, "stage": s["stage"], "players": s["players"]})).apply()
        fps = eng.fighter_ptrs()
        if s.get("fighter_writes"):
            eng.mem(writes=[(t, fps[int(slot)] + int(off), val) for slot, t, off, val in s["fighter_writes"]])
        if s.get("hitboxes"):                            # the game's own hitbox display (ftDrawCommon_800805C8:
            from ..engine import layout as L             # Fighter.x21FC_flag.x0.b6 draws fp->x914, the hitboxes;
            off = L.fighter_offset("x21FC_flag")          # b6 of gm/types.h UnkFlagStruct, MSB-first bitfield)
            slots = range(len(fps)) if s["hitboxes"] is True else [int(k) for k in s["hitboxes"]]
            cur = eng.mem(reads=[("u8", fps[k] + off) for k in slots])
            eng.mem(writes=[("u8", fps[k] + off, int(v) | (0x80 >> 6)) for k, v in zip(slots, cur)])
        if s.get("collision"):
            addr, mask = camera_bit("x399_b3")
            cur = eng.mem(reads=[("u8", addr)])[0]
            eng.mem(writes=[("u8", addr, int(cur) | mask)])
        if s.get("camera"):
            eng.mem(writes=[camera_mode_write(s["camera"])])
            eng.run([{}] * 120)                          # the fixed camera eases to the stage view
        eng.save("root")
        labels = {f"p{i}": i for i in range(len(s["players"]))}
        tr = T.Tracer(eng, labels, FIELDS + INPUTS)
        steps = {int(k): resolve_steps(fps, prog, int(k), (1 - int(k) if int(k) < 2 else 0) if len(fps) > 1 else 0) for k, prog in s["programs"].items()}

        react = None
        if s.get("react"):                               # hit reactions exactly as the searches apply them (felk_worker)
            from ..engine.pool import DAMAGE
            from ..engine import layout as L
            react = {int(k): {**r, "hitlag": ["f32", fps[int(k)] + L.fighter_offset("x195c_hitlag_frames")],
                              "motion": ["s32", fps[int(k)] + L.fighter_offset("motion_id")], "damage": sorted(DAMAGE)}
                     for k, r in s["react"].items()}

        def run() -> list[dict]:
            eng.load("root")
            if s["seed"] is not None:
                eng.mem(writes=[("u32", SEED_ADDR, int(s["seed"]))])
            if seeds:
                eng.next_seeds = seeds
            return tr.run(steps=steps, n=s["frames"], **({"react": react} if react else {}))

        rows = run()
        ok, msg = check(rows) if check else (True, "no check")
        print(f"check: {'OK' if ok else 'FAILED'} - {msg}")
        if not ok and not force:
            raise SystemExit("not rendered (the outcome check failed; --force renders anyway)")
        eng.call("capture", prefix="c_")
        rows2 = run()
        eng.call("capture", prefix=None)
    diverged = next((r["j"] for r, r2 in zip(rows, rows2) if r != r2), None)
    if diverged is not None:
        print(f"WARNING: the captured run differs from the checked one from frame {diverged}")
    data = {"spec": {k: v for k, v in s.items() if k != "programs"}, "check": msg, "rows": rows2}
    write_atomic((out / "capture.json"), json.dumps(data))
    print(f"captured {len(list(cap.glob('c_*.rgb')))} frames -> {cap}")
    return data


BTN_X, BTN_Y, BTN_R, BTN_L = 0x400, 0x800, 0x20, 0x40


def auto_captions(seq: list[dict], n: int) -> dict[int, str]:
    """Row index -> a label for the overlay: "JUMP" for a fresh X/Y press on the ground, "L-CANCEL" for a fresh L/R
    press in the air, each shown for n rows."""
    out: dict[int, str] = {}
    prev = 0
    for i, r in enumerate(seq):
        b = int(r["buttons"])
        new = b & ~prev
        prev = b
        label = None
        if new & (BTN_X | BTN_Y) and not r.get("airborne"):
            label = "JUMP"
        elif new & (BTN_R | BTN_L) and r.get("airborne"):
            label = "L-CANCEL"
        if label:
            for k in range(i, min(i + n, len(seq))):
                out[k] = label
    return out


def _font(size: int):
    for f in ("arialbd.ttf", "segoeuib.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def hold_inputs(seq: list[dict], n: int) -> list[dict]:
    """For display only: keep each button press and C-stick flick lit for n frames, so a one-frame input (a short
    hop's X, a C-stick aerial) survives a GIF that shows every 2nd frame and stays readable. The main stick and the
    analog trigger are shown as they were, except that a trigger press is held like a button."""
    if n <= 1:
        return seq
    out = [dict(r) for r in seq]
    for i, r in enumerate(seq):
        for k in range(i + 1, min(i + n, len(seq))):
            o = out[k]
            o["buttons"] = int(o["buttons"]) | int(r["buttons"])
            if (r["cstick_x"] ** 2 + r["cstick_y"] ** 2) > 0.09 and (r["cstick_x"] ** 2 + r["cstick_y"] ** 2) > (o["cstick_x"] ** 2 + o["cstick_y"] ** 2):
                o["cstick_x"], o["cstick_y"] = r["cstick_x"], r["cstick_y"]
            o["trigger"] = max(o["trigger"], r["trigger"])
    return out


def _frame(cap: Path, j: int) -> Image.Image:
    """Frame j's picture. Dolphin now and then presents no picture for one frame (in one batch of
    renders, 6 of 175, one frame each); the state is exact, only the image is missing, so the one before stands in, named."""
    f = cap / f"c_{j:05d}.rgb"
    if not f.exists():
        k = max((int(x.stem[2:]) for x in cap.glob("c_*.rgb") if int(x.stem[2:]) < j), default=None)
        if k is None:
            raise FileNotFoundError(f)
        print(f"WARNING: no picture of frame {j}; frame {k}'s stands in")
        f = cap / f"c_{k:05d}.rgb"
    b = f.read_bytes()
    return Image.frombytes("RGB", (int.from_bytes(b[:4], "little"), int.from_bytes(b[4:8], "little")), b[8:])


FIRST_GOOD = 2
PRESENTATION = ("range", "every", "ms", "hold_ms", "width", "overlay", "overlay_corner", "crop", "input_hold", "auto_captions",
                "overlay_scale", "keyframes", "frame_counter", "counter_from", "hitstun_label")
# where m-overlay's Default skin draws each stick: centre x and radius as fractions of its 512x256 canvas's width,
# centre y of its height (measured on a rendered frame, 2026-10-31)
RINGS = {"stick": (0.17, 0.45, 0.145), "cstick": (0.465, 0.45, 0.115)}


def _bar(im: Image.Image, text: str, W: int) -> None:
    """A caption bar across the bottom of the frame, wrapped to its width."""
    fnt = _font(max(14, W // 28))
    d = ImageDraw.Draw(im)
    words, lines, cur = text.split(), [], ""
    for w in words:
        if d.textlength(f"{cur} {w}".strip(), font=fnt) > W - 24 and cur:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    lh = fnt.size + 6
    top = im.height - lh * len(lines) - 12
    d.rectangle((0, top, W, im.height), fill=(0, 0, 0, 200))
    for i, ln in enumerate(lines):
        d.text((12, top + 6 + i * lh), ln, font=fnt, fill=(255, 235, 0, 255))
def _ffmpeg() -> Path | None:
    """SSBM_FFMPEG, else `ffmpeg_path` in local.toml, else ffmpeg on the PATH; None when there is none."""
    import os
    env = os.environ.get("SSBM_FFMPEG") or local_setting("ffmpeg_path") or shutil.which("ffmpeg")
    return Path(env) if env else None


_FOUND = _ffmpeg()
FFMPEG = _FOUND or Path("ffmpeg")      # importers build commands with it; need_ffmpeg() says what is missing


def need_ffmpeg() -> Path:
    """The ffmpeg to run, or a clear error naming the settings (MP4 output only: GIFs need no ffmpeg)."""
    if _FOUND is None or not _FOUND.is_file() and not shutil.which(str(_FOUND)):
        raise RuntimeError(f"ffmpeg not found{f' at {_FOUND}' if _FOUND else ''}: MP4 clips need it. Install ffmpeg and put "
                           "it on the PATH, or name ffmpeg.exe in local.toml (ffmpeg_path = \"...\") or SSBM_FFMPEG.")
    return _FOUND


def compose(name: str, overlay: bool = True, every: int | None = None, width: int | None = None) -> tuple[list, dict]:
    """The clip's frames as RGB images, cropped, resized, with the controller overlay and its labels drawn in.
    Presentation comes from the spec as it is now, so edits to range/width/overlay apply without re-rendering."""
    out = OUT / name
    data = json.loads((out / "capture.json").read_text(encoding="utf-8"))
    rows = data["rows"]
    current, _check = load_spec(name)
    s = {**data["spec"], **{k: current.get(k) for k in PRESENTATION}}
    a, b = s["range"]
    # the first picture after the root's load (c_00001) is the framebuffer of the run before it (the check run's
    # last frame; seen 2026-10-28 in a 60 fps GIF), so a clip starts at row 2 at the earliest
    js = list(range(max(a, FIRST_GOOD), min(b, len(rows) - 1) + 1, every or s["every"]))
    W = width or s["width"]
    ov_dir, captions = None, {}
    if overlay and s.get("overlay") is not None and OV.available():   # no m-overlay configured: no overlay
        lab = f"p{s['overlay']}"
        captions = auto_captions([r[lab] for r in rows], 14) if s.get("auto_captions") else {}
        ov_dir = OV.render(hold_inputs([{k: r[lab][k] for k in INPUTS} for r in rows], s.get("input_hold") or 0), name)
    keys = {int(k["row"]): k for k in (s.get("keyframes") or [])}
    hs = s.get("hitstun_label")            # {"port": i, "name": "Fox", "pause_ms": 1500}: his hitstun counter on every frame
    stun_end = None
    if hs is not None:
        lab = f"p{hs['port']}"
        if any("hitstun" not in r[lab] for r in rows):
            raise ValueError(f"{name}: capture has no hitstun field; render it again with --force")
        seen = False
        lo = hs.get("from_row", 0)
        for j, r in enumerate(rows):
            if j < lo:
                continue
            if r[lab]["hitstun"] > 0:
                seen = True
            elif seen and stun_end is None:
                stun_end = j                   # the first frame after the last hit's hitstun runs out: he can act
        if stun_end is not None and hs.get("pause_ms") and stun_end not in keys:
            r = rows[stun_end][lab]
            keys[stun_end] = {"row": stun_end, "ms": hs["pause_ms"],
                              "text": f"Hitstun over: {hs.get('name', 'he')} can act, at y {r['y']:.1f}"}
    frames, durs = [], []
    for j in js:
        key = keys.get(j)
        durs.append(int(key.get("ms", 2000)) if key else s["ms"])
        im = _frame(out / "cap", j)
        if s.get("crop"):                                # [x0, y0, x1, y1] as fractions of the frame
            x0, y0, x1, y1 = s["crop"]
            im = im.crop((round(x0 * im.width), round(y0 * im.height), round(x1 * im.width), round(y1 * im.height)))
        im = im.resize((W, round(im.height * W / im.width)), Image.LANCZOS)
        im = im.convert("RGBA")
        if s.get("frame_counter"):
            fnt = _font(max(12, W // 34))
            d = ImageDraw.Draw(im)
            t = f"frame {j - (a if s.get('counter_from') is None else s['counter_from'])}"
            d.rectangle((6, 6, 6 + d.textlength(t, font=fnt) + 12, 6 + fnt.size + 8), fill=(0, 0, 0, 170))
            d.text((12, 9), t, font=fnt, fill=(255, 255, 255, 255))
        if hs is not None:
            r = rows[j][f"p{hs['port']}"]
            fnt = _font(max(12, W // 34))
            d = ImageDraw.Draw(im)
            if j < hs.get("from_row", 0):
                t = None
            elif r["hitstun"] > 0:
                t, col = f"{hs.get('name', 'P' + str(hs['port'] + 1))} hitstun: {r['hitstun']:.0f}", (255, 90, 90, 255)
            elif stun_end is not None and j >= stun_end:
                t, col = f"{hs.get('name', 'P' + str(hs['port'] + 1))}: can act", (90, 255, 120, 255)
            else:
                t = None
            if t:
                y0 = 6 + fnt.size + 14
                d.rectangle((6, y0, 6 + d.textlength(t, font=fnt) + 12, y0 + fnt.size + 8), fill=(0, 0, 0, 170))
                d.text((12, y0 + 3), t, font=fnt, fill=col)
        if key and key.get("text"):
            _bar(im, key["text"], W)
        if ov_dir is None:
            frames.append(im.convert("RGB"))
            continue
        ov = Image.open(ov_dir / f"f_{j + 1:05d}.png").convert("RGBA")       # Lua frame i = trace row i - 1
        ow = int(W * (s.get("overlay_scale") or 0.40))
        ov = ov.resize((ow, ow // 2), Image.LANCZOS)
        panel = Image.new("RGBA", ov.size, (0, 0, 0, 120))
        panel.alpha_composite(ov)
        if key and key.get("ring") in RINGS:             # a paused moment: ring the stick that matters
            cx, cy, rr = RINGS[key["ring"]]
            d = ImageDraw.Draw(panel)
            r = rr * ow
            lw = max(3, ow // 90)
            d.ellipse((cx * ow - r, cy * ow / 2 - r, cx * ow + r, cy * ow / 2 + r), outline=(255, 235, 0, 255), width=lw)
        corner = s.get("overlay_corner", "tr")
        x = 6 if corner.endswith("l") else W - ow - 6
        y = 6 if corner.startswith("t") else im.height - ov.height - 6
        im.alpha_composite(panel, (x, y))
        cap = captions.get(j)
        if cap:                                          # a label under the controller: what the press is for
            fnt = _font(max(12, W // 30))
            d = ImageDraw.Draw(im)
            ty = y + ov.height + 4 if corner.startswith("t") else y - fnt.size - 12
            tw = d.textlength(cap, font=fnt)
            d.rectangle((x, ty, x + tw + 14, ty + fnt.size + 8), fill=(0, 0, 0, 170))
            d.text((x + 7, ty + 3), cap, font=fnt, fill=(255, 235, 0, 255))
        frames.append(im.convert("RGB"))
    return frames, {**s, "_overlay": ov_dir is not None, "_durs": durs}


def gif(name: str, overlay: bool = True) -> Path:
    out = OUT / name
    frames, s = compose(name, overlay)
    if s["_overlay"]:                                    # per-frame palette keeping m-overlay's colours exact
        q = []
        for im in frames:
            pal = im.quantize(colors=236, method=Image.Quantize.MEDIANCUT).getpalette()[:236 * 3]
            for c in KEEP:
                for f in (1.0, 0.5):
                    pal += [round(v * f) for v in c]
            pi = Image.new("P", (1, 1))
            pi.putpalette(pal + [0] * (768 - len(pal)))
            q.append(im.quantize(palette=pi, dither=Image.Dither.NONE))
        frames = q
    else:                                                # one palette for the clip, from its middle frame
        pal = frames[len(frames) // 2].quantize(colors=255, method=Image.Quantize.MEDIANCUT)
        frames = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    durs = list(s["_durs"])
    durs[-1] = max(durs[-1], s["hold_ms"])
    path = out / f"{name}.gif"
    with atomic_path(path) as tmp, open(tmp, "wb") as fh:       # a stopped render leaves the old GIF, not half of one
        frames[0].save(fh, format="GIF", save_all=True, append_images=frames[1:], duration=durs, loop=0, optimize=True)
    with atomic_path(out / f"{name}_peek.png") as tmp, open(tmp, "wb") as fh:
        frames[len(frames) // 2].convert("RGB").save(fh, format="PNG")
    print(f"{path}: {path.stat().st_size // 1024} KB, {len(frames)} frames" + (" (Discord free limit is 10 MB)" if path.stat().st_size > 10e6 else ""))
    return path


def side_by_side(names: list[str], out_name: str, titles: list[str] | None = None, width: int = 640,
                 crf: int = 26, vertical: bool = False) -> Path:
    """Several clips' MP4 frames next to each other (each at width px, game speed, keyframe pauses held), with a
    title over each -> data/clips/<out_name>/<out_name>.mp4. The clips must have the same number of frames.
    vertical: stacked top to bottom instead (wide crops read better that way on a phone)."""
    import subprocess
    sets = []
    for n in names:
        frames, s = compose(n, True, every=1, width=width)
        held = []
        for im, ms in zip(frames, s["_durs"]):
            held += [im] * (max(1, round(ms / (1000 / 60))) if ms > s["ms"] else 1)
        sets.append(held)
    m = max(len(f) for f in sets)
    sets = [f + [f[-1]] * (m - len(f) + 30) for f in sets]
    h = max(f[0].height for f in sets)
    W, H = (width, h * len(sets)) if vertical else (width * len(sets), h)
    W, H = W - W % 2, H - H % 2
    out = OUT / out_name
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{out_name}.mp4"
    cmd = [str(need_ffmpeg()), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "60",
           "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart",
           str(path)]
    pr = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    fnt = _font(max(14, width // 26))
    for i in range(len(sets[0])):
        canvas = Image.new("RGB", (W, H))
        for k, f in enumerate(sets):
            ox, oy = (0, k * h) if vertical else (k * width, 0)
            canvas.paste(f[i], (ox, oy))
            if titles:
                d = ImageDraw.Draw(canvas)
                tw = d.textlength(titles[k], font=fnt)
                x = ox + (width - tw) / 2
                y = oy + 12 if vertical else H - fnt.size - 16    # stacked: over the sky, clear of the floor
                d.rectangle((x - 8, y - 4, x + tw + 8, y + fnt.size + 8), fill=(0, 0, 0))
                d.text((x, y), titles[k], font=fnt, fill=(255, 235, 0))
        pr.stdin.write(canvas.tobytes())
    pr.stdin.close()
    if pr.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    print(f"{path}: {path.stat().st_size // 1024} KB")
    return path


def video(name: str, overlay: bool = True, crf: int = 26, width: int | None = None) -> Path:
    """An H.264 MP4 at game speed (every frame, 60 fps) with a short hold on the last frame: a fraction of a GIF's
    size, for pages that loop many clips (<video autoplay muted loop playsinline>). width overrides the spec's (the
    capture is 1280 px wide); a lower crf is a sharper, larger file (18 is near lossless to the eye)."""
    import subprocess
    out = OUT / name
    frames, s = compose(name, overlay, every=1, width=width)
    held = []
    for im, ms in zip(frames, s["_durs"]):             # a paused keyframe holds for its ms; every other frame is one
        held += [im] * (max(1, round(ms / (1000 / 60))) if ms > s["ms"] else 1)
    frames = held + [frames[-1]] * 30                          # half a second on the outcome
    w, h = frames[0].size
    w, h = w - w % 2, h - h % 2
    path = out / f"{name}{'' if s['_overlay'] or s.get('overlay') is None else '_game'}.mp4"   # without the overlay: its own file
    cmd = [str(need_ffmpeg()), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "60",
           "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart",
           str(path)]
    pr = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for im in frames:
        pr.stdin.write(im.crop((0, 0, w, h)).tobytes())
    pr.stdin.close()
    if pr.wait() != 0:
        raise RuntimeError(f"ffmpeg failed for {name}")
    frames[len(frames) // 2].save(out / f"{name}_peek.png")
    print(f"{path}: {path.stat().st_size // 1024} KB, {len(frames)} frames")
    return path
