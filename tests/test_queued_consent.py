"""Exercise the terminal input queue without a window or a desktop session."""

from unittest.mock import Mock

import pytest

from statside.term import Terminal, _Window


COMMANDS = ["/switch", "切换到 B/same.sav 并继续", "Switch to B/same.sav and continue",
            "确认计分", "Confirm scoring", "/retry", "/clean apply", "/clean open", "/undo word"]
FRESH = [*COMMANDS, "同意", "yes", "1", "只做第 2 条"]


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


@pytest.mark.parametrize("reply", FRESH + [
    " 2。 ", "3、", "只做第 1 条", "Only do number 2", "可以", "对", "correct",
    "就按这个做", "Go ahead with this plan", "确认范围", " confirm scope ", "CONFIRM SCOPE", "确认范围。", "Confirm scope!",
])
def test_busy_reply_cannot_answer_a_future_prompt(ui, reply):
    ui.t.busy = "Working"
    submit(ui, reply)
    ui.t.busy = ""
    assert ui.t.take() is None
    assert ui.t.typed() == ""
    assert not ui.past


@pytest.mark.parametrize("message", [
    "选第一个", "pick 2", "YES!", "y", "okay", "好的。", "正确", "That's right.",
    "写吧", "同意，下载", "agree and download", "确认", "confirm", "参照组是什么意思？",
])
def test_retired_shortcuts_are_queued_as_messages_not_authorizations(ui, message):
    ui.t.busy = "Working"
    submit(ui, message)
    ui.t._check = lambda: None
    ui.t.show([("StatSide", ["New prompt"])])
    assert ui.t.take() == message
    assert not ui.t.reply(message)


def test_reference_selection_cannot_cross_a_preview_while_questions_survive(ui):
    ui.t.busy = "Working"
    submit(ui, "参照组是什么意思？")
    submit(ui, "参照组 大三")
    ui.t._check = lambda: None
    ui.t.reference_levels = ("大一", "大二", "大三")
    ui.t.show([("StatSide", ["New prompt"])])
    assert ui.t.take() == "参照组是什么意思？" and ui.t.take() is None
    ui.t.taken.clear()
    ui.t.still.set()
    submit(ui, "参照组 大三")
    assert ui.t.take() == "参照组 大三"


@pytest.mark.parametrize("text,old", [("/new 是什么？", "/n"), ("@1.csv 是什么？", "@1"), ("/n", "/n")])
def test_automatic_menu_completion_cannot_replace_a_question(ui, text, old):
    type_text(ui, text)
    ui.menu, ui.asked, ui.chosen = [("/new", "New chat")], old, 0
    ui.enter()
    assert ui.t.take() == text


def test_keyboard_selection_is_an_explicit_menu_action(ui):
    type_text(ui, "/")
    ui.menu, ui.asked, ui.chosen = [("/new", "New"), ("/undo", "Undo")], "/", 0
    ui.shut = ""
    ui.updown(1)
    ui.enter()
    assert ui.t.take() == "/undo"


def test_plain_numbers_are_messages_without_an_active_choice(ui):
    ui.t.choice_count = 0
    ui.t.busy = "Working"
    for text in ("1", "可以", "correct"):
        submit(ui, text)
        assert ui.t.take() == text
    submit(ui, "1")
    ui.t._check = lambda: None
    ui.t.choice_count = 2
    ui.t.show([("StatSide", ["New choices"])])
    assert ui.t.take() is None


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


@pytest.mark.parametrize("reply", FRESH + ["1", "yes", "确认范围", "confirm scope"])
def test_reply_requires_a_fresh_submission_after_rendering(ui, reply):
    ui.t.still.clear()
    submit(ui, reply)
    ui.t.still.set()
    assert ui.t.take() is None
    submit(ui, reply)
    assert ui.t.take() == reply
    assert ui.t.take() is None


@pytest.mark.parametrize("reply", FRESH + ["确认范围", "confirm scope", "确认范围！", "Confirm scope."])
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


@pytest.mark.parametrize("reply", FRESH)
def test_confirmation_cannot_follow_a_queued_selection_or_reuse_a_draft(ui, reply):
    submit(ui, "1")
    submit(ui, reply)
    assert ui.t.take() == "1" and ui.t.take() is None
    type_text(ui, reply[:2])
    ui.t.taken.clear()
    submit(ui, reply)
    assert ui.t.take() is None
    ui.fill(reply)
    ui.enter()
    assert ui.t.take() is None


@pytest.mark.parametrize("reply", FRESH)
def test_confirmation_cannot_cross_a_redraw_or_a_multiline_paste(ui, reply):
    ui.t._check = lambda: None
    submit(ui, reply)
    ui.t.show([("StatSide", ["Another preview"])])
    ui.t.still.set()
    assert ui.t.take() is None
    for pasted in ("1\n" + reply, reply + "\n", reply + "\nnext", "\n" + reply):
        submit(ui, pasted)
        if reply in COMMANDS or pasted.strip() == reply:
            assert ui.t.take() is None
        else:
            # Ordinary multiline questions must arrive intact, never as a bare approval.
            assert ui.t.take() == pasted and not ui.t.reply(pasted)
            ui.t.taken.clear()
    submit(ui, reply)
    assert ui.t.take() == reply


def test_uncollected_number_does_not_transfer_to_another_preview(ui):
    ui.t._check = lambda: None
    submit(ui, "1")
    submit(ui, "What is the current sample?")
    ui.t.show([("StatSide", ["New choices"])])
    ui.t.still.set()
    assert ui.t.take() == "What is the current sample?"
    assert ui.t.take() is None


@pytest.mark.parametrize("reply", FRESH)
def test_paste_cannot_trim_a_second_line_into_consent(ui, reply):
    ui.root = Mock()
    ui.root.clipboard_get.return_value = reply + "\r\n"
    ui.type = Mock()
    assert ui.paste() == "break"
    ui.type.assert_not_called()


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


@pytest.mark.parametrize("reply", ["1", "2", "可以", "/undo word"])
def test_provider_switch_drops_old_selection_queued_reply_and_undo_history(ui, reply):
    ui.t._do = ui.t.jobs.put  # Pump the UI job queue in memory.
    ui.t.choice_count = 2
    submit(ui, reply)
    assert list(ui.t.sent) == [reply]
    ui.t.discard_pending()
    ui.options, ui.picked = [(0, "1"), (1, "2")], 0
    ui.enter()
    assert ui.t.take() is None
    while not ui.t.jobs.empty():
        ui.t.jobs.get_nowait()(ui)
    assert not ui.options and ui.picked == -1 and not ui.past
    ui.inp.edit_reset.assert_called_once()
    assert ui.t.take() is None and not ui.t.typed()
    submit(ui, reply)
    assert ui.t.take() == reply


def test_discard_retires_a_clean_draft_and_input_queued_before_the_ui_updates(ui):
    ui.t._check = lambda: None
    submit(ui, "/clean 先查 age")
    type_text(ui, "/clean 原来那份的 999 呢")
    ui.t.discard_pending()
    assert ui.t.take() is None
    ui.enter()
    assert ui.t.take() is None
    while not ui.t.jobs.empty():
        ui.t.jobs.get_nowait()(ui)
    assert ui.t.typed() == ui.text() == "" and ui.t.take() is None
    submit(ui, "/clean 新数据")
    assert ui.t.take() == "/clean 新数据"
