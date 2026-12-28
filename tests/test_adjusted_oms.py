"""Offline tests using sanitized SPSS 27 output from the bundled simulation."""

import xml.etree.ElementTree as ET
from copy import deepcopy
from pathlib import Path

import pytest

from statside import adjusted, lang, plan, results


AGE = {"mode": "adjust", "field": "", "levels": [], "limit": 0,
       "targets": ["S1", "S2"], "kind": "pearson", "controls": ["age"]}


@pytest.mark.parametrize("question, expected", [
    ("控制年龄以后，焦虑和社会支持还有相关吗？", AGE),
    ("请计算控制性别和年级后的焦虑与社会支持的偏相关。", AGE | {"controls": ["gender", "grade"]}),
    ("控制年龄后，请计算社会支持和焦虑的 Pearson 偏相关系数。", AGE | {"targets": ["S2", "S1"]}),
    ("计算焦虑和社会支持的皮尔逊偏相关，控制年龄。", AGE),
    ("控制年龄后，焦虑和社会支持是否仍显著相关？", AGE),
    ("Is there a correlation between anxiety and social support after controlling for age?", AGE),
    ("Does anxiety still correlate with social support after adjusting for age?", AGE),
    ("Are anxiety and social support still correlated after controlling for age?", AGE),
    ("Compute the partial Pearson correlation between S1 and S2, controlling for age.", AGE),
    ("After adjusting for age, correlate anxiety with social support.", AGE),
    ("Partial correlation of S1 and S2 controlling for gender and grade.",
     AGE | {"controls": ["gender", "grade"]}),
])
def test_simple_adjustment_only(sav, question, expected):
    _, profile, setup = sav
    assert adjusted.parse(question, profile, setup) == expected


def test_controls_follow_local_dictionary_names(survey):
    _, profile, setup = survey
    keys = [next(v["name"] for v in profile["variables"] if label in v["label"])
            for label in ("年龄", "性别", "年级")]
    assert adjusted.parse("控制年龄后，焦虑和社会支持相关吗？", profile, setup) == AGE | {"controls": keys[:1]}
    assert adjusted.parse("控制性别和年级后，焦虑与社会支持相关吗？", profile, setup) == AGE | {"controls": keys[1:]}


def test_explicit_columns_and_labels_with_no_assumed_coding():
    def field(key, label):
        return {"name": key, "label": label, "kind": "numeric", "unique": 20, "role": "other", "value_labels": {}}

    profile = {"variables": [field("Years", "工龄"), field("Hours", "时长"), field("Sat", "满意度")]}
    setup = {"scales": [{"id": "S4", "name": "睡眠质量"}]}
    before = deepcopy((profile, setup))
    expected = AGE | {"targets": ["Sat", "S4"], "controls": ["Hours", "Years"]}
    assert adjusted.parse("控制时长、工龄后，满意度与睡眠质量是否相关？", profile, setup) == expected
    assert adjusted.parse("Correlate Sat with S4 adjusting for Hours and Years.", profile, setup) == expected
    assert (profile, setup) == before
    profile["variables"].append(field("Other", "工龄"))
    assert adjusted.parse("控制工龄后，满意度与睡眠质量是否相关？", profile, setup) is None
    setup["scales"].append({"id": "S8", "name": "满意度"})
    assert adjusted.parse("控制时长后，满意度与睡眠质量是否相关？", profile, setup) is None


@pytest.mark.parametrize("question", [
    "只看女生，控制年龄以后，焦虑和社会支持还有相关吗？", "控制年龄后按性别分别算焦虑和社会支持的相关",
    "请计算焦虑与社会支持的偏相关", "不控制年龄，算焦虑和社会支持的相关",
    "控制年龄后，焦虑和社会支持是否不相关？", "控制年龄后，焦虑和社会支持的半偏相关",
    "控制年龄后，计算社交焦虑和社会支持的相关", "控制年龄和收入后，焦虑和社会支持相关吗",
    "控制年龄后，算焦虑和社会支持的相关以及信度", "控制年龄后，算焦虑和社会支持的斯皮尔曼相关",
    "控制年龄后，算焦虑和社会支持的相关，再不控制算一次", "控制男生和女生后，焦虑和社会支持相关吗？",
    "控制年龄后，算年龄和社会支持的偏相关", "控制年龄后，算焦虑和性别的相关",
    "Do not correlate S1 and S2 controlling for age.", "Correlate S1 and S2 without controlling for age.",
    "Compute a Spearman partial correlation of S1 and S2 controlling for age.",
    "Partial correlation of S1 and S2 controlling for age and unknown.",
    "Semi-partial correlation between S1 and S2 controlling for age.",
    "Correlate S1 with S2 controlling for age for the first 100 cases.",
    "Correlate S1 with S2 controlling for age in women.", "Correlate S1 with S2 controlling for age > 21.",
    "Correlate S1 and S2 controlling for age or grade.", "Correlate S1 and S1 controlling for age.",
    "Correlate S1 and S2 controlling for age and age.", "Correlate S1 and S2 controlling for Q1.",
    "Correlate S1 and S2 controlling for age and run a regression.",
    "Correlate S1 and S2 controlling for age, then controlling for grade.",
    "Partial correlation of S1 and S2 and age controlling for grade.",
    "Correlate S1 and S2 controlling for @.", "What was the last partial correlation controlling for age?",
])
def test_no_inferred_or_conflicting_intent(sav, question):
    _, profile, setup = sav
    assert adjusted.parse(question, profile, setup) is None


