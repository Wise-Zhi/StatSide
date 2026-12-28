"""Scope checks apply to the original question, even without a proposed plan."""

import pytest

from statside import lang, scope


PROFILE = {"variables": [
    {"name": "site_code", "label": "校区", "levels": [1, 2, 3],
     "value_labels": {"1": "Oak", "2": "Elm", "3": "Pine"}},
    {"name": "arm", "label": "干预方式", "levels": ["运动", "阅读", "休息"]},
    {"name": "Q1", "role": "item", "levels": ["同意", "反对"]},
]}
SETUP = {"scales": [{"id": "S1", "name": "焦虑"}, {"id": "S2", "name": "社会支持"}]}


@pytest.mark.parametrize("question", [
    "我只关心其中一组，能帮我算算这组里睡眠时长和精力得分的皮尔逊相关吗？",
    "在该组中计算这两个变量的关系", "那另外一组呢？", "只在一组里算", "我只想要其中一个组的平均值",
    "I only want a correlation for one of these groups.",
    "What about the other group?", "Use the same subgroup for the next correlation.",
    "Run a Pearson correlation in this group.", "Show the mean for a specific subgroup.",
])
def test_a_group_without_a_name_cannot_authorize_the_full_sample(question):
    message = scope.issue(question, PROFILE, SETUP)
    assert "哪一组" in message or "which group" in message.lower(), message


def test_a_collection_of_variables_does_not_mean_a_sample_group():
    assert not scope.issue("我想对这组变量做信度分析", PROFILE, SETUP)


@pytest.mark.parametrize("question", [
    "请把男生和女生分开，分别计算焦虑和社会支持的相关。",
    "请按年级分别计算焦虑和社会支持的相关。",
    "焦虑和社会支持的相关，男女各算一次。",
    "分性别做焦虑和社会支持的相关，看两组结果。",
    "Run the correlation between anxiety and social support separately for men and women.",
    "Calculate the correlation of anxiety and social support within each grade.",
    "请分组计算信度，按性别分。",
    "各年级内分别做回归",
    "按性别算焦虑和年龄的相关",
    "男生女生各自的焦虑均值是多少？",
    "在男生和女生中分别拟合回归模型",
    "分别算出男生与女生的相关系数。",
    "男生算一次，女生再算一次",
    "把数据分成男女两组，各做一次相关。",
    "按年级分组，在各年级内比较男女焦虑",
    "不按性别分组，按年级分别做相关。",
    "各个年级分别做一个相关",
    "分男生女生，给出各自结果",
    "分别报告男生和女生的相关系数",
    "先按年级分别计算相关，再比较不同年级的结果。",
    "按性别分组看相关，比较两组的相关系数。",
    "焦虑与社会支持，男女各算一次，再对比结果",
    "参照上次结果，按性别分别算相关",
    "Stratify the analysis by gender.",
    "Split by grade and show the results.",
    "Compute a separate regression for each group.",
    "Correlations by gender, please.",
    "Run the analysis for men and women separately.",
    "Fit separate regressions for male and female students.",
    "Calculate a correlation in each of the groups.",
    "Run the analysis separately for each level of gender.",
    "Do not pool the sample. Split the data by grade.",
    "Show separate results for the two groups.",
    "Analyze the correlation within each of the grades.",
    "Show male and female participants separately.",
    "Report within-group correlations.",
    "Give me a regression per age group.",
    "Fit one model for men and one for women.",
    "Compute correlations separately for women and men, then compare the results.",
    "Calculate the correlation for each grade separately and compare the results.",
    "Compare age in each grade separately for men and women.",
    "Use the previous results for context, then compute correlations separately by gender.",
])
def test_separate_results_stop_before_pooling_without_metadata(question):
    reply = scope.issue(question, {}, {})
    assert "分组" in reply and "筛选" in reply
    assert scope.split_requested(question, {}, {})


@pytest.mark.parametrize("question", [
    "按校区分别算焦虑和社会支持的相关",
    "每个干预方式单独算一次信度",
    "运动与阅读分开做分析",
    "Show the mean for each SITE_CODE.",
    "Fit regressions separately for Oak and Elm",
    "Correlate S1 and S2 within each level of arm",
    "Give a separate correlation for Oak and Elm.",
    "按 site_code 分层分析焦虑与社会支持的关系。",
])
def test_separate_results_recognize_local_fields_and_levels(question, monkeypatch):
    monkeypatch.setattr(lang, "now", "en")
    reply = scope.issue(question, PROFILE, SETUP)
    assert "separate" in reply and "full sample" in reply
    assert scope.split_requested(question, PROFILE, SETUP)


def test_metadata_is_literal_and_items_and_scale_names_are_not_groups():
    profile = {"variables": [
        {"name": "site", "label": "学校", "role": "demographic"},
        {"name": "program", "value_labels": {"1": "A+B", "2": "C.D"}},
        {"name": "Q2", "role": "item", "levels": ["Foo", "Bar"]},
        {"name": "S1", "levels": [1, 2]},
    ]}
    assert scope.split_requested("按学校分别做相关", profile, SETUP)
    assert scope.split_requested("A+B and C.D separately", profile, SETUP)
    for q in ("AAAB and CXD separately", "Foo and Bar separately", "Check reliability for each S1"):
        assert not scope.issue(q, profile, SETUP)


