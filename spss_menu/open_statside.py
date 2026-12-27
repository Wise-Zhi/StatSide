# -*- coding: utf-8 -*-
"""SPSS menu command to launch the sidebar or bring it to the foreground if already running.

Use only the standard library under Python 3.8 bundled with SPSS. Do not connect to SPSS or read data.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import time

TITLE = "统计侧边栏"
STARTING = 30  # Seconds to suppress duplicate launches while the sidebar starts.
SW_RESTORE, SW_SHOWMINNOACTIVE = 9, 7


def find_window():
    """Find the desktop window by title. Browser tabs also include the browser name, so they do not match."""
    find = ctypes.windll.user32.FindWindowW
    find.argtypes, find.restype = [ctypes.c_wchar_p, ctypes.c_wchar_p], ctypes.c_void_p
    return find(None, TITLE)


def bring_front(hwnd):
    user32, h = ctypes.windll.user32, ctypes.c_void_p(hwnd)
    if user32.IsIconic(h):
        user32.ShowWindow(h, SW_RESTORE)
    user32.SetForegroundWindow(h)


def clean_env(env):
    """SPSS sets variables such as PYTHONHOME for its own interpreter. Inheriting them can prevent the sidebar's Python from starting."""
    return {k: v for k, v in env.items() if not k.upper().startswith("PYTHON") and k.upper() != "VIRTUAL_ENV"}


def start(bat):
    info = subprocess.STARTUPINFO()
    info.dwFlags, info.wShowWindow = subprocess.STARTF_USESHOWWINDOW, SW_SHOWMINNOACTIVE
    # Add outer quotes so cmd keeps paths containing spaces, parentheses, or & intact.
    env = clean_env(os.environ)
    env["STATSIDE_SIDEBAR"] = "1"
    return subprocess.Popen('cmd.exe /d /s /c ""%s""' % bat, startupinfo=info, env=env,
                            creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)


def main(here, marker=os.path.join(tempfile.gettempdir(), "statside-starting")):
    hwnd = find_window()
    if hwnd:
        bring_front(hwnd)
        return "front"
    bat = os.path.join(os.path.dirname(here), "start.bat")
    if not os.path.isfile(bat):
        ctypes.windll.user32.MessageBoxW(None, "找不到侧边栏的启动文件：\n%s\n\n文件夹挪过地方的话，请在菜单编辑器里重新选一次。" % bat, TITLE, 0x30)
        return "missing"
    try:
        if 0 <= time.time() - os.path.getmtime(marker) < STARTING:
            return "starting"
    except OSError:
        pass
    with open(marker, "w"):
        pass
    start(bat)
    return "started"


if __name__ == "__main__":
    main(os.path.dirname(os.path.abspath(globals().get("__file__") or sys.argv[0])))
