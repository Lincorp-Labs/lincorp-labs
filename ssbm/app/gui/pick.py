"""A file or folder dialog, run as a child process of the GUI's server and answered on its standard output.

    python -m ssbm.app.gui.pick iso | zip | slp | folder | replays     ->  {"path": "C:/..."}  or  {"path": null}

The server itself opens no window and needs no window toolkit: on Windows this uses the system's own dialogs through
ctypes (GetOpenFileNameW, SHBrowseForFolderW); elsewhere it tries tkinter, loaded only then. The file is only named
here, never opened. SSBM_GUI_PICK=PATH answers with that path and shows nothing, SSBM_GUI_PICK=none answers "no file"
(tests: a server started with test=True sets it, so no dialog can open from one).
"""
from __future__ import annotations

import json
import os
import sys

KINDS = {
    "iso": ("Your Melee Disc Image", [("Disc images (*.iso, *.gcm, *.ciso)", "*.iso;*.gcm;*.ciso"), ("All files", "*.*")]),
    "zip": ("A Zip Of Replays", [("Zip archives (*.zip)", "*.zip"), ("All files", "*.*")]),
    "slp": ("A Slippi Replay", [("Slippi replays (*.slp)", "*.slp"), ("All files", "*.*")]),
    "folder": ("A Folder", None),
    "replays": ("Your Replay Folder", None),
}


def _owner():
    """An invisible always-on-top window to own the dialog, so it opens above the browser."""
    import ctypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.CreateWindowExW.restype = ctypes.c_void_p
    u.CreateWindowExW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32] + [ctypes.c_int] * 4 \
        + [ctypes.c_void_p] * 4
    hwnd = u.CreateWindowExW(0x00000008 | 0x00000080, "STATIC", "", 0x80000000, 0, 0, 0, 0, None, None, None, None)
    if hwnd:
        u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        u.SetForegroundWindow(hwnd)
    return hwnd


def _open_file(title: str, filters: list[tuple[str, str]]) -> str | None:
    import ctypes
    import ctypes.wintypes as wt

    class OFN(ctypes.Structure):
        _fields_ = [("lStructSize", wt.DWORD), ("hwndOwner", ctypes.c_void_p), ("hInstance", ctypes.c_void_p),
                    ("lpstrFilter", ctypes.c_void_p), ("lpstrCustomFilter", ctypes.c_void_p), ("nMaxCustFilter", wt.DWORD),
                    ("nFilterIndex", wt.DWORD), ("lpstrFile", ctypes.c_void_p), ("nMaxFile", wt.DWORD),
                    ("lpstrFileTitle", ctypes.c_void_p), ("nMaxFileTitle", wt.DWORD), ("lpstrInitialDir", ctypes.c_wchar_p),
                    ("lpstrTitle", ctypes.c_wchar_p), ("Flags", wt.DWORD), ("nFileOffset", wt.WORD),
                    ("nFileExtension", wt.WORD), ("lpstrDefExt", ctypes.c_wchar_p), ("lCustData", ctypes.c_void_p),
                    ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", ctypes.c_wchar_p), ("pvReserved", ctypes.c_void_p),
                    ("dwReserved", wt.DWORD), ("FlagsEx", wt.DWORD)]
    flt = ctypes.create_unicode_buffer("".join(f"{a}\0{b}\0" for a, b in filters) + "\0")
    buf = ctypes.create_unicode_buffer(32768)
    ofn = OFN()
    ofn.lStructSize = ctypes.sizeof(OFN)
    ofn.hwndOwner = _owner()
    ofn.lpstrFilter = ctypes.addressof(flt)
    ofn.lpstrFile = ctypes.addressof(buf)
    ofn.nMaxFile = len(buf)
    ofn.lpstrTitle = title
    ofn.Flags = 0x00080000 | 0x00001000 | 0x00000800 | 0x00000004 | 0x00000008     # explorer, file and path must
    #                                                             exist, no read-only box, keep the working directory
    dlg = ctypes.WinDLL("comdlg32", use_last_error=True)
    dlg.GetOpenFileNameW.argtypes = [ctypes.POINTER(OFN)]
    return buf.value if dlg.GetOpenFileNameW(ctypes.byref(ofn)) and buf.value else None


def _open_folder(title: str) -> str | None:
    import ctypes
    import ctypes.wintypes as wt

    class BROWSEINFO(ctypes.Structure):
        _fields_ = [("hwndOwner", ctypes.c_void_p), ("pidlRoot", ctypes.c_void_p), ("pszDisplayName", ctypes.c_void_p),
                    ("lpszTitle", ctypes.c_wchar_p), ("ulFlags", wt.UINT), ("lpfn", ctypes.c_void_p),
                    ("lParam", ctypes.c_void_p), ("iImage", ctypes.c_int)]
    ole, shell = ctypes.WinDLL("ole32"), ctypes.WinDLL("shell32", use_last_error=True)
    ole.CoInitialize(None)
    name = ctypes.create_unicode_buffer(260)
    bi = BROWSEINFO()
    bi.hwndOwner = _owner()
    bi.pszDisplayName = ctypes.addressof(name)
    bi.lpszTitle = title
    bi.ulFlags = 0x0001 | 0x0040 | 0x0200          # file system folders only, the newer dialog, no New Folder button
    shell.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BROWSEINFO)]
    shell.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    pidl = shell.SHBrowseForFolderW(ctypes.byref(bi))
    if not pidl:
        return None
    path = ctypes.create_unicode_buffer(32768)
    ok = shell.SHGetPathFromIDListW(pidl, path)
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoTaskMemFree(pidl)
    return path.value if ok and path.value else None


def _tk(kind: str, title: str, filters) -> str | None:
    from importlib import import_module  # by name: only where there is no system dialog to call, and the .exe's
    tkinter = import_module("tkinter")   # build (which bundles what the code imports) must not pick up Tcl/Tk
    filedialog = import_module("tkinter.filedialog")
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        if filters is None:
            return filedialog.askdirectory(title=title) or None
        return filedialog.askopenfilename(title=title, filetypes=[(a, b.replace(";", " ")) for a, b in filters]) or None
    finally:
        root.destroy()


def pick(kind: str) -> str | None:
    title, filters = KINDS[kind]
    forced = os.environ.get("SSBM_GUI_PICK")
    if forced:
        return None if forced == "none" else forced
    if os.name == "nt":
        return _open_folder(title) if filters is None else _open_file(title, filters)
    return _tk(kind, title, filters)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in KINDS:
        print(__doc__)
        return 2
    try:
        path = pick(argv[0])
    except Exception as e:  # noqa: BLE001 - the page then asks for the path as text
        print(json.dumps({"path": None, "error": f"{type(e).__name__}: {e}"}))
        return 1
    print(json.dumps({"path": path.replace("\\", "/") if path else None}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
