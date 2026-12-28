"""Exercise the terminal input queue without a window or a desktop session."""

from unittest.mock import Mock

import pytest

from statside.term import Terminal, _Window


@pytest.fixture
def ui():
    window = _Window.__new__(_Window)
    window.t = Terminal()
    window.busy, window.past, window.slow = "", [], set()
    window.picked, window.options, window.menu = -1, [], []
    window.pasted, window.back, window.entries = {}, 0, []
    window.inp = Mock()
    window.inp.get.return_value = ""
    window.inp.insert.side_effect = lambda at, text: setattr(window.inp.get, "return_value", text)
    window.inp.compare.return_value = False
    window.layout = lambda: None
    window.pick = lambda index: setattr(window, "picked", index)
    window.composing = lambda: False
    window.step = lambda n: False

    return window


def type_text(ui, text):
    ui.inp.get.return_value = text
    ui.modified(e=object())


def submit(ui, text):
    type_text(ui, text)
    assert ui.enter() == "break"


@pytest.mark.parametrize("reply", [
    "1", " 2。 ", "3、", "选第一个", "pick 2", "只做第 1 条", "Only do number 2",
    "YES!", "y", "okay", "可以", "好的。", "对", "正确", "That's right.",
    "就按这个做", "Go ahead with this plan", "写吧", "同意，下载", "agree and download",
    "确认", "confirm", "确认范围", " confirm scope ", "CONFIRM SCOPE", "确认范围。", "Confirm scope!",
])
def test_busy_reply_cannot_answer_a_future_prompt(ui, reply):
    ui.t.busy = "Working"
    submit(ui, reply)
    ui.t.busy = ""
    assert ui.t.take() is None
    assert ui.t.typed() == ""
    assert not ui.past


def test_reply_cannot_overtake_a_question_before_or_after_collection(ui):
    submit(ui, "Compare the groups")
    submit(ui, "1")
    assert ui.t.take() == "Compare the groups"
    submit(ui, "yes")
    assert ui.t.take() is None


def test_new_work_invalidates_uncollected_reply_but_keeps_the_next_question(ui):
    submit(ui, "1")
    submit(ui, "Which cases were included?")
    ui.t._check = lambda: None  # Queue a display update without starting a UI thread.
    ui.t.show([], busy="Reading new data")
    ui.t.show([])
    assert ui.t.take() == "Which cases were included?"
    assert ui.t.take() is None


@pytest.mark.parametrize("reply", ["1", "yes", "确认范围", "confirm scope"])
def test_reply_requires_a_fresh_submission_after_rendering(ui, reply):
    ui.t.still.clear()
    submit(ui, reply)
    ui.t.still.set()
    assert ui.t.take() is None
    submit(ui, reply)
    assert ui.t.take() == reply
    assert ui.t.take() is None


@pytest.mark.parametrize("reply", ["确认范围", "confirm scope", "确认范围！", "Confirm scope."])
def test_scope_opt_in_must_be_entered_after_preview_and_cannot_be_recalled(ui, reply):
    ui.t.still.clear()
    type_text(ui, reply)
    ui.t.still.set()
    ui.enter()
    assert ui.t.take() is None and not ui.t.typed()
    submit(ui, reply)
    assert ui.t.take() == reply
    assert not ui.past
    ui.entries = [("我", ["Compare the groups"]), ("我", [reply])]
    ui.updown(-1)
    assert ui.t.typed() == "Compare the groups"


def test_restoring_an_early_scope_draft_is_not_a_fresh_opt_in(ui):
    ui.past = ["Compare the groups"]
    ui.t.still.clear()
    type_text(ui, "confirm scope")
    ui.updown(-1)
    ui.t.still.set()
    ui.updown(1)
    ui.enter()
    assert ui.t.take() is None


def test_busy_questions_commands_and_cancellation_keep_their_order(ui):
    ui.t.busy = ui.busy = "Working"
    messages = ["1 和 2 组有差别吗？", "如何确认范围？", "Can you confirm scope for group 1?",
                "yes, but what about group 2?", "/check", "不用", "no", "cancel"]
    for text in messages:
        submit(ui, text)
    assert ui.escape() == "break" and ui.t.stopped()
    assert [ui.t.take() for _ in messages] == messages
    assert ui.t.take() is None and ui.past == messages


def test_visible_numbered_choice_still_works(ui):
    ui.options, ui.picked = [(0, "1"), (1, "2")], 1
    submit(ui, "")
    assert ui.t.take() == "2"
    assert ui.picked == -1 and not ui.options and not ui.past
