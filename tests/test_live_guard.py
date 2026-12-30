"""Synthetic SAV + recorded OMS only. Exercise desktop boundaries without a window, provider or SPSS."""
import io
import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pyreadstat
import pytest

from statside import ai, chats, connect, desk, interpretation, package, spss, publication
from export_fixture import only_result, preview_tool, approve_export
from statside.data import DataError
from statside.server import Session
from statside.worker import spss_worker as worker
from test_desk import FakeSpss, NoWindow, SAV, ask, my_files  # noqa: F401

Q = "男生和女生的焦虑有差别吗"
TT = [{"method": "ttest", "group": "gender", "targets": ["S1"]}]


class Experiments(FakeSpss):
    def __init__(self, path, a, b):
        super().__init__(path)
        self.a, self.b, self.live = a, b, a
        self.outputs = ["sav_ttest"] * 8
        self.calls = []
        self.after_run = self.on_snapshot = None

    def __call__(self, op, **req):
        self.calls.append((op, req))
        if op == "snapshot":
            if self.on_snapshot:
                return self.on_snapshot(req)
            Path(req["file"]).write_bytes(self.live)
            return dict(self.data, done=True)
        out = super().__call__(op, **req)
        if op == "run" and self.after_run:
            self.after_run()
        return out


@pytest.fixture
def pair(tmp_path, my_files, monkeypatch):
    a = SAV.read_bytes()
    df, meta = pyreadstat.read_sav(str(SAV), user_missing=True)
    # Keep the case count, variable count, groups, paths and names. Change real observations.
    df["gender"] = 3 - df["gender"]
    path = tmp_path / "same.sav"
    pyreadstat.write_sav(df, str(path), column_labels=meta.column_names_to_labels,
                        variable_value_labels=meta.variable_value_labels)
    b = path.read_bytes()
    path.write_bytes(a)
    f = Experiments(path, a, b)
    d = desk.Desk(f, tmp_path / "home"/"memory.json", ai.Config(), NoWindow())
    d.brain = object()  # No transport. Local commands only.
    monkeypatch.setattr(desk.connect, "house", lambda *_: None)
    monkeypatch.setattr(d, "think", lambda *_: None)
    d.tick()
    d.tick()
    assert d.key and d.s.ds is not None
    d.chat["title"] = "A"
    return d, f


def analysed(pair):
    d, f = pair
    d.work("A", lambda: d.do(Q, TT), Q)
    record, = d.s.done.values()
    assert "t(321)" in str(record["result"])
    return record["record_ref"]


@pytest.mark.parametrize("request_text", ["/check", "/paper", "detail", "syntax", "report", "pack", "redo"])
def test_same_name_path_and_size_cannot_reuse_results(pair, tmp_path, request_text):
    d, f = pair
    ref = analysed(pair)
    f.live = f.b
    if request_text.startswith("/"):
        ask(d, f, request_text)
    elif request_text in ("report", "pack"):
        kind = "word" if request_text == "report" else "zip"
        d.work("verify", lambda: publication.offer(d, only_result(d), kind), request_text)
    elif request_text == "redo":
        assert not hasattr(d, "redo")
        d.work("verify", lambda: d.catch_up(rerun=True), request_text)
    else:
        # Exercise the boundary even when the natural-language route requires an agent.
        d.work("verify", getattr(d, request_text), request_text)
    answer = "\n".join(d.log[-1][1])
    assert d.s.analysis_hold and ref not in answer and "t(321)" not in answer
    assert not d.asked and len(f.ran) == 1
    assert not list(tmp_path.glob("*.docx")) and not list(tmp_path.glob("*.zip"))


def scripted_proposal(pair, monkeypatch, tool, question):
    from test_agent import FakeAgent
    d, f = pair
    d.brain = FakeAgent(d)
    monkeypatch.setattr(desk.process, "ready", lambda: False)
    monkeypatch.setattr(d, "think", desk.Desk.think.__get__(d))

    approve_export(monkeypatch)
    d.brain.script = [preview_tool(tool)]
    ask(d, f, question)
    assert d.asked


