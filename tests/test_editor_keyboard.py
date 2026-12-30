"""Keyboard navigation is a display feature, not an authority to execute."""
import json

import pytest

from statside import chats, desk, editor_menu, editor_outline
from test_desk import ask, me, my_files  # noqa: F401
from typed_fixture import typed, typed_session  # noqa: F401


def arrow(d, f, by):
    d._direction = by
    d.tick()
    assert d.shown == f.text


@pytest.fixture
def unconfirmed(tmp_path, my_files, preserve_ui_language, monkeypatch):
    yield from typed_session(tmp_path, monkeypatch, confirm=False)


def test_arrows_enter_and_escape_on_active_prompt(unconfirmed):
    d, f = unconfirmed.d, unconfirmed.f
    assert not d.sure and d._picker and "↑" in f.text
    assert "其他" in f.text and f.text.count("Q3, Q7") == 1
    initial = d.log.copy()
    arrow(d, f, 1)
    assert "▶  确认计分" in f.text and not d.sure and initial == d.log
    arrow(d, f, 1)
    assert "▶  修改计分规则" in f.text and not d.sure
    arrow(d, f, 0)
    assert "▶  确认计分" not in f.text and "▶  修改计分规则" not in f.text and not d.sure
    arrow(d, f, 1)
    ask(d, f, "")
    assert d.sure and not f.ran and not d._picker
    assert "修改计分规则" not in f.text and "反向题对吗？" not in f.text
    assert "Q3, Q7" in f.text and "/* 你  确认计分 */" in f.text
    assert "修改计分规则" in str(d.log)


def test_custom_row_consumes_stale_options(me):
    d, f = me
    arrow(d, f, -1)
    assert "▶  其他要求…" in f.text
    ask(d, f, "")
    assert not d._picker and not d.sure and not d.choices and not d._score_offer
    assert not f.ran and f.text.endswith("> \n")


@pytest.mark.parametrize("change", ["background", "composing", "different menu", "draft", "changed above", "busy", "arrow race"])
def test_editor_selection_cannot_follow_changed_context(me, change):
    d, f = me
    hit = []
    d.ways("Save?", [("Save", lambda: hit.append("yes")), ("Cancel", lambda: hit.append("no"))])
    d.draw()
    arrow(d, f, 1)
    if change == "background":
        d.window.front = lambda: False
    elif change == "composing":
        d.window.composing = lambda: True
    elif change == "different menu":
        d.ways("New question?", [("Save", lambda: hit.append("late"))])
    elif change == "draft":
        f.text = f.text.replace("> \n", "> 演\n")
        d.tick()
        f.text = d.shown
    elif change == "changed above":
        f.text = f.text.replace("Save?", "Something else?")
    elif change == "busy":
        d.draw(busy="Working")
        assert not d._picker
        return
    elif change == "arrow race":
        d._direction = 1
    ask(d, f, "")
    assert not hit


def test_only_explicit_options_are_active(me):
    d, f = me
    d._dismiss_prompt()
    d.say("  1  Save", "  2  Cancel", who="AI")
    d.draw()
    assert not d._picker and "↑" not in f.text
    d.say("  1  Save", "  2  Cancel", who="StatSide")
    d.draw()
    assert not d._picker


def test_options_are_inert_in_history():
    opt = editor_menu.Option(2, "Continue")
    assert json.loads(json.dumps(opt)) == "  2  Continue"
    assert not isinstance(json.loads(json.dumps(opt)), editor_menu.Option)


def test_scoped_summary_is_not_a_command_or_a_result(typed):
    h = typed
    q = "焦虑和社会支持做 Pearson 相关"
    note = "焦虑与支持的总体关联"
    offer = h.propose(q, dict(mode="all", steps=[dict(method="correlation", targets=["S1", "S2"])],
                              navigator_topic=note))
    assert offer.navigator_topic == note
    assert note not in h.f.text and note not in str(offer.sample)
    assert h.d._picker and not h.f.ran
    h.allow = True
    h.f.outputs = ["sav_correlation"]
    arrow(h.d, h.f, 1)
    assert "▶  确认方案，复核后运行" in h.f.text and "1  确认范围" not in h.f.text and not h.f.ran
    ask(h.d, h.f, "")
    assert len(h.f.ran) == 1 and len(h.d.s.done) == 1
    assert "尚未运行" not in h.f.text and "复核后运行" not in h.f.text
    assert "确认范围" in h.f.text and "尚未运行" in str(h.d.log)
    assert note in h.f.text and h.f.text.index(note) < h.f.text.index(q)
    assert note not in json.dumps(h.d.s.done, ensure_ascii=False, default=str)
    assert note not in str(h.reviews) and note not in chats.recap(h.d.log)
    assert note not in "".join(h.f.ran)
    assert note in str(editor_outline.saved(h.d.log))
    ask(h.d, h.f, "/undo")
    assert note not in str(editor_outline.saved(h.d.log))


@pytest.mark.parametrize("issue", ["replaced","changed"])
def test_scope_requires_intact_rendered_prompt(typed, issue):
    h = typed
    h.propose("焦虑与社会支持的相关", dict(mode="all", steps=[dict(method="correlation",targets=["S1","S2"])]))
    if issue == "changed":
        h.d.log[-1][1][1] += "changed"
    else:
        h.d.say("替换了原先的界面")
    ask(h.d,h.f,"确认范围")
    assert not h.reviews and not h.f.ran and not h.d.s.done


