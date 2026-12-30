"""Adversarial request checks independent of the planner and display language."""
from __future__ import annotations

import copy

import pytest

from conftest import ROOT
from statside import plan, server
from statside.data import DataError
from test_desk import ask, my_files  # noqa: F401
from test_request_mismatch import denied_outputs
from test_reviewed_answers import reply, verdict
from typed_fixture import typed  # noqa: F401

T = {"method": "ttest", "group": "gender", "targets": ["S1"]}
A = {"method": "anova", "group": "grade", "targets": ["S1"]}
R = {"method": "regression", "outcome": "S1", "predictors": ["S2"]}
D = {"method": "descriptives", "targets": ["S1"]}
L = {"method": "reliability", "targets": ["S1"]}
C = {"method": "chisq", "targets": ["gender", "grade"]}
P = {"method": "paired", "targets": ["S1", "S2"]}
B = {"method": "correlation", "targets": ["S1", "S2"]}


def veto(h, question, steps, caption):
    """Script a veto, never infer the verdict from the question or the model's caption."""
    receipt, bad = h.send(question, "propose_analysis", {"mode": "all", "steps": steps}, reply=caption)
    d = h.d
    assert not h.f.ran and not h.reviews and not d.s.plans
    if bad:
        # Only these malformed payloads may stop before the independent review.
        assert steps in ([R | {"covariates": ["age"]}], [R | {"outcome": ["S1", "age"]}],
                         [T | {"where_clause": "grade=1"}], [{"method": "syntax", "syntax": "FREQUENCIES gender."}],
                         [D | {"targets": ["age", "age"]}])
        assert receipt["error"] and not d._scope_offer
    else:
        assert receipt["recorded"] and receipt["executed"] is False
        assert d._scope_offer and d._scope_offer.sample == {"mode": "all", "batch": steps}
        h.confirm(d._scope_offer, allow=False)
        assert h.reviews[-1]["user_message"] == question and h.reviews[-1]["proposal"]["batch"] == steps
    assert d.s.analysis_hold and not h.f.ran and not d.s.done and not d.s.plans
    assert not d.chat["plans"] and not d.asked and not d.agreed and not d.mine()


@pytest.mark.parametrize("q,steps", [
    ("按性别比较社会支持，做独立样本 t 检验", [T, D]),
    ("Compare social support by gender with an independent t-test.", [T]),
    ("只计算年龄的描述统计。", [D]),
    ("只计算焦虑的信度", [L | {"targets": ["S1", "S2"]}]),
    ("Estimate McDonald's omega for anxiety", [L]),
    ("用性别和年级做双因素方差分析，看它们对焦虑的影响", [A]),
    ("用年级做方差分析看焦虑，另加年龄为协变量", [A]),
    ("按性别做焦虑的方差分析", [A]),
    ("Estimate a linear regression predicting anxiety from social support, controlling for age.", [R]),
    ("以年龄为协变量，用社会支持预测焦虑", [R]),
    ("线性回归，控制年龄后，用焦虑预测社会支持", [R | {"predictors": ["age", "S2"]}]),
    ("控制年龄后，用社会支持预测焦虑，做线性回归", [R | {"covariates": ["age"]}]),
    ("用社会支持预测焦虑，做线性回归", [R | {"outcome": ["S1", "age"]}]),
    ("年龄、性别做卡方检验", [C]),
    ("对焦虑和社会支持做独立样本 t 检验", [P]),
    ("按性别比较焦虑的独立样本 t 检验", [T | {"where_clause": "grade=1"}]),
    ("比较男女的焦虑，做独立样本 t 检验", [{"method": "syntax", "syntax": "FREQUENCIES gender."}]),
    ("焦虑和社会支持的 Pearson 相关", [B, D]),
    ("做焦虑、社会支持的相关和年龄的描述统计", [B]),
    ("按性别比较焦虑，做独立样本t检验", [A]),
    ("年龄的描述统计", [D | {"targets": ["age", "age"]}]),
])
def test_no_silent_plan_drift(sav, typed, q, steps):
    veto(typed, q, steps, "分析")
    # Keep the separate, lower-level Session contract as a regression guard.
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        s.prepare("分析", setup, copy.deepcopy(steps), request=q)
    assert s.analysis_hold and not s.plans


