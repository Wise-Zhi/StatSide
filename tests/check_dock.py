"""Test docking with real windows. Launch a mock SPSS window and the sidebar, then check sidebar placement after moving, minimizing, and maximizing the window. Opens visible windows for about 20 seconds."""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

from statside import dock

dock.use_real_pixels()
HERE = Path(__file__).parent
env = {k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"}
FAKE = r"IBM SPSS Statistics 数据编辑器（模拟窗口）"
fake = subprocess.Popen([sys.executable, str(HERE / "fake_spss.py")])
side = subprocess.Popen([sys.executable, "-X", "utf8", "-m", "statside.app", "--target", FAKE], env=env)
u, ok = dock.user32, True


def wait(pattern):
    for _ in range(150):
        found = dock.find_windows(re.compile(pattern))
        if found:
            return found[0]
        time.sleep(0.1)
    raise SystemExit(f"没等到窗口：{pattern}")


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print("通过" if cond else "失败", name, extra)


def glued():
    t, s = dock.visible_rect(f), dock.visible_rect(w)
    want = dock.place(t, dock.work_area(f), s.right - s.left, dock.min_height(w))
    return max(abs(a - b) for a, b in zip(s, want)) <= 12, f"SPSS={tuple(t)} 侧边栏={tuple(s)}"


try:
    f, w = wait(FAKE), wait("^统计侧边栏$")
    time.sleep(2)
    check("启动后吸附", *glued())
    for x, y, cx, cy in [(60, 40, 800, 600), (300, 120, 700, 560)]:
        u.SetWindowPos(f, None, x, y, cx, cy, dock.SWP_NOZORDER | dock.SWP_NOACTIVATE)
        time.sleep(0.4)
        check("移动和缩放后跟随", *glued())
    u.ShowWindow(f, 6)
    time.sleep(0.6)
    check("SPSS 最小化时收起", not u.IsWindowVisible(w))
    u.ShowWindow(f, 9)
    time.sleep(0.8)
    check("还原后回来", u.IsWindowVisible(w) and glued()[0])
    u.ShowWindow(f, 3)
    time.sleep(1.2)
    t, s, work = dock.visible_rect(f), dock.visible_rect(w), dock.work_area(f)
    check("SPSS 最大化时让出右边一栏", glued()[0] and abs(t.right - s.left) <= 2 and abs(s.right - work.right) <= 2 and abs(t.left - work.left) <= 2, f"{tuple(t)} {tuple(s)}")
    u.PostMessageW(w, 0x10, 0, 0)  # The user clicks the sidebar's close button.
    time.sleep(1)
    check("关掉侧边栏后 SPSS 恢复最大化", u.IsZoomed(f))
    side.wait(10)
    side = subprocess.Popen([sys.executable, "-X", "utf8", "-m", "statside.app", "--target", FAKE], env=env)
    w = wait("^统计侧边栏$")
    time.sleep(2)
    check("再打开又让出来", glued()[0] and not u.IsZoomed(f), glued()[1])
    u.ShowWindow(f, 9)
    time.sleep(0.6)
    r = dock.outer_rect(w)
    u.SetWindowPos(w, None, r.left - 200, r.top + 60, 0, 0, dock.SWP_NOSIZE | dock.SWP_NOZORDER | dock.SWP_NOACTIVATE)
    time.sleep(0.4)
    moved = dock.outer_rect(w)
    u.SetWindowPos(f, None, 100, 60, 800, 600, dock.SWP_NOZORDER | dock.SWP_NOACTIVATE)
    time.sleep(0.4)
    check("用户拖走后不再抢回", dock.outer_rect(w) == moved)
    fake.terminate()
    time.sleep(0.8)
    check("SPSS 关闭后侧边栏还在", side.poll() is None and u.IsWindowVisible(w))
finally:
    fake.terminate()
    side.terminate()
print("全部通过" if ok else "有失败")
sys.exit(not ok)