@pytest.mark.parametrize("change", ["switched", "external", "during-save", "cancel", "undo", "later-preview"])
def test_expired_preview_never_issues_a_save_to_a_new_provider(pair, monkeypatch, change):
    d, f = pair
    analysed(pair)
    provider = connect.House("openai-completions", "https://first.invalid", "first", "dummy")
    replacement = connect.House("openai-completions", "https://second.invalid", "second", "dummy")
    monkeypatch.setattr(d, "_scope_provider", lambda: provider)
    scripted_proposal(pair, monkeypatch, "word", "写报告")
    first = d.asked[0]
    issued = []

    def record(owner, house, instructions, payload, *, proposal):
        nonlocal provider
        assert owner is d and house == provider and instructions == publication.SAVE
        issued.append(proposal)
        args = {"preview_id": json.loads(payload)["preview_id"]}
        receipt, bad = proposal.call("save_report", args)
        assert not bad and receipt["recorded"] and not receipt["saved"]
        provider = replacement
        return ""

    monkeypatch.setattr(interpretation, "ask", record)
    if change == "switched":
        d.brain_changed()
    elif change in ("external", "during-save"):
        if change == "external":
            provider = replacement
        ask(d, f, "1")
    elif change == "later-preview":
        d.brain.script = [preview_tool("word")]
        ask(d, f, "重新预览")
        assert d.asked and d.asked[0] is not first
        first()
        assert d.asked and not issued
        ask(d, f, "2")
    else:
        ask(d, f, "2" if change == "cancel" else "/undo")
    first()
    assert len(issued) == int(change == "during-save")
    assert not d.asked and not d.mine() and not list(d.folder().glob("*.docx"))
    assert len(f.ran) == 1 and not (d.home / "errors.txt").exists()


@pytest.mark.parametrize("fault", ["absent", "reused-id", "duplicate", "extra-field"])
def test_overwrite_requires_one_new_save_ticket(pair, monkeypatch, fault):
    d, f = pair
    ref = analysed(pair)
    scripted_proposal(pair, monkeypatch, "word", "生成第一版")
    approved = interpretation.ask
    ids = []

    def save(owner, house, instructions, payload, *, proposal):
        assert owner is d and type(proposal) is publication.Save
        assert instructions == publication.SAVE and json.loads(payload)["ids"] == [ref]
        ids.append(json.loads(payload)["preview_id"])
        if len(ids) == 1:
            return approved(owner, house, instructions, payload, proposal=proposal)
        assert len(ids) == 2 and ids[1] != ids[0]
        args = {"preview_id": ids[1]}
        if fault == "absent":
            return "saved"
        if fault == "reused-id":
            args["preview_id"] = ids[0]
        if fault == "extra-field":
            args["path"] = "other.docx"
        if fault == "duplicate":
            assert not proposal.call("save_report", args)[1]
        assert proposal.call("save_report", args)[1]
        return ""

    monkeypatch.setattr(interpretation, "ask", save)
    assert not ids and not d.mine()
    ask(d, f, "1")
    report = d.mine()
    assert report and len(ids) == 1
    before, modified = report.read_bytes(), report.stat().st_mtime_ns
    d.brain.script = [preview_tool("word")]
    ask(d, f, "覆盖之前的报告")
    assert len(d.asked) == 3 and len(ids) == 1
    retry = d.asked[1]
    ask(d, f, "2")
    retry()
    assert len(ids) == 2 and not d.asked and len(f.ran) == 1
    assert report.read_bytes() == before and report.stat().st_mtime_ns == modified
    assert list(d.folder().glob("*.docx")) == [report] and not (d.home / "errors.txt").exists()


@pytest.mark.parametrize("tool, question", [("word", "写报告"), ("zip", "复现包")])
@pytest.mark.parametrize("replace_source", [True, False])
def test_harness_tool_confirmation_is_bound_to_source(pair, tmp_path, monkeypatch, tool, question, replace_source):
    d, f = pair
    ref = analysed(pair)
    scripted_proposal(pair, monkeypatch, tool, question)
    assert d.asked and not list(tmp_path.glob("*.docx")) and not list(tmp_path.glob("*.zip"))
    if replace_source:
        f.live = f.b
    ask(d, f, "1")
    if replace_source:
        assert d.s.analysis_hold and len(f.ran) == 1
        assert not list(tmp_path.glob("*.docx")) and not list(tmp_path.glob("*.zip"))
    elif tool == "word":
        assert not d.s.analysis_hold and len(f.ran) == 1 and d.mine()
        with zipfile.ZipFile(d.mine()) as doc:
            assert ref.encode() in doc.read("word/document.xml")
    else:
        assert not d.s.analysis_hold and len(f.ran) == 2
        archive, = tmp_path.glob("*.zip")
        with zipfile.ZipFile(archive) as z:
            assert z.read("data.sav") == f.a


