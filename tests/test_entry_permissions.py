"""Entry points exercised with the in-memory bridge and a scripted conversation."""

from types import SimpleNamespace

import pytest

from statside import chats, connect, reference_choice, report, word

from test_agent import me  # noqa: F401
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


def preview_plan(d):
    d.sure = True
    d.show_plan([{"question": "示例问题", "request": "请列方案", "why": "示例",
                  "titles": ["示例"], "steps": [{"method": "descriptives", "targets": ["Q1"]}]}], [])
    d.draw()
    assert d.agreed and d.choices


@pytest.mark.parametrize("decline", ["不用", "2", "取消"])
def test_document_prompt_replaces_plan_even_when_declined(me, monkeypatch, decline):
    d, f, _ = me
    preview_plan(d)
    attempts = []

    def stop_review(*args):
        attempts.append(args)
        raise AssertionError("A superseded plan reached review")

    monkeypatch.setattr(d, "_review_action", stop_review)
    d.brain.script = [lambda box: "请说明你的问题。"]
    ask(d, f, "@调查问卷.txt")
    assert d.pending
    ask(d, f, decline)
    assert not d.pending and not d.chat["read"]
    ask(d, f, "可以")
    assert not attempts and not f.ran and not d.agreed
    assert len(d.brain.heard) == 1 and d.brain.box.q == "可以"
    assert not (d.home / "errors.txt").exists()


def test_plan_choice_is_still_available_on_its_own_prompt(me, monkeypatch):
    d, f, _ = me
    preview_plan(d)
    selected = []

    def record(items, *, navigation=None):
        assert navigation is None  # This manually created prompt has no model title.
        selected.append(items)

    expected = d.agreed
    monkeypatch.setattr(d, "run_plan", record)
    d.brain.script = [lambda box: "请说明你的问题。"]
    ask(d, f, "1")
    ask(d, f, "可以")
    assert selected == [expected] and not f.ran and not d.agreed
    assert not (d.home / "errors.txt").exists()
    assert len(d.brain.heard) == 1 and d.brain.box.q == "可以"


@pytest.mark.parametrize("how", ["typed", "queued"])
@pytest.mark.parametrize("text", ["参照组是什么意思？", "参照组 大一会怎样？", "reference group A or B?"])
def test_reference_followup_is_a_new_turn(me, monkeypatch, how, text):
    d, f, _ = me
    d._reference_choice = reference_choice.Choice(SimpleNamespace(), "grade", "年级", ("大一", "大二", "大三"))
    monkeypatch.setattr(d, "_select_reference", lambda *_: pytest.fail("Not a selection"))
    d.brain.script = [lambda box: "这是一个解释。"]
    if how == "typed":
        ask(d, f, text)
    else:
        d.next = text
        d.tick()
    assert len(d.brain.heard) == 1 and d.brain.box.q == text
    assert not d._reference_choice and not f.ran


@pytest.mark.parametrize("text", ["@1.csv 是当前文件吗？", "@1a.sav", "@1？", "Q1  和  Q2", "@12"])
def test_numbered_shortcut_needs_a_boundary(me, text):
    d, f, _ = me
    d.names = ["other.sav"]
    d.brain.script = [lambda box: "收到。"]
    ask(d, f, text)
    assert d.brain.box.q == text and not d.pending and not d.chat["read"] and not f.ran


@pytest.mark.parametrize("selection", ["1", "2"])
def test_model_options_preserve_different_endings_and_are_never_commands(me, selection):
    d, f, _ = me
    values = ["请保留所有变量名称" * 11 + x for x in ("仅解释，不执行", "先提出建议，等我确认")]

    def clarify(box):
        assert not box.call("ask_user", {"question": "你想怎么做？", "options": values})[1]
        return ""

    d.brain.script = [clarify, lambda box: "收到。"]
    ask(d, f, "有哪些选择？")
    assert all(x in str(d.log[-1]) for x in values)
    ask(d, f, selection)
    selected = values[int(selection) - 1]
    assert d.brain.box.q == selected and len(d.brain.heard) == 2
    assert d.log[-2] == ("我", [selected]) and selected in chats.recap(d.log)
    assert not d.offer and not d.choices and not f.ran


