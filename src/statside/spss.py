"""Connect to an existing SPSS session through its official bundled scripting API without modifying any SPSS files."""

from __future__ import annotations

import ctypes
import json
import re
import shutil
import subprocess
import tempfile
import threading
from ctypes import wintypes
from pathlib import Path

from . import dock, find
from .lang import L

WORKER = Path(__file__).parent / "worker" / "spss_worker.py"
TIMEOUT = {"snapshot": 60, "run": 180, "learn": 60}
_lock = threading.Lock()

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
dock.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]


# Example data window title: "*Survey.sav [DataSet1] - IBM SPSS Statistics Data Editor". The asterisk indicates unsaved changes.
EDITOR = re.compile(r"^(\*?)(.*?) \[([^\[\]]+)\] - IBM SPSS Statistics.*(数据编辑器|資料編輯器|Data Editor)")
BLANK = re.compile(r"^(无标题|未标题|無標題|未命名|Untitled)\s*\d*$", re.I)


class SpssError(RuntimeError):
    """An SPSS connection error suitable for display to the user."""


class Manual(SpssError):
    """This SPSS installation requires manual file drag-and-drop and syntax copying because automatic connection is unavailable."""


class DataChanged(SpssError):
    """The user added or removed rows or columns in SPSS after the data was read."""


class _Entry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("base", wintypes.LONG),
                ("flags", wintypes.DWORD), ("exe", wintypes.WCHAR * 260)]


_k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_k32.Process32FirstW.argtypes = _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]


def _processes() -> dict[int, tuple[str, int]]:
    """{process_id: (program_name, parent_process_id)}"""
    out, e = {}, _Entry(size=ctypes.sizeof(_Entry))
    snap = _k32.CreateToolhelp32Snapshot(2, 0)
    try:
        more = _k32.Process32FirstW(snap, ctypes.byref(e))
        while more:
            out[e.pid] = (e.exe.lower(), e.parent)
            more = _k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k32.CloseHandle(snap)
    return out


def _has_window(pid: int) -> bool:
    owner, found = wintypes.DWORD(), []

    def visit(hwnd, _):
        dock.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and dock.user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    dock.user32.EnumWindows(dock.ENUM(visit), 0)
    return bool(found)


def version(home: Path) -> tuple[int, ...]:
    """Return the version from stats.exe or an empty string if unavailable."""
    v, exe, size = ctypes.WinDLL("version"), str(home / "stats.exe"), wintypes.DWORD()
    n = v.GetFileVersionInfoSizeW(exe, ctypes.byref(size))
    buf, at = ctypes.create_string_buffer(n or 1), ctypes.POINTER(wintypes.DWORD)()
    if not n or not v.GetFileVersionInfoW(exe, 0, n, buf) or not v.VerQueryValueW(buf, "\\", ctypes.byref(at), ctypes.byref(size)):
        return ()
    return at[2] >> 16, at[2] & 0xFFFF, at[3] >> 16, at[3] & 0xFFFF


def launcher(home: Path) -> Path | None:
    """Locate the Python 3 interpreter bundled with SPSS since version 24."""
    return next((x for x in (home / "statisticspython3.bat", home / "bin" / "statisticspython3.bat") if x.exists()), None)


def shut_out(home: Path) -> bool:
    """SPSS 29 through 31.0.1 must launch the helper internally because external connections start a hidden SPSS instance."""
    return (29,) <= version(home) < (31, 0, 2)


def installed() -> list[Path]:
    """List SPSS installations newest first. Query Windows, then check common locations on each drive."""
    import winreg
    out = []
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0, winreg.KEY_READ | view) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                            if "SPSS Statistics" in winreg.QueryValueEx(k, "DisplayName")[0]:
                                out.append(Path(winreg.QueryValueEx(k, "InstallLocation")[0]))
                    except OSError:
                        pass
        except OSError:
            pass
    for d in find.drives():
        for root in ("Program Files", "Program Files (x86)", "."):
            out += [x.parent for x in (Path(d) / root / "IBM").glob("SPSS*/**/stats.exe")]
    return sorted({x for x in out if (x / "stats.exe").is_file()}, key=version, reverse=True)


_manual: set[Path] = set()  # Skip installations already confirmed to lack automatic connection support.


def manual() -> bool:
    return bool(_manual) and home() in _manual


def _exe(hwnd: int) -> Path | None:
    pid = wintypes.DWORD()
    dock.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = _k32.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return None
    try:
        buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return Path(buf.value) if _k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else None
    finally:
        _k32.CloseHandle(handle)


def active() -> dict | None:
    """Identify the user's current dataset from window titles alone. This avoids connecting to SPSS on frequent checks."""
    if manual():
        return None
    for hwnd in dock.find_windows(EDITOR):
        star, file, name = EDITOR.search(dock.title(hwnd)).groups()[:3]
        if not star and BLANK.match(file):  # Empty sheet shown at SPSS startup
            continue
        return {"file": file, "name": name}
    return None


def home() -> Path | None:
    """Return the running SPSS installation directory or None if SPSS is closed."""
    for hwnd in dock.find_windows(re.compile(dock.DEFAULT_TARGET)):
        exe = _exe(hwnd)
        if exe and exe.name.lower() == "stats.exe":
            return exe.parent
    return None


