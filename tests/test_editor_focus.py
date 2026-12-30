"""Focus, input races and the native SPSS 27 Syntax Editor outline."""

import pytest

from statside import desk, editor_menu, editor_outline
from test_desk import ask, me, my_files  # noqa: F401
from test_editor_keyboard import arrow, unconfirmed  # noqa: F401


@pytest.fixture
def pane(monkeypatch):
    """One Java window with two panes. Log posted events without touching Windows."""
    window = desk.Window()
    sent = []
    monkeypatch.setattr(window, "_find", lambda: 123)
    monkeypatch.setattr(window, "_where", lambda: "ours")
    monkeypatch.setattr(window, "composing", lambda: False)
    monkeypatch.setattr(window, "_down", lambda key: 0)
    monkeypatch.setattr(window, "rest", lambda: None)
    monkeypatch.setattr(window, "SETTLE", 0)
    monkeypatch.setattr(window, "_key", lambda key: [(0x100, key, 1)])

    def post(*events, to):
        assert to == 123
        sent.extend((msg, key) for msg, key, _ in events)

    monkeypatch.setattr(window, "_post", post)
    return window, sent


@pytest.mark.parametrize("snapshots, expected, tabs, pads", [
    ([True], True, 0, 1),                    # Already in the editor
    ([False, False, True], True, 1, 2),     # Navigator, then editor
    ([False, False, False], False, 1, 2),   # No acknowledgement
    ([None], False, 0, 1),                  # Concurrent edit
    ([False, None], False, 1, 1),           # Edited during F6
])
def test_only_one_pane_switch_and_never_enter(pane, snapshots, expected, tabs, pads):
    win, events = pane
    assert win.focus_choice((20, 2), iter(snapshots).__next__) is expected
    assert events.count((0x100, 0x75)) == tabs
    assert events.count((desk.IME_CHAR, 32)) == pads
    assert not any(key in (0x22, 0x23, 0x26, 0x28) for msg, key in events if msg == 0x100)
    assert bool(win._verified) is expected
    assert not any(key == 13 for _, key in events)


@pytest.mark.parametrize("why", ["minimized", "elsewhere", "mouse down", "IME"])
def test_unavailable_pane_receives_nothing(pane, why):
    win, events = pane
    win._where = lambda: {"minimized": "none", "elsewhere": "spss"}.get(why, "ours")
    win._down = lambda vk: 0x8000 if why == "mouse down" else 0
    win.composing = lambda: why == "IME"
    assert not win.focus_choice((20, 2), lambda: pytest.fail("No probe allowed"))
    assert not events


@pytest.mark.parametrize("control", ["ComboBox", "ComboLBox", "ToolbarWindow32", "", None])
def test_unknown_or_native_nontext_control_rejects_keys(monkeypatch, control):
    win, events = desk.Window(), []
    user32 = desk.dock.user32
    monkeypatch.setattr(win, "_find", lambda: 123)
    monkeypatch.setattr(user32, "GetForegroundWindow", lambda: 123)
    monkeypatch.setattr(user32, "IsIconic", lambda handle: False)
    monkeypatch.setattr(win, "_post", lambda *keys, **kwargs: events.extend(keys))

    def focused(thread, info):
        info._obj.hwndActive, info._obj.hwndFocus = 123, 321
        return control is not None

    def name(handle, buf, n):
        buf.value = control or ""
        return len(buf.value)

    monkeypatch.setattr(user32, "GetGUIThreadInfo", focused)
    monkeypatch.setattr(user32, "GetClassNameW", name)
    monkeypatch.setattr(user32, "GetAncestor", lambda h, flag: 123)
    win._verified = 123
    assert not win.front() and not win.ready() and not win.box(10, 2)
    assert not win.focus_choice((10, 2), lambda: pytest.fail("no document probe"))
    assert not events


def test_no_caret_keys_before_the_first_document_readback(pane):
    win, events = pane
    assert not win.box(10, 2) and not events
    assert win.focus_choice((10, 2), lambda: True)
    assert events == [(desk.IME_CHAR, 32)]
    assert win.box(10, 2)
    assert events.count((0x100, 0x26)) == 2


