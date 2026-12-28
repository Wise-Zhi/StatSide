"""An export must match every included comparison, including its subtraction order."""

import pytest

from statside import ai


INDEPENDENT = {"method": "ttest", "group": "gender", "targets": ["S1"]}
WELCH = INDEPENDENT | {"row": "welch", "order": [2, 1]}
POOLED = INDEPENDENT | {"row": "pooled", "order": [1, 2]}
PAIRED = {"method": "paired", "targets": ["S1", "S2"]}
PEARSON = {"method": "correlation", "targets": ["S1", "S2"]}


@pytest.fixture(scope="module")
def survey():
    from conftest import opened

    _, profile, setup = opened(".sav")
    return profile, setup


def issue(survey, text, *steps):
    # The old question is not evidence for the selected row or direction.
    return ai.export_issue(text, [[text, list(steps)]], *survey)


@pytest.mark.parametrize("text", [
    "导出Welch男减女报告", "导出男减女报告", "导出均值差（男生－女生）",
    "把男组平均分减女组平均分写进报告", "导出等方差行报告", "按第一行生成报告",
    "生成男减女的复现包", "做第1行的重现包", "把组1减组2的结果放入 ZIP",
    "Export the mean difference, men minus women",
    "Write the equal variances assumed row to Word",
    "Make a replication package for male − female",
    "Export a reproducibility ZIP for the first row",
    "Export Welch and pooled t tests", "导出女减男和男减女", "导出未知组减女",
    "Export women - unknown", "Export group 1 - group 2 as a replication ZIP",
])
def test_opposite_or_uncertain_contrasts_do_not_export(survey, text):
    assert issue(survey, text, WELCH)


@pytest.mark.parametrize("text", [
    "导出Welch女减男报告", "导出女减男报告", "按第二行生成报告", "导出不等方差行报告",
    "把女生的平均分减男生的平均分写进报告", "生成组2减组1的复现包",
    "Export the independent samples t test of anxiety by gender, women minus men",
    "Export the second row", "Write a report using equal variances not assumed",
    "Make a replication package for female − male", "Export a ZIP of the unequal variances row",
    "导出ZIP女减男", "Export a replication ZIP for group 2 minus group 1",
])
def test_matching_row_or_direction_does_not_require_both(survey, text):
    assert issue(survey, text, WELCH) == ""


@pytest.mark.parametrize("text,step", [
    ("导出第二行", INDEPENDENT), ("Export Welch", INDEPENDENT | {"row": "auto"}),
    ("导出女减男", INDEPENDENT), ("导出均值差", INDEPENDENT),
    ("导出男减女", PAIRED), ("Export the independent t test", PAIRED),
    ("导出配对样本 t 检验", WELCH), ("Export the paired t test, second row", PAIRED),
    ("Export paired t results, social support minus anxiety", PAIRED),
    ("导出配对样本 t 检验，S2 减 S1", PAIRED),
    ("导出焦虑和社会支持的配对检验，社会支持减焦虑", PAIRED),
    ("导出独立t结果", PAIRED), ("Export the dependent t-test", WELCH),
    ("Export the paired and independent t tests", PAIRED),
    ("Export the mean difference", PEARSON), ("做第二行的复现包", PEARSON),
    ("Export the difference between anxiety and social support", PEARSON),
    ("导出焦虑和社会支持的差异", PEARSON), ("导出平均分之差", PEARSON),
    ("Export the difference in group means", INDEPENDENT),
    ("Export the mean difference", PAIRED),
    ("导出男减女", INDEPENDENT | {"row": "welch"}),
    ("Create a ZIP for men minus women", PEARSON), ("导出均值差", {"method": "syntax"}),
])
def test_explicit_requests_need_the_right_test_and_recorded_choices(survey, text, step):
    assert issue(survey, text, step)


