"""Offline contract for an explicitly scoped, two-target correlation."""

from copy import deepcopy

import pytest

from conftest import opened
from statside import selection


def expected(mode, field="", levels=(), limit=0, targets=("S1", "S2"), kind="pearson"):
    return {"mode": mode, "field": field, "levels": list(levels), "limit": limit,
            "targets": list(targets), "kind": kind}


GENDER = expected("split", "gender", ["男", "女"])
GRADE = expected("split", "grade", ["大一", "大二", "大三", "大四"])


@pytest.fixture(scope="module")
def survey_metadata():
    _, profile, setup = opened(".sav")
    return profile, setup


@pytest.mark.parametrize("question, result", [
    ("计算全样本焦虑和社会支持的 Pearson 相关。", None),
    ("只看女生，焦虑和社会支持有关系吗？", expected("include", "gender", ["女"])),
    ("光看男生，焦虑和社会支持有关系吗？", expected("include", "gender", ["男"])),
    ("请把男生和女生分开，分别计算焦虑和社会支持的相关。", GENDER),
    ("请按年级分别计算焦虑和社会支持的相关。", GRADE),
    ("焦虑和社会支持的相关，男女各算一次。", GENDER),
    ("分性别做焦虑和社会支持的相关，看两组结果。", GENDER),
    ("Run the correlation between anxiety and social support separately for men and women.", GENDER),
    ("Calculate the correlation of anxiety and social support within each grade.", GRADE),
    ("大一和大二合在一起，算一下焦虑与社会支持的相关，其他年级不算。",
     expected("include", "grade", ["大一", "大二"])),
    ("把前一百份问卷拿来做焦虑和社会支持的相关。", expected("first", limit=100)),
    ("控制年龄以后，焦虑和社会支持还有相关吗？", None),
    ("请计算控制性别和年级后的焦虑与社会支持的偏相关。", None),
    ("不区分性别，所有人合在一起算焦虑和社会支持的相关。", None),
    ("Calculate the Pearson correlation of anxiety and social support in the full sample.", None),
    ("请算焦虑和社会支持的 Spearman 相关。", None),
])
def test_original_questions(survey_metadata, question, result):
    assert selection.parse(question, *survey_metadata) == result


@pytest.mark.parametrize("question, expected_scope", [
    ("焦虑与社会支持的相关系数，男生和女生各是多少？", GENDER),
    ("焦虑和社会支持的皮尔逊相关，男性和女性分别是多少？", GENDER),
    ("Could you run a Pearson correlation for anxiety and social support separately for each gender?", GENDER),
    ("Can you please compute a correlation between anxiety and social support for each grade?", GRADE),
    ("Would you calculate a correlation between anxiety and social support for women only?",
     expected("include", "gender", ["女"])),
    ("男女各是多少？只看大一。", None),
    ("Could you compare the correlations of anxiety and social support for each gender?", None),
    ("焦虑和社会支持的相关系数，男生和女生各是多少，有没有差异？", None),
    ("Could you run a correlation between S1 and S2 for each grade after excluding women?", None),
])
def test_complete_questions_allow_politeness_and_trailing_group_clauses(survey_metadata, question, expected_scope):
    assert selection.parse(question, *survey_metadata) == expected_scope


@pytest.mark.parametrize("question, result", [
    ("仅在大三学生中分析社会支持与焦虑的相关", expected("include", "grade", ["大三"], targets=["S2", "S1"])),
    ("在女生中，计算焦虑与社会支持的相关", expected("include", "gender", ["女"])),
    ("合并大三和大一，计算焦虑与社会支持的相关", expected("include", "grade", ["大一", "大三"])),
    ("请按当前顺序取最后八十行，计算焦虑和社会支持的相关", expected("last", limit=80)),
    ("按年级分别分析焦虑总分与社会支持总分的相关性", GRADE),
    ("Is anxiety related to social support only for women?", expected("include", "gender", ["女"])),
    ("Only men, calculate the correlation between S1 and S2.", expected("include", "gender", ["男"])),
    ("For women only, is social support correlated with age?",
     expected("include", "gender", ["女"], targets=["S2", "age"])),
    ("Use the first 75 responses for the Pearson correlation of S1 and S2.", expected("first", limit=75)),
    ("Run separate correlations for men and women between S1 and S2.", GENDER),
    ("Correlate S1 and S2 for each level of grade.", GRADE),
    ("Split the sample by grade and correlate S1 and S2.", GRADE),
])
def test_bilingual_variants(survey_metadata, question, result):
    assert selection.parse(question, *survey_metadata) == result