def test_busy_question_uses_identical_alignment_and_markup(me):
    d, _ = me
    d._dismiss_prompt()
    d.log = [("我", ["第一个句子. */ 第二个问题"]), ("StatSide", ["本地消息"]), ("AI", ["回复"])]
    a = d._lay("工作中")[0]
    b = d._lay("")[0]
    assert a == b
    prompt = next(x for x in a if "第一个句子" in x)
    assert prompt.startswith("/* 你  ") and prompt.endswith(" */") and prompt.count("*/") == 1
    assert a[a.index(prompt) + 1] == editor_outline.SPACE
    assert "● StatSide  本地消息" in a and "● AI  回复" in a
    assert "*/" in d.log[0][1][0]


def test_menu_uses_hint_as_a_boundary_not_the_final_blank(me):
    d, f = me
    hit = []
    d.ways("Choose", [("First", lambda: hit.append("first")), ("Next", lambda: hit.append("next"))])
    d.draw()
    arrow(d, f, 1)
    assert d._picked == 0
    assert d.spot[-1] == 2 and f.text.endswith("> \n" + editor_menu.hint(0) + "\n")
    # In SPSS 27 passing over the last row can append a newline at EOF.
    # It is not pressing Enter inside the prompt and cannot activate a choice.
    f.text += "\n"
    d.tick()
    assert not hit and d._picked == -1 and f.text == d.shown
    arrow(d, f, 1)
    # Pressing Enter on the hint, even just one row below the input, is inert.
    at = f.text.rindex(editor_menu.hint(0)) + 1
    f.text = f.text[:at] + "\n" + f.text[at:]
    d.tick()
    assert not hit and not f.ran


def test_enter_before_selection_restores_empty_menu(me):
    d, f = me
    orig = f.text
    assert d._picker and d._picked == -1
    ask(d, f, "")
    assert d._picker and d._picked == -1 and not d.sure and not f.ran
    assert orig == f.text == d.shown


def test_navigation_scopes_short_taps_to_one_editor(monkeypatch):
    win = desk.Window()
    win.reset_navigation()
    key = 0x28
    events = [{key: 1}, {}, {key: 1}]
    handle = [12]
    monkeypatch.setattr(win, "_find", lambda: 12)
    monkeypatch.setattr(desk.dock.user32, "GetForegroundWindow", lambda: handle[0])
    monkeypatch.setattr(win, "composing", lambda: False)
    def sample(vk):
        assert vk in (0x26, 0x28, 0x1b)
        state = events[0].get(vk, 0) if events else 0
        if vk == 0x1b and events:
            events.pop(0)
        return state
    monkeypatch.setattr(win, "_down", sample)
    assert win.navigation(.25) == 1 and not events
    handle[0] = 888
    events.extend([{0x26: 1}])
    assert win.navigation(.01) is None and events
    handle[0] = 12
    assert win.navigation(.04) is None and not events
    monkeypatch.setattr(win, "composing", lambda: True)
    events.extend([{0x26: 1}])
    assert win.navigation(.04) is None and not events


def test_resume_editor_never_leaves_a_stale_choice_mark(unconfirmed):
    d, f = unconfirmed.d, unconfirmed.f
    arrow(d, f, 1)
    assert "▶  确认计分" in f.text
    d.window.front = lambda: False
    d.tick()
    assert d._picked == -1
    d.window.front = lambda: True
    d.tick()
    assert "○  确认计分" in f.text and "▶  确认计分" not in f.text
    ask(d, f, "")
    assert not d.sure and not f.ran
    arrow(d, f, 1)
    ask(d, f, "")
    assert d.sure and not f.ran


def test_typed_text_must_not_confirm_a_previous_choice(unconfirmed):
    d, f = unconfirmed.d, unconfirmed.f
    arrow(d, f, 1)
    at = f.text.rindex("> ") + 2
    f.text = f.text[:at] + "再核对一下" + f.text[at:]
    d.tick()
    assert d._picked == -1 and "再核对一下" in f.text
    assert not d.sure and not f.ran


def test_compact_overview_only_abbreviates_exact_contiguous_identifiers():
    from statside import scoring
    ids = ["Q1", "Q2", "Q3", "Q4"]
    assert scoring.item_names(ids, compact=True) == "Q1–Q4"
    assert scoring.item_names(ids) == "Q1, Q2, Q3, Q4"
    for fields in [ids[:3], ids[:2] + ["Q4", "Q5"], ["Q1", "Q2", "Q2", "Q3"],
                   ["Q01", "Q02", "Q03", "Q04"], ids[:3] + ["R4"], ids[::-1]]:
        assert scoring.item_names(fields, compact=True) == ", ".join(fields)


def test_numbered_shortcut_confirms_scoring_once(unconfirmed):
    d, f = unconfirmed.d, unconfirmed.f
    assert not d.sure
    ask(d, f, "1")
    assert d.sure and not f.ran and "/* 你  确认计分 */" in f.text
    assert not d._picker and not d._score_offer
