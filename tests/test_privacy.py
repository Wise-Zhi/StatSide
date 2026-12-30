"""Verify the scope of user consent in a temporary directory using only mock credentials and services."""

import json

import pytest

from statside import ai, connect, desk, report, word
from test_agent import me  # noqa: F401
from test_desk import FakeSpss, NoWindow, SAV, ask, my_files  # noqa: F401


def test_offline_choice_overrides_environment(tmp_path, monkeypatch, my_files):
    home = tmp_path / "settings"
    monkeypatch.setenv("STATSIDE_API_KEY", "fake-env-key")
    connect.off(home)
    f = FakeSpss(SAV)
    d = desk.Desk(f, home / "r.json", window=NoWindow(), brain=desk.Brain(home))
    sent = []

    def model(*args, **kwargs):
        sent.append(True)
        raise ai.AIError("offline")

    monkeypatch.setattr(ai, "ask_model", model)
    d.tick()
    d.tick()
    ask(d, f, "焦虑和社会支持有关系吗")
    assert not sent and not d.s.config.ready and not d.brain


@pytest.mark.parametrize("prefix", ["这是我的 key ", "OPENAI_API_KEY=", ""])
def test_pasting_a_secret_in_chat_never_contacts_a_provider(me, monkeypatch, prefix):
    d, f, _ = me
    contacted = []
    monkeypatch.setattr(connect, "ask_models", lambda *_: contacted.append(True) or ["demo"])
    d.brain.script = [lambda _: "ignored"]
    fake = "sk-proj-" + "test0123" * 5
    ask(d, f, prefix + fake)
    assert not contacted and not d.brain.heard
    assert fake not in f.text + json.dumps(d.log) + json.dumps(d.chat)
    assert not connect.house(d.home, {})


def test_only_selecting_a_file_grants_access(me):
    d, _, folder = me
    (folder / "1.txt").write_text("private", encoding="utf-8")
    box = d.brain.box
    box.begin("帮我看一下 Q1")
    result, bad = box.call("read_document", {"name": "1.txt"})
    assert not bad and "waiting" in result and not d.chat["read"]


def test_duplicate_file_name_in_subfolder_does_not_share_consent(me):
    d, _, folder = me
    other = folder / "archive"
    other.mkdir()
    (other / "调查问卷.txt").write_text("private", encoding="utf-8")
    d.chat["read"].append("调查问卷.txt")
    box = d.brain.box
    box.begin("核对反向题")
    for tool, name in [("read_document", "archive/调查问卷.txt"), ("open_data", str(d.file))]:
        assert box.call(tool, {"name": name})[1]


@pytest.mark.parametrize("question,name", [("读 @11.txt", "1.txt"), ("用 @new-notes.txt", "notes.txt"),
                                           ("参考 @调查问卷.txt.bak", "调查问卷.txt"), ("请检查 survey23", "survey2.txt"),
                                           ("不要读别的，只读 @新调查问卷.txt", "调查问卷.txt")])
def test_partial_filenames_are_not_consent(me, question, name):
    d, _, folder = me
    (folder / name).write_text("private", encoding="utf-8")
    box = d.brain.box
    box.begin(question)
    result, bad = box.call("read_document", {"name": name})
    assert not bad and "waiting" in result and not d.chat["read"]


@pytest.mark.parametrize("question", ["@调查问卷.txt 帮我检查", "读一下“调查问卷.txt”", "请读 调查问卷.txt。"])
def test_precise_filename_works_in_chinese(me, question):
    d, f, _ = me
    calls = []

    def read(box):
        assert box.q == question
        calls.append(box.call("read_document", {"name": "调查问卷.txt"}))
        return "收到。"

    d.brain.script = [read, read]
    ask(d, f, question)
    assert "waiting" in calls[0][0] and "text" not in calls[0][0] and not calls[0][1]
    assert d.pending and not d.chat["read"]
    ask(d, f, "1")
    result, bad = calls[1]
    assert not bad and "焦虑量表" in result["text"]
    assert not d._read_access and not d.chat["read"] and not d.pending


def ask_for_edit(d, f, folder):
    doc = folder / "我的论文.docx"
    doc.write_bytes(report.build({"title": "原来的标题", "rows": 1}))
    before = doc.read_bytes()

    def script(box):
        box.call("edit_word", {"name": doc.name, "changes": [{"n": 1, "text": "另一个标题"}]})
        return ""

    d.brain.script = [script, script]
    request = ask(d, f, "改我的论文的标题")
    assert d.pending and not d.asked and "另一个标题" not in request and doc.read_bytes() == before
    preview = ask(d, f, "可以")
    assert d.asked and not d.pending and not d._read_access
    assert doc.read_bytes() == before
    assert doc.name in preview and "另一个标题" in preview
    return doc, before


