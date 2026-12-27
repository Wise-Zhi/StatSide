import sys

import pytest

if sys.platform != "win32":
    pytest.skip("只支持 Windows", allow_module_level=True)

from statside.dock import Rect, make_room, place

WORK = Rect(0, 0, 1920, 1040)


def test_right_then_left_then_overlay():
    assert place(Rect(100, 50, 1400, 900), WORK, 400) == Rect(1400, 50, 1800, 900)
    assert place(Rect(500, 50, 1900, 900), WORK, 400) == Rect(100, 50, 500, 900)
    assert place(Rect(0, 0, 1920, 1040), WORK, 400) == Rect(1520, 0, 1920, 1040)


def test_stays_on_screen():
    for t in [Rect(-3000, -500, -2000, 0), Rect(1800, 900, 2600, 1500), Rect(100, 1000, 500, 1030), Rect(0, 0, 5000, 5000)]:
        r = place(t, WORK, 400, 720)
        assert r.left >= 0 and r.right <= 1920 and r.top >= 0 and r.bottom <= 1040 and r.bottom - r.top >= 720


def test_second_monitor_with_negative_coordinates():
    assert place(Rect(-1900, 10, -800, 900), Rect(-1920, 0, 0, 1040), 400) == Rect(-800, 10, -400, 900)


def test_moves_to_the_other_spss_window_when_one_is_minimized(monkeypatch):
    from types import SimpleNamespace
    from statside import dock
    minimized = {10}
    monkeypatch.setattr(dock, "user32", SimpleNamespace(
        GetForegroundWindow=lambda: 99, IsWindow=lambda h: True, IsWindowVisible=lambda h: True, IsIconic=lambda h: h in minimized))
    monkeypatch.setattr(dock, "title", lambda h: "记事本")
    monkeypatch.setattr(dock, "find_windows", lambda *_: [10, 20])
    d = dock.Dock(1)
    d.target = 10
    assert d._pick() == 20
    # Windows may still report a newly minimized window as foreground. Avoid switching back to it.
    monkeypatch.setattr(dock.user32, "GetForegroundWindow", lambda: 10)
    monkeypatch.setattr(dock, "title", lambda h: "a.sav [数据集1] - IBM SPSS Statistics 数据编辑器")
    d.target = 20
    assert d._pick() == 20
    minimized.add(20)
    d.target, d._last_scan = 20, 0
    assert d._pick() == 20  # Stay attached to the original window and minimize with it only when all windows are minimized.


@pytest.mark.parametrize("title, yes", [
    ("*脏 数据.sav [数据集1] - IBM SPSS Statistics 数据编辑器", True), ("*输出1 [文档1] - IBM SPSS Statistics 查看器", True),
    ("Untitled1 [DataSet0] - IBM SPSS Statistics Data Editor", True), ("IBM SPSS Statistics 27", False), ("IBM SPSS Statistics", False)])
def test_message_boxes_are_not_targets(title, yes):
    import re
    from statside.dock import DEFAULT_TARGET
    assert bool(re.search(DEFAULT_TARGET, title)) is yes


@pytest.mark.parametrize("target, fill, want", [
    (Rect(0, 0, 1920, 1040), True, Rect(0, 0, 1520, 1040)),        # Maximized window fills the remaining space.
    (Rect(200, 50, 1700, 900), False, Rect(20, 50, 1520, 900)),    # Move without narrowing.
    (Rect(50, 50, 1900, 900), False, Rect(0, 50, 1520, 900)),      # Too wide. Move first, then narrow.
    (Rect(100, 50, 1400, 900), False, None),                       # There is already room on the right.
    (Rect(500, 50, 1900, 900), False, None)])                      # There is room on the left.
def test_spss_makes_room(target, fill, want):
    got = make_room(target, WORK, 400, 700, fill)
    assert got == want
    if got:  # After adjustment, the sidebar fits flush against the right edge without overlapping.
        assert place(got, WORK, 400).left >= got.right


def test_narrow_screen_is_left_alone():
    assert make_room(Rect(0, 0, 1024, 700), Rect(0, 0, 1024, 700), 400, 700, True) is None
