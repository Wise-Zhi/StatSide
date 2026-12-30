"""Case scope is independent of the requested analysis and its outcomes."""

from copy import deepcopy

import pytest

from conftest import opened
from statside import cohorts, lang, plan, scope


@pytest.fixture(scope="module")
def metadata():
    _, profile, setup = opened(".sav")
    return profile, setup


def sample(mode, field="", levels=(), limit=0):
    return {"mode": mode, "field": field, "levels": list(levels), "limit": limit, "controls": []}


GRADES = ["大一", "大二", "大三", "大四"]
BY_GRADE = sample("split", "grade", GRADES)
BY_SEX = sample("split", "gender", ["男", "女"])
FRESHMEN = sample("include", "grade", ["大一"])
WOMEN = sample("include", "gender", ["女"])


@pytest.mark.parametrize("question, expected, rest", [
    ("只看大一学生，比较男女的焦虑总分，做独立样本 t 检验。", FRESHMEN, "比较男女的焦虑总分，做独立样本 t 检验。"),
    ("在大一新生中比较男女的焦虑总分，做独立样本 t 检验。", FRESHMEN, "比较男女的焦虑总分，做独立样本 t 检验。"),
    ("请在大一新生中比较焦虑，女生减男生。", FRESHMEN, "请比较焦虑，女生减男生。"),
    ("按年级分别比较男女焦虑总分，做独立样本 t 检验。", BY_GRADE, "比较男女焦虑总分，做独立样本 t 检验。"),
    ("分年级做男女焦虑总分的独立样本 t 检验。", BY_GRADE, "做男女焦虑总分的独立样本 t 检验。"),
    ("For each grade, run an independent samples t-test comparing anxiety by gender.", BY_GRADE,
     "run an independent samples t-test comparing anxiety by gender."),
    ("排除大四学生后，做男女焦虑总分的独立样本 t 检验。", sample("include", "grade", GRADES[:-1]),
     "做男女焦虑总分的独立样本 t 检验。"),
    ("按性别分别做年级对焦虑和社会支持总分的单因素方差分析。", BY_SEX, "做年级对焦虑和社会支持总分的单因素方差分析。"),
    ("男生和女生分开，分别用单因素方差分析比较各年级的焦虑和社会支持总分。", BY_SEX,
     "用单因素方差分析比较各年级的焦虑和社会支持总分。"),
    ("Run one-way ANOVAs of anxiety and social support by grade separately for men and women.", BY_SEX,
     "Run one-way ANOVAs of anxiety and social support by grade."),
    ("用单因素方差分析比较大一、大二、大三的焦虑和社会支持总分。", sample("include", "grade", GRADES[:3]),
     "用单因素方差分析比较grade的焦虑和社会支持总分。"),
    ("比较大一和大二的男女比例，做卡方检验。", sample("include", "grade", GRADES[:2]), "比较grade的男女比例，做卡方检验。"),
    ("在女生中比较不同年级的焦虑和社会支持总分，做单因素方差分析。", WOMEN, "比较不同年级的焦虑和社会支持总分，做单因素方差分析。"),
    ("按年级分别用社会支持、性别和年龄预测焦虑，做多元线性回归。", BY_GRADE, "用社会支持、性别和年龄预测焦虑，做多元线性回归。"),
    ("Fit a separate regression for each grade predicting anxiety from social support, gender and age.",
     BY_GRADE, "Fit a regression predicting anxiety from social support, gender and age."),
    ("按年级分别对焦虑和社会支持总分做配对样本 t 检验。", BY_GRADE, "对焦虑和社会支持总分做配对样本 t 检验。"),
    ("大一新生的性别、年龄和焦虑总分的描述统计。", FRESHMEN, "性别、年龄和焦虑总分的描述统计。"),
    ("按年级分别计算焦虑量表和社会支持量表的内部一致性信度。", BY_GRADE, "计算焦虑量表和社会支持量表的内部一致性信度。"),
    ("只取前100份问卷，比较男女焦虑总分，做独立样本 t 检验。", sample("first", limit=100),
     "比较男女焦虑总分，做独立样本 t 检验。"),
])
def test_embedded_scope_leaves_the_analysis_intact(metadata, question, expected, rest):
    assert cohorts.parse(question, *metadata) == (expected, rest)
    assert scope.issue(question, *metadata)


