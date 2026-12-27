"""测试用的窗口都开在另一个 Windows 桌面上：用户看不到，也不可能抢走用户的焦点。"""
import ctypes
from ctypes import wintypes

u32 = ctypes.WinDLL("user32", use_last_error=True)
u32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
u32.CreateDesktopW.restype = wintypes.HANDLE
u32.SetThreadDesktop.argtypes = u32.CloseDesktop.argtypes = [wintypes.HANDLE]
_desk = None


def go() -> None:
    """把现在这个线程搬过去。去不了就报错，绝不退回用户的桌面。"""
    global _desk
    _desk = _desk or u32.CreateDesktopW("statside-test", None, None, 0, 0x10000000, None)
    if not _desk or not u32.SetThreadDesktop(_desk):
        raise OSError(f"no separate desktop: {ctypes.get_last_error()}")


def move_terminals(term) -> None:
    """以后开的终端都在那边。"""
    if not hasattr(term.Terminal, "_here"):
        term.Terminal._here = term.Terminal._life

        def life(self, *a):
            try:
                go()
            except OSError as e:
                self.error, self.closed = e, True
                return self.ready.set()
            self._here(*a)
        term.Terminal._life = life