@pytest.fixture
def local():
    site = {"name": "Site_ID", "label": "校区", "kind": "numeric", "role": "other",
            "unique": 3, "levels": [9, 2, 5], "value_labels": {"2": "Elm", "5": "Pine", "9": "Oak"}}
    score = {"name": "Years", "label": "工龄", "kind": "numeric", "role": "demographic",
             "unique": 17, "value_labels": {}}
    return ({"variables": [site, score], "rows": 320},
            {"scales": [{"id": "S4", "name": "睡眠质量"}, {"id": "S8", "name": "生活满意度"}]})


@pytest.mark.parametrize("question, result", [
    ("请按校区分组算生活满意度和睡眠质量的斯皮尔曼相关",
     expected("split", "Site_ID", ["Oak", "Elm", "Pine"], targets=["S8", "S4"], kind="spearman")),
    ("Correlate sleep quality and years by site_id.",
     expected("split", "Site_ID", ["Oak", "Elm", "Pine"], targets=["S4", "Years"])),
    ("Compute Spearman's rank correlation between S4 and S8 for ELM only.",
     expected("include", "Site_ID", ["Elm"], targets=["S4", "S8"], kind="spearman")),
    ("Use Pine and oak only to correlate S8 and S4.",
     expected("include", "Site_ID", ["Oak", "Pine"], targets=["S8", "S4"])),
    ("Pool Pine and Elm for the correlation between S4 and S8.",
     expected("include", "Site_ID", ["Elm", "Pine"], targets=["S4", "S8"])),
    ("只看 Elm 和 Oak，算工龄与睡眠质量的相关。",
     expected("include", "Site_ID", ["Oak", "Elm"], targets=["Years", "S4"])),
    ("Using the first 50 rows, correlate S8 with S4.", expected("first", limit=50, targets=["S8", "S4"])),
    ("Pearson correlation of S4 and S8 in the last 37 cases.", expected("last", limit=37, targets=["S4", "S8"])),
    ("仅用最后２５份答卷算S4和S8的相关", expected("last", limit=25, targets=["S4", "S8"])),
    ("前一百零五行，计算S4与S8的皮尔逊相关系数", expected("first", limit=105, targets=["S4", "S8"])),
])
def test_local_labels_and_keys_in_source_order(local, question, result):
    before = deepcopy(local)
    assert selection.parse(question, *local) == result
    assert local == before