@pytest.mark.parametrize("question", [
    "大一和大二合在一起，算一下焦虑与社会支持的相关，其他年级不算。",
    "只看大二和大三的相关",
    "仅保留运动、阅读两组，分析焦虑",
    "Pool freshmen and sophomores for the regression",
    "Use Oak and Elm only to predict anxiety.",
    "Restrict the sample to groups A and B.",
    "合并大一与大二做相关",
    "只看大一和大二，在这些学生中比较男女的焦虑",
    "分析大一、大二学生中焦虑和社会支持的相关",
    "Correlate anxiety and support among freshmen and sophomores.",
    "Pool grade 1 and grade 2 for a correlation.",
    "Combine Oak and Elm, then compare anxiety by gender.",
    "只取大一和大二做相关",
    "大一与大二一起做相关",
    "Only use cases in grades 1 and 2.",
    "Calculate the correlation in freshmen and sophomores.",
    "只保留大一和大二比较男女的焦虑",
    "Compare men and women using only freshmen and sophomores.",
    "Combine Oak and Elm to compare anxiety by gender.",
    "只看 grade=1 和 grade=2 的相关",
    "Grade=1 and grade=2 only, run the correlation.",
    "把前一百份问卷拿来做焦虑和社会支持的相关。",
    "最后 ５０ 个样本做回归",
    "仅取后十名学生",
    "计算第21至第80行数据的均值",
    "用第十一到二十五份答卷",
    "用第 1 行到第 50 行，计算平均分",
    "限最前面三十份问卷",
    "仅分析最后50条记录",
    "只保留前100条，做相关",
    "分析第 １０～４０ 例",
    "取前一百份有效问卷",
    "只取第10-50份",
    "只看第10个样本",
    "Use the first 100 cases.",
    "Repeat for the last 25 respondents.",
    "Describe anxiety in rows 11–50",
    "Analyze participants 10 through 40",
    "Use only observations 3 to 30.",
    "Run a regression for the first one hundred responses",
    "Use cases from 101 to 150",
    "The last 50 valid questionnaires, please",
    "Use the last five records.",
    "Run a regression on the first 100 survey responses.",
    "只看女生，焦虑和社会支持有关系吗？",
    "光看男生，焦虑和社会支持有关系吗？",
])
def test_restricted_sample_is_a_hold_but_not_a_split(question):
    assert "筛选" in scope.issue(question, PROFILE, SETUP)
    assert not scope.split_requested(question, PROFILE, SETUP)


@pytest.mark.parametrize("question", [
    "计算全样本焦虑和社会支持的 Pearson 相关。",
    "不区分性别，所有人合在一起算焦虑和社会支持的相关。",
    "Calculate the Pearson correlation of anxiety and social support in the full sample.",
    "不分组，男女合并做相关",
    "不要按年级分开算，用全样本做相关",
    "不按性别分别算，一起做相关",
    "别把男生和女生分开，全样本做回归",
    "不要分组，也别分层，算一下全样本的相关",
    "请不要区分性别，计算全样本的相关",
    "不按性别分，直接算相关",
    "Do not split by gender. Use all cases for the correlation.",
    "Report an unstratified correlation for the whole sample.",
    "Compute the correlation without splitting by grade.",
    "Don't analyze men and women separately. Run a pooled correlation.",
    "Use the whole sample without grouping by gender.",
    "Run a single correlation, not separate correlations by grade.",
    "Don't split the data by grade. Run one overall correlation.",
    "Do not run separate correlations for men and women.",
    "Report pooled results, without separate results for each grade.",
    "分别比较男女的焦虑和社会支持，两项都用 Welch",
    "以年级为分组变量，比较各年级的焦虑均值",
    "只研究大二和大三的差异",
    "只看大一和大二的焦虑谁高",
    "计算全样本的焦虑均值。按性别比较年龄。",
    "按性别分别比较焦虑和社会支持，女生减男生",
    "比较男女各自的焦虑平均分",
    "分组变量是性别，结果变量是焦虑",
    "请分别计算焦虑和社会支持的均值与标准差",
    "Compare the means of men and women separately for anxiety and support.",
    "Compare anxiety by gender and grade separately.",
    "Compare anxiety by gender, and social support by gender separately.",
    "Compare grade=1 and grade=2 on anxiety.",
    "Compare group A and group B using a t-test.",
    "Compare the mean for each group using ANOVA.",
    "Only compare Oak and Elm on anxiety",
    "Compare the difference in anxiety between freshmen and sophomores.",
    "Is anxiety predicted by gender?",
    "Do anxiety means vary by gender?",
    "Are the means different by gender?",
    "Run the regression of anxiety on gender and grade.",
    "焦虑和社会支持分别算信度",
    "分别计算性别和年级的频数",
    "Run separate analyses for anxiety and social support.",
    "Report a mean for each scale.",
    "Check item correlations within each scale.",
    "Estimate reliability for S1 and S2 separately.",
    "Give me the results of the last two analyses.",
    "Use the first 10 items and the last 12 items as separate scales.",
    "按第2行，取 Welch 的结果",
    "只做前两项分析",
    "上次结果里，男女各有多少人？",
    "刚才按年级分别计算的相关系数是多少？",
    "查看刚才分组得出的相关系数",
    "How many people were in each group?",
    "What were the means for each group in the previous analysis?",
    "把标题改成按年级分别做相关",
    "What does split by gender mean?",
    "只看性别和年级是否相关",
    "按性别比较焦虑，女组在前",
])
def test_comparison_review_or_multiple_outcomes_are_not_sample_restrictions(question):
    assert not scope.issue(question, PROFILE, SETUP)
    assert not scope.split_requested(question, PROFILE, SETUP)
