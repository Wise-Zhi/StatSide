"""Check user-specified methods, roles and correlation edges before execution."""
from __future__ import annotations

from copy import deepcopy

import pytest

from conftest import opened
from statside import ai, intent, plan


T = {"method": "ttest", "group": "gender", "targets": ["S1"]}
A = {"method": "anova", "group": "grade", "targets": ["S1"]}
R = {"method": "regression", "outcome": "S1", "predictors": ["S2", "gender", "age"]}
D = {"method": "descriptives", "targets": ["age"]}


def corr(*targets):
    return {"method": "correlation", "targets": list(targets)}


MATRIX = corr("S1", "S2", "age")
EDGES = [corr("S1", "age"), corr("age", "S2")]
PAIR_REQUEST = "只计算焦虑与年龄的相关、社会支持与年龄的相关"


@pytest.fixture(scope="module")
def survey_meta():
    _, profile, setup = opened(".sav")
    return profile, setup


@pytest.mark.parametrize("question, step", [
    ("计算年龄的均值", T),
    ("控制年龄后再做一次。", T),
    ("控制年级后再做一次。", R),
    (PAIR_REQUEST, MATRIX),
])
def test_substitution_cannot_be_prepared(sav, question, step):
    session, _, setup = sav
    with pytest.raises(plan.PlanError):
        session.prepare("分析", setup, [deepcopy(step)], request=question)
    assert session.analysis_hold and not session.plans


@pytest.mark.parametrize("question, step", [
    ("计算年龄的平均数", D),
    ("年龄的均值及标准差", D),
    ("What is the mean age?", D),
    ("Calculate the average of age", D),
    ("计算焦虑总分的均值", D | {"targets": ["S1"]}),
    ("计算焦虑量表均值", D | {"targets": ["S1"]}),
    ("比较男女的焦虑均值", T),
    ("比较不同年级的焦虑平均值", A),
    ("Compare mean anxiety between men and women.", T),
    ("用社会支持预测焦虑，控制性别和年龄", R),
    ("控制性别和年龄后，用社会支持预测焦虑，做多元线性回归。", R),
    ("用社会支持预测焦虑，性别和年龄作为控制变量。", R),
    ("Predict anxiety from social support with age and gender as controls.", R),
    ("用社会支持预测焦虑，同时控制性别和年龄。", R),
])
def test_identifiable_method_and_variables(survey_meta, question, step):
    assert not ai.request_issue(question, [step], *survey_meta)
    assert ai.request_issue(question, [corr("S1", "age")], *survey_meta)


@pytest.mark.parametrize("question, step", [
    ("计算年龄的均值", D | {"targets": ["S1", "age"]}),
    ("计算年龄的均值", D | {"targets": ["S1"]}),
    ("焦虑", T),
    ("年龄", D),
    ("焦虑", D | {"targets": ["S1"]}),
    ("比较男女", T),
    ("按班级比较男女焦虑", T),
    ("计算抑郁的均值", D),
    ("计算年龄和抑郁的均值", D),
    ("求抑郁和压力的相关", corr("S1", "age")),
    ("计算抑郁的描述统计", D),
    ("用抑郁预测压力", R),
    ("比较男女的抑郁，做 Welch 检验", T),
    ("比较男女的焦虑和抑郁，做独立样本 t 检验", T),
    ("Compare anxiety and depression by gender using a t-test", T),
    ("计算焦虑和抑郁与年龄的相关", corr("S1", "age")),
    ("计算年龄的偏度和峰度", D),
    ("请对年龄做未知检验", D),
    ("请对焦虑按班级比较", T),
    ("按班级做焦虑的独立样本 t 检验", T),
    ("按性别比较焦虑，控制年龄", T),
    ("Repeat after adjusting for age.", T),
    ("Control age and repeat.", T),
    ("Control for grade and repeat the previous model.", R),
    ("控制年龄后再做一次。", R),
    ("控制性别和年龄后，用社会支持预测焦虑，做多元线性回归。", R | {"predictors": ["S2", "age"]}),
    ("控制性别和年龄后，用社会支持预测焦虑，做多元线性回归。", R | {"predictors": ["S1", "gender", "age"], "outcome": "S2"}),
    ("用社会支持预测焦虑，控制年龄和一个未知量表", R | {"predictors": ["S2", "age"]}),
    ("对焦虑做信度分析，再计算年龄的均值", {"method": "reliability", "targets": ["S1"]}),
])
def test_no_invented_procedure_group_or_control(survey_meta, question, step):
    assert ai.request_issue(question, [step], *survey_meta)


def test_summary_mean_is_independent_of_scale_scoring(survey_meta):
    profile, setup = survey_meta
    desc = [{"method": "descriptives", "targets": ["S1"]}]
    for score in ("sum", "mean"):
        settings = deepcopy(setup)
        settings["scales"][0]["score"] = score
        assert intent.read("计算焦虑的均值", profile, settings).methods == {"descriptives"}
        assert not ai.request_issue("计算焦虑的均值", desc, profile, settings)
        for name, required in (("总分", "sum"), ("题均分", "mean"), ("每题均值", "mean")):
            error = ai.request_issue(f"计算焦虑{name}的均值", desc, profile, settings)
            assert bool(error) == (score != required)