@pytest.mark.parametrize("question", [
    "比较男女的焦虑总分，做独立样本 t 检验。", "比较男女生的焦虑总分。", "独立样本 Welch 检验比较焦虑，女生减男生。",
    "按性别比较焦虑，女组在前", "分别比较男女的焦虑和社会支持，两项都用 Welch",
    "按性别分别比较焦虑和社会支持，女生减男生", "男生的平均值和女生的平均值有差异吗？", "比较男女各自的焦虑平均分",
    "用单因素方差分析比较不同年级的焦虑和社会支持总分。", "控制年龄后，比较各年级的焦虑和社会支持总分，用协方差分析。",
    "用双因素方差分析检验性别和年级对焦虑及社会支持总分的影响。", "以年级为分组变量，比较各年级的焦虑均值",
    "用社会支持、性别和年龄预测焦虑，做多元线性回归。", "控制年级后，用社会支持、性别和年龄预测焦虑，做多元线性回归。",
    "做多元线性回归，控制性别、年龄和年级后，社会支持能否预测焦虑？", "排除性别的影响后计算均值。",
    "做卡方检验，看看性别和年级是否有关联。", "请分别计算性别和年级的频数", "只计算社会支持量表的信度。",
    "按第2行，取 Welch 的结果", "只做前两项分析", "刚才按年级分别计算的结果是多少？",
    "把标题改成按年级分别做回归", "不分男女，用全样本做回归", "不要按年级分开算，用全样本做回归",
    "Compare men and women using Welch's test.", "Compare anxiety by gender and grade separately.",
    "Compare the means of men and women separately for anxiety and support.", "Women minus men, use Welch.",
    "Use gender and age to predict anxiety.", "Is anxiety predicted by gender?", "Control for grade in the regression.",
    "Run the regression of anxiety on gender and grade.", "Use only age as a predictor.",
    "Fit separate models for anxiety and support.", "Run a one-way ANOVA by grade.",
    "  What were the results for women in the previous analysis?  ", "Change the title to 'For each grade'.",
    "Don't split the data by grade. Run one overall model.", "Use the first 10 items and the last 12 items.",
    "按性别分组比较焦虑总分", "按年级分别比较焦虑和社会支持", "分别比较各年级的焦虑",
    "按性别分组，比较焦虑均值", "以性别分组做t检验", "不按性别分，直接做回归",
    "Compare gender=2 vs gender=1 on anxiety.", "比较性别=男和性别=女的得分",
    "Compare anxiety in women vs men.", "Compare anxiety among men and women.", "Compare the means for each gender.",
    "Use grade as a factor and sex as a covariate.", "Estimate anxiety predicted by gender and age.",
    "Show the previous results for men only.", "Do not analyze men and women separately.",
    "Use the pooled results, without separate analyses for each grade.",
    "只看男女的焦虑差异", "只看女生和男生焦虑是否有差异", "在女生和男生中比较焦虑，女生减男生",
    "只研究大二和大三的差异", "only include anxiety and support in the regression",
    "Compare the mean for each group using ANOVA.", "Only include age and gender as predictors in a regression.",
    "回归只保留性别和年龄两个自变量。",
])
def test_no_case_request_means_no_text_change(metadata, question):
    assert cohorts.parse(question, *metadata) == (None, question)


