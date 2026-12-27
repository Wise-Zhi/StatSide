"""Keep the sidebar beside the SPSS window using only window queries and moves."""

from __future__ import annotations

import ctypes
import re
import threading
import time
from ctypes import wintypes
from typing import NamedTuple

DEFAULT_TARGET = r" - IBM SPSS Statistics"  # Data and output titles start with "filename - IBM SPSS Statistics ...". Dialog titles omit the filename prefix.
MIN_SIZE = (340, 480)  # Minimum sidebar width and height in pixels at 100% scaling

SW_HIDE, SW_MAXIMIZE, SW_SHOWNOACTIVATE = 0, 3, 4
SPSS_LEAST = 700  # Minimum width reserved for SPSS in pixels at 100% scaling
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_ASYNC = 0x1, 0x2, 0x4, 0x10, 0x4000
GW_HWNDPREV = 3
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14


class Rect(NamedTuple):
    left: int
    top: int
    right: int
    bottom: int


def place(target: Rect, work: Rect, width: int, min_height: int = MIN_SIZE[1]) -> Rect:
    """Dock on the right if possible, then try the left. If neither fits (e.g., SPSS is maximized), overlay the inside right edge."""
    if work.right - target.right >= width:
        left = max(target.right, work.left)
    elif target.left - work.left >= width:
        left = min(target.left, work.right) - width
    else:
        left = min(target.right, work.right) - width
    left = max(work.left, left)
    height = min(max(min(target.bottom, work.bottom) - max(target.top, work.top), min_height), work.bottom - work.top)
    top = min(max(target.top, work.top), work.bottom - height)
    return Rect(left, top, left + width, top + height)


def make_room(target: Rect, work: Rect, width: int, least: int, fill: bool = False) -> Rect | None:
    """Compute SPSS bounds when neither side fits the sidebar. Move first and narrow only if needed. For maximized windows, fill uses all remaining space.
    Return None if the sidebar already fits or shrinking SPSS would make it unusable.
    """
    free = work.right - work.left - width
    if free < least:
        return None
    if fill:
        return Rect(work.left, work.top, work.left + free, work.bottom)
    if work.right - target.right >= width or target.left - work.left >= width:
        return None
    w = min(target.right - target.left, free)
    left = max(work.left, min(target.left, work.left + free - w))
    return Rect(left, target.top, left + w, target.bottom)


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [ENUM, wintypes.LPARAM]
for _f in ("IsWindow", "IsWindowVisible", "IsIconic", "IsZoomed", "GetDpiForWindow"):
    getattr(user32, _f).argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindow.argtypes, user32.GetWindow.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
user32.ShowWindow.argtypes = user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
user32.MonitorFromWindow.argtypes, user32.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


def use_real_pixels() -> None:
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        user32.SetProcessDPIAware()


def outer_rect(hwnd: int) -> Rect:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return Rect(r.left, r.top, r.right, r.bottom)


def visible_rect(hwnd: int) -> Rect:
    """Exclude the invisible Windows border."""
    r = wintypes.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)):
        return outer_rect(hwnd)
    return Rect(r.left, r.top, r.right, r.bottom)


def work_area(hwnd: int) -> Rect:
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))
    w = info.rcWork
    return Rect(w.left, w.top, w.right, w.bottom)


def move(hwnd: int, want: Rect, flags: int = 0) -> None:
    """Position by visible edges, compensating for the invisible border."""
    now, outer = visible_rect(hwnd), outer_rect(hwnd)
    user32.SetWindowPos(
        hwnd, None, want.left - (now.left - outer.left), want.top - (now.top - outer.top),
        (want.right - want.left) + (outer.right - outer.left) - (now.right - now.left),
        (want.bottom - want.top) + (outer.bottom - outer.top) - (now.bottom - now.top),
        SWP_NOZORDER | SWP_NOACTIVATE | flags)


def min_height(hwnd: int) -> int:
    return MIN_SIZE[1] * (user32.GetDpiForWindow(hwnd) or 96) // 96


def title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def find_windows(pattern: re.Pattern, skip: int = 0) -> list[int]:
    """Search from the top of the Z-order so the most recently used SPSS window comes first."""
    found: list[int] = []

    def visit(hwnd, _):
        if hwnd != skip and user32.IsWindowVisible(hwnd) and pattern.search(title(hwnd)):
            cloaked = wintypes.DWORD()
            dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
            if not cloaked.value:
                found.append(hwnd)
        return True

    user32.EnumWindows(ENUM(visit), 0)
    return found