@pytest.fixture
def command():
    return ET.parse(Path(__file__).with_name("oms_scope") / "partial_age.xml").find("{*}command")


@pytest.fixture
def refs():
    return [plan.Ref(key, key, key + "_score", True, [], []) for key in ("S1", "S2")]


@pytest.fixture
def controls():
    return [plan.Ref("age", "年龄", "age", True, [], [])]


def tabs(command):
    return [results.Table(t, command.get("command", "")) for t in command.findall("{*}pivotTable")]


def test_fixed_native_syntax(command, refs, controls):
    expected = command.find(".//{*}category[@text='Syntax']/{*}cell").get("text")
    assert " ".join(adjusted.syntax(refs, controls).split()) == expected
    controls.append(plan.Ref("hours", "Working hours", "hours", True, [], []))
    assert "BY age hours /SIGNIFICANCE=TWOTAIL" in " ".join(adjusted.syntax(refs, controls).split())


@pytest.mark.parametrize("language", ["zh", "en"])
def test_raw_oms_values_and_localized_partial_description(command, refs, controls, language):
    previous = lang.now
    try:
        lang.use(language)
        verdict, lines, notes, table = adjusted.read(tabs(command), refs, controls)
        assert table["head"][0] == lang.L("变量", "Variable")
        for text in (verdict, lines[0], table["title"]):
            assert lang.L("偏相关", "partial correlation") in text.lower()
    finally:
        lang.use(previous)
    assert table["controls"] == ["age"]
    assert table["coefficient"] == -0.33199849597974
    assert table["pair_counts"] == [["S1", "S2", 319]]
    assert "n = 319" in table["note"] and "年龄" in table["note"]
    assert "r(316) = −.33" in lines[0] and "p < .001" in lines[0]
    assert "年龄" in lines[0] and "Pearson" in str(table) and notes == []


@pytest.mark.parametrize("significance", ["显著性（双尾）", "显著性 （双尾）", "显著性(双侧)"])
def test_simplified_chinese_headers_and_nonsignificant_result(command, refs, controls, significance):
    labels = {"Control Variables": "控制变量", "Correlation": "相关性", "N": "个案数",
              "Significance (2-tailed)": significance, "df": "自由度", "Variables": "变量"}
    for node in command.iter():
        if node.get("text") in labels:
            node.set("text", labels[node.get("text")])
    for c in command.findall(".//{*}cell[@number='-0.33199849597974']"):
        c.attrib.update(number="0", text=".000")
    for c in command.findall(".//{*}cell[@number='1.2783179984158e-09']"):
        c.attrib.update(number="1", text="1.000")
    verdict, lines, _, table = adjusted.read(tabs(command), refs, controls)
    assert lang.L("不显著", "not significant") in verdict and "p = 1.000" in lines[0]
    assert table["coefficient"] == 0.0


def test_two_controls_require_the_exact_oms_heading_and_adjusted_df(command, refs, controls):
    # SPSS 27 emits one combined display label, without varName, for multiple controls.
    desc = command.find("{*}pivotTable[@subType='Descriptive Statistics']/{*}dimension")
    hours = deepcopy(desc.find("{*}category[@varName='age']"))
    hours.attrib.update(varName="hours", label="时长", text="时长")
    desc.append(hours)
    controls.append(plan.Ref("hours", "时长", "hours", True, [], []))
    heading = command.find("{*}pivotTable[@subType='Correlations']/{*}dimension/{*}category")
    heading.attrib.clear()
    heading.set("text", "年龄 & 时长")
    for df in command.findall(".//{*}cell[@number='316']"):
        df.attrib.update(number="315", text="315")
    _, lines, _, table = adjusted.read(tabs(command)[1:], refs, controls)
    assert "r(315)" in lines[0] and table["controls"] == ["age", "hours"]
    heading.set("text", "年龄 & 年级")
    with pytest.raises(ValueError):
        adjusted.read(tabs(command)[1:], refs, controls)
    hours.attrib.update(label="年龄", text="年龄")
    heading.set("text", "年龄 & 年龄")
    with pytest.raises(ValueError):
        adjusted.read(tabs(command)[1:], refs, controls)