@pytest.mark.parametrize("question", [
    "用全样本比较男女的焦虑，女生减男生，采用 Welch 检验。",
    "请只看全样本的描述统计。", "不分组，男女合并做回归。", "不分男女，所有人一起做描述统计。",
    "不要按年级分开，全样本做回归。", "用所有样本按性别比较焦虑。", "全样本按性别分组做独立样本t检验。",
    "用全部样本，控制性别和年级后做回归。", "用全样本做性别和年级的卡方检验。",
    "Compare men and women in the full sample.", "Use all participants to predict anxiety from grade and sex.",
    "Use the whole sample without grouping by gender.", "Pool men and women for the regression.",
    "Only include all cases, then describe age.", "Analyze the entire dataset, controlling for age.",
])
def test_full_sample_is_unchanged(metadata, question):
    assert cohorts.parse(question, *metadata) == (None, question)


@pytest.mark.parametrize("question, expected, rest", [
    ("只看女生，对焦虑和社会支持的总分进行配对样本 t 检验。", WOMEN, "对焦虑和社会支持的总分进行配对样本 t 检验。"),
    ("仅纳入性别为“女”的个案，控制年龄后做回归", WOMEN, "控制年龄后做回归"),
    ("Describe AGE for female participants only.", WOMEN, "Describe AGE."),
    ("Among first-year students, compare men and women.", FRESHMEN, "compare men and women."),
    ("After excluding seniors, compare anxiety by sex.", sample("include", "grade", GRADES[:3]), "compare anxiety by sex."),
    ("Exclude freshmen and compare anxiety by gender", sample("include", "grade", GRADES[1:]), "compare anxiety by gender"),
    ("Fit models separately by year of study.", BY_GRADE, "Fit models."),
    ("Stratify the sample by sex and describe AGE.", BY_SEX, "describe AGE."),
    ("Within each level of gender, compare means across grades.", BY_SEX, "compare means across grades."),
    ("各年级内分别做回归", BY_GRADE, "做回归"),
    ("男女分开做信度分析", BY_SEX, "做信度分析"),
    ("只保留大三和大一，分析年龄", sample("include", "grade", ["大一", "大三"]), "分析年龄"),
    ("仅用最后２５份答卷算S4和S8的信度", sample("last", limit=25), "算S4和S8的信度"),
    ("按当前顺序取前一百零五行，描述年龄", sample("first", limit=105), "描述年龄"),
    ("Run a paired test on the last 37 cases.", sample("last", limit=37), "Run a paired test."),
    ("Using the first  50 rows, compare AGE  by Gender!", sample("first", limit=50), "compare AGE  by Gender!"),
    ("只用后2行做描述统计", sample("last", limit=2), "做描述统计"),
    ("Only women, describe age.", WOMEN, "describe age."),
    ("只看女生的焦虑均值。", WOMEN, "焦虑均值。"),
    ("请仅在大一学生中，比较男女的均值", FRESHMEN, "请比较男女的均值"),
    ("只分析大一到大三的学生，描述年龄。", sample("include", "grade", GRADES[:3]), "描述年龄。"),
    ("只看性别=2的学生，做回归", WOMEN, "做回归"),
    ("Describe anxiety where gender is female.", WOMEN, "Describe anxiety."),
    ("Restrict the sample to grade=1, compare women and men.", FRESHMEN, "compare women and men."),
    ("Fit separate models for men and women.", BY_SEX, "Fit models."),
    ("按年级计算均值", BY_GRADE, "计算均值"),
    ("每个年级做一次检验", BY_GRADE, "做一次检验"),
    ("Compute means by grade.", BY_GRADE, "Compute means."),
    ("在各年级中，分别比较男女", BY_GRADE, "比较男女"),
    ("请把男生和女生分开，分别计算年龄均值", BY_SEX, "请计算年龄均值"),
    ("Compare freshmen, juniors and sophomores on age.", sample("include", "grade", GRADES[:3]),
     "Compare grade on age."),
])
def test_more_scope_forms_preserve_controls_case_and_spacing(metadata, question, expected, rest):
    assert cohorts.parse(question, *metadata) == (expected, rest)