def test_background_repaint_does_not_cycle_panes_without_a_user_arrow(pane):
    win, events = pane
    assert not win.focus_choice((), lambda: False)
    assert events == [(desk.IME_CHAR, 32)]
    assert not win._verified


@pytest.mark.parametrize("outline", [False, True])
def test_outline_selection_is_collapsed_only_on_an_explicit_arrow_in_verified_window(pane, outline):
    win, events = pane
    assert win.focus_choice((), lambda: True)
    assert events == [(desk.IME_CHAR, 32)]
    events.clear()
    reads = [False, False, True] if outline else [True]
    assert win.focus_choice((20, 2), iter(reads).__next__)
    expected = [(0x100, 0x27), (desk.IME_CHAR, 32)]
    assert events == (expected + [(0x100, 0x75)] if outline else []) + expected
    assert not any(key == 13 for _, key in events)


def test_composition_resets_the_arrow_listener_and_does_not_authorize(unconfirmed):
    d, f = unconfirmed.d, unconfirmed.f
    arrow(d, f, 1)
    calls = []
    d.window.reset_navigation = lambda: calls.append("reset")
    original = f.text
    f.text = original.replace("\n> \n", "\n> ni\n")
    d._direction = 1
    d.tick()
    assert calls and d._direction is None and d._picked == -1
    f.text = original
    d.tick()
    d.tick()
    ask(d, f, "")
    assert not d.sure and not f.ran


def test_focus_probe_acknowledges_the_exact_prompt_only(unconfirmed):
    d, f = unconfirmed.d, unconfirmed.f

    def probe(spot, read_back):
        assert spot == d.spot and read_back() is False
        f.text = f.text.replace("\n> \n", "\n>  \n")
        return read_back()

    d.window.focus_choice = probe
    arrow(d, f, 1)
    assert d._picked == 0 and "\n>  \n" not in f.text and not d.sure
    ask(d, f, "")
    assert d.sure and not f.ran


def test_navigation_focus_loss_between_snapshots_invalidates_choice(unconfirmed):
    d, f = unconfirmed.d, unconfirmed.f
    arrow(d, f, 1)
    assert d._picked == 0
    d.window.navigation_lost = True
    d.window.navigation = lambda delay: None
    d.wait(0.01)
    d.tick()
    assert d._picked == -1 and "▶" not in f.text
    ask(d, f, "")
    assert not d.sure and not f.ran


@pytest.mark.parametrize("event", ["other pane", "click", "F6", "unknown"])
def test_same_frame_pane_change_retires_choice(unconfirmed, pane, monkeypatch, event):
    d, f = unconfirmed.d, unconfirmed.f
    win, events = pane
    focus = [321]
    monkeypatch.setattr(desk.dock.user32, "GetForegroundWindow", lambda: 123)
    monkeypatch.setattr(desk.dock.user32, "IsIconic", lambda h: False)
    monkeypatch.setattr(win, "_focused_control", lambda h: focus[0])
    win._verified = 123
    d.window.arm_choice, d.window.choice_current = win.arm_choice, win.choice_current
    arrow(d, f, 1)
    assert d._picked == 0 and win.choice_current()
    if event in ("click", "F6"):
        win._down = lambda key: int(key == (1 if event == "click" else 0x75))
    else:
        focus[0] = 654 if event == "other pane" else None
    ask(d, f, "")
    assert not d.sure and not f.ran and not events and d._picked == -1
    focus[0], win._down = 321, lambda key: 0
    assert not win.choice_current()
    arrow(d, f, 1)
    ask(d, f, "")
    assert d.sure and not f.ran


