"""Offline intent must survive translation into a fixed analysis template."""

import pytest

from replay import replay_plan
from statside import ai, lang, scope


@pytest.fixture
def ask(sav):
    _, profile, setup = sav
    return lambda question: replay_plan(question, profile, setup)


def test_scope_issue_precedes_method_and_field_checks(sav, monkeypatch):
    _, profile, setup = sav
    question = "Partial correlation between anxiety and social support among women"
    expected = scope.issue(question, profile, setup)
    assert expected
    calls = []

    def check(text, data, settings):
        calls.append((text, data, settings))
        return expected

    monkeypatch.setattr(scope, "issue", check)
    assert replay_plan(question, profile, setup) == {"reply": expected, "steps": []}
    assert calls == [(question, profile, setup)]


@pytest.mark.parametrize("question,command", [
    ("Spearman's rank correlation between anxiety and social support", "/PRINT=SPEARMAN"),
    ("焦虑与社会支持做斯皮尔曼相关", "/PRINT=SPEARMAN"),
    ("Paired-samples t-test for S2 and S1", "T-TEST PAIRS=S2_score WITH S1_score"),
    ("社会支持和焦虑做配对样本 t 检验", "T-TEST PAIRS=S2_score WITH S1_score"),
    ("Paired t for S2 vs S1", "T-TEST PAIRS=S2_score WITH S1_score"),
    ("Paired ttest comparing S2 with S1", "T-TEST PAIRS=S2_score WITH S1_score"),
    ("社会支持和焦虑做相关样本t检验", "T-TEST PAIRS=S2_score WITH S1_score"),
])
def test_explicit_method_reaches_syntax_without_running_it(sav, question, command, scripted_model):
    scripted_model(sav[0])
    session, _, setup = sav
    if command.startswith("T-TEST PAIRS"):
        # This syntax fixture needs comparable units. Distinct original score
        # ranges are tested separately and must now stop before execution.
        for scale in setup["scales"]:
            scale.update(score="mean", min=1, max=7)
    result = session.ask({"question": question, "setup": setup})
    assert result["by"] == "ai"
    assert command in result["syntax"]
    assert "Pearson" not in result["reply"]


@pytest.mark.parametrize("question", [
    "Logistic regression of anxiety on social support",
    "做二元逻辑回归，用年龄预测性别",
    "Does age predict gender?",
    "Partial correlation between anxiety and social support",
    "Correlate anxiety and social support controlling for age",
    "Is anxiety related to social support after adjusting for age?",
    "控制年龄后焦虑与社会支持的相关性",
    "焦虑和社会支持的偏相关",
    "以年龄为协变量，比较男女焦虑",
    "Kendall's tau for anxiety and social support",
    "Wilcoxon signed-rank test on S1 and S2",
    "单样本 t 检验看焦虑的平均分",
    "Run a two-way ANOVA of anxiety by gender and grade",
    "McDonald's omega reliability of anxiety",
    "One-tailed Pearson correlation between S1 and S2",
    "Age-adjusted correlation between S1 and S2",
    "调整年龄后，看焦虑和社会支持的关系",
    "Rank correlation of anxiety with social support",
    "焦虑和社会支持的秩相关",
    "Nonparametric test for anxiety by gender",
    "Spearman-Brown reliability of S1",
    "Spearman-Brown coefficient of S1 and S2",
    "Nonparametric correlation between age and anxiety",
])
def test_unsupported_method_or_adjustment_never_degrades_to_another_test(ask, question):
    result = ask(question)
    assert not result["steps"] and result["reply"]


@pytest.mark.parametrize("question", [
    "Paired t test for age, S1 and S2", "配对样本t检验比较性别和焦虑",
    "Independent samples t test for anxiety and social support",
    "Pearson correlation of gender and anxiety", "性别和焦虑做斯皮尔曼相关",
    "Chi-square test for age and anxiety", "对焦虑与社会支持做方差分析",
    "Pearson and Spearman correlations of anxiety and age",
    "Compare anxiety and social support", "焦虑和社会支持有差异吗", "S1 versus S2",
])
def test_mismatched_inputs_or_conflicting_methods_need_clarification(ask, question):
    assert not ask(question)["steps"]