@pytest.mark.parametrize("question", [
    "只看20岁的学生，做性别和年级的卡方检验。", "只看年龄>20的学生，做回归。", "Describe scores for people aged 20.",
    "只看大一女生，做回归", "只看女生和大一，做回归", "按性别和年级分别做回归", "按年级分别做检验，只看女生",
    "只看大一和大五，比较男女", "仅纳入未成年人，描述年龄", "排除大五后，做检验。", "仅保留男生或未知组，做回归",
    "只看大一，排除大四，比较男女。", "只看女生，前20行算信度", "只看女生，再对全样本做描述统计。",
    "只看女生和女生，做回归", "排除缺失后做回归", "按未知字段分别比较男女得分", "按年龄分别比较男女得分",
    "For each grade, fit a regression excluding women.", "Only include women over 20.", "Use women and freshmen only.",
    "Run separate analyses for each grade and sex.", "Filter to unknown groups and describe scores.",
    "Use the first 10 and last 20 rows.", "排除前20行，比较男女", "按年龄排序后取前50条记录",
    "前一百二份问卷做回归", "前十份有效答卷做检验", "Use the last 20 valid cases.", "Only use the first 0 cases.",
    "Use the first 326 participants.", "Use rows 5 through 10.", "Last 20 cases in each grade.",
    "只看大一的女生，比较年龄。", "只看大一至大五的学生，做回归", "按年级分别算女生的均值",
    "Exclude seniors and unknown groups, compare anxiety.", "Exclude juniors who are missing scores.",
    "Only use women with complete data.", "Only use women who are eligible.", "Analyze female freshmen only.",
    "Only include students with grade=5.", "Describe scores where grade is unknown.",
    "Only include women aged 20.", "For each district, compare men and women.",
    "Split by grade and gender, compare means.", "只看大一的前10条记录，做检验。", "排除大二和其他组后比较男女",
    "按年级分别比较男女，只看新生。", "只看大一和大二分别做回归", "前100行和后50行都用",
    "Do not use the first 50 cases.", "只看大一，把其他年级也算进去", "Exclude seniors and then use the whole sample.",
    "只看女生和大二的差异", "只研究大一和大一的差异", "Only include age and an unknown subgroup in the regression.",
    "Only include women and comparex participants.", "只看大一和大五的差异",
])
def test_invalid_or_multiple_scopes_pause_instead_of_silently_widening(metadata, question):
    with pytest.raises(cohorts.ScopeError):
        cohorts.parse(question, *metadata)


@pytest.fixture
def local():
    site = {"name": "Site_ID", "label": "校区 (Campus)", "kind": "numeric", "role": "other",
            "unique": 4, "levels": [9, 2, 5, 8], "valid": 80, "missing": 0,
            "value_labels": {"2": "West", "5": "North West", "9": "North", "8": "Elm"}}
    return {"variables": [site], "rows": 80}, {"scales": [], "missing": []}


@pytest.mark.parametrize("question, expected, rest", [
    ("按校区分别比较工龄", sample("split", "Site_ID", ["North", "West", "North West", "Elm"]), "比较工龄"),
    ("Compute means for each Campus.", sample("split", "Site_ID", ["North", "West", "North West", "Elm"]), "Compute means."),
    ("Only include North West, describe HOURS.", sample("include", "Site_ID", ["North West"]), "describe HOURS."),
    ("Exclude Elm and north, run a test.", sample("include", "Site_ID", ["West", "North West"]), "run a test."),
    ("Compare Elm and West on HOURS.", sample("include", "Site_ID", ["West", "Elm"]), "Compare Site_ID on HOURS."),
    ("只看校区为「West」的记录，做检验", sample("include", "Site_ID", ["West"]), "做检验"),
])
def test_local_dictionary_order_longest_names_and_no_mutation(local, question, expected, rest):
    original = deepcopy(local)
    assert cohorts.parse(question, *local) == (expected, rest)
    assert local == original


@pytest.mark.parametrize("change", [
    {"kind": "string"}, {"role": "item"}, {"unique": 5}, {"levels": [9, 2, 2, 8]},
    {"value_labels": {"9": "North", "2": "West", "5": "west", "8": "Elm"}}, {"value_labels": {}},
])
def test_split_requires_complete_distinct_labels(local, change):
    local[0]["variables"][0].update(change)
    with pytest.raises(cohorts.ScopeError):
        cohorts.parse("For each Campus, compare HOURS.", *local)


