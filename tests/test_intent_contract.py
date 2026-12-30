"""Adversarial request checks independent of the planner and display language."""
from __future__ import annotations

import copy

import pytest

from conftest import ROOT
from statside import ai, plan, server
from statside.data import DataError
from test_desk import ask, my_files  # noqa: F401
from test_agent import me  # noqa: F401

T = {"method": "ttest", "group": "gender", "targets": ["S1"]}
A = {"method": "anova", "group": "grade", "targets": ["S1"]}
R = {"method": "regression", "outcome": "S1", "predictors": ["S2"]}
D = {"method": "descriptives", "targets": ["S1"]}
L = {"method": "reliability", "targets": ["S1"]}
C = {"method": "chisq", "targets": ["gender", "grade"]}
P = {"method": "paired", "targets": ["S1", "S2"]}
B = {"method": "correlation", "targets": ["S1", "S2"]}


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
def test_no_silent_plan_drift(sav, q, steps):
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        s.prepare("分析", setup, copy.deepcopy(steps), request=q)
    assert s.analysis_hold and not s.plans


@pytest.mark.parametrize("question, step", [
    ("Do a one-way ANOVA comparing anxiety across grades.", A),
    ("控制年龄后，用社会支持预测焦虑，做线性回归", R | {"predictors": ["age", "S2"]}),
    ("Regress anxiety on social support controlling for age", R | {"predictors": ["S2", "age"]}),
    ("比较男女焦虑，独立样本 Welch 检验，女生减男生", T),
    ("性别与年级的卡方检验", C),
    ("计算焦虑的内部一致性", L),
    ("计算焦虑的描述统计", D),
    ("焦虑和社会支持的相关", B),
])
def test_evidence_agrees_with_requested_roles(sav, question, step):
    s, _, setup = sav
    assert s.prepare(question, setup, [copy.deepcopy(step)])["id"] in s.plans


def test_unaccepted_reply_cannot_leave_last_result_in_review(me):
    d, f, _ = me
    ask(d, f, "不用")
    ask(d, f, "对")
    f.outputs = ["sav_ttest"]
    def first(box):
        _, bad = box.call("analyse", {"question": "比较男女焦虑", "steps": [T]})
        assert not bad
        return "已比较。"
    d.brain.script = [first, lambda box: "请问您需要哪种估计方法？"]
    ask(d, f, "比较男女焦虑，做独立样本 t 检验。")
    assert len(f.ran) == 1
    ask(d, f, "请用社会支持预测焦虑，做线性回归。")
    assert d.s.analysis_hold
    for cmd in ("/check", "/paper", "看语法", "写报告"):
        ask(d, f, cmd)
        assert "t(321)" not in str(d.log[-1]) and not d.mine()


def test_plan_binding_survives_in_memory_edits(sav):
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


def test_old_statement_bound_to_wrong_measure_cannot_be_reviewed(sav):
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
def test_unlike_scales_cannot_bypass_review_with_generated_names(me, targets):
    d, f, _ = me
    ask(d, f, "不用")
    ask(d, f, "对")
    def propose(box):
        _, bad = box.call("analyse", {"question": "配对分析", "steps": [P | {"targets": targets}]})
        assert bad
        return "两者差异显著。"
    d.brain.script = [propose]
    ask(d, f, "对焦虑和社会支持的总分进行配对样本 t 检验。")
    assert "分数范围不同" in str(d.log[-1]) and d.s.analysis_hold and not f.ran
    for cmd in ("/check", "/paper", "看语法", "写报告"):
        ask(d, f, cmd)
        assert "T-TEST" not in str(d.log[-1])
        assert not d.mine() and not d.s.done and not f.ran


def test_narrative_cannot_impersonate_an_analysis(me):
    d, f, _ = me
    d.brain.script = [lambda box: "有关系。"]
    ask(d, f, "焦虑和社会支持有没有关系")
    assert not f.ran and "有关系。" not in str(d.log[-1]) and d.s.analysis_hold


def test_correlational_question_does_not_authorize_an_unrequested_battery(sav):
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        s.prepare("都看看", setup, [B, T, D], request="焦虑和社会支持有没有关系")
