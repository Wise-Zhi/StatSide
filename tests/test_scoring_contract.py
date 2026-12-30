"""Scoring and missing-value consent through the desktop's current Harness channel."""
from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile

import pandas as pd
import pyreadstat
import pytest
import test_desk

from statside import agent, clean_tools, file_consent, plan, sample_audit, scoring, spss_facts
from statside.data import DataError, Dataset, Variable
from statside.recognize import recognize
from statside.server import Session
from test_desk import ask, my_files  # noqa: F401
from test_desktop_harness_integrity import desktop  # noqa: F401


def dataset(columns):
    return Dataset("test.sav", "sav", pd.DataFrame(columns, dtype=float), [Variable(n) for n in columns])


def open_snapshot(h, tmp_path, monkeypatch, frame, *, missing=None, **metadata):
    """Use the same SAV for import, live checks and the tool's dictionary."""
    path = tmp_path / "current.sav"
    pyreadstat.write_sav(frame, str(path), missing_ranges=missing, **metadata)
    monkeypatch.setattr(test_desk, "SAV", path)
    h.f.data = dict(h.f.data, path=str(path), cases=len(frame), variables=len(frame.columns))
    h.d._bind(h.f.data)
    assert h.d.file == path and h.d.chat["stamp"] == h.d.stamp
    assert h.d._proposal_current()
    assert h.d.s.ds.frame.equals(frame)
    return h.d.s.ds


@pytest.mark.parametrize("third,declared,n", [(22, False, 4), (60, False, 4), (22, True, 3)])
def test_real_extreme_is_not_a_missing_rule(desktop, tmp_path, monkeypatch, third, declared, n):
    d = desktop.d
    frame = pd.DataFrame({"age": [20, 21, third, 88]}, dtype=float)
    ds = open_snapshot(desktop, tmp_path, monkeypatch, frame, missing={"age": [88]} if declared else None)
    assert ds.var("age").missing_ranges == ([(88, 88)] if declared else [])
    v, = d.s.profile["variables"]
    assert v["valid"] == n and v["missing"] == 4 - n
    assert not d.setup["missing"]
    assert len(plan.Context(ds, d.setup).valid("age")) == n
    assert spss_facts.inspect(d, ["age"])["fields"][0]["nonmissing_n"] == n
    receiver = clean_tools.Receiver(d.s, ds)
    response, bad = receiver.call("inspect_clean", {"fields": ["age"],
                                  "checks": [{"op": "equal", "field": "age", "value": 88}]})
    assert not bad and response["match_counts"] == [1]
    assert response["fields"][0]["valid"] == n and response["fields"][0]["declared_missing"] == 4 - n
    assert ds.frame.equals(frame) and not d.setup["missing"]
    built = plan.build(ds, d.setup, [{"method": "descriptives", "targets": ["age"]}], structured=True)
    assert "MISSING VALUES age" not in built["syntax"]


def test_observed_endpoints_must_not_compile_a_reverse_key():
    ds = dataset({"Q1": [1, 2, 3, 4], "Q2": [2, 3, 4, 1], "Q3": [4, 3, 2, 1], "age": [20, 21, 22, 88]})
    scale, = recognize(ds)["scales"]
    setup = {"scales": [scale | {"reverse": ["Q3"]}], "missing": []}
    assert "age" in plan.build(ds, setup, [{"method": "descriptives", "targets": ["age"]}], structured=True)["syntax"]
    for structured in (True, False):
        with pytest.raises(plan.PlanError, match="范围|range"):
            plan.build(ds, setup, [{"method": "descriptives", "targets": ["S1"]}], structured=structured)