@pytest.mark.parametrize("value", ["/new", "/undo word", "@调查问卷.txt", "确认范围", "确认计分", "可以", "1"])
def test_model_option_is_only_a_message_even_after_undo(me, value):
    d, f, _ = me
    owner = d.chat["id"]

    def clarify(box):
        assert not box.call("ask_user", {"question": "怎么继续？", "options": [value, "其他"]})[1]
        return ""

    d.brain.script = [clarify, lambda box: "收到。", lambda box: "请重新选择。"]
    ask(d, f, "有哪些选择？")
    ask(d, f, "1")
    assert len(d.brain.heard) == 2 and d.brain.box.q == value
    assert d.chat["id"] == owner and not d.pending and not d.sure and not f.ran
    ask(d, f, "/undo")
    assert not d.choices and not d._model_choices and not d.pending and not d.asked
    ask(d, f, "1")
    assert len(d.brain.heard) == 3 and d.brain.box.q == "1" and not f.ran


@pytest.mark.parametrize("options", ["ab", [True, 1], ["", "ok"], ["同一个", "同一个"]])
def test_invalid_model_options_do_not_create_buttons(me, options):
    box = me[0].brain.box
    assert box.call("ask_user", {"question": "选哪项？", "options": options})[1]
    assert not box.wants


def test_stale_callback_cannot_act_after_replacement_or_replay(me):
    d, f, _ = me
    calls = []
    d.ways("First", [("OK", lambda: calls.append(1)), ("Cancel", d.no)])
    old = d.asked[0]
    d.ways("Second", [("OK", lambda: calls.append(2)), ("Cancel", d.no)])
    current = d.asked[0]
    old()
    assert not calls and d.asked[0] is current
    ask(d, f, "可以")
    current()
    assert calls == [2]


@pytest.mark.parametrize("q", ["可以", "1", "只做第 1 条", "就按这个做"])
def test_queued_reply_never_approves_new_plan(me, q, monkeypatch):
    d, f, _ = me
    preview_plan(d)
    monkeypatch.setattr(d, "run_plan", lambda *_: pytest.fail("Queued approval"))
    d.next = q
    d.tick()
    assert not f.ran and d.agreed


def test_color_does_not_spend_current_scoring_choice(me):
    d, f, _ = me
    current = d._score_offer
    ask(d, f, "/view plain")
    assert current and d._score_offer is current
    ask(d, f, "1")
    assert d.sure and not d.brain.heard and not f.ran


def test_document_approval_is_one_turn_not_a_name_in_history(me):
    d, f, folder = me
    file = folder / "调查问卷.txt"
    received = []

    def read(box):
        received.append(box.call("read_document", {"name": file.name})[0])
        return "收到。"

    d.brain.script = [read, read]
    ask(d, f, "@" + file.name)
    assert not received and d.pending
    ask(d, f, "可以")
    assert "焦虑量表" in received[0]["text"]
    d.chat["read"].append(file.name)
    file.write_text("Private replacement", encoding="utf8")
    ask(d, f, "先别读文件")
    assert "waiting" in received[1] and "text" not in received[1] and d.pending
    assert not f.ran


@pytest.mark.parametrize("change", ["replace", "chat", "dataset", "provider"])
@pytest.mark.parametrize("kind", ["open", "read"])
def test_file_prompt_expires_on_change(me, monkeypatch, change, kind):
    d, f, folder = me
    file = folder / ("new.sav" if kind == "open" else "new.txt")
    file.write_bytes(b"before")
    monkeypatch.setattr(d, "load", lambda *_: pytest.fail("Expired switch"))
    d.brain.script = [lambda box: pytest.fail("Expired read")]
    ask(d, f, "@" + file.name)
    assert d.pending
    if change == "replace":
        file.write_bytes(b"replacement")
    elif change == "chat":
        d.chat["id"] += "-other"
    elif change == "dataset":
        d.stamp += "-other"
    else:
        d.brain_changed()
        d.brain.script = [lambda box: "收到。"]
    ask(d, f, "1")
    assert not d.pending and not d.chat["read"] and not f.ran


@pytest.mark.parametrize("kind", ["open", "read"])
@pytest.mark.parametrize("field", ["model", "url", "key"])
def test_file_consent_cannot_follow_external_provider_change(me, monkeypatch, kind, field):
    from dataclasses import replace
    d, f, folder = me
    target = folder / ("other.sav" if kind == "open" else "other.txt")
    target.write_bytes(b"private")
    provider = connect.House("openai-completions", "https://first.invalid", "first", "dummy")
    monkeypatch.setattr(d, "_scope_provider", lambda: provider)
    monkeypatch.setattr(d, "load", lambda *_: pytest.fail("Expired open permission"))
    d.brain.script = [lambda box: pytest.fail("Expired read permission")]
    ask(d, f, "@" + target.name)
    assert d.pending and not d.brain.heard
    provider = replace(provider, **{field: "changed"})
    ask(d, f, "1")
    assert not d.pending and not d._read_access and not d.brain.heard and not f.ran
    assert "请重新选择文件" in str(d.log[-1])


