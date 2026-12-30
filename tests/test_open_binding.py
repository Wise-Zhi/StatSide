"""Ordinary file opens use an in-memory SpssClient and a fake editor only."""

from pathlib import Path
import shutil

import pytest

from statside import ai, desk, spss
from statside.worker import spss_worker as worker
from test_agent import FakeAgent
from test_desk import FakeSpss, NoWindow, SAV, ask, my_files  # noqa: F401
from test_worker_target_identity import A, B, Client, Doc, failed, untouched


@pytest.fixture(autouse=True)
def offline(monkeypatch, preserve_ui_language, tmp_path):
    monkeypatch.setattr(worker, "utf8", lambda: None)
    monkeypatch.setattr(desk, "DEFAULT", tmp_path / "home" / "memory.json")
    monkeypatch.setattr(desk.connect, "house", lambda *_: None)


@pytest.mark.parametrize("source", [None, A, B])
def test_duplicate_path_never_chooses_a_window(source):
    docs = [Doc(**B), Doc("Copy", "C:/surveys/./b.sav")]
    if source == A:
        docs.insert(0, Doc(**A))
    c = Client(*docs)
    if source is None:
        c.active = None
    before = c.active
    assert worker.handle(c, dict(op="open", file=B["path"])) == {"done": False}
    untouched(c)
    assert c.active is before and c.docs == docs


@pytest.mark.parametrize("fault", ["failed", "ignored", "duplicate", "inactive", "wrong-path"])
def test_ordinary_open_never_retries_or_reports_a_nonactive_document(fault):
    c = Client(Doc(**A))
    existing = fault in {"failed", "ignored", "duplicate"}
    if existing:
        c.add(Doc(**B))
        if fault == "duplicate":
            def duplicate(doc):
                c.active = doc
                c.add(Doc("Copy", doc.path))
            c.activate = duplicate
        else:
            c.activate = failed if fault == "failed" else lambda _: None
    else:
        def open_doc(path):
            c.opens.append(path)
            if fault == "wrong-path":
                c.active = c.add(Doc("B", "C:/elsewhere/b.sav"))
                return c.active
            return c.add(Doc(**B))
        c.OpenDataDoc = open_doc
    assert worker.handle(c, dict(op="open", file=B["path"])) == {"done": False}
    assert c.opens == ([] if existing else [B["path"]])
    assert c.activations == (["B"] if existing else [])
    assert c.docs[0].name == "A" and c.docs[0].modified and not c.syntax


@pytest.mark.parametrize("expected", [None, {"name": "Other", "path": A["path"]}, {}])
def test_stale_source_blocks_open_before_activation(expected):
    c = Client(Doc(**A), Doc(**B))
    assert worker.handle(c, dict(op="open", file=B["path"], expected=expected)) == {"done": False}
    untouched(c)


def test_standalone_open_can_reuse_one_unambiguous_window():
    c = Client(Doc(**A), Doc(**B))
    assert worker.handle(c, dict(op="open", file="C:/surveys/./b.sav")) == worker.info(c.docs[1])
    assert c.active is c.docs[1] and c.activations == ["B"] and not c.opens and not c.syntax


def editor(source):
    """Run Desk.load through the actual worker open handler and separate state reads."""
    c = Client(source) if source else Client()
    f = FakeSpss("")
    calls = []

    def bridge(op, **kw):
        calls.append((op, kw))
        if op == "open":
            return worker.handle(c, dict(op=op, **kw))
        if op == "run":
            pytest.fail("Opening files must not submit syntax")
        f.data = worker.info(c.active) if c.active else None
        return f(op, **kw)

    d = desk.Desk(bridge, desk.DEFAULT, ai.Config(), NoWindow())
    d.brain = FakeAgent(d)
    if source:
        d.tick()
        d.tick()
        assert d.key == (source.path, source.name)
    calls.clear()
    return d, f, c, calls


@pytest.mark.parametrize("source", [None, "unsaved", "saved"])
@pytest.mark.parametrize("existing", [False, True])
def test_verified_open_preserves_the_previous_dataset(tmp_path, source, existing):
    first = Doc("A", str(tmp_path / "A.sav") if source == "saved" else "") if source else None
    d, f, c, calls = editor(first)
    target = tmp_path / "乙.sav"
    shutil.copyfile(SAV, target)
    if existing:
        c.add(Doc("", str(target)))
    d.load(target)
    assert [op for op, _ in calls] == ["open", "state"]
    assert calls[0][1]["expected"] == (dict(name="A", path=first.path) if first else None)
    assert calls[1][1]["chat"] is False and "打开 乙.sav" in str(d.log[-1])
    assert c.opens == ([] if existing else [target.as_posix()])
    assert c.activations == ([""] if existing else [])
    assert Path(c.active.path) == target and not c.syntax and not f.ran and not d.brain.heard
    if first:
        assert first in c.docs and first.modified