@pytest.mark.parametrize("choice", ["1", "2"])
def test_word_update_or_copy_cannot_follow_live_replacement(pair, tmp_path, monkeypatch, choice):
    d, f = pair
    ref = analysed(pair)
    scripted_proposal(pair, monkeypatch, "word", "写报告")
    ask(d, f, "1")
    original = d.mine()
    before = original.read_bytes()
    with zipfile.ZipFile(original) as doc:
        assert ref.encode() in doc.read("word/document.xml")
    scripted_proposal(pair, monkeypatch, "word", "写报告")
    assert "另存" in str(d.log[-1])
    f.live = f.b
    ask(d, f, choice)
    assert d.s.analysis_hold and len(f.ran) == 1
    assert list(tmp_path.glob("*.docx")) == [original] and original.read_bytes() == before


def test_approval_no_longer_matches_after_preview(pair):
    d, f = pair
    d.work("方案", lambda: d.show_plan([dict(question=Q, steps=TT, titles=["t"], why="两组")], []), Q)
    f.live = f.b
    ask(d, f, "1")
    assert d.s.analysis_hold and not d.s.done and not d.agreed and not f.ran


def test_no_live_snapshot_on_idle_or_preview_listing(pair):
    d, f = pair
    f.calls.clear()
    for _ in range(10):
        d.tick()
    ask(d, f, "/history")
    assert not any(op in ("snapshot", "open", "run") for op, _ in f.calls)


@pytest.mark.parametrize("what", ["write", "zip", "redo", "catch_up"])
def test_resumed_report_cannot_rerun_an_old_plan_on_b(pair, what, tmp_path):
    d, f = pair
    analysed(pair)
    approved = only_result(d)
    d.s.done.clear()
    f.live = f.b
    try:
        if what == "redo":
            assert not hasattr(d, "redo")
            d.catch_up(rerun=True)
        else:
            getattr(d, what)(**({"selection": approved} if what in {"write", "zip"} else {}))
    except DataError:
        pass
    assert d.s.analysis_hold and len(f.ran) == 1
    assert not list(tmp_path.glob("*.docx")) and not list(tmp_path.glob("*.zip"))


@pytest.mark.parametrize("phase", ["submit", "completed", "verify_failed"])
def test_rejects_a_late_or_unverifiable_table(pair, phase):
    d, f = pair
    ready = d.s.prepare(Q, d.setup, TT)
    if phase == "submit":
        f.live = f.b
    elif phase == "completed":
        f.after_run = lambda: setattr(f, "live", f.b)
    else:
        f.after_run = lambda: setattr(f, "on_snapshot", lambda _: {"done": False})
    with pytest.raises(DataError):
        d.s.run(ready)
    assert len(f.ran) == int(phase != "submit") and not d.s.done and not d.s.plans and d.s.analysis_hold


def test_switch_after_poll_does_not_activate_previous_source(pair):
    d, f = pair
    analysed(pair)
    f.data = f.data | {"name": "Other"}
    f.calls.clear()
    d.check()
    assert d.s.analysis_hold and "t(321)" not in str(d.log[-1])
    assert not any(op in {"snapshot", "run", "open"} for op, _ in f.calls)


def test_unchanged_report_and_replication_keep_valid_records(pair, tmp_path, monkeypatch):
    d, f = pair
    ref = analysed(pair)
    d.check()
    assert ref in str(d.log[-1])
    scripted_proposal(pair, monkeypatch, "word", "写报告")
    assert not d.mine() and len(f.ran) == 1
    ask(d, f, "1")
    scripted_proposal(pair, monkeypatch, "zip_with_word", "生成包含报告的复现包")
    assert not list(tmp_path.glob("*.zip")) and len(f.ran) == 1
    ask(d, f, "1")
    assert len(f.ran) == 2 and d.mine()
    with zipfile.ZipFile(next(tmp_path.glob("*.zip"))) as z:
        assert z.read("data.sav") == f.a
        with zipfile.ZipFile(io.BytesIO(z.read("report.docx"))) as w:
            assert ref.encode() in w.read("word/document.xml")
    assert all(r.get("active_only") for op,r in f.calls if op in ("snapshot", "run"))