def test_no_complement_when_missing_cases_are_unaccounted_for(local):
    profile, setup = local
    field = profile["variables"][0]
    for change in ({"missing": 1}, {"valid": 79}, {"valid": None, "missing": None}):
        with pytest.raises(cohorts.ScopeError):
            cohorts.parse("Exclude Elm, describe hours.", profile | {"variables": [field | change]}, setup)
    setup["missing"] = [{"variable": "Site_ID", "value": 5}]
    with pytest.raises(cohorts.ScopeError):
        cohorts.parse("Exclude Elm, describe hours.", *local)


def test_shared_label_cannot_choose_a_field_or_an_ineligible_competitor(local):
    variables = local[0]["variables"]
    variables.append(variables[0] | {"name": "Other", "label": "District", "kind": "string"})
    with pytest.raises(cohorts.ScopeError):
        cohorts.parse("Run a model for West only.", *local)


def test_errors_use_live_language(metadata, monkeypatch):
    for language in ("en", "zh"):
        monkeypatch.setattr(lang, "now", language)
        with pytest.raises(cohorts.ScopeError) as exc:
            cohorts.parse("只看20岁的学生，做性别和年级的卡方检验。", *metadata)
        assert isinstance(exc.value, ValueError)
        assert str(exc.value) and str(exc.value).isascii() == (language == "en")


def test_a_string_factor_in_an_ordinary_comparison_is_not_a_filter():
    profile = {"variables": [{"name": "Sex", "kind": "string", "role": "demographic", "unique": 2,
                              "levels": ["男", "女"], "value_labels": {}}]}
    question = "比较男女焦虑得分。"
    assert cohorts.parse(question, profile, {}) == (None, question)
    with pytest.raises(cohorts.ScopeError):
        cohorts.parse("只看女生，描述年龄", profile, {})


def test_aliases_do_not_depend_on_code_order_or_column_spelling(local):
    site = local[0]["variables"][0]
    site.update(label="1、您的性别", unique=2, levels=[9, 2], value_labels={"9": "Female", "2": "Male"})
    assert cohorts.parse("分性别计算均值", *local) == (sample("split", "Site_ID", ["Female", "Male"]), "计算均值")
    assert cohorts.parse("只看女生，计算均值", *local) == (sample("include", "Site_ID", ["Female"]), "计算均值")
    assert cohorts.parse("Use only sex=2, describe HOURS", *local) == (sample("include", "Site_ID", ["Male"]), "describe HOURS")
    site["value_labels"] = {"9": "F", "2": "M"}
    with pytest.raises(cohorts.ScopeError):
        cohorts.parse("只看男生，计算均值", *local)


@pytest.mark.parametrize("question, mode, rest", [
    ("只看满20岁的学生，做性别和年级的卡方检验。", "at_least", "做性别和年级的卡方检验。"),
    ("只看年龄>=20的学生，做回归。", "at_least", "做回归。"),
    ("仅纳入年龄不低于２０岁的个案，比较男女的焦虑。", "at_least", "比较男女的焦虑。"),
    ("在年满二十周岁的学生中，控制年龄后做回归", "at_least", "控制年龄后做回归"),
    ("分析20岁及以上学生的年龄均值", "at_least", "分析年龄均值"),
    ("年龄不超过20岁，做卡方检验", "at_most", "做卡方检验"),
    ("仅看年龄≤20的记录，比较年级", "at_most", "比较年级"),
    ("只分析20岁及以下的样本，计算信度", "at_most", "计算信度"),
    ("Describe scores for people aged 20 or older.", "at_least", "Describe scores."),
    ("Use only records with age >= 20, compare anxiety by sex.", "at_least", "compare anxiety by sex."),
    ("Select cases with age >= 20.", "at_least", "."),
    ("Among participants aged at least 20, compare men and women.", "at_least", "compare men and women."),
    ("Describe grade where age is at most 20.", "at_most", "Describe grade."),
    ("Run a chi-square test of sex and grade for age <= 20.", "at_most", "Run a chi-square test of sex and grade."),
    ("For students aged 20 or younger, fit a model.", "at_most", "fit a model."),
])
def test_explicit_inclusive_thresholds(metadata, question, mode, rest):
    assert cohorts.parse(question, *metadata) == (sample(mode, "age", limit=20), rest)