@pytest.mark.parametrize("text,step", [
    ("按第一行导出", POOLED), ("导出男减女均值差", POOLED), ("导出均值差", WELCH),
    ("Export the independent samples t test", INDEPENDENT),
    ("导出男女焦虑的独立样本 t 检验结果", INDEPENDENT),
    ("导出男女焦虑的差异", INDEPENDENT), ("Export the dependent t-test", PAIRED),
    ("导出非配对 t 检验", INDEPENDENT),
    ("Export the paired t test of social support and anxiety", PAIRED),
    ("Export paired t results, anxiety minus social support", PAIRED),
    ("导出焦虑减社会支持", PAIRED | {"targets": ["S1_score", "S2_score"]}),
    ("导出配对 t 检验，差值方向为焦虑减社会支持", PAIRED),
    ("将配对样本 t 检验，S1 减 S2，放入复现包", PAIRED),
])
def test_compatible_comparisons(survey, text, step):
    assert issue(survey, text, step) == ""


@pytest.mark.parametrize("text", [
    "", "写报告", "导出 Word", "导出全部结果", "做个复现包", "生成复现包（ZIP）",
    "Please export all results to Word", "Make a replication package", "ZIP",
    "Create a reproducibility package with a Word report",
    "Export all results - including the replication ZIP", "生成2025-2026年全部结果的复现包",
    "Export all results for 2025-2026", "ZIP all results on the 1-10 scale",
])
def test_generic_exports_are_independent_of_analysis_history(survey, text):
    assert ai.export_issue(text, [], *survey) == ""
    assert issue(survey, text, WELCH, POOLED, PAIRED, PEARSON, {"method": "syntax"}) == ""


def test_whole_report_must_agree_on_any_requested_contrast(survey):
    other = WELCH | {"targets": ["S2"]}
    assert issue(survey, "导出全部独立样本 t 检验", WELCH, POOLED) == ""
    assert issue(survey, "Export the paired and independent t tests", PAIRED, WELCH) == ""
    assert issue(survey, "两项都按女减男导出复现包", WELCH, other) == ""
    assert issue(survey, "导出女减男的复现包", WELCH, other | {"order": [1, 2]})
    assert issue(survey, "Export the second row", WELCH, POOLED)
    plans = [["one", [WELCH]], ["two", [POOLED]]]
    assert ai.export_issue("Export a ZIP of men minus women", plans, *survey)
    assert ai.export_issue("Export the first row and paired t test", plans + [["three", [PAIRED]]], *survey)


@pytest.mark.parametrize("kind,levels,labels,order,correct,wrong", [
    ("numeric", [4, 9], {"4": "女", "9": "男"}, [4, 9], "女减男", "男减女"),
    ("numeric", [1, 2], {"1": "实验组", "2": "对照组"}, [2, 1], "对照减实验", "实验减对照"),
    ("string", ["A", "B"], {"A": "Arm A", "B": "Arm B"}, ["B", "A"], "Arm B minus Arm A", "Arm A minus Arm B"),
    ("string", ["A", "B"], {"A": "Arm A", "B": "Arm B"}, ["B", "A"], "B-A", "A-B"),
    ("string", ["red", "blue"], {"red": "Arm A", "blue": "Arm B"}, ["blue", "red"], "blue-red", "red-blue"),
])
def test_group_codes_and_labels_come_from_the_current_dictionary(kind, levels, labels, order, correct, wrong):
    group = {"name": "arm", "label": "Arm", "role": "other", "kind": kind,
             "unique": 2, "levels": levels, "value_labels": labels}
    survey = {"variables": [group]}, {}
    step = WELCH | {"group": "arm", "order": order}
    assert issue(survey, "Export " + correct, step) == ""
    assert issue(survey, "Export " + wrong, step)


def test_no_order_inference_from_old_question_or_missing_dictionary(survey):
    for step in (WELCH | {"order": [1, 1]}, WELCH | {"order": [3, 1]}, WELCH | {"group": "gone"}):
        assert issue(survey, "导出女减男报告", step)
    for text in ("导出女减男报告", "生成组2-组1的复现包", "ZIP group 2 - group 1"):
        assert ai.export_issue(text, [["女减男", [WELCH]]], {}, {})


def test_contrast_mismatch_identifies_what_needs_checking(survey, monkeypatch):
    from statside import lang

    monkeypatch.setattr(lang, "now", "zh")
    assert "方向" in issue(survey, "导出男减女的报告", WELCH)
    monkeypatch.setattr(lang, "now", "en")
    assert "row" in issue(survey, "Export the first row", WELCH)