@pytest.mark.parametrize("question", [
    "Describe resilience", "描述一下幸福感", "Average of score_7",
    "Cronbach's alpha for resilience", "幸福感量表的信度", "Reliability of age",
    "Check reliability for S99", "描述 Q1", "描述年龄和身高",
    "Reliability of anxiety and burnout", "Describe workplace anxiety",
    "Spearman correlation of S1, S2 and S99",
])
def test_unresolved_target_is_neither_all_fields_nor_a_partial_list(ask, question):
    assert not ask(question)["steps"]


@pytest.mark.parametrize("question,method", [
    ("Please describe the sample", "descriptives"), ("帮我做一下描述性统计", "descriptives"),
    ("Show descriptive statistics for all variables", "descriptives"),
    ("样本基本情况", "descriptives"), ("Check reliability", "reliability"),
    ("Cronbach’s alpha for all scales", "reliability"), ("各量表的内部一致性", "reliability"),
    ("帮我做个信度分析", "reliability"), ("描述一下样本情况", "descriptives"),
])
def test_generic_requests_keep_the_legacy_defaults(sav, question, method):
    _, profile, setup = sav
    expected = [v["name"] for v in profile["variables"] if v["role"] == "demographic"]
    step, = replay_plan(question, profile, setup)["steps"]
    assert step["method"] == method
    assert step["targets"] == (expected if method == "descriptives" else []) + ["S1", "S2"]


@pytest.mark.parametrize("question,predictors", [
    ("Regress anxiety on social support and age", ["S2", "age"]),
    ("Predict anxiety from social support", ["S2"]),
    ("Is anxiety predicted by social support?", ["S2"]),
    ("What is the effect of social support on anxiety?", ["S2"]),
    ("焦虑是否受到社会支持的影响？", ["S2"]),
    ("用社会支持和年龄预测焦虑", ["S2", "age"]),
    ("社会支持能不能预测焦虑", ["S2"]),
    ("Does gender predict anxiety?", ["gender"]),
    ("Does social support significantly predict anxiety?", ["S2"]),
    ("社会支持是否能预测焦虑？", ["S2"]),
    ("Can we use social support to predict anxiety?", ["S2"]),
    ("Social support can predict anxiety?", ["S2"]),
])
def test_direction_comes_from_the_request_not_mention_order(ask, question, predictors):
    assert ask(question)["steps"] == [
        {"method": "regression", "outcome": "S1", "predictors": predictors}
    ]


@pytest.mark.parametrize("question", [
    "Regression between anxiety and social support", "焦虑和社会支持做回归",
    "Does social support predict age and anxiety?",
    "Don't correlate anxiety and age", "Do not run a regression on S1 and S2",
    "不要分析焦虑和社会支持的相关性", "别做信度分析", "不用比较男生和女生的焦虑",
    "No t-test for anxiety by gender", "请勿描述样本",
    "不分析焦虑和社会支持", "不进行焦虑和社会支持的相关分析",
    "别对焦虑和社会支持做相关分析",
])
def test_no_plan_for_unclear_roles_or_negated_analysis(ask, question):
    assert not ask(question)["steps"]


@pytest.mark.parametrize("question,method,targets", [
    ("What is the average age?", "descriptives", ["age"]),
    ("描述焦虑和社会支持的平均分", "descriptives", ["S1", "S2"]),
    ("How reliable is the anxiety scale?", "reliability", ["S1"]),
    ("焦虑量表的信度怎么样", "reliability", ["S1"]),
    ("Is there a negative correlation between age and anxiety?", "correlation", ["age", "S1"]),
    ("焦虑与社会支持有没有相关性", "correlation", ["S1", "S2"]),
    ("Do men and women differ in average anxiety?", "ttest", ["S1"]),
    ("比较不同性别的焦虑，不假定等方差", "ttest", ["S1"]),
    ("Independent samples t-test of anxiety by gender", "ttest", ["S1"]),
    ("Compare anxiety by gender, do not assume equal variances", "ttest", ["S1"]),
    ("焦虑的平均分是多少？", "descriptives", ["S1"]),
    ("What's the mean and standard deviation of age?", "descriptives", ["age"]),
    ("请帮我看看焦虑量表的信度好不好", "reliability", ["S1"]),
])
def test_simple_requests_still_work(ask, question, method, targets):
    step, = ask(question)["steps"]
    assert (step["method"], step["targets"]) == (method, targets)


