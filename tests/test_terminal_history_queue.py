"""Exercise the terminal submission queue and startup file handoff without a GUI or SPSS."""

from pathlib import Path

import pandas as pd
import pyreadstat
import pytest

from statside import desk
from statside.worker import spss_worker as worker
import test_desk
from test_desk import my_files  # noqa: F401
from test_history_navigation import archived
from test_open_binding import editor, offline  # noqa: F401
from test_queued_consent import submit, ui  # noqa: F401
from test_worker_target_identity import Client, Doc
from typed_fixture import typed  # noqa: F401


def attach_terminal(d, ui):
    """Run the real queue and window input methods with synchronous, headless rendering."""
    def render(want, same, slow):
        ui.all = want
        ui.t.still.set()

    ui.all = []
    ui.change = render
    ui.spin = lambda: None
    ui.t.alive = lambda: True
    ui.t._do = lambda job: job(ui)
    d.term = ui.t
    d.draw()


def test_failed_history_switch_never_sends_the_queued_question_to_the_source(typed, ui):
    d, f = typed.d, typed.f
    original = d.chat["id"], d.key
    target = d.file.with_name("B.sav")
    target.write_bytes(d.file.read_bytes())
    other = archived(d, target)
    attach_terminal(d, ui)
    submit(ui, "/resume 实验乙")
    d.tick()
    submit(ui, "1")
    d.tick()
    assert d.archive.selected["id"] == other["id"] and "/switch" in ui.status

    question = "只看乙问卷，乙组有哪些变量？"
    assert not ui.t.reply(question)
    opens = []

    def bridge(op, **kw):
        if op == "open":
            assert kw["history"] and Path(kw["file"]) == target
            assert kw["expected"] == {k: f.data[k] for k in ("name", "path")}
            opens.append(kw)
            # Enter while the worker is still opening B, before A is read back.
            submit(ui, question)
            return {"done": False}
        return f(op, **kw)

    d.bridge = bridge
    submit(ui, "/switch")
    d.tick()
    assert len(opens) == 1 and not d.archive and (d.chat["id"], d.key) == original
    assert "未恢复旧聊天" in str(ui.entries)
    typed.action = (question, lambda _: "收到。")
    try:
        d.tick()
    finally:
        typed.action = None
    assert not typed.turns and question not in str(d.log) and not f.ran
    assert not ui.t.sent and not ui.t.taken and question not in ui.past

    # Discarding a stale submission must not disable the next deliberate question in A.
    fresh = "甲问卷有哪些变量？"
    submit(ui, fresh)
    d.draw()  # An ordinary redraw on the same page must preserve a queued question.
    typed.action = (fresh, lambda _: "收到。")
    try:
        d.tick()
    finally:
        typed.action = None
    assert [q for q, _ in typed.turns] == [fresh] and question not in typed.inputs[0]
    assert (d.chat["id"], d.key) == original and not f.ran


def test_worker_rejects_unbound_open_with_active_source(tmp_path):
    # Reproduce the old cold-start payload separately from Desk's one-shot handoff.
    client = Client(Doc("A", str(tmp_path / "A.sav")))
    request = {"op": "open", "file": (tmp_path / "B.sav").as_posix(), "expected": None}
    assert worker.handle(client, request) == {"done": False}
    assert client.active is client.docs[0] and not client.opens and not client.activations and not client.syntax


@pytest.mark.parametrize("changed", [False, True], ids=["active-A", "active-changed-before-open"])
def test_cold_file_handoff_binds_the_observed_active_before_open(tmp_path, monkeypatch, changed):
    # editor(None) has not polled yet. Its bridge delegates open to the real worker handler.
    d, f, client, calls = editor(None)
    source, target = tmp_path / "A.sav", tmp_path / "B.sav"
    for path, score in ((source, 1), (target, 2)):
        pyreadstat.write_sav(pd.DataFrame({"id": [1, 2, 3, 4], "score": [score] * 4}), path)
    first = client.active = client.add(Doc("A", str(source)))
    original = d.bridge

    def bridge(op, **kw):
        if op == "snapshot":
            assert Path(client.active.path) in (source, target)
            monkeypatch.setattr(test_desk, "SAV", Path(client.active.path))
        if op == "open" and changed:
            client.active = client.add(Doc("C", ""))
        return original(op, **kw)

    d.bridge = bridge
    assert not d.key and not calls
    desk.hand_over(d.home, target)
    for _ in range(6):
        d.tick()
    request, = [kw for op, kw in calls if op == "open"]
    operations = [op for op, _ in calls]
    assert operations.index("state") < operations.index("open") and "state" in operations[operations.index("open") + 1:]
    assert request["file"] == target.as_posix() and not (d.home / "open").exists()
    assert request["expected"] == {"name": "A", "path": str(source)}, (calls, client.opens, d.key)
    assert first.modified and first in client.docs and not client.syntax and not f.ran and not d.brain.heard
    if changed:
        assert client.active.name == "C" and not client.opens and not client.activations
        assert not d.key and not d.s.link and "打开 B.sav" not in str(d.log)
    else:
        assert client.opens == [target.as_posix()] and not client.activations
        assert d.key == (client.active.path, client.active.name) and Path(d.s.link["path"]) == target
        assert d.s.ds.frame["score"].tolist() == [2] * 4
