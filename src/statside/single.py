"""用 Windows 互斥量保证只开一个助手。等待旧窗口退出，保留未响应的进程。"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from pathlib import Path

NAME = "statside-desk"
WAIT, EVERY = 8.0, 5.0  # 最长等待时间和心跳间隔，单位为秒
K = ctypes.WinDLL("kernel32", use_last_error=True)
K.CreateMutexW.restype = wintypes.HANDLE
K.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
K.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]


class Only:
    def __init__(self, home: Path, name: str = NAME):
        self.file, self.last = home / "alive", 0.0
        self.lock = K.CreateMutexW(None, False, name)

    def _mine(self, seconds: float) -> bool:
        return K.WaitForSingleObject(self.lock, int(seconds * 1000)) in (0, 0x80)  # 0x80：旧的没打招呼就没了

    def take(self, wait: float = WAIT) -> bool:
        """只有取得互斥量才能接手。心跳超时不能证明原进程已退出。"""
        return self._mine(wait)

    def turn(self, there, wait: float = WAIT) -> bool:
        """边等边看：旧的窗口好好地开着就马上算了，不然用户一关窗，等着的这个又冒出来。"""
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if self._mine(0.2):
                return True
            if there() and self.well():
                return False
        return self.take(0)

    def well(self, within: float = 3 * EVERY) -> bool:
        """旧的刚刚还报过平安。"""
        b = self._beat()
        return bool(b) and time.time() - b[1] < within

    def beat(self) -> None:
        """报个平安。写不了也不耽误用。"""
        if time.monotonic() - self.last > EVERY:
            self.last = time.monotonic()
            try:
                self.file.parent.mkdir(parents=True, exist_ok=True)
                self.file.write_text(str(os.getpid()), encoding="ascii")
            except OSError:
                pass

    def _beat(self) -> tuple[int, float] | None:
        try:
            return int(self.file.read_text(encoding="ascii")), self.file.stat().st_mtime
        except (OSError, ValueError):
            return None

    def leave(self) -> None:
        try:
            self.file.unlink(missing_ok=True)
        except OSError:
            pass