@pytest.mark.parametrize("question", [
    PAIR_REQUEST,
    "只计算焦虑与年龄、社会支持与年龄的相关",
    "分别计算焦虑、社会支持与年龄的相关",
    "计算年龄分别与焦虑和社会支持的相关",
    "Correlate anxiety with age and social support with age.",
    "Compute correlations of age with anxiety and social support.",
    "Compute correlations of anxiety and social support with age.",
    "Compute correlations between anxiety and age and between social support and age.",
    "计算焦虑、社会支持、年龄的两两相关，但不包括焦虑与社会支持的相关",
    "只算焦虑和年龄、社会支持和年龄的相关，不要计算社会支持与焦虑的相关",
])
def test_only_named_pairs_can_be_returned(survey_meta, question):
    assert not ai.request_issue(question, EDGES[::-1], *survey_meta)
    assert ai.request_issue(question, [MATRIX], *survey_meta)
    assert ai.request_issue(question, EDGES[:1], *survey_meta)
    assert ai.request_issue(question, [EDGES[0], corr("S2", "S1")], *survey_meta)


@pytest.mark.parametrize("question", [
    "计算焦虑、社会支持和年龄的相关矩阵",
    "计算焦虑、社会支持、年龄之间的两两相关",
    "Correlations among age, anxiety and social support",
])
def test_matrix_needs_every_pair(survey_meta, question):
    assert not ai.request_issue(question, [MATRIX], *survey_meta)
    assert not ai.request_issue(question, [*EDGES, corr("S2", "S1")], *survey_meta)
    assert ai.request_issue(question, EDGES, *survey_meta)


def test_matching_uses_score_aliases_and_pair_order(survey_meta):
    steps = [corr("AGE", "s2_score"), corr("s1_score", "age")]
    assert not ai.request_issue("S2 和 age 的相关、age 与 S1_score 的相关", steps, *survey_meta)
    assert ai.request_issue(PAIR_REQUEST, steps + [corr("S1", "S2")], *survey_meta)


def test_disjoint_item_pairs_cannot_be_rewired(survey_meta):
    question = "只算 Q1 与 Q2、Q3 与 Q4 的相关"
    assert not ai.request_issue(question, [corr("Q4", "Q3"), corr("Q1", "Q2")], *survey_meta)
    assert ai.request_issue(question, [corr("Q1", "Q3"), corr("Q2", "Q4")], *survey_meta)
    assert ai.request_issue(question, [corr("Q1", "Q2", "Q3", "Q4")], *survey_meta)


def test_export_checks_edges_across_all_available_results(survey_meta):
    question = "导出焦虑与年龄的相关、社会支持与年龄的相关报告"
    plans = [["first", EDGES[:1]], ["second", EDGES[1:]]]
    assert not ai.export_issue(question, plans, *survey_meta)
    assert ai.export_issue(question, [["matrix", [MATRIX]]], *survey_meta)
    assert ai.export_issue(question, plans + [["extra", [corr("S1", "S2")]]], *survey_meta)
    assert ai.export_issue("导出年龄的均值", [["contrast", [T | {"targets": ["age"]}]]], *survey_meta)
    assert not ai.export_issue("导出年龄的均值", [["summary", [D]]], *survey_meta)
    assert not ai.export_issue("导出全部结果", [["matrix", [MATRIX]]], *survey_meta)


def test_known_pairs_prepare_as_distinct_steps(sav):
    s, _, setup = sav
    ready = s.prepare("相关", setup, deepcopy(EDGES), request=PAIR_REQUEST)
    assert ready["id"] in s.plans


@pytest.mark.parametrize("question,step", [
    ("比较男女的社会支持总分，做独立样本 t 检验。", T | {"targets": ["S2"]}),
    ("用单因素方差分析比较不同年级的焦虑和社会支持总分。", A | {"targets": ["S1", "S2"]}),
    ("用焦虑、性别和年龄预测社会支持，做多元线性回归。", R | {"outcome": "S2", "predictors": ["S1", "gender", "age"]}),
])
def test_survey_corrections_keep_all_explicit_roles(sav, question, step):
    s, profile, setup = sav
    assert intent.retry_method(question, profile, setup) == step["method"]
    assert s.prepare(question, setup, [deepcopy(step)])["id"] in s.plans


@pytest.mark.parametrize("question", [
    "整套常规分析都帮我跑一下", "焦虑和社会支持的整套常规分析都帮我跑一下", "Run everything",
])
def test_broad_request_preserves_the_planner_choice(survey_meta, question):
    assert not ai.request_issue(question, [D, T, MATRIX], *survey_meta)