def test_read_consent_rechecks_provider_after_snapshot(me, monkeypatch):
    d, f, _ = me
    provider = connect.House("openai-completions", "https://first.invalid", "first", "dummy")
    monkeypatch.setattr(d, "_scope_provider", lambda: provider)
    snapshot = word.snapshot

    def change(path):
        nonlocal provider
        source = snapshot(path)
        provider = connect.House("openai-completions", "https://other.invalid", "second", "dummy")
        return source

    monkeypatch.setattr(word, "snapshot", change)
    d.brain.script = [lambda box: pytest.fail("The new provider must not receive the document")]
    ask(d, f, "@调查问卷.txt")
    assert d.pending
    ask(d, f, "可以")
    assert not d.pending and not d._read_access and not d.brain.heard and not f.ran
    assert "请重新选择文件" in str(d.log[-1])


def test_changed_report_cannot_be_read_using_the_old_report_name(me):
    d, f, folder = me
    path = folder / "report.docx"
    path.write_bytes(report.build({"title": "Old", "rows": 1}))
    d.chat["report"] = {"path": str(path), "sha": word.sha(path)}
    path.write_bytes(report.build({"title": "Private replacement", "rows": 1}))
    result, bad = d.brain.box.call("read_word", {})
    assert "paragraphs" not in result and "Private replacement" not in str(result)
    assert bad or "waiting" in result
    assert not f.ran


def test_unrequested_edit_on_current_report_needs_a_local_choice(typed, monkeypatch):
    from test_report_edit_guard import preview_title, publish_report
    d, f = typed.d, typed.f
    path = publish_report(typed, monkeypatch)
    before, runs = path.read_bytes(), list(f.ran)
    expired = preview_title(typed, path, "Proposed", question="标题是什么？")
    ask(d, f, "2")
    expired()
    assert path.read_bytes() == before and not d.asked and f.ran == runs
    assert not word.kept(path, d.home / "word").exists()


@pytest.mark.parametrize("kind", ["action", "plan", "file", "menu"])
@pytest.mark.parametrize("alter", ["replace", "change"])
def test_only_unchanged_visible_prompt_owns_the_next_number(me, monkeypatch, kind, alter):
    d, f, folder = me
    called = []
    monkeypatch.setattr(d, "run_plan", called.append)
    monkeypatch.setattr(d, "load", called.append)
    if kind == "action":
        d.ways("First", [("OK", lambda: called.append("action")), ("Cancel", d.no)])
    elif kind == "plan":
        preview_plan(d)
    elif kind == "file":
        d.request("open", d.file)
    else:
        d.choose([d.file], "Files")
    old = d.offer[0] if d.offer else None
    if alter == "replace":
        d.say("Another question", who="AI")
    else:
        d.log[-1][1][0] = "A different question"
    d.draw()
    d.brain.script = [lambda box: "收到。"]
    ask(d, f, "1")
    if old:
        old()
    assert not called and not f.ran and not d.pending and not d.agreed


def test_file_menu_cannot_open_a_replacement_at_the_same_path(me, monkeypatch):
    d, f, folder = me
    candidate = folder / "other.sav"
    candidate.write_bytes(b"data")
    d.choose([candidate], "Choose")
    d.draw()
    monkeypatch.setattr(d, "load", lambda *_: pytest.fail("Changed file"))
    candidate.write_bytes(b"replacement")
    ask(d, f, "1")
    assert not f.ran and not d.offer


def test_invalid_selection_does_not_spend_the_current_prompt(me):
    d, f, _ = me
    ask(d, f, "9")
    assert d._score_offer and d.choices
    ask(d, f, "1")
    assert d.sure and not d.brain.heard and not f.ran


def test_unrelated_explicit_confirmation_does_not_leave_file_permission_pending(me):
    d, f, _ = me
    ask(d, f, "@调查问卷.txt")
    assert d.pending
    ask(d, f, "确认计分")
    assert not d.pending and not d._score_offer
    d.brain.script = [lambda box: "收到。"]
    ask(d, f, "可以")
    assert d.brain.box.q == "可以" and not d.chat["read"] and not d._read_access


def test_direct_conversation_entry_invalidates_an_outstanding_permission(me):
    d, f, _ = me
    ask(d, f, "@调查问卷.txt")
    assert d.pending
    d.brain.script = [lambda box: "收到。"]
    d.ask("可以")
    assert d.brain.box.q == "可以" and not d.pending and not d.chat["read"] and not f.ran
