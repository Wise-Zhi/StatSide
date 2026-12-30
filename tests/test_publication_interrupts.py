"""Exercise late interruptions after an approved export has started."""

import os
import tempfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import pyreadstat
import pytest

import test_desk
from export_fixture import approve_export, preview_tool
from statside import chats, interpretation, report, word
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


def analyse(h):
    steps = [{"method": "correlation", "targets": ["S1", "S2"]}]
    offer = h.propose("计算焦虑和社会支持的 Pearson 相关", {"mode": "all", "steps": steps})
    h.f.outputs = ["sav_correlation"]
    h.confirm(offer, allow=True)
    record, = h.d.s.done.values()
    assert record["steps"] == steps and "r(321)" in str(record["result"])
    return record["record_ref"]


@pytest.fixture
def analysed(typed):
    analyse(typed)
    return typed


def preview(h, kind):
    question = {"word": "将这个相关结果导出到 Word", "zip": "导出含原始数据的 ZIP 复现包",
                "zip_with_word": "导出含原始数据和 Word 报告的 ZIP 复现包"}[kind]
    ref = h.d._recent_result()["record_ref"]
    reviews = len(h.export_reviews)
    h.turn(question, preview_tool(kind))
    review, = h.export_reviews[reviews:]
    export = review["proposal"]["export"]
    assert review["user_message"] == question and export["format"] == kind and export["ids"] == [ref]
    assert h.d.asked and ref in str(h.d.log[-1])
    if kind != "word":
        assert "data.sav" in str(h.d.log[-1])
        h.f.outputs = ["sav_correlation"]


def save(h, monkeypatch, choice="1"):
    with monkeypatch.context() as patch:
        approve_export(patch)
        issued = Mock(wraps=interpretation.ask)
        patch.setattr(interpretation, "ask", issued)
        ask(h.d, h.f, choice)
    issued.assert_called_once()
    ticket = issued.call_args.kwargs["proposal"]
    assert ticket.recorded and not ticket.failed
    assert not h.d.asked


def staging(d):
    return (set(d.folder().glob(".statside-*")) | set(d.folder().glob("*.tmp"))
            | set((d.home / "word").glob("recovery-*"))
            | set(Path(tempfile.gettempdir()).glob("statside-*")))


def after_sync(monkeypatch, folder, event, pattern=".statside-*/*"):
    sync = os.fsync

    def after(fd):
        sync(fd)
        if any(p.is_file() and os.path.samestat(p.stat(), os.fstat(fd))
               for p in folder.glob(pattern)):
            event()

    monkeypatch.setattr(os, "fsync", after)


@pytest.mark.parametrize("phase", ["rerun", "sync", "render", "word_sync"])
def test_escape_during_approved_publication(analysed, monkeypatch, phase):
    h = analysed
    d, f = h.d, h.f
    kind = "word" if phase in {"render", "word_sync"} else "zip"
    preview(h, kind)
    before = staging(d)
    interrupted = []

    def escape():
        assert d.listening is None and not d.halt
        d._interrupt()  # The same handler the Esc watcher calls after the model returns.
        interrupted.append(d.halt)

    if phase == "rerun":
        f.during = escape
    elif phase in {"sync", "word_sync"}:
        after_sync(monkeypatch, d.folder(), escape)
    else:
        build = report.build

        def render(*args, **kwargs):
            body = build(*args, **kwargs)
            escape()
            return body

        monkeypatch.setattr(report, "build", render)
    save(h, monkeypatch)
    assert interrupted == [True]
    assert len(f.ran) == (1 if kind == "word" else 2) and not f.outputs
    assert staging(d) == before
    for path in d.folder().glob("*.zip"):
        with ZipFile(path) as archive:
            if archive.read("data.sav") == d.s.content:
                pytest.fail("Esc published a ZIP with the complete original SAV")
        pytest.fail("Esc published an archive")
    assert not list(d.folder().glob("*.docx")) and not d.mine()