@pytest.mark.parametrize("kind", ["word", "zip"])
def test_guard_final_publication_after_build(pair, tmp_path, kind, monkeypatch):
    d, f = pair
    analysed(pair)
    obj, method = (d.s, "report") if kind == "word" else (package, "make")
    build = getattr(obj, method)
    def change(*a, **kw):
        result = build(*a, **kw)
        f.live = f.b
        return result
    monkeypatch.setattr(obj, method, change)
    with pytest.raises(DataError):
        (d.write if kind == "word" else d.zip)(selection=only_result(d))
    assert not list(tmp_path.glob("*.docx")) and not list(tmp_path.glob("*.zip"))


def test_live_read_disconnect_after_submit_is_persisted_and_never_retried(pair):
    d, f = pair
    def dead(_):
        raise ConnectionError("private channel metadata")
    f.after_run = lambda: setattr(f, "on_snapshot", dead)
    d.work("test", lambda: d.do(Q, TT), Q)
    assert len(f.ran)==1 and not d.s.done and d.s.analysis_hold and not d.s.plans
    assert chats.latest(d.home,d.data["path"])["bridge_interrupted"]
    assert "private channel metadata" not in str(d.log)


@pytest.mark.parametrize("disconnect", [True, False])
def test_failed_replication_never_writes_an_unverified_archive(pair, tmp_path, disconnect):
    d, f = pair
    analysed(pair)
    def replace():
        if disconnect:
            raise ConnectionError("private")
        f.live = f.b
    f.after_run = replace
    with pytest.raises(DataError):
        d.zip(selection=only_result(d))
    assert len(f.ran) == 2 and d.s.analysis_hold and not list(tmp_path.glob("*.zip"))


def test_non_desktop_runners_do_not_start_a_bridge(pair):
    d, f = pair
    f.calls.clear()
    from test_desk import REAL
    s = Session(runner=lambda *_: (REAL/"sav_ttest.xml").read_bytes())
    s.open("sample.sav", f.a, dict(d.s.link))
    s.run(s.prepare(Q, d.setup, TT))
    assert s.report({"setup": d.setup})[1].startswith(b"PK") and not f.calls


def test_explicit_rebind_after_replacement_has_only_b_in_check_and_word(pair, monkeypatch):
    d, f = pair
    old_ref, old_stamp = analysed(pair), d.stamp
    f.live = f.b
    d.check()
    assert d.s.analysis_hold and len(f.ran) == 1
    d._bind(f.data)
    assert d.stamp != old_stamp and not d.s.done and not d.chat["plans"]
    # Only gender differs. The two score vectors still match the recorded correlation.
    f.outputs = ["sav_correlation"]
    d.work("B", lambda: d.do("焦虑和社会支持有关系吗", [
        {"method": "correlation", "targets": ["S1", "S2"]}]), "B")
    record, = d.s.done.values()
    d.check()
    assert record["record_ref"] in str(d.log[-1]) and old_ref not in str(d.log[-1])
    scripted_proposal(pair, monkeypatch, "word", "为新数据生成报告")
    assert not d.mine() and len(f.ran) == 2
    ask(d, f, "1")
    with zipfile.ZipFile(d.mine()) as doc:
        text = "".join(ET.fromstring(doc.read("word/document.xml")).itertext())
    assert record["record_ref"] in text and old_ref not in text
    assert "r(321)" in text and "t(321)" not in text


@pytest.mark.parametrize("action", ["update", "copy", "package"])
def test_delayed_export_choice_cannot_move_to_a_new_binding(pair, action, tmp_path, monkeypatch):
    d, f = pair
    analysed(pair)
    scripted_proposal(pair, monkeypatch, "word", "写报告")
    ask(d, f, "1")
    old = d.mine()
    before = old.read_bytes()
    scripted_proposal(pair, monkeypatch, "zip" if action == "package" else "word", "再预览一次")
    callback = d.asked[int(action == "update")]
    f.live = f.b
    d._bind(f.data)
    f.outputs = ["sav_correlation", "sav_correlation"]
    d.work("B", lambda: d.do("焦虑和社会支持有关系吗", [
        {"method": "correlation", "targets": ["S1", "S2"]}]), "B")
    assert d.s.done and not d.s.analysis_hold
    callback()
    assert old.read_bytes() == before and list(tmp_path.glob("*.docx")) == [old]
    assert len(f.ran) == 2 and not list(tmp_path.glob("*.zip"))