@pytest.mark.parametrize("question", [
    "只看女生", "只看女生，算相关", "仅看女生，比较焦虑和社会支持",
    "只看女生，算焦虑和社会支持的平均分", "按性别分别做焦虑和社会支持的回归",
    "只看女生，焦虑和社会支持的偏相关", "只看女生，控制年龄后算焦虑和社会支持的相关",
    "按性别算焦虑和社会支持的相关，再算信度", "按性别算焦虑和社会支持的相关，写报告",
    "不要按性别算焦虑和社会支持的相关", "把标题改成按年级分别算焦虑和社会支持的相关",
    "只看女生，焦虑和社会支持的相关，排除缺失", "只看大一女生，焦虑和社会支持有关系吗",
    "按年级分别算女生的焦虑和社会支持的相关", "按性别和年级分别算焦虑和社会支持的相关",
    "大一和大二分开算焦虑与社会支持的相关", "大一和大五合在一起算焦虑与社会支持的相关",
    "大一和大二合在一起，算焦虑与社会支持的相关，其他性别不算",
    "大一和大二合在一起，算焦虑与社会支持的相关，大二不算",
    "按年级分别算焦虑和社会支持的相关，看两组结果",
    "只看女生和男生，算焦虑和社会支持的相关", "光看男生，算社交焦虑和社会支持的相关",
    "按年级做性别和社会支持的相关", "按年级做焦虑和社会支持及年龄的相关",
    "按性别做焦虑和社会支持及身高的相关", "只看女生，算Q1和Q2的相关",
    "前一百份有效问卷算焦虑和社会支持的相关", "按年龄排序后前100行算焦虑和社会支持的相关",
    "前一百二份问卷算焦虑与社会支持的相关", "前100题算焦虑和社会支持的相关",
    "Compare the correlations of S1 and S2 by grade.",
    "Correlate S1 and S2 for women and men.", "Correlate S1 and S2 separately for women.",
    "Correlate S1 and S2 among women and freshmen only.", "Correlate S1 and S2 except women.",
    "Correlate S1 and S2 by age.", "Correlate S1 and S2 by gender excluding men.",
    "Do not correlate S1 with S2 for women.", "Correlate S1 with S2 only for women over 20.",
    "Correlate S1 with S2 for women only, then for everyone.",
    "Calculate an adjusted correlation of S1 and S2 for women.",
    "Calculate a partial correlation of S1 and S2 within each grade.",
    "Pearson and Spearman correlations of S1 and S2 by gender.",
    "Kendall correlation between S1 and S2 by grade.", "Rank correlation of S1 and S2 by gender.",
    "Change the title to 'correlation of S1 and S2 by grade'.",
    "What was the correlation of S1 and S2 by grade in the last analysis?",
    "Correlate S1 and S99 by gender.", "Correlate S1 and S1 by gender.",
    "Correlate S1 and S2 and S99 by gender.", "Correlate S1 and S2 for gender=2.",
    "Correlate S1 and S2 for the first 0 rows.", "Correlate S1 and S2 for the last 9999 cases.",
    "Correlate S1 and S2 in the first 20 and last 30 cases.",
    "Correlate S1 and S2 in the last 20 cases by gender.",
    "Correlate S1 and S2 among the first 100 valid cases.",
    "Correlate S1 for women and S2.", "Correlate S1 in the first 10 rows with S2.",
    "焦虑与只看女生的社会支持做相关", "焦虑和按年级计算的社会支持做相关",
    "Correlate S1 and S2 in the last 326 cases.", "Correlate S1 and S2 in the first two rows.",
    "Correlate S1 and S2 only for women eligible for follow-up.",
    "Pool women to correlate S1 and S2.", "大二合并计算焦虑和社会支持的相关",
    "按年级算焦虑和社会支持的相关，其他年级不算", "请按年级分别算焦虑和社会支持的相关，限男生",
    "大一、大二分别合并算焦虑和社会支持的相关", "算焦虑与社会支持的相关，只取后20个有效样本",
])
def test_uncertain_or_unsupported_requests_are_not_certified(survey_metadata, question):
    assert selection.parse(question, *survey_metadata) is None


@pytest.mark.parametrize("change", [
    {"kind": "string"}, {"role": "item"}, {"role": "id"}, {"role": "unknown"},
    {"unique": 4}, {"levels": []}, {"levels": [9, 2, 2]}, {"value_labels": {}},
    {"value_labels": {"9": "Oak", "2": "Elm"}}, {"value_labels": {"9": "Oak", "2": "", "5": "Pine"}},
    {"value_labels": {"9": "Oak", "2": "oak", "5": "Pine"}},
    {"value_labels": {"9": "Oak", "2": "West\nElm", "5": "Pine"}},
    {"value_labels": {"9": "Oak", "2": "E" * 66, "5": "Pine"}},
    {"levels": [9, 2.5, 5], "value_labels": {"9": "Oak", "2.5": "Elm", "5": "Pine"}},
    {"levels": [9, 2**53, 5], "value_labels": {"9": "Oak", str(2**53): "Elm", "5": "Pine"}},
    {"name": "not a column"},
])
def test_incomplete_or_ambiguous_grouping_metadata(local, change):
    profile, setup = local
    profile["variables"][0].update(change)
    assert selection.parse("Correlate S4 and S8 by Site_ID.", profile, setup) is None
    assert selection.parse("Correlate S4 and S8 among Oak only.", profile, setup) is None