@pytest.mark.parametrize("method,formula", [("sum", "SUM.3"), ("mean", "MEAN.3")])
def test_unlabelled_sample_needs_actual_key_before_scoring(desktop, tmp_path, monkeypatch, method, formula):
    h, d = desktop, desktop.d
    frame = pd.DataFrame({"Q1": [1, 2, 3, 4], "Q2": [2, 3, 4, 1], "Q3": [4, 3, 2, 1]}, dtype=float)
    open_snapshot(h, tmp_path, monkeypatch, frame)
    assert d.setup["scales"][0]["max"] is None
    q = f"Q1 Q2 Q3, reverse Q3, 1–5, use {method}."
    key = dict(id="S1", name="Survey Scale", reverse=["Q3"], items=list(frame.columns), score=method)
    h.send(q, ("set_scales", {"scales": [key], "evidence": q}))
    assert h.calls[-1][-1] and not d._score_offer and not d.sure
    h.send(q, ("set_scales", {"scales": [key | dict(min=1, max=5)], "evidence": q}))
    assert not h.calls[-1][-1] and d.setup["scales"][0]["max"] is None
    ask(d, h.f, "确认计分")
    assert d.sure
    scale, = spss_facts.inspect(d, ["S1"])["fields"]
    assert scale["confirmed"] and (scale["min"], scale["max"], scale["score"]) == (1, 5, method)
    step = {"method": "descriptives", "targets": ["S1"]}
    syntax = plan.build(d.s.ds, d.setup, [step], structured=True)["syntax"]
    assert "COMPUTE Q3_R = 6 - Q3." in syntax and "5 - Q3." not in syntax
    assert f"{formula}(Q1, Q2, Q3_R)" in syntax and not h.f.ran


@pytest.mark.parametrize("value", [True, "999", None, float("nan"), float("inf"), 43210])
def test_missing_code_requires_an_observed_finite_numeric_value(desktop, value):
    box = agent.Box(desktop.d)
    box.begin("Please set the missing code for age.")
    result, bad = box.call("set_scales", {"scales": [], "evidence": box.q,
                                          "missing": [{"variable": "age", "value": value}]})
    assert bad and result.get("error") and not box.wants and not desktop.d.setup["missing"]


def test_new_key_for_raw_columns_requires_the_full_definition(desktop):
    d = desktop.d
    q = "Use a new score A with Q1 and Q4, 1 to 5, total, reverse Q1."
    key = dict(id="A", name="Short form", items=["Q1", "Q4"], reverse=["Q1"], min=1, max=5, score="sum")
    desktop.send(q, ("set_scales", {"scales": [key], "evidence": q}))
    assert not desktop.calls[-1][-1] and len(d.setup["scales"]) == 2
    ask(d, desktop.f, "确认计分")
    assert d.sure and len(d.setup["scales"]) == 3
    syntax = plan.build(d.s.ds, d.setup, [{"method": "descriptives", "targets": ["A"]}], structured=True)["syntax"]
    assert "COMPUTE Q1_R = 6 - Q1." in syntax and "SUM.2(Q1_R, Q4)" in syntax


def test_key_changes_membership_bounds_and_aggregation_only_after_consent(desktop):
    h = desktop
    before = deepcopy(h.d.setup)
    question = "把 S1 改成 Q1、Q2、Q3 的均分，1 到 5 分，只有 Q3 反向。"
    scale = dict(id="S1", name="焦虑", items=["Q1", "Q2", "Q3"], reverse=["Q3"], min=1, max=5, score="mean")
    h.send(question, ("set_scales", {"scales": [scale], "evidence": question}))
    assert not h.calls[-1][-1] and h.d.setup == before and not h.f.ran
    preview = " ".join(h.d.log[-1][1])
    assert all(token in preview for token in ("Q1", "Q2", "Q3", "1–5", "均分", question))
    ask(h.d, h.f, "确认计分")
    assert h.d.sure and h.d.setup["scales"][0]["items"] == scale["items"]
    built = plan.build(h.d.s.ds, h.d.setup, [{"method": "descriptives", "targets": ["S1"]}], structured=True)
    assert "COMPUTE Q3_R = 6 - Q3." in built["syntax"]
    assert "MEAN.3(Q1, Q2, Q3_R)" in built["syntax"]
    assert not h.f.ran


