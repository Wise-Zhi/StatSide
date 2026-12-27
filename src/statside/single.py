"""Use a Windows mutex to allow only one assistant instance. Wait for the old window to close and leave unresponsive processes running."""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from pathlib import Path

NAME = "statside-desk"
WAIT, EVERY = 8.0, 5.0  # Maximum wait and heartbeat interval in seconds
K = ctypes.WinDLL("kernel32", use_last_error=True)
K.CreateMutexW.restype = wintypes.HANDLE
K.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
K.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]


class Only:
    def __init__(self, home: Path, name: str = NAME):
        self.file, self.last = home / "alive", 0.0
        self.lock = K.CreateMutexW(None, False, name)

    def _mine(self, seconds: float) -> bool:
        return K.WaitForSingleObject(self.lock, int(seconds * 1000)) in (0, 0x80)  # 0x80 indicates that the previous owner exited without releasing the mutex.

    def take(self, wait: float = WAIT) -> bool:
        """Take over only after acquiring the mutex. A heartbeat timeout does not prove the previous process exited."""
        return self._mine(wait)

    def turn(self, there, wait: float = WAIT) -> bool:
        """Check while waiting and exit immediately if the existing window is healthy. Otherwise the waiting instance would reopen it as soon as the user closed it."""
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if self._mine(0.2):
                return True
            if there() and self.well():
                return False
        return self.take(0)

    def well(self, within: float = 3 * EVERY) -> bool:
        """Check whether the previous instance sent a recent heartbeat."""
        b = self._beat()
        return bool(b) and time.time() - b[1] < within

    def beat(self) -> None:
        """Record a heartbeat. Continue operating if the write fails."""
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