def test_ambiguous_levels_and_targets(local):
    profile, setup = local
    profile["variables"].append(dict(profile["variables"][0], name="Other", label="组别"))
    assert selection.parse("Correlate S4 and S8 for Pine only.", profile, setup) is None
    setup["scales"].append({"id": "S9", "name": "睡眠质量"})
    assert selection.parse("按校区算睡眠质量和生活满意度的相关", profile, setup) is None


def test_ineligible_field_cannot_silently_disambiguate_a_shared_label(local):
    profile, setup = local
    profile["variables"].append(dict(profile["variables"][0], name="Arm", label="组别", kind="string"))
    assert selection.parse("Correlate S4 and S8 among Oak only.", profile, setup) is None


def test_reject_missing_codes_and_conflicting_scoring(local):
    profile, setup = local
    setup["missing"] = [{"variable": "Site_ID", "value": 5}]
    assert selection.parse("Correlate S4 and S8 by Site_ID.", profile, setup) is None
    setup["scales"][0]["score"] = "mean"
    assert selection.parse("前50行计算睡眠质量总分与生活满意度的相关", profile, setup) is None


def test_incomplete_metadata_cannot_infer_unknown_fields_or_order(local):
    profile, setup = local
    assert selection.parse("按校区算睡眠质量和生活满意度的相关", {}, setup) is None
    assert selection.parse("按校区算睡眠质量和生活满意度的相关", profile, {}) is None
    del profile["rows"]
    assert selection.parse("前50行计算S4和S8的相关", profile, setup) is None


def test_english_label_boundaries_and_compound_names(local):
    profile, setup = local
    profile["variables"][0]["value_labels"] = {"2": "West", "5": "North West", "9": "North"}
    assert selection.parse("Correlate S4 with S8 for North West only.", profile, setup) == expected(
        "include", "Site_ID", ["North West"], targets=["S4", "S8"])
    assert selection.parse("Correlate S4 with S8 for Western only.", profile, setup) is None
    assert selection.parse("Correlate S4 with S8 for West North only.", profile, setup) is None


def test_single_letter_codes_do_not_turn_an_article_into_a_level(local):
    profile, setup = local
    profile["variables"][0]["value_labels"] = {"2": "B", "5": "C", "9": "A"}
    assert selection.parse("Run a correlation of S4 and S8 by Site_ID.", profile, setup) == expected(
        "split", "Site_ID", ["A", "B", "C"], targets=["S4", "S8"])
    assert selection.parse("Correlate S4 and S8 among B only.", profile, setup) == expected(
        "include", "Site_ID", ["B"], targets=["S4", "S8"])


def test_gender_aliases_use_the_actual_labels_and_never_assume_code_order(local):
    profile, setup = local
    site = profile["variables"][0]
    site.update(name="Sex", label="Gender", unique=2, levels=[4, 7], value_labels={"4": "Female", "7": "Male"})
    assert selection.parse("男女分开算S4和S8的相关", profile, setup) == expected(
        "split", "Sex", ["Female", "Male"], targets=["S4", "S8"])
    assert selection.parse("只看男生，算S4和S8的相关", profile, setup) == expected(
        "include", "Sex", ["Male"], targets=["S4", "S8"])
    site["value_labels"] = {"4": "F", "7": "M"}
    assert selection.parse("只看男生，算S4和S8的相关", profile, setup) is None