@pytest.mark.parametrize("answer", ["不用", "可以"])
def test_document_read_consent_does_not_allow_silent_edits(me, answer):
    d, f, folder = me
    doc, before = ask_for_edit(d, f, folder)
    ask(d, f, answer)
    if answer == "不用":
        assert doc.read_bytes() == before
    else:
        assert word.read(doc)[0]["text"] == "另一个标题"
        d.brain.script = [lambda _: "请用撤销命令。"]
        ask(d, f, "改回去")
        assert d.brain.box.q == "改回去" and doc.read_bytes() != before
        ask(d, f, "/undo word")
        assert doc.read_bytes() == before
        ask(d, f, "/undo word")
        assert doc.read_bytes() == before


def test_document_changed_while_preview_was_open(me):
    d, f, folder = me
    doc, _ = ask_for_edit(d, f, folder)
    newer = report.build({"title": "用户刚刚改过", "rows": 1})
    doc.write_bytes(newer)
    ask(d, f, "可以")
    assert doc.read_bytes() == newer


@pytest.mark.parametrize("change", ["undo-source", "backup", "replaced", "cancelled", "other-question"])
def test_delayed_edit_or_undo_cannot_overwrite_another_version(me, change):
    d, f, folder = me
    doc, before = ask_for_edit(d, f, folder)
    accept = d.asked[0]
    if change == "replaced":
        replacement = doc.with_name("different.docx")
        replacement.write_bytes(before)
        replacement.replace(doc)
        ask(d, f, "1")
    elif change == "cancelled":
        ask(d, f, "2")
    elif change == "other-question":
        d.brain.script = [lambda _: "收到。", lambda _: "收到。"]
        ask(d, f, "这是哪个文件？")
        ask(d, f, "可以")
    else:
        ask(d, f, "1")
        assert word.read(doc)[0]["text"] == "另一个标题"
        target = doc if change == "undo-source" else word.kept(doc, d.home / "word")
        target.write_bytes(report.build({"title": "New", "rows": 1}))
        before = doc.read_bytes()
        ask(d, f, "/undo word")
    accept()
    assert doc.read_bytes() == before and not f.ran and not (d.home / "errors.txt").exists()


@pytest.mark.parametrize("change", ["undo", "switch", "external"])
def test_edit_consent_cannot_survive_undo_or_provider_change(me, monkeypatch, change):
    d, f, folder = me
    current = connect.House("openai-completions", "https://one.invalid", "one", "dummy")
    monkeypatch.setattr(d, "_scope_provider", lambda: current)
    doc, before = ask_for_edit(d, f, folder)
    delayed = d.asked[0]
    if change == "undo":
        ask(d, f, "/undo")
    elif change == "switch":
        d.brain_changed()
    else:
        current = connect.House("openai-completions", "https://two.invalid", "two", "dummy")
        ask(d, f, "1")
    delayed()
    assert not d.pending and not d._read_access and not d.asked and not d.offer
    assert doc.read_bytes() == before and not d._word_undo and not word.kept(doc, d.home / "word").exists()
    assert not f.ran and not (d.home / "errors.txt").exists()


def test_new_chat_cancels_unconfirmed_edits(me):
    d, f, folder = me
    doc, before = ask_for_edit(d, f, folder)
    delayed = d.asked[0]
    ask(d, f, "/new")
    delayed()
    assert not d.asked and not d.offer and not d.agreed and not d.pending
    assert d._score_offer and d.choices == ["确认计分", "不对"] and not d._read_access
    assert "确认计分" in f.text and not d.sure and not f.ran
    assert doc.read_bytes() == before


def test_hand_edited_report_needs_confirmation(me):
    d, f, folder = me
    doc = folder / "我的论文.docx"
    d.chat["report"] = {"path": str(doc), "sha": "a-different-version"}
    ask_for_edit(d, f, folder)


@pytest.mark.parametrize("syntax", ["LIST VARIABLES=age gender.", "SUMMARIZE /TABLES=age /CELLS=COUNT.", "lis age.", "REPORT FORMAT=LIST /VARIABLES=age."])
def test_case_listings_are_not_sent_to_the_model(syntax):
    from statside import free
    with pytest.raises(free.Refused):
        free.check(syntax)


def test_failed_write_keeps_file_and_previous_undo(tmp_path, monkeypatch):
    from pathlib import Path
    doc = tmp_path / "论文.docx"
    backups = tmp_path / "backup"
    doc.write_bytes(b"v1")
    word.save(doc, b"v2", backups)
    original = Path.replace

    def fail_on_final_write(self, dest):
        if dest == doc:
            raise PermissionError("in use")
        return original(self, dest)

    monkeypatch.setattr(Path, "replace", fail_on_final_write)
    with pytest.raises(word.DataError):
        word.save(doc, b"v3", backups)
    assert doc.read_bytes() == b"v2"
    assert word.kept(doc, backups).read_bytes() == b"v1"
    assert not list(tmp_path.rglob(".statside-*"))