@pytest.mark.parametrize("question, step, proposal", [
    ("Do a one-way ANOVA comparing anxiety across grades.", A, A),
    ("控制年龄后，用社会支持预测焦虑，做线性回归", R | {"predictors": ["age", "S2"]}, R | {"controls": ["age"]}),
    ("Regress anxiety on social support controlling for age", R | {"predictors": ["S2", "age"]}, R | {"controls": ["age"]}),
    ("比较男女焦虑，独立样本 Welch 检验，女生减男生", T, T | {"row": "welch", "order": [2, 1]}),
    ("性别与年级的卡方检验", C, C),
    ("计算焦虑的内部一致性", L, L),
    ("计算焦虑的描述统计", D, D),
    ("焦虑和社会支持的相关", B, B),
])
def test_evidence_agrees_with_requested_roles(sav, typed, question, step, proposal):
    # The SDK supplies the role, test row and direction explicitly.
    offer = typed.propose(question, {"mode": "all", "steps": [proposal]})
    assert offer.sample == {"mode": "all", "batch": [proposal]} and not typed.f.ran
    s, _, setup = sav
    assert s.prepare(question, setup, [copy.deepcopy(step)])["id"] in s.plans


@pytest.fixture
def window(typed):
    # These earlier replies do not authorize the next analysis. The fixture has
    # already obtained a separate, explicit scoring confirmation.
    typed.turn("不用", lambda channel: "好的。")
    typed.turn("对", lambda channel: "请说明具体问题。")
    assert not typed.f.ran and not typed.reviews and not typed.d.s.plans
    return typed


def test_unaccepted_reply_cannot_leave_last_result_in_review(window, monkeypatch):
    h, d, f = window, window.d, window.f
    question = "比较男女焦虑，做独立样本 t 检验。"
    offer = h.propose(question, {"mode": "all", "steps": [T]}, reply="已比较。")
    assert not f.ran and "已比较。" not in f.text
    f.outputs = ["sav_ttest"]
    h.confirm(offer, allow=True)
    assert len(f.ran) == len(d.s.done) == 1 and "t(321)" in str(d.log[-1])
    prior = set(d.s.done)
    draft = "请问您需要哪种估计方法？"
    with monkeypatch.context() as mp:
        text, reviews, _ = reply(h, mp, "请用社会支持预测焦虑，做线性回归。", draft,
                                 lambda r: verdict(r, "reject"))
    assert len(reviews) == 1 and reviews[0]["draft"] == draft and not reviews[0]["records"]
    assert d.s.analysis_hold and draft not in text and "t(321)" not in text
    denied_outputs(h, text, prior)
    assert len(f.ran) == 1 and not d.mine()


def test_plan_binding_survives_in_memory_edits(sav, typed):
    offer = typed.propose("比较男女的焦虑，做独立样本 t 检验", {"mode": "all", "steps": [T]})
    offer.sample["batch"][0]["targets"] = ["S2"]
    ask(typed.d, typed.f, "确认范围")
    assert offer.consumed and not typed.reviews and not typed.f.ran and not typed.d.s.done
    assert typed.d.s.analysis_hold and not typed.d.s.plans
    s, _, setup = sav
    s.link = {"name": "test"}
    ran = []
    s.runner = lambda code, *_: ran.append(code) or (ROOT / "tests/spss27/sav_ttest.xml").read_bytes()
    ready = s.prepare("比较男女的焦虑，做独立样本 t 检验", setup, [T])
    saved = s.plans[ready["id"]]
    saved["steps"][0]["targets"] = ["S2"]
    with pytest.raises((DataError, plan.PlanError)):
        s.run(ready)
    assert not ran and not s.done and s.analysis_hold