@pytest.mark.parametrize("kind", ["zip_with_word", "word"])
@pytest.mark.parametrize("change", ["active_data", "edited_data", "record", "replaced", "other_writer", "own_save"])
def test_last_check_after_copy_and_sync(analysed, monkeypatch, kind, change):
    h = analysed
    d, f = h.d, h.f
    folder = d.folder()
    extension = "*.docx" if kind == "word" else "*.zip"
    # A previous authorized export must survive both a refusal and a successful Save As.
    preview(h, kind)
    save(h, monkeypatch)
    old, = folder.glob(extension)
    original = word.snapshot(old)
    if kind != "word":
        with ZipFile(old) as archive:
            assert archive.read("data.sav") == d.s.content and "report.docx" in archive.namelist()
    if change == "replaced":
        # Keep two genuine seals for the same plan. Either run alone passes the history check.
        earlier = dict(d.s.done)
        approved_id = analyse(h)
        assert approved_id != next(iter(earlier.values()))["record_ref"]
    if change == "edited_data":
        # Simulate editing values in place. The bridge still reports the exact same active file.
        frame, meta = pyreadstat.read_sav(str(test_desk.SAV), user_missing=True)
        frame["gender"] = 3 - frame["gender"]
        edited = folder / "edited.sav"
        pyreadstat.write_sav(frame, str(edited), column_labels=meta.column_names_to_labels,
                             variable_value_labels=meta.variable_value_labels)

    preview(h, kind)
    before = staging(d)
    runs = len(f.ran)
    fired = []
    other = {}

    def change_after_sync():
        assert list(folder.glob(extension)) == [old]
        fired.append(change)
        if change == "active_data":
            f.data = {**f.data, "name": "数据集2"}
        elif change == "edited_data":
            monkeypatch.setattr(test_desk, "SAV", edited)
        elif change == "record":
            record, = d.s.done.values()
            record["result"]["steps"][0]["lines"] = ["altered after approval"]
        elif change == "replaced":
            d.s.done.clear()
            d.s.done.update(earlier)
            assert not d._history_issue() and d._recent_result()["record_ref"] != approved_id
        elif change == "other_writer":
            other.update(deepcopy(d.chat))
            other["title"] = "另一窗口保存的新版本"
            chats.save(d.home, other)
            with pytest.raises(chats.Conflict):
                chats.check(d.home, d.chat, d._chat_identity)
        else:
            previous = d.chat["revision"]
            assert d.keep() and d.chat["revision"] != previous
            chats.check(d.home, d.chat, d._chat_identity)

    after_sync(monkeypatch, folder, change_after_sync)
    save(h, monkeypatch)
    assert fired == [change]
    assert len(f.ran) == runs + int(kind != "word") and not f.outputs
    assert staging(d) == before and word.snapshot(old) == original
    if other:
        chats.check(d.home, other)
    new = set(folder.glob(extension)) - {old}
    if change == "own_save":
        current, = new
        if kind == "word":
            assert current == d.mine()
        else:
            with ZipFile(current) as archive:
                assert archive.read("data.sav") == d.s.content and "report.docx" in archive.namelist()
    else:
        assert not new


@pytest.mark.parametrize("phase", ["backup_synced", "document_written"])
def test_escape_preserves_overwritten_word_and_undo(analysed, monkeypatch, phase):
    h = analysed
    d = h.d
    preview(h, "word")
    save(h, monkeypatch)
    old = d.mine()
    original = word.snapshot(old)
    previous = deepcopy(d.chat["report"])
    # An approved rerun produces a new record ID, so a write cannot pass as identical.
    assert analyse(h) not in previous["ids"]
    preview(h, "word")
    assert len(d.asked) == 3
    backup = d.home / "word"
    undo = word.kept(old, backup)
    backup.mkdir(exist_ok=True)
    undo.write_bytes(b"prior undo state")
    before = staging(d)
    stopped = []

    def escape():
        assert d.listening is None and not d.halt
        d._interrupt()
        stopped.append(d.halt)

    if phase == "backup_synced":
        after_sync(monkeypatch, backup, escape, "recovery-*")
    else:
        rewrite = word._rewrite

        def interrupt_first_write(file, body):
            rewrite(file, body)
            if not stopped:
                assert body != original[1]
                escape()

        monkeypatch.setattr(word, "_rewrite", interrupt_first_write)
    save(h, monkeypatch, "2")
    assert stopped == [True] and len(h.f.ran) == 2
    assert staging(d) == before and list(d.folder().glob("*.docx")) == [old]
    if phase == "backup_synced":
        assert word.snapshot(old) == original
    assert old.read_bytes() == original[1] and undo.read_bytes() == b"prior undo state"
    assert d.chat["report"] == previous and d.mine() == old