@pytest.mark.parametrize("question", [
    "只看20岁的学生，做回归", "只看未满20岁的学生，比较男女", "年龄超过20岁，比较男女",
    "只看不满20岁的学生，做回归", "年龄等于20岁，做回归", "只看年龄在18至20岁之间的学生，做回归",
    "只看年龄>=20且年龄<=30的记录，做回归", "只看满20岁的女生，做回归", "只看满20岁的学生，按年级分别做检验",
    "排除满20岁的学生后做检验", "Use age >= 20.5.", "Use age > 20.", "Use age=20.",
    "Use age >= 20 and <= 30.", "Use 20 <= age <= 30.", "Use participants aged 20 to 30.",
    "Use age >= 20 or gender = 2.", "Include women aged 20 or older.", "Only the first 50 cases aged at least 20.",
    "Use grade >= 2.", "Use S1 >= 20.", "Only include users with experience >= 8.", "Use age >= 20%.",
    "只看全样本，同时只纳入满20岁的学生", "全样本，排除女生后比较年级。", "Use all cases and only those aged at least 20.",
    "只看年龄不低于20且不超过25的学生", "Age >= 20 to 25, compare groups.", "Age >= 20, <= 25, describe scores.",
    "年龄18到20岁及以上，做回归", "Exclude cases with age >= 20.", "不纳入满20岁的学生，做回归。",
])
def test_thresholds_do_not_approximate_other_conditions(metadata, question):
    with pytest.raises(cohorts.ScopeError):
        cohorts.parse(question, *metadata)


def test_thresholds_require_a_unique_real_numeric_field(local):
    profile, setup = local
    experience = {"name": "Tenure", "label": "工龄", "role": "other", "kind": "numeric",
                  "unique": 24, "value_labels": {}}
    age = experience | {"name": "Years", "label": "您的年龄（岁）"}
    question = "只看满20岁的学生，做回归"
    with pytest.raises(cohorts.ScopeError):
        cohorts.parse(question, profile, setup)
    profile["variables"].extend([experience, age])
    assert cohorts.parse(question, profile, setup) == (sample("at_least", "Years", limit=20), "做回归")
    assert cohorts.parse("仅纳入工龄不超过5年的记录，计算均值", profile, setup) == (
        sample("at_most", "Tenure", limit=5), "计算均值")
    assert cohorts.parse("Describe hours where TENURE >= 3.", profile, setup) == (
        sample("at_least", "Tenure", limit=3), "Describe hours.")
    profile["variables"].append(age | {"name": "age"})
    for text in (question, "Run a test where age >= 20."):
        with pytest.raises(cohorts.ScopeError):
            cohorts.parse(text, profile, setup)


def test_scale_reference_and_comparison_do_not_hide_a_second_filter(metadata):
    profile, setup = metadata
    for text in ("只看男女的焦虑差异，限大一", "只研究大二和大三的差异，排除女生",
                 "Only include anxiety and support in the regression for women only.",
                 "只看大二和大三的男女比例，做卡方检验", "Compare means for each group using ANOVA, for women only.",
                 "Exclude freshmen and compare anxiety by gender", "只看大一女生，社会支持能预测焦虑吗"):
        assert scope.issue(text, profile, setup), text


def test_group_cues_with_minimal_metadata():
    profile = {"variables": [{"name": "Site", "levels": [3, 4, 9], "value_labels": {"3": "X", "4": "Y", "9": "Z"}},
                             {"name": "S1", "levels": [1, 2]}]}
    setup = {"scales": [{"id": "S1", "name": "Stress"}]}
    for text in ("Compare X and Y on Stress", "Check reliability for each S1", "按性别分别比较睡眠和压力，男生减女生"):
        assert not scope.issue(text, profile, setup), text
    for text in ("Only include X and Y, compare stress", "For each site, compare men and women.",
                 "按年级分别比较男女的睡眠", "Compare stress for women only."):
        assert scope.issue(text, profile, setup), text