def test_method_words_inside_a_full_label_are_data(sav):
    _, profile, setup = sav
    setup["scales"][0]["name"] = "Self-control"
    setup["scales"][1]["name"] = "Average workload"
    result = replay_plan("Is self-control related to average workload?", profile, setup)
    assert result["steps"] == [{"method": "correlation", "targets": ["S1", "S2"]}]


def test_clarification_follows_reply_language(ask, monkeypatch):
    monkeypatch.setattr(lang, "now", "en")
    en = ask("控制年龄后焦虑与社会支持的相关性")
    monkeypatch.setattr(lang, "now", "zh")
    zh = ask("控制年龄后焦虑与社会支持的相关性")
    assert en["steps"] == zh["steps"] == []
    assert en["reply"] != zh["reply"]


@pytest.mark.parametrize("question,expected", [
    ("请做焦虑和社会支持两项总分的描述统计。", {"method": "descriptives", "targets": ["S1", "S2"]}),
    ("请分别描述年龄、焦虑和社会支持这三个变量。", {"method": "descriptives", "targets": ["age", "S1", "S2"]}),
    ("用社会支持总分预测焦虑总分，做一元线性回归。", {"method": "regression", "outcome": "S1", "predictors": ["S2"]}),
    ("Run a linear regression predicting social support from anxiety.", {"method": "regression", "outcome": "S2", "predictors": ["S1"]}),
    ("做线性回归，因变量是焦虑，自变量是年龄。", {"method": "regression", "outcome": "S1", "predictors": ["age"]}),
    ("以年龄和社会支持为自变量，以焦虑为因变量，进行多元线性回归。", {"method": "regression", "outcome": "S1", "predictors": ["age", "S2"]}),
    ("Fit a multiple linear regression of anxiety on age and social support.", {"method": "regression", "outcome": "S1", "predictors": ["age", "S2"]}),
    ("Linear regression: outcome is age, predictors are anxiety and social support.", {"method": "regression", "outcome": "age", "predictors": ["S1", "S2"]}),
])
def test_natural_counts_and_regression_phrases(ask, question, expected):
    assert ask(question)["steps"] == [expected]


@pytest.mark.parametrize("question", [
    "描述焦虑和幸福感两项总分", "请描述这两个未知量表", "描述焦虑和社会支持三个变量",
    "做线性回归，因变量是年龄和焦虑，自变量是社会支持。",
    "Run a linear regression predicting age and anxiety from social support.",
    "用年龄和社会支持预测焦虑，做一元线性回归。",
])
def test_counts_and_role_labels_do_not_override_missing_or_conflicting_fields(ask, question):
    assert ask(question)["steps"] == []


PEARSON = {"method": "correlation", "targets": ["S1", "S2"]}
SPEARMAN = PEARSON | {"kind": "spearman"}
PAIRED = {"method": "paired", "targets": ["S1", "S2"]}
REGRESSION = {"method": "regression", "outcome": "S1", "predictors": ["S2"]}