def test_worker_reply_must_not_claim_a_different_dataset(pair):
    d, f = pair
    def forged(op, **kw):
        out = f(op, **kw)
        return out | {"name": "Other", "path": ""} if op == "run" else out
    d.bridge = forged
    with pytest.raises(DataError):
        d.s.run(d.s.prepare(Q, d.setup, TT))
    assert not d.s.done and d.s.analysis_hold and len(f.ran)==1


@pytest.mark.parametrize("fresh", [False, True])
def test_post_run_allows_only_the_missing_values_just_submitted(pair, tmp_path, fresh):
    d, f = pair
    d.setup["missing"] = [{"variable": "age", "value": 999}]
    df, meta = pyreadstat.read_sav(str(SAV), user_missing=True)
    df["S1_score"] = 42.
    def save(code):
        path = tmp_path / "derived.sav"
        pyreadstat.write_sav(df, str(path), column_labels=meta.column_names_to_labels,
                            variable_value_labels=meta.variable_value_labels, missing_ranges={"age": [code]})
        f.live = path.read_bytes()
    step = {"method": "regression", "outcome": "S1", "predictors": ["S2", "gender", "age"]}
    ready = d.s.prepare("用社会支持、性别和年龄预测焦虑，做多元线性回归。", d.setup, [step])
    assert "MISSING VALUES age (999)." in ready["syntax"]
    f.outputs = ["sav_regression"]
    f.after_run = lambda: save(999)
    d.s.run(ready)
    d.s.ensure_reportable(d.setup)
    assert not d.s.ds.var("age").missing_ranges and "S1_score" not in d.s.ds.frame
    # A fresh chat on the same document retains valid SPSS dictionary changes.
    if fresh:
        ask(d, f, "/new")
        assert not d.s.done
        d.s.require_live(d.setup)
    save(998)
    with pytest.raises(DataError):
        (d.s.require_live if fresh else d.s.ensure_reportable)(d.setup)
    assert d.s.analysis_hold and len(f.ran) == 1


def test_one_shot_reader_checks_active_source_without_a_real_client(pair, monkeypatch):
    d, f = pair
    def read(_):
        return dict(f.data, open=[f.data]), f.a
    def client(req, folder):
        assert req["active_only"] and req["op"] == "snapshot"
        return f(**req)
    monkeypatch.setattr(spss, "read_active", read)
    monkeypatch.setattr(spss, "_call", client)
    session = Session(runner=lambda *_: pytest.fail("must not submit to B"))
    session.open_from_spss({})
    ready = session.prepare(Q, d.setup, TT)
    f.live = f.b
    with pytest.raises(spss.SpssError):
        session.run(ready)
    assert session.analysis_hold and not session.done and not session.plans


def test_no_automatic_replay_if_worker_rejects_the_current_source(pair):
    d, f = pair
    bridge = d.bridge
    attempts = []
    def race(op, **kw):
        if op == "run":
            attempts.append(kw)
            return {"gone": True, "done": False}
        return bridge(op, **kw)
    d.bridge = race
    with pytest.raises(DataError):
        d.s.run(d.s.prepare(Q, d.setup, TT))
    assert d.s.analysis_hold and len(attempts) == 1 and not d.s.done


@pytest.mark.parametrize("active_index", [0, 1])
@pytest.mark.parametrize("op", ["snapshot", "run"])
def test_worker_active_only_has_no_activation_or_fallback(tmp_path, op, active_index):
    docs = [SimpleNamespace(GetDatasetName=lambda n=n:n, GetDocumentPath=lambda n=n:n+".sav",
                            GetCaseCount=lambda:5, GetVariableCount=lambda:2, IsModified=lambda:True)
            for n in ("A","B")]
    file = tmp_path/"result"
    calls = []
    def run(text):
        calls.append(text)
        file.write_text("synthetic", encoding="utf8")
    c = SimpleNamespace(GetActiveDataDoc=lambda:docs[active_index], RunSyntax=run,
                        GetDataDocuments=lambda:SimpleNamespace(Size=lambda:2, GetItemAt=docs.__getitem__))
    req = dict(op=op, name="A", path="A.sav", cases=5, variables=2, active_only=True,
               file=str(file),syntax="FREQUENCIES x.")
    out = worker.handle(c, req)
    assert out["done"] is (active_index==0)
    assert len(calls)==int(active_index==0)
    assert not any("DATASET ACTIVATE" in x for x in calls)