def test_missing_code_needs_its_own_reviewable_proposal(desktop):
    h = desktop
    assert not h.d.setup["missing"]
    q = "将 age 的 999 设为缺失，其他字段不变。"
    rules = [{"variable": "age", "value": 999}]
    h.send(q, ("set_scales", {"scales": [], "missing": rules, "evidence": q}))
    assert not h.calls[-1][-1] and not h.d.setup["missing"]
    assert "age" in str(h.d.log[-1]) and "999" in str(h.d.log[-1])
    ask(h.d, h.f, "确认计分")
    assert h.d.setup["missing"] == rules and not h.d.sure
    assert len(plan.Context(h.d.s.ds, h.d.setup).valid("age")) == 322
    fact, = spss_facts.inspect(h.d, ["age"])["fields"]
    assert fact["additional_missing_codes"] == [999] and fact["nonmissing_n"] == 322
    assert not h.f.ran


def test_withdrawing_a_missing_rule_reopens_only_the_invalidated_key(desktop, tmp_path, monkeypatch):
    d = desktop.d
    frame, meta = pyreadstat.read_sav(str(test_desk.SAV), user_missing=True)
    frame.loc[0, "Q3"] = 99
    ds = open_snapshot(desktop, tmp_path, monkeypatch, frame, column_labels=meta.column_names_to_labels,
                       variable_value_labels=meta.variable_value_labels)
    assert ds.valid("Q3").eq(99).sum() == 1 and not d.setup["missing"]
    q = "S1 计总分，Q3 反向，1 到 5 分，Q3 的 99 记为缺失。"
    rule = dict(id="S1", name="焦虑", reverse=["Q3"], min=1, max=5, score="sum")
    code = [{"variable": "Q3", "value": 99}]
    desktop.send(q, ("set_scales", {"scales": [rule], "missing": code, "evidence": q}))
    ask(d, desktop.f, "确认计分")
    assert d.sure and d.setup["missing"] == code and not scoring.unresolved(ds, d.setup)

    # Reinstating a valid observation is allowed. It can invalidate an earlier key.
    for text, missing in (("撤销 Q3 的缺失码，保留 99。", []), ("Q3 的 99 记为缺失。", code)):
        before = deepcopy(d.setup)
        desktop.send(text, ("set_scales", {"scales": [], "missing": missing, "evidence": text}))
        assert d._score_offer and d.setup == before
        ask(d, desktop.f, "确认计分")
        assert d.setup["missing"] == missing and not d.sure
        assert scoring.needs_review(d, {"targets": ["S1"]})
        assert not scoring.needs_review(d, {"targets": ["S2", "age"]})
        assert set(scoring.unresolved(ds, d.setup)) == (set() if missing else {"S1"})
        assert d.chat["scoring_review"] == d._scoring_review() and not desktop.f.ran
    pd.testing.assert_frame_equal(ds.frame, frame)


def test_age_preview_does_not_require_unrelated_scale_confirmation(desktop):
    h = desktop
    assert h.d.setup["scales"] and not h.d.sure
    step = {"method": "descriptives", "targets": ["age"]}
    offer = h.propose("计算年龄均值", "propose_analysis", {"mode": "all", "steps": [step]})
    assert offer.unchanged(h.d, h.d._scope_provider())
    assert not h.d._score_offer and not h.d.sure and not h.f.ran


@pytest.mark.parametrize("key", [
    {"min": False, "max": 5}, {"min": "1", "max": 5}, {"min": 1}, {"max": 5, "min": 5},
    {"items": ["Q1", "Q1"]}, {"items": ["Q1", "ID"]}, {"items": ["Q2"]},
    {"score": "median"}, {"max": 4, "min": 1}, {"score": None}, {"unexpected": True},
])
def test_invalid_key_cannot_reach_consent(desktop, key):
    d = desktop.d
    before = deepcopy(d.setup)
    box = agent.Box(d)
    box.begin("Q1 需要反向计分")
    result, bad = box.call("set_scales", {"scales": [dict(id="S1", name="量表", reverse=["Q1"]) | key],
                                          "evidence": box.q})
    assert bad and result.get("error") and not box.wants and d.setup == before


