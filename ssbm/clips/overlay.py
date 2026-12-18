"""Controller display for clips: m-overlay draws its own Default skin for each traced input frame.

m-overlay (its exe named by `moverlay_path` in local.toml; without it clips render with no overlay) normally reads a
live Dolphin; live screen capture failed (the desktop came back solid purple and PrintWindow misses
OpenGL, 2026-10-06). Instead, for each clip a patched copy of m-overlay's
application.love is built whose main.lua paints the skin from the clip's traced inputs (fighter
+0x620/0x624 stick, 0x638/0x63C C-stick, 0x650 trigger, 0x65C buttons) into an offscreen canvas,
writes one PNG per frame to %APPDATA%/m-overlay/<dir>, then quits. The copy is swapped in for the
original only while m-overlay runs; the original is backed up first, restored in a `finally`, and
checked byte for byte afterwards. Lua frame i holds trace row i - 1.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

from ..config import DATA, local_setting

_MOVERLAY = local_setting("moverlay_path")                # m-overlay-x64.exe, or unset: clips without the overlay
MOVERLAY = Path(_MOVERLAY) if _MOVERLAY else None
APP = Path(os.environ.get("APPDATA", "")) / "m-overlay" / "application.love"
BACKUP = DATA / "clips" / "_moverlay" / "application.love.orig"

PATCH = r'''
local __clip_load = love.load
function love.load(a, b)
	__clip_load(a, b)
	local frames = require("clip_inputs")
	local game = rawget(memory, "game") or {}
	game.translateJoyStick = game.translateJoyStick or function(x, y) return x, y end
	game.translateCStick = game.translateCStick or function(x, y) return x, y end
	game.translateTriggers = game.translateTriggers or function(l, r) return l, r end
	rawset(memory, "game", game)
	local skin = overlay.m_tRegisteredSkins["Default"]
	local canvas = love.graphics.newCanvas(512, 256)
	love.filesystem.createDirectory("%(dir)s")
	for i, f in ipairs(frames) do
		local controller = {
			buttons = { pressed = f[1] },
			joystick = { x = f[2], y = f[3] },
			cstick = { x = f[4], y = f[5] },
			analog = { l = f[6], r = 0, float = f[6] },
			plugged = 0,
		}
		love.graphics.setCanvas({ canvas, stencil = true })
		love.graphics.clear(34/255, 34/255, 34/255, 1)
		love.graphics.setColor(1, 1, 1, 1)
		skin:Paint(controller)
		love.graphics.setCanvas()
		canvas:newImageData():encode("png", string.format("%(dir)s/f_%%05d.png", i))
	end
	love.event.quit()
end
'''


def available() -> bool:
    """m-overlay is configured (moverlay_path in local.toml) and installed."""
    return MOVERLAY is not None and MOVERLAY.exists() and APP.exists()


def _md5(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest()


class _SwapLock:
    """One m-overlay swap at a time across processes: there is one application.love, so renders run in parallel
    (2026-10-13) interleaved their swaps and left a patched copy in place. A lock
    file held with msvcrt.locking for the whole swap; the others wait."""

    def __enter__(self):
        import msvcrt
        import time
        BACKUP.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(BACKUP.parent / "swap.lock", "a+")
        while True:
            try:
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                return self
            except OSError:
                time.sleep(0.2)

    def __exit__(self, *exc):
        import msvcrt
        self.f.seek(0)
        msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        self.f.close()


def render(inputs: list[dict], name: str, timeout: float = 300.0) -> Path:
    """inputs: per trace row {"buttons", "stick_x", "stick_y", "cstick_x", "cstick_y", "trigger"}.
    Returns the folder of PNGs (f_00001.png = row 0). Swaps are serialised across processes (_SwapLock)."""
    with _SwapLock():
        return _render(inputs, name, timeout)


def _render(inputs: list[dict], name: str, timeout: float) -> Path:
    if not available():
        raise FileNotFoundError(f"m-overlay not installed ({MOVERLAY}, {APP})")
    BACKUP.parent.mkdir(parents=True, exist_ok=True)
    if not BACKUP.exists():
        shutil.copy2(APP, BACKUP)
    elif _md5(APP) != _md5(BACKUP):
        raise RuntimeError(f"{APP} differs from the backup {BACKUP}: a previous swap may not have been restored "
                           "(or m-overlay updated). Check it by hand before rendering.")
    folder = f"clip_{name}"
    rows = ["{%d,%.4f,%.4f,%.4f,%.4f,%.4f}" % (int(r["buttons"]) & 0xFFFFFFFF, r["stick_x"], r["stick_y"],
                                              r["cstick_x"], r["cstick_y"], r["trigger"]) for r in inputs]
    patched = BACKUP.parent / f"{folder}.love"
    with zipfile.ZipFile(BACKUP) as zi, zipfile.ZipFile(patched, "w", zipfile.ZIP_DEFLATED) as zo:
        for it in zi.infolist():
            data = zi.read(it.filename)
            if it.filename == "main.lua":
                data += (PATCH % {"dir": folder}).encode()
            zo.writestr(it, data)
        zo.writestr("clip_inputs.lua", "return {" + ",\n".join(rows) + "}\n")
    out = APP.parent / folder
    shutil.rmtree(out, ignore_errors=True)
    try:
        shutil.copy2(patched, APP)
        # hidden for its whole life, like the engines (felk.keep_hidden): started with SW_HIDE, and any window it
        # makes later is hidden as it appears (2026-10-08: it popped up while waiting for Dolphin)
        from ..engine.felk import keep_hidden
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        proc = subprocess.Popen([str(MOVERLAY)], cwd=str(MOVERLAY.parent), startupinfo=si)
        keep_hidden(proc)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            raise
    finally:
        shutil.copy2(BACKUP, APP)
        patched.unlink(missing_ok=True)     # 8 MB per render, rebuilt every time (570 of them filled the disk)
        if _md5(APP) != _md5(BACKUP):
            raise RuntimeError(f"could not restore {APP} from {BACKUP}")
    n = len(list(out.glob("f_*.png")))
    if n != len(inputs):
        raise RuntimeError(f"m-overlay wrote {n} of {len(inputs)} frames to {out}")
    return out