def _manual_hint() -> str:
    return L("请把数据存成 .sav 拖到这里，分析时复制语法到 SPSS 里运行。",
             "Save your data as a .sav file, drag it here, then copy the analysis syntax into SPSS to run it.")


def _guard_connection(where: Path, before: dict, folder: Path) -> None:
    """Report only hidden instances launched directly by this connection helper. Never use the process list to decide which session to close."""
    try:
        worker = int((folder / "worker.pid").read_text(encoding="ascii"))
    except (OSError, ValueError):
        return
    if worker > 0 and any(exe == "stats.exe" and parent == worker and pid not in before and not _has_window(pid)
                          for pid, (exe, parent) in _processes().items()):
        _manual.add(where)
        raise Manual(L("连接助手另开了一个后台 SPSS，已停止自动连接。", "The helper started a background SPSS session. Automatic connection stopped. ") + _manual_hint())


def _stop_launcher(launcher: subprocess.Popen) -> None:
    """On timeout, stop only our cmd process using the handle saved at creation. Leave all SPSS sessions running."""
    if launcher.poll() is None:
        launcher.terminate()
        launcher.wait(5)


def _call(req: dict, folder: Path) -> dict:
    where = home()
    if not where:
        raise SpssError(L("没有找到打开的 SPSS。请先打开 SPSS 和数据。", "No open SPSS was found. Please open SPSS and your data first."))
    if where in _manual:
        raise Manual(_manual_hint())
    bat = launcher(where)
    if not bat:
        _manual.add(where)
        raise Manual(L("这个 SPSS 没有装 Python 组件，连不上。", "This SPSS has no Python component, so I cannot connect. ") + _manual_hint())
    before = _processes()
    # Copy the script to a temporary directory and launch it by its short name. The install path may be long or contain spaces,
    # and the local spss.py would shadow the spss module bundled with SPSS.
    shutil.copyfile(WORKER, folder / "worker.py")
    request, reply = folder / "request.json", folder / "reply.json"
    request.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")
    p = subprocess.Popen(f'cmd.exe /d /s /c ""{bat}" worker.py --managed request.json reply.json"', cwd=folder, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        p.wait(TIMEOUT[req["op"]])
    except subprocess.TimeoutExpired:
        _stop_launcher(p)
        _guard_connection(where, before, folder)
        raise SpssError(L("SPSS 太久没有回应。请看看 SPSS 里是不是有对话框没关。", "SPSS has not responded for a long time. Is a dialog box still open?")) from None
    _guard_connection(where, before, folder)
    if not reply.exists():
        raise SpssError(L("连不上 SPSS。请关掉 SPSS 里打开的对话框再试。", "I cannot connect to SPSS. Close any open dialog box in SPSS and try again."))
    out = json.loads(reply.read_text(encoding="utf-8"))
    if "error" in out:
        raise SpssError(L(f"SPSS 没有完成操作（{out['error'][:200]}）。", f"SPSS did not finish the operation ({out['error'][:200]})."))
    return out


def read_active(name: str = "") -> tuple[dict, bytes]:
    """Return the identity of the active or specified dataset and a .sav copy. Delete the copy after reading it."""
    with _lock, tempfile.TemporaryDirectory(prefix="statside-", ignore_cleanup_errors=True) as d:
        f = Path(d) / "data.sav"
        out = _call({"op": "snapshot", "file": f.as_posix(), "name": name}, Path(d))
        if not out["variables"] or not out["cases"]:
            raise SpssError(L("SPSS 里还没有数据。请先在 SPSS 里打开问卷。", "There is no data in SPSS yet. Please open your questionnaire data first."))
        if not out.get("done"):
            raise SpssError(L("没能读到 SPSS 里的数据，请再试一次。", "I could not read the data in SPSS. Please try again."))
        return out, f.read_bytes()


def run(syntax: str, link: dict) -> bytes:
    """Run in the user's visible SPSS session and return OMS output. link identifies the dataset at read time. Update its dimensions after execution."""
    with _lock, tempfile.TemporaryDirectory(prefix="statside-", ignore_cleanup_errors=True) as d:
        f = Path(d) / "result.xml"
        out = _call({"op": "run", "file": f.as_posix(), "syntax": syntax, **link}, Path(d))
        if out.get("gone"):
            raise SpssError(L("SPSS 里找不到刚才读取的那份数据，可能已经关掉或另存了。请点“换数据”重新读取。", "The data I read is no longer in SPSS. It may have been closed or saved under another name. Please read it again."))
        if out.get("changed"):
            raise DataChanged(L("SPSS 里的数据增减了行或列，请重新读取，再运行。", "Rows or columns in the SPSS data have changed. Please read it again, then run."))
        link.update({k: out[k] for k in ("cases", "variables") if k in out})
        if not out.get("done"):
            raise SpssError(L("SPSS 运行了，但没有交回结果。请看 SPSS 的输出窗口。", "SPSS ran but returned no result. Please look at the Output Viewer."))
        return f.read_bytes()