@pytest.mark.parametrize("question,step", [
    ("Spearman correlation between anxiety and social support", PEARSON),
    ("焦虑和社会支持的斯皮尔曼秩相关", PAIRED),
    ("Pearson's r for anxiety and social support", SPEARMAN),
    ("焦虑与社会支持做皮尔逊相关", REGRESSION),
    ("Paired t-test for anxiety and social support", PEARSON),
    ("Paired t test: S1 vs S2", PEARSON),
    ("配对样本t检验比较焦虑与社会支持", {"method": "ttest", "group": "gender", "targets": ["S1"]}),
    ("Regress social support on anxiety", REGRESSION),
    ("用焦虑预测社会支持", REGRESSION),
    ("做线性回归，因变量是焦虑，自变量是年龄。", REGRESSION),
    ("Does social support predict anxiety?", PEARSON),
    ("Predict anxiety from social support and age", REGRESSION),
    ("Run a logistic regression predicting gender from anxiety", REGRESSION),
    ("用年龄预测性别，做二元逻辑回归", REGRESSION),
    ("Partial correlation between S1 and S2 controlling for age", PEARSON),
    ("Partial correlations for S1 and S2", PEARSON),
    ("Are anxiety and social support related after controlling for age?", PEARSON),
    ("控制年龄后检验焦虑与社会支持的相关性", SPEARMAN),
    ("Kendall's tau for S1 and S2", PEARSON),
    ("Wilcoxon signed-rank test on S1 and S2", PAIRED),
    ("Two-way ANOVA of anxiety by gender and grade", {"method": "anova", "group": "grade", "targets": ["S1"]}),
    ("焦虑和社会支持做因子分析", PEARSON),
])
def test_plan_issue_reports_clear_template_conflicts_in_both_languages(sav, monkeypatch, question, step):
    _, profile, setup = sav
    monkeypatch.setattr(lang, "now", "zh")
    zh = ai.plan_issue(question, [step], profile, setup)
    monkeypatch.setattr(lang, "now", "en")
    en = ai.plan_issue(question, [step], profile, setup)
    assert zh and en and zh != en


@pytest.mark.parametrize("question,steps", [
    ("Pearson correlation of anxiety and social support", [PEARSON]),
    ("斯皮尔曼相关，焦虑和社会支持", [SPEARMAN]),
    ("Paired-samples t test of S1 and S2", [PAIRED]),
    ("Is anxiety predicted by social support?", [REGRESSION]),
    ("用社会支持预测焦虑", [REGRESSION | {"outcome": "S1_score", "predictors": ["S2_score"]}]),
    ("Regress anxiety on social support and age", [REGRESSION | {"predictors": ["age", "S2"]}]),
    ("Regression between anxiety and social support", [REGRESSION]),
    ("How are S1 and S2 related?", [SPEARMAN]),
    ("Pearson chi-square for gender and grade", [{"method": "chisq", "targets": ["gender", "grade"]}]),
    ("Spearman correlation", []),
    ("Run a logistic regression", [{"method": "syntax", "syntax": "LOGISTIC REGRESSION gender WITH age."}]),
    ("Write custom syntax for a partial correlation", [PEARSON]),
    ("Spearman and Pearson correlations for S1 and S2", [PEARSON]),
    ("Spearman and Kendall rank correlations of S1 and S2", [SPEARMAN]),
    ("Fit linear and logistic regression models", [REGRESSION]),
    ("用焦虑预测社会支持，同时比较线性回归和逻辑回归", [REGRESSION]),
    ("After the logistic regression, show Pearson's r for anxiety and age", [PEARSON]),
    ("Does anxiety predict social support? Also report descriptive statistics.", [REGRESSION]),
    ("先做相关，再做线性回归", [PEARSON]),
    ("Describe anxiety and then check Spearman correlation", [{"method": "descriptives", "targets": ["S1"]}]),
    ("Check Spearman correlation", [PEARSON, SPEARMAN]),
    ("不要用皮尔逊，做斯皮尔曼相关", [SPEARMAN]),
    ("Can you explain the difference between logistic and linear regression?", [REGRESSION]),
    ("Predict anxiety from social support adjusting for age", [REGRESSION | {"predictors": ["S2", "age"]}]),
])
def test_plan_issue_leaves_matches_and_ambiguous_or_custom_requests_alone(sav, question, steps):
    _, profile, setup = sav
    assert ai.plan_issue(question, steps, profile, setup) == ""