@pytest.mark.parametrize("timing", ["probe", "before write", "after write"])
@pytest.mark.parametrize("draft", ["请先核对", "1\n"])
def test_edit_during_arrow_cannot_authorize_menu(unconfirmed, timing, draft):
    d, f = unconfirmed.d, unconfirmed.f

    def probe(spot, read_back):
        f.text = f.text.replace("\n> \n", "\n> " + draft + "\n")
        return read_back()

    if timing == "probe":
        d.window.focus_choice = probe
    elif timing == "before write":
        f.sneak = draft
    else:
        f.just = draft
    d._direction = 1
    d.tick()
    assert d._picked == -1 and draft in f.text
    d.tick()
    d.tick()
    assert not d.sure and not f.ran
    if "\n" not in draft:
        assert f.text.count(draft) == 1


@pytest.mark.parametrize("ime", [None, False, True])
def test_menu_leaves_pinyin_to_the_editor_until_committed(unconfirmed, ime):
    d, f = unconfirmed.d, unconfirmed.f
    for pos in (-1, 0, 1):
        if pos >= 0:
            arrow(d, f, 1)
        assert f.text.endswith("\n" + editor_outline.SPACE + "\n> \n" + editor_menu.hint(pos) + "\n")
    # SPSS may return an unknown or inactive composition state while a
    # candidate is still on screen. Pauses between letters can be arbitrary.
    d.window.composing = lambda: ime
    d.window.typing = lambda: False
    original, writes = f.text, len(f.seen)
    for part in ("n", "ni", "你", "你j", "你jian'yan", "你检验"):
        f.text = original.replace("\n> \n", "\n> " + part + "\n")
        for _ in range(4):
            d.tick()
        assert len(f.seen) == writes
        assert f.text.endswith("\n> " + part + "\n" + editor_menu.hint(1) + "\n")
        assert d._picked == -1 and not d.sure and not f.ran
    d.window.composing = lambda: False
    f.text = original
    d.tick()
    d.tick()
    assert "▶" not in f.text and d._picked == -1 and not d.sure
    assert f.text.endswith("\n> \n" + editor_menu.hint() + "\n")


def test_switch_to_terminal_forgets_the_editor_choice(unconfirmed):
    from test_views import FakeTerminal

    d, f = unconfirmed.d, unconfirmed.f
    arrow(d, f, 1)
    d.term = FakeTerminal()
    d.draw()
    assert d._picker is None and d._picked == d._painted_choice == -1
    d.term = None
    d.draw()
    ask(d, f, "")
    assert not d.sure and not f.ran


def test_number_and_enter_arriving_with_arrow_need_fresh_enter(unconfirmed):
    d, f = unconfirmed.d, unconfirmed.f
    arrow(d, f, 1)
    d._direction = 1
    ask(d, f, "1")
    d.tick()
    assert d._picked == -1 and not d.sure and not f.ran
    assert "\n> 1\n" in f.text and "▶" not in f.text
    ask(d, f, "", at=f.text.rindex("> 1") + 3)
    assert d.sure and not f.ran


def test_failed_focus_read_disarms_a_visible_choice(unconfirmed):
    d, f = unconfirmed.d, unconfirmed.f
    arrow(d, f, 1)

    def unavailable(spot, read_back):
        raise OSError("Read failed")

    d.window.focus_choice = unavailable
    d._direction = 1
    with pytest.raises(OSError):
        d.tick()
    assert d._picked == -1
    ask(d, f, "")
    assert not d.sure and not f.ran


@pytest.mark.parametrize("edit", ["", "这里有新输入"])
def test_late_acknowledgement_does_not_leave_a_phantom_draft(unconfirmed, edit):
    d, f = unconfirmed.d, unconfirmed.f

    def delayed(spot, read_back):
        assert read_back() is False
        f.text = f.text.replace("\n> \n", "\n>  \n")
        assert read_back() is True
        f.sneak = edit
        return False

    d.window.focus_choice = delayed
    d._direction = 1
    d.tick()
    d.tick()
    assert not d.sure and not f.ran and d._picked == -1
    if edit:
        assert f.text.count(edit) == 1
    else:
        assert f.text == d.shown and not d.box(f.text)
        del d.window.focus_choice
        arrow(d, f, 1)
        assert d._picked == 0
