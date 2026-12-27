# -*- coding: utf-8 -*-
"""SPSS 菜单里的“统计侧边栏”：没开就启动，已经开着就把它叫到前面。

由 SPSS 自带的 Python 3.8 运行，只用标准库。不连接 SPSS，不读数据。
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import time

TITLE = "统计侧边栏"
STARTING = 30  # 秒。启动要几秒，这期间再点一次不会开出第二个
SW_RESTORE, SW_SHOWMINNOACTIVE = 9, 7


def find_window():
    """按标题找桌面小窗。浏览器标签页的标题后面还带浏览器名，不会被当成它。"""
    find = ctypes.windll.user32.FindWindowW
    find.argtypes, find.restype = [ctypes.c_wchar_p, ctypes.c_wchar_p], ctypes.c_void_p
    return find(None, TITLE)


def bring_front(hwnd):
    user32, h = ctypes.windll.user32, ctypes.c_void_p(hwnd)
    if user32.IsIconic(h):
        user32.ShowWindow(h, SW_RESTORE)
    user32.SetForegroundWindow(h)


def clean_env(env):
    """SPSS 会给自己的 Python 设 PYTHONHOME 之类的变量，带过去会让侧边栏的 Python 起不来。"""
    return {k: v for k, v in env.items() if not k.upper().startswith("PYTHON") and k.upper() != "VIRTUAL_ENV"}


def start(bat):
    info = subprocess.STARTUPINFO()
    info.dwFlags, info.wShowWindow = subprocess.STARTF_USESHOWWINDOW, SW_SHOWMINNOACTIVE
    # 最外层再套一对引号，路径里有空格、括号、& 时 cmd 才不会拆开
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