def test_incomplete_category_profile_cannot_certify_an_implicit_subset(local):
    profile, setup = local
    del profile["variables"][0]["unique"]
    text = "Compare North and Elm on hours."
    with pytest.raises(cohorts.ScopeError):
        cohorts.parse(text, profile, setup)
    assert scope.issue(text, profile, setup)


@pytest.mark.parametrize("text", [
    "只看寄宿生，比较男女的焦虑总分。", "请仅分析通勤者，按性别比较焦虑。",
    "只看外地户籍，比较男女的焦虑。", "仅看夜班员工对比男女的年龄", "只看交换生，男女谁高？",
    "只看寄宿生，比较大一和大二的男女比例。", "只看寄宿生，按年级分别比较男女。",
    "Only include boarders, compare anxiety by gender.", "Include only commuters and compare men and women.",
    "Only use night-shift workers, compare anxiety by sex.", "Only include scholarship recipients. Men vs women.",
])
def test_unmatched_population_cannot_disappear_before_a_comparison(metadata, text):
    with pytest.raises(cohorts.ScopeError):
        cohorts.parse(text, *metadata)
    assert scope.issue(text, *metadata)


@pytest.mark.parametrize("text, caption", [
    ("只看寄宿生，比较男女的焦虑总分。", ""),
    ("只看寄宿生，比较男女的焦虑总分。", "比较男女的焦虑总分。"),
    ("Only include boarders, compare anxiety by gender.", "Compare anxiety by gender."),
])
def test_prepare_cannot_default_to_all_rows_for_unknown_subset(sav, text, caption):
    session, profile, setup = sav
    steps = [{"method": "ttest", "group": "gender", "targets": ["S1"]}]
    with pytest.raises(plan.PlanError) as error:
        session.prepare(caption or text, setup, steps, request=text if caption else "")
    assert str(error.value) == scope.issue(text, profile, setup)
    assert session.sample_pending and session.analysis_hold and not session.plans


@pytest.mark.parametrize("text", [
    "只看男女的焦虑差异", "只看焦虑总分，比较男女。", "只看显著性，比较男女焦虑。",
    "only include anxiety and support in the regression", "只看全样本，比较男女的焦虑。",
])
def test_focus_on_outcomes_or_reporting_is_not_an_unknown_population(metadata, text):
    assert cohorts.parse(text, *metadata) == (None, text)
    assert not scope.issue(text, *metadata)


def test_contrast_order_focus_does_not_hide_an_unknown_population(metadata):
    text = "只看女减男方向的 Welch 行"
    assert cohorts.parse(text, *metadata) == (None, text)
    assert scope.issue("只看住校生，" + text, *metadata)
    assert scope.issue("只看住校生，比较男女焦虑，女生减男生。", *metadata)


def test_real_label_overrides_uncertainty_about_an_unfamiliar_cohort(metadata):
    profile, setup = metadata
    residence = {"name": "residence", "label": "居住方式", "role": "demographic", "kind": "numeric",
                 "unique": 2, "levels": [2, 7], "value_labels": {"2": "走读生", "7": "寄宿生"}}
    profile = profile | {"variables": [*profile["variables"], residence]}
    text = "只看寄宿生，比较男女的焦虑总分。"
    assert cohorts.parse(text, profile, setup) == (sample("include", "residence", ["寄宿生"]), "比较男女的焦虑总分。")


def test_prepare_permits_an_exhaustive_contrast(sav):
    session, _, setup = sav
    step = {"method": "ttest", "group": "gender", "targets": ["S1"]}
    result = session.prepare("只看男女的焦虑差异", setup, [step])
    assert result["id"] in session.plans and "T-TEST" in result["syntax"]