@pytest.mark.parametrize("bad", ["categorical", "overlap", "no controls", "derived control", "three targets"])
def test_never_generate_or_read_an_invalid_design(command, refs, controls, bad):
    if bad == "categorical":
        controls[0].continuous = False
    elif bad == "overlap":
        controls[0].column = refs[0].column
    elif bad == "no controls":
        controls.clear()
    elif bad == "derived control":
        controls[0].scale = {"id": "age"}
    else:
        refs.append(plan.Ref("S3", "S3", "S3_score", True, [], []))
    with pytest.raises(ValueError):
        adjusted.syntax(refs, controls)
    with pytest.raises(ValueError):
        adjusted.read(tabs(command), refs, controls)


@pytest.mark.parametrize("damage", [
    "wrong command", "no command", "duplicate matrix", "no descriptives", "missing N", "wrong target N",
    "wrong control N", "fractional N", "missing control", "control mismatch", "wrong axis", "missing target name",
    "missing column name", "wrong control label", "wrong control axis", "unknown extra table", "duplicate N",
    "wrong pair", "duplicate cell", "wrong statistic", "one-tailed", "bad df", "asymmetric r", "asymmetric p",
    "missing r", "missing p", "invalid r", "invalid p", "nonfinite N", "nonfinite r", "nonfinite p",
])
def test_inconsistent_oms_is_unreportable(command, refs, controls, damage):
    desc = command.find("{*}pivotTable[@subType='Descriptive Statistics']")
    matrix = command.find("{*}pivotTable[@subType='Correlations']")
    axis = matrix.find("{*}dimension")
    row = axis.find(".//{*}category[@varName='S1_score']")
    if damage == "wrong command":
        command.set("command", "Correlations")
    elif damage == "no command":
        del command.attrib["command"]
    elif damage == "duplicate matrix":
        command.append(deepcopy(matrix))
    elif damage == "no descriptives":
        command.remove(desc)
    elif damage == "missing N":
        desc.find(".//{*}category[@text='N']").clear()
    elif damage == "missing control":
        desc.find(".//{*}category[@varName='age']").clear()
    elif damage in {"wrong target N", "wrong control N"}:
        column = "age" if damage == "wrong control N" else "S2_score"
        desc.find(f".//{{*}}category[@varName='{column}']//{{*}}cell[@number='319']").set("number", "323")
    elif damage == "control mismatch":
        axis[0].set("varName", "grade")
    elif damage == "wrong control label":
        axis[0].set("label", "年级")
    elif damage == "wrong control axis":
        axis.set("axis", "column")
    elif damage == "wrong axis":
        axis.set("text", "Group")
    elif damage == "missing target name":
        del row.attrib["varName"]
    elif damage == "missing column name":
        del row.find(".//{*}category[@varName='S2_score']").attrib["varName"]
    elif damage == "unknown extra table":
        command.append(ET.Element(results.NS + "pivotTable", subType="Other"))
    elif damage == "duplicate N":
        stats = desc.find(".//{*}category[@varName='age']/{*}dimension")
        stats.append(deepcopy(stats.find("{*}category[@text='N']")))
    elif damage == "wrong pair":
        row.set("varName", "S3_score")
    elif damage == "duplicate cell":
        row.append(deepcopy(row[0]))
    elif damage == "wrong statistic":
        row.find(".//{*}category[@text='Correlation']").set("text", "Spearman's rho")
    elif damage == "one-tailed":
        row.find(".//{*}category[@text='Significance (2-tailed)']").set("text", "Significance (1-tailed)")
    else:
        numbers = {"N": "319", "df": "316", "r": "-0.33199849597974", "p": "1.2783179984158e-09"}
        how, name = damage.split()
        for cell in command.findall(f".//{{*}}cell[@number='{numbers[name]}']"):
            if how == "missing":
                del cell.attrib["number"]
            elif how == "asymmetric":
                cell.set("number", "0.1")
                break
            else:
                cell.set("number", {"invalid": "1.2", "bad": "317", "nonfinite": "nan", "fractional": "319.1"}[how])
    with pytest.raises(ValueError):
        adjusted.read(tabs(command), refs, controls)
