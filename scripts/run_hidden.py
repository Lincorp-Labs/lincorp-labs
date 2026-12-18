"""Run a command on a separate, never-shown Windows desktop, so nothing it or its children open can appear or take focus
(2026-12-01: renders kept flashing windows that stole focus; m-overlay and Dolphin are hidden by polling
every 50 ms in felk.keep_hidden, which still lets a window show and activate for a moment).

    python scripts/run_hidden.py [--wait] [--log FILE] -- COMMAND [ARGS...]

Every process the command starts inherits the desktop ("melee-hidden", created in WinSta0 on first use), so a whole
queue (e.g. a shell script of clip renders) runs with no window ever reaching the user's desktop. Prints a pid;
--wait blocks until it exits and returns its exit code (without it, a detached pythonw copy does the waiting, which
keeps the desktop alive). --log appends the command's stdout / stderr to FILE.
"""
import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
from pathlib import Path

DESKTOP = "melee-hidden"
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)
GENERIC_ALL = 0x10000000
CREATE_NO_WINDOW = 0x08000000
STARTF_USESTDHANDLES = 0x100


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE),
                ("hStdError", wt.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


def ensure_desktop() -> None:
    h = u32.OpenDesktopW(DESKTOP, 0, False, GENERIC_ALL)
    if not h:
        h = u32.CreateDesktopW(DESKTOP, None, None, 0, GENERIC_ALL, None)
        if not h:
            raise OSError(ctypes.get_last_error(), "CreateDesktopW failed")
    # keep the handle open for this process's life only; the desktop lives while any process uses it


def spawn(argv: list[str], log: str | None = None) -> PROCESS_INFORMATION:
    ensure_desktop()
    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(si)
    si.lpDesktop = f"WinSta0\\{DESKTOP}"
    inherit = False
    if log:
        import msvcrt
        f = open(log, "ab")
        h = msvcrt.get_osfhandle(f.fileno())
        k32.SetHandleInformation(h, 1, 1)               # HANDLE_FLAG_INHERIT
        si.dwFlags |= STARTF_USESTDHANDLES
        si.hStdOutput = si.hStdError = h
        # stdin too: with STARTF_USESTDHANDLES a null stdin is an invalid handle, and a child Python's subprocess.run
        # then fails in GetStdHandle (WinError 6, render_all 2026-12-01)
        nul = open("NUL", "rb")
        hin = msvcrt.get_osfhandle(nul.fileno())
        k32.SetHandleInformation(hin, 1, 1)
        si.hStdInput = hin
        inherit = True
    pi = PROCESS_INFORMATION()
    cmd = subprocess.list2cmdline(argv)
    ok = k32.CreateProcessW(None, ctypes.create_unicode_buffer(cmd), None, None, inherit, CREATE_NO_WINDOW,
                            None, None, ctypes.byref(si), ctypes.byref(pi))
    if not ok:
        raise OSError(ctypes.get_last_error(), f"CreateProcessW failed: {cmd}")
    return pi


def main(argv: list[str]) -> int:
    if "--" not in argv or not argv[argv.index("--") + 1:]:
        print(__doc__)
        return 0 if any(a in ("-h", "--help") for a in argv) else 2
    wait ="--wait" in argv[: argv.index("--")]
    log = argv[argv.index("--log") + 1] if "--log" in argv[: argv.index("--")] else None
    cmd = argv[argv.index("--") + 1:]
    if not wait:
        # The desktop is destroyed once no handle to it is left. If this process exits before the child's first
        # thread attaches, user32 fails to initialise in the child (seen 2026-12-01: "DLL load failed while importing
        # _imaging"). So a no-wait run hands off to a detached, windowless copy of itself that does wait.
        pyw = Path(sys.executable).with_name("pythonw.exe")
        child = [str(pyw if pyw.exists() else sys.executable), str(Path(__file__).resolve()), "--wait"]
        child += (["--log", log] if log else []) + ["--"] + cmd
        p = subprocess.Popen(child, creationflags=0x00000008 | CREATE_NO_WINDOW,     # DETACHED_PROCESS
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(p.pid, flush=True)
        return 0
    pi = spawn(cmd, log)
    print(pi.dwProcessId, flush=True)
    if not wait:
        return 0
    k32.WaitForSingleObject(pi.hProcess, 0xFFFFFFFF)
    code = wt.DWORD()
    k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
    return code.value


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