class Dock:
    def __init__(self, side: int, pattern: str = DEFAULT_TARGET, interval: float = 0.03):
        self.side, self.pattern, self.interval = side, re.compile(pattern), interval
        self.on = True
        self.target: int | None = None
        self._placed: Rect | None = None
        self._hidden = False
        self._last_scan = 0.0
        self._before: dict[int, Rect | None] = {}  # Original bounds, or None if originally maximized
        self._after: dict[int, Rect] = {}  # Adjusted bounds. Skip restoration if the user moved the window afterward.
        self._asked = None
        self._stop = threading.Event()

    def status(self) -> dict:
        return {"on": self.on, "attached": bool(self.target)}

    def enable(self, on: bool) -> None:
        self._placed = None
        self.on = on

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self.give_back()

    def _squeeze(self, width: int) -> None:
        """Make room for the sidebar without covering tables. Send the request asynchronously so a busy SPSS cannot block the sidebar."""
        h = self.target
        if user32.GetAsyncKeyState(1) < 0:  # The user is dragging the window.
            return
        zoomed, rect = bool(user32.IsZoomed(h)), visible_rect(h)
        if self._asked == (h, zoomed, rect):  # The previous request is still pending or SPSS refused to shrink.
            return
        fill = zoomed or (h in self._before and self._before[h] is None and h not in self._after)
        want = make_room(rect, work_area(h), width, SPSS_LEAST * (user32.GetDpiForWindow(h) or 96) // 96, fill)
        if not want:
            return
        self._asked = (h, zoomed, rect)
        if zoomed:  # Restore maximized windows before resizing. Position them on the next pass.
            self._before[h] = None
            self._after.pop(h, None)
            user32.ShowWindowAsync(h, SW_SHOWNOACTIVATE)
            return
        self._before.setdefault(h, rect)
        self._after[h] = want
        move(h, want, SWP_ASYNC)

    def give_back(self) -> None:
        """Restore the original SPSS window state when the sidebar closes or collapses."""
        for h, old in self._before.items():
            new = self._after.get(h)
            if not new or not user32.IsWindow(h) or user32.IsIconic(h) or user32.IsZoomed(h):
                continue
            if max(abs(a - b) for a, b in zip(visible_rect(h), new)) > 2:
                continue
            if old is None:
                user32.ShowWindowAsync(h, SW_MAXIMIZE)
            else:
                move(h, old, SWP_ASYNC)
        self._before.clear()
        self._after.clear()
        self._asked = None

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            if not user32.IsWindow(self.side):
                return
            self.tick()

    def _show(self) -> None:
        if self._hidden:
            user32.ShowWindow(self.side, SW_SHOWNOACTIVATE)
            self._hidden = False

    def _pick(self) -> int | None:
        front = user32.GetForegroundWindow()
        if front and front not in (self.side, self.target) and not user32.IsIconic(front) and self.pattern.search(title(front)):
            return front
        alive = self.target if self.target and user32.IsWindow(self.target) and user32.IsWindowVisible(self.target) else None
        if alive and not user32.IsIconic(alive):
            return alive
        if time.monotonic() - self._last_scan < 0.5:
            return alive
        self._last_scan = time.monotonic()
        # SPSS has separate data and output windows. If the docked window is minimized, switch to the other visible window.
        windows = find_windows(self.pattern, self.side)
        return next((w for w in windows if not user32.IsIconic(w)), alive or (windows[0] if windows else None))

    def tick(self) -> None:
        self.target = self._pick()
        if not self.on or not self.target:
            self._show()
            self._placed = None
            return
        if user32.IsIconic(self.target):
            if not self._hidden:
                user32.ShowWindow(self.side, SW_HIDE)
                self._hidden = True
            return
        self._show()
        if user32.IsIconic(self.side):  # The user minimized the sidebar.
            self._placed = None
            self.give_back()
            return
        now = visible_rect(self.side)
        if self._placed and max(abs(a - b) for a, b in zip(now[:2], self._placed[:2])) > 24:
            self.enable(False)  # Stop docking if the user dragged the sidebar away.
            return
        self._squeeze(now.right - now.left)
        want = place(visible_rect(self.target), work_area(self.target), now.right - now.left, min_height(self.side))
        if want != self._placed:
            move(self.side, want)
            self._placed = want
        if user32.GetForegroundWindow() == self.target and user32.GetWindow(self.target, GW_HWNDPREV) != self.side:
            user32.SetWindowPos(self.side, user32.GetWindow(self.target, GW_HWNDPREV), 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