@pytest.mark.parametrize("changed", [False, True])
def test_evidence_is_current_and_verbatim_and_the_document_must_stay_authorized(desktop, changed):
    d = desktop.d
    q = "Q3   is reversed."
    rule = {"scales": [dict(id="S1", name="Stress Scale", reverse=["Q3"])]}
    box = agent.Box(d)
    box.begin(q)
    for quote in ("Q3 is reversed.", "q3   is reversed.", "   ", None):
        assert box.call("set_scales", rule | {"evidence": quote})[1] and not box.wants
    desktop.send(q)
    question = "Use the key in key.txt to update the scoring."
    box.begin(question)
    assert box.call("set_scales", rule | {"evidence": q})[1]
    path = d.folder() / "key.txt"
    path.write_text(q, encoding="utf-8")
    d.chat["read"].append(path.name)  # A stale legacy entry grants no permission.
    assert box.call("set_scales", rule | {"evidence": q})[1]
    read = ("read_document", {"name": path.name})
    desktop.send(question, read)
    request = d.pending
    assert isinstance(request, file_consent.Request) and request.question == question and request.path == path
    assert "waiting" in desktop.calls[-1][2] and "text" not in desktop.calls[-1][2]
    assert not d._read_access and not d._score_offer and not d.sure
    # Approval resumes the original question with a new Harness turn ID.
    desktop.expected = request.question
    desktop.actions = [read, ("set_scales", rule | {"evidence": q})]
    try:
        ask(d, desktop.f, "可以")
    finally:
        desktop.expected = None
    assert desktop.turns[-1][1] != desktop.turns[-2][1]
    assert desktop.calls[-2][2]["text"] == q and not desktop.calls[-2][-1]
    assert not desktop.calls[-1][-1] and desktop.calls[-1][2]["reverse_confirmed"] is False
    assert d._score_offer and not d.pending and not d._read_access and not d.sure
    assert "Stress Scale" in str(d.log[-1]) and q in str(d.log[-1])
    if changed:
        path.write_text("Key withdrawn.", encoding="utf-8")
    ask(d, desktop.f, "确认计分")
    if changed:
        assert not d.sure and d.setup["scales"][0]["name"] != "Stress Scale"
    else:
        assert d.sure and d.setup["scales"][0]["name"] == "Stress Scale" and d.why == q
    assert not d._score_offer and not d._read_access and not desktop.f.ran
    desktop.send(question, read)
    assert isinstance(d.pending, file_consent.Request) and d.pending is not request
    assert "waiting" in desktop.calls[-1][2] and "text" not in desktop.calls[-1][2]
    ask(d, desktop.f, "不用")
    assert not d._read_access and not d.pending and not d._score_offer and not desktop.f.ran


def test_incomplete_scale_does_not_block_an_independent_key(desktop, tmp_path, monkeypatch):
    d = desktop.d
    frame, meta = pyreadstat.read_sav(str(test_desk.SAV), user_missing=True)
    # The second scale has no dictionary endpoints and one oppositely coded item.
    frame["Q11"] = 8 - frame["Q11"]
    labels = {k: v for k, v in meta.variable_value_labels.items() if k not in d.setup["scales"][1]["items"]}
    open_snapshot(desktop, tmp_path, monkeypatch, frame, column_labels=meta.column_names_to_labels,
                  variable_value_labels=labels)
    second = d.setup["scales"][1]
    assert second["min"] is second["max"] is None and "Q11" in second["reverse"]
    q = "Q3 反向，S1 为总分"
    desktop.send(q, ("set_scales", {"scales": [dict(id="S1", name="焦虑", reverse=["Q3"], score="sum")],
                                    "evidence": q}))
    ask(d, desktop.f, "确认计分")
    assert not scoring.needs_review(d, {"targets": ["S1"]})
    assert scoring.needs_review(d, {"approved_plan": [{"steps": [{"outcome": "S2"}]}]})
    assert not scoring.needs_review(d, {"targets": ["age"], "reason": "S2"})
    assert scoring.needs_review(d, {"custom_syntax": [{"syntax": "FREQUENCIES Q11_R."}]})
    assert not d.sure and not desktop.f.ran
    # Repeated reloads must preserve exactly the reviewed subset and its evidence.
    from statside import chats
    for _ in range(2):
        assert d.keep()
        saved = deepcopy(chats.latest(d.home, str(d.file)))
        assert d._restore(saved)
        assert not d.sure and d.why == q and d.setup["_reviewed_scales"] == ["S1"]
        assert d.chat["scoring_review"] == d._scoring_review()
        assert not scoring.needs_review(d, {"targets": ["S1"]})
        assert scoring.needs_review(d, {"targets": ["S2"]})
        assert not d._score_offer and not d._read_access and not desktop.f.ran
    d._bind(desktop.f.data, selected=saved)
    assert d.chat["scoring_review"] == d._scoring_review() and d.why == q
    assert not d.sure and d.setup["_reviewed_scales"] == ["S1"]
    assert not scoring.needs_review(d, {"targets": ["S1"]})
    assert scoring.needs_review(d, {"targets": ["S2"]})
    for field in ("why", "stamp", "rules", "approval"):
        altered = deepcopy(saved)
        if field == "rules":
            altered["setup"]["scales"][0]["reverse"] = []
        elif field == "approval":
            altered["setup"]["_reviewed_scales"].append("S2")
        else:
            altered[field] += "changed"
        assert d._restore(altered)
        assert not d.sure and not d.why and not d.setup.get("_reviewed_scales")
        assert all(scoring.needs_review(d, {"targets": [key]}) for key in ("S1", "S2"))
        assert not d.chat.get("scoring_review") and not desktop.f.ran