def test_ordinary_menu_stale_source_cannot_activate_the_target(tmp_path):
    first = Doc("A", str(tmp_path / "A.sav"))
    d, f, c, calls = editor(first)
    target = tmp_path / "B.sav"
    shutil.copyfile(SAV, target)
    c.add(Doc("B", str(target)))
    d.choose([target], "选择文件")
    d.draw()
    original = d.bridge

    def change_before_open(op, **kw):
        if op == "open":
            c.active = c.add(Doc("C", ""))
        return original(op, **kw)

    d.bridge = change_before_open
    ask(d, f, "1")
    assert sum(op == "open" for op, _ in calls) == 1
    untouched(c)
    assert c.active.name == "C" and "打开 B.sav" not in str(d.log[-1])
    assert not d.key and not d.s.link and d._failed_key and not d.brain.heard


@pytest.mark.parametrize("fault", ["wrong-active", "wrong-return", "failed", "missing", "empty", "shape", "error"])
def test_readback_failure_cannot_attach_a_different_chat(tmp_path, fault):
    first = Doc("A", str(tmp_path / "A.sav"))
    d, f, c, calls = editor(first)
    target = tmp_path / "B.sav"
    shutil.copyfile(SAV, target)
    original = d.bridge
    d.next = "来自旧聊天的输入"

    def unreliable(op, **kw):
        if op == "state" and fault == "error":
            raise spss.SpssError("simulated state failure")
        out = original(op, **kw)
        if op == "open":
            if fault == "wrong-active":
                c.active = c.add(Doc("Other", str(target)))
            elif fault == "wrong-return":
                out["path"] = first.path
            elif fault == "failed":
                out["done"] = False
            elif fault == "missing":
                c.active = None
            elif fault == "empty":
                c.active.cases = 0
            elif fault == "shape":
                c.active.variables += 1
        return out

    d.bridge = unreliable
    d.load(target)
    assert c.opens == [target.as_posix()] and not c.activations
    assert "打开 B.sav" not in str(d.log[-1]) and "Active" in str(d.log)
    assert not d.key and not d.s.link and not d.s.ds and d._failed_key and not d.next
    d.bridge = original
    d.tick()
    d.tick()
    assert not d.key and not d.s.ds and not d.brain.heard and not f.ran
    assert not any(op == "snapshot" for op, _ in calls)


@pytest.mark.parametrize("fault", ["error", "no-data-field", "invalid-type"])
def test_first_open_needs_explicit_retry_after_unreadable_state(tmp_path, fault):
    d, f, c, calls = editor(None)
    target = tmp_path / "B.sav"
    shutil.copyfile(SAV, target)
    original = d.bridge

    def unreliable(op, **kw):
        if op == "state":
            if fault == "error":
                raise spss.SpssError("simulated state failure")
            return {} if fault == "no-data-field" else {"data": []}
        return original(op, **kw)

    d.bridge = unreliable
    d.load(target)
    assert d._failed_key and not d.key and "/retry" in str(d.log)
    d.bridge = original
    d.draw()
    d.tick()
    d.tick()
    assert not d.s.ds and not any(op == "snapshot" for op, _ in calls)
    ask(d, f, "/retry")
    d.tick()
    assert d.key == (c.active.path, c.active.name) and d.s.ds
    assert c.opens == [target.as_posix()] and not c.syntax and not d.brain.heard


def test_ambiguous_target_keeps_the_still_active_chat(tmp_path):
    first = Doc("A", str(tmp_path / "A.sav"))
    d, f, c, _ = editor(first)
    target = tmp_path / "B.sav"
    c.add(Doc("B", str(target)))
    c.add(Doc("Copy", target.as_posix()))
    original = d.chat["id"], d.key, d.s.ds
    d.load(target)
    untouched(c)
    assert c.active is first and not d._failed_key
    assert d.chat["id"] == original[0] and d.key == original[1] and d.s.ds is original[2]
    assert "打开 B.sav" not in str(d.log[-1]) and "Active" in str(d.log)


def test_converted_sheet_verifies_the_sav_but_shows_its_origin(tmp_path):
    d, _, c, calls = editor(None)
    sheet = tmp_path / "来访表.xlsx"
    shutil.copyfile(SAV.with_suffix(".xlsx"), sheet)
    d.load(sheet)
    saved = Path(c.active.path)
    assert saved.suffix == ".sav" and saved.is_file() and desk.origin(saved) == sheet
    assert not sheet.with_suffix(".sav").exists() and "打开 来访表.xlsx" in str(d.log[-1])
    assert [op for op, _ in calls] == ["open", "state"] and not c.syntax