@pytest.mark.parametrize("question", [
    "全样本，焦虑和社会支持有关系吗",
    "用全样本分析焦虑和社会支持的相关",
    "Use the full sample. What is the correlation between anxiety and social support?",
    "Use all cases. Are anxiety and social support related?",
    "Are anxiety and social support related in the entire sample?",
    "不分男女，焦虑与社会支持有关系吗？",
])
def test_full_sample_restatement_can_prepare_correlation_after_hold(sav, question, scripted_model):
    scripted_model(sav[0])
    session, _, setup = sav
    session.hold_analysis(sample=True)
    assert session.sample_issue("Are anxiety and social support related?")
    result = session.ask({"question": question, "setup": setup})
    assert result["by"] == "ai" and result["syntax"], result["reply"]
    plan = session.plans[result["id"]]
    assert plan["question"] == question
    assert plan["steps"] == [PEARSON]


@pytest.mark.parametrize("question,step", [
    ("用全样本描述年龄", {"method": "descriptives", "targets": ["age"]}),
    ("Check reliability of anxiety using all cases", {"method": "reliability", "targets": ["S1"]}),
    ("Use all cases. Predict anxiety from social support.", REGRESSION),
    ("全样本，用社会支持预测焦虑", REGRESSION),
])
def test_full_sample_qualifier_is_not_a_target_or_a_method(sav, question, step):
    _, profile, setup = sav
    profile["variables"].append(dict(profile["variables"][3], name="cases", label="Cases"))
    assert replay_plan(question, profile, setup)["steps"] == [step]
    if step["method"] == "regression":
        assert ai.plan_issue(question, [PEARSON], profile, setup)


@pytest.mark.parametrize("question", [
    "用全样本描述幸福感", "Using all cases, check reliability of burnout",
    "全样本", "Use the full sample.", "不用全样本分析焦虑和社会支持的相关",
])
def test_full_sample_alone_cannot_supply_an_analysis_or_missing_target(ask, question):
    assert not ask(question)["steps"]


@pytest.mark.parametrize("question", [
    "请把焦虑和社会支持的 Spearman 相关写进报告",
    "把焦虑与社会支持的 Kendall 相关写入报告",
    "Export the partial correlation of anxiety and social support",
    "导出控制年龄后焦虑与社会支持的相关报告",
    "Write the report using a rank correlation",
    "Write a report on the paired t-test for anxiety and social support",
    "Write the regression report", "导出焦虑的信度分析", "把社会支持与年龄的相关写入 Word",
    "Export Pearson's r between age and social support", "Write up the results for age",
    "Export Pearson correlation for S1 and S99", "写一份焦虑和睡眠质量相关报告",
    "Export the Pearson correlation between anxiety and burnout",
    "写一份焦虑和幸福感的相关报告", "Export the Pearson correlation between height and weight",
    "把年龄和社会支持的关系写进报告",
])
def test_export_issue_checks_actual_steps_even_if_old_question_says_otherwise(sav, question):
    _, profile, setup = sav
    assert ai.export_issue(question, [[question, [PEARSON]]], profile, setup)


@pytest.mark.parametrize("question,step", [
    ("请把焦虑和社会支持的 Spearman 相关写进报告", SPEARMAN),
    ("Export Pearson correlation for social support and anxiety", PEARSON),
    ("写焦虑和社会支持的相关分析报告", SPEARMAN),
    ("导出焦虑和社会支持的配对样本 t 检验结果", PAIRED),
    ("Write the report for the regression of anxiety on social support", REGRESSION),
    ("把社会支持预测焦虑的回归结果写进报告", REGRESSION),
    ("Export the regression report", REGRESSION),
    ("Export the results of the regression of anxiety on social support", REGRESSION),
    ("写一份社会支持预测焦虑的报告", REGRESSION),
    ("Export correlation results for anxiety and social support", PEARSON | {"targets": ["S2_score", "S1_score"]}),
    ("Export the independent samples t test of anxiety by gender", {"method": "ttest", "group": "gender", "targets": ["S1"]}),
    ("导出信度分析报告", {"method": "reliability", "targets": ["S1"]}),
    ("Write the descriptive statistics for age", {"method": "descriptives", "targets": ["age"]}),
    ("Export Pearson chi-square for gender and grade", {"method": "chisq", "targets": ["gender", "grade"]}),
    ("Write a report of the one-way ANOVA", {"method": "anova", "group": "grade", "targets": ["S1"]}),
])
def test_export_issue_accepts_specific_matches(sav, question, step):
    _, profile, setup = sav
    assert ai.export_issue(question, [["previous question", [step]]], profile, setup) == ""