def test_restore_drops_unverified_sample_extrema_and_codes(desktop, tmp_path, monkeypatch):
    d = desktop.d
    frame, meta = pyreadstat.read_sav(str(test_desk.SAV), user_missing=True)
    open_snapshot(desktop, tmp_path, monkeypatch, frame, column_labels=meta.column_names_to_labels)
    assert d.s.profile["scales"][0]["min"] is d.s.profile["scales"][0]["max"] is None
    saved = deepcopy(d.chat)
    saved.update(sure=True, setup=deepcopy(d.setup))
    saved["setup"]["scales"][0].update(min=1, max=4, range_from_labels=False)
    saved["setup"]["missing"] = [{"variable": "age", "value": 999}]
    assert d._restore(saved) and not d.sure and not d.setup["missing"]
    assert d.setup["scales"][0]["max"] is None
    with pytest.raises(plan.PlanError, match="范围|range"):
        plan.Context(d.s.ds, d.setup).ref("S1")


def test_unbounded_forward_score_is_verified_and_reported_without_imputed_limits(tmp_path):
    # Remove only S2's value labels. All responses and the scored values match the recorded OMS.
    frame, meta = pyreadstat.read_sav(str(test_desk.SAV), user_missing=True)
    labels = dict(meta.variable_value_labels)
    for i in range(11, 23):
        labels.pop(f"Q{i}")
    path = tmp_path / "forward.sav"
    pyreadstat.write_sav(frame, str(path), column_labels=meta.column_names_to_labels, variable_value_labels=labels)
    recorded = (test_desk.REAL / "sav_correlation.xml").read_bytes()
    session = Session(runner=lambda *_: recorded)
    profile = session.open(path.name, path.read_bytes(), {"name": "sample", "path": str(path),
                                                         "cases": len(frame), "variables": len(frame.columns)})
    first, second = profile["scales"]
    assert first["reverse"] == ["Q3", "Q7"] and not second["reverse"]
    assert second["min"] is second["max"] is None
    setup = {"scales": deepcopy(profile["scales"]), "missing": [{"variable": "age", "value": 999}], "clean": []}
    step = {"method": "correlation", "targets": ["S1", "S2", "age"]}
    ready = session._prepare_tool("计算焦虑、社会支持和年龄的相关", setup, [step])
    assert "SUM.12(" in ready["syntax"] and "MISSING VALUES age (999)." in ready["syntax"]
    result = session.run(ready)
    counts = result["steps"][0]["sample_audit"]["counts"]
    assert sorted(x["observed"] for x in counts) == [319, 322, 323]
    assert all(x["expected"] == x["observed"] for x in counts)
    record, = session.done.values()
    sample_audit.verify(session.ds, record)
    _, body = session.report({"setup": setup})
    with ZipFile(BytesIO(body)) as report:
        text = report.read("word/document.xml").decode("utf-8")
    assert "社会支持" in text and "未提供" in text and "None" not in text
    altered = deepcopy(record)
    altered["result"]["steps"][0]["sample_audit"]["counts"][0]["observed"] += 1
    with pytest.raises(DataError):
        sample_audit.verify(session.ds, altered)