def test_old_statement_bound_to_wrong_measure_cannot_be_reviewed(sav, typed):
    typed.f.outputs = ["sav_ttest"]
    offer = typed.propose("比较男女的焦虑，做独立样本 t 检验", {"mode": "all", "steps": [T]})
    typed.confirm(offer, allow=True)
    completed = typed.d._recent_result()
    completed["request"] = "做男女社会支持的独立样本 t 检验"
    completed["_record_id"] = server._record_id(completed)
    assert typed.d.s.review_issue(completed)
    with pytest.raises(DataError):
        typed.d.s.report({"setup": typed.d.setup})
    ask(typed.d, typed.f, "/check")
    assert "t(321)" not in str(typed.d.log[-1]) and len(typed.f.ran) == 1
    s, _, setup = sav
    s.link = {"name": "test"}
    s.runner = lambda *_: (ROOT / "tests/spss27/sav_ttest.xml").read_bytes()
    ready = s.prepare("比较男女的焦虑，做独立样本 t 检验", setup, [T])
    s.run(ready)
    record = s.done[ready["id"]]
    record["request"] = "做男女社会支持的独立样本 t 检验"
    record["_record_id"] = server._record_id(record)
    assert s.review_issue(record)
    with pytest.raises(DataError):
        s.report({"setup": setup})


@pytest.mark.parametrize("targets", [["S1", "S2"], ["S1_score", "S2_score"], ["s1", "S2_SCORE"]])
def test_unlike_scales_cannot_bypass_review_with_generated_names(window, targets, monkeypatch):
    h, d, f = window, window.d, window.f
    q = "对焦虑和社会支持的总分进行配对样本 t 检验。"
    steps = [P | {"targets": targets}]
    draft = "两者差异显著。"

    def legacy(channel):
        result, bad = channel.call("analyse", {"question": "配对分析", "steps": steps})
        assert bad and result["error"]
        return draft

    h.turn(q, legacy)
    assert not f.ran and d.s.analysis_hold and not d._scope_offer and not h.reviews
    receipt, bad = h.send(q, "propose_analysis", {"mode": "all", "steps": steps}, reply=draft)
    if targets == ["s1", "S2_SCORE"]:
        # The dictionary admits exact identifiers only.
        assert bad and receipt["error"] and not d._scope_offer and not h.reviews
    else:
        assert not bad and receipt["recorded"] and receipt["executed"] is False
        assert not f.ran and not h.reviews and d._scope_offer.sample == {"mode": "all", "batch": [P]}
        from statside import interpretation
        def reject_ranges(owner, house, instructions, payload):
            assert "REJECT_SCALE_RANGE" in instructions
            assert h.reviewer(owner, house, instructions, payload) == "REJECT"
            return "REJECT_SCALE_RANGE"
        with monkeypatch.context() as patch:
            patch.setattr(interpretation, "ask", reject_ranges)
            h.confirm(d._scope_offer, allow=False)
        scales = h.reviews[-1]["dictionary"]["scales"]
        assert [(s["id"], s["n_items"], s["item_min"], s["item_max"], s["score"]) for s in scales] == [
            ("S1", 10, 1, 5, "sum"), ("S2", 12, 1, 7, "sum")]
    refusal = str(d.log[-1])
    assert d.s.analysis_hold and not f.ran and all(draft not in screen for screen in f.seen)
    denied_outputs(h, refusal, set())
    assert not d.mine() and not d.s.done and not f.ran
    if h.reviews:
        assert "分数范围不同" in refusal
    else:
        # An unresolved identifier never reached the model. Claiming that two
        # scores had been compared would be misleading.
        assert targets == ["s1", "S2_SCORE"] and "名称" in refusal and "分数范围不同" not in refusal


def test_narrative_cannot_impersonate_an_analysis(typed, monkeypatch):
    d, f = typed.d, typed.f
    text, reviews, screens = reply(typed, monkeypatch, "焦虑和社会支持有没有关系", "有关系。",
                                   lambda r: verdict(r, "reject"), chunks=["有关系。"])
    assert len(reviews) == 1 and reviews[0]["draft"] == "有关系。" and reviews[0]["records"] == []
    assert "有关系。" not in text and all("有关系。" not in s for s in screens)
    assert not f.ran and "有关系。" not in str(d.log[-1]) and d.s.analysis_hold


def test_correlational_question_does_not_authorize_an_unrequested_battery(sav, typed):
    veto(typed, "焦虑和社会支持有没有关系", [B, T, D], "都看看")
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        s.prepare("都看看", setup, [B, T, D], request="焦虑和社会支持有没有关系")