@pytest.mark.parametrize("question,step", [
    ("Export Pearson correlation", SPEARMAN),
    ("把焦虑预测社会支持的回归结果写进报告", REGRESSION),
    ("Export the regression of social support on anxiety", REGRESSION),
    ("Write a report predicting social support from anxiety", REGRESSION),
    ("Export the paired t test", {"method": "ttest", "group": "gender", "targets": ["S1"]}),
    ("Export Welch's t-test", {"method": "ttest", "group": "gender", "targets": ["S1"], "row": "pooled"}),
    ("Export the pooled t test", {"method": "ttest", "group": "gender", "targets": ["S1"], "row": "welch"}),
    ("Export the Pearson correlation for S1 and S2", PEARSON | {"targets": ["S1", "S2", "age"]}),
    ("Export the reliability for anxiety only", {"method": "reliability", "targets": ["S1", "S2"]}),
    ("Write the correlation report", {"method": "syntax", "syntax": "CORRELATIONS age S1_score."}),
])
def test_export_issue_refuses_swaps_and_unverifiable_details(sav, question, step):
    _, profile, setup = sav
    assert ai.export_issue(question, [["", [step]]], profile, setup)


@pytest.mark.parametrize("question", [
    "write report", "write the report", "导出 Word", "写报告", "用英文写报告",
    "Please export all the current results to Word.", "把之前的分析结果全部写进报告",
])
def test_generic_exports_do_not_impose_an_analysis_or_require_history(sav, question):
    _, profile, setup = sav
    plans = [["earlier", [PEARSON, REGRESSION]], ["later", [{"method": "syntax"}]]]
    assert ai.export_issue(question, plans, profile, setup) == ""
    assert ai.export_issue(question, [], profile, setup) == ""


def test_export_issue_checks_the_whole_report_without_combining_unrelated_fields(sav):
    _, profile, setup = sav
    other = PEARSON | {"targets": ["age", "S2"]}
    plans = [["one", [PEARSON]], ["two", [other]]]
    assert ai.export_issue("Export the correlations", plans, profile, setup) == ""
    assert ai.export_issue("Export Pearson for age and anxiety", plans, profile, setup)
    assert ai.export_issue("只导出焦虑与社会支持的相关", plans, profile, setup)
    assert ai.export_issue("Export just the most recent correlation", plans, profile, setup)
    assert ai.export_issue("仅导出上一次的相关分析", plans, profile, setup)
    assert ai.export_issue("Write the Spearman report", [], profile, setup)
    both = [["first", [PEARSON]], ["second", [REGRESSION]]]
    assert ai.export_issue("Write the correlation and regression report", both, profile, setup) == ""
    assert ai.export_issue("Write the correlation report", both, profile, setup)
    assert ai.export_issue("Export Spearman and Pearson", [["both", [SPEARMAN, PEARSON]]], profile, setup) == ""
    assert ai.export_issue("Export Spearman and Pearson", [["one", [PEARSON]]], profile, setup)


def test_export_issue_is_localized(sav, monkeypatch):
    _, profile, setup = sav
    args = ("Export the Spearman report", [["old", [PEARSON]]], profile, setup)
    monkeypatch.setattr(lang, "now", "zh")
    zh = ai.export_issue(*args)
    monkeypatch.setattr(lang, "now", "en")
    en = ai.export_issue(*args)
    assert zh and en and zh != en
