"""Offline R7 regression checks with a simulated survey and independent OLS tables."""

from copy import deepcopy
from xml.etree import ElementTree as ET

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from statside import display, lang, plan, regression_terms, report, results, sample_audit, server
from statside.data import DataError, Variable
from test_report import paragraphs


QUESTION = "做多元线性回归，控制性别、年龄和年级后，社会支持能否预测焦虑？"
BASE = dict(method="regression", outcome="S1", predictors=["S2", "gender", "age", "grade"])
pytestmark = pytest.mark.usefixtures("preserve_ui_language")


def regression(level="大一", field="grade"):
    return deepcopy(BASE) | {"reference": {"field": field, "level": level}}


def build(sav, step):
    s, _, setup = sav
    return plan.build(s.ds, setup, [step], QUESTION)


def test_session_validation_contract(sav):
    ds, setup = sav[0].ds, sav[2]
    step = regression()
    regression_terms.validate_step(ds, step)
    ctx = plan.Context(ds, setup)
    refs = [ctx.ref(key) for key in [step["outcome"], *step["predictors"]]]
    factor = regression_terms.resolve(ctx, step, refs)
    assert factor.key == "grade" and factor.level_names == ["大一", "大二", "大三", "大四"]
    with pytest.raises(plan.PlanError):
        regression_terms.validate_step(ds, step | {"reference": {"field": "grade", "level": 1}})


@pytest.mark.parametrize("level", ["大一", "大二", "大三", "大四"])
def test_uses_k_minus_one_temporary_terms_and_original_fields(sav, level):
    step = regression(level)
    built = build(sav, step)
    spec, = built["specs"]
    assert step == regression(level) and spec["reference"] == step["reference"]
    assert [r.key for r in spec["refs"]] == ["S1", *BASE["predictors"]]
    assert "参照" in str(spec["roles"]) and level in str(spec["roles"])
    assert QUESTION in built["syntax"] and built["syntax"].count("TEMPORARY.") == 1
    before, after = built["syntax"].split("TEMPORARY.")
    assert "EXECUTE." in before and "EXECUTE." not in after
    terms = spec["indicators"]
    assert list(terms.values()) == [("grade", k) for k, v in enumerate(["大一", "大二", "大三", "大四"], 1) if v != level]
    assert after.split("/METHOD=ENTER ")[1].split("/SCATTERPLOT")[0].split() == ["S2_score", "gender", "age", *terms]
    for name, (_, code) in terms.items():
        assert f"COMPUTE {name}=(grade={code})." in after
        assert f"IF (MISSING(grade)) {name}=$SYSMIS." in after


def test_bare_or_incompatible_reference_cannot_enable_a_regression(sav):
    for bad in [BASE, regression(1), regression("1"), regression("大一 "), regression("大五"),
                regression("男", "gender"), regression("19", "age"), regression("大一", "S1"),
                regression() | {"reference": None}, regression() | {"reference": {"level": "大一"}},
                regression() | {"reference": dict(field="grade", level="大一", code=1)},
                regression() | {"predictors": ["S2", "gender", "age"]},
                regression() | {"predictors": ["S2", "grade", "grade"]},
                regression() | {"method": "correlation", "targets": ["S1", "S2"]}]:
        with pytest.raises(plan.PlanError):
            build(sav, bad)


def test_three_levels_nonconsecutive_codes_and_colliding_column_names(sav):
    ds = sav[0].ds
    ds.frame["site"] = ds.frame.grade.map({1: -5, 2: 20, 3: 31, 4: 31})
    ds.variables.append(Variable("site", "Campus", value_labels={-5: "North", 20: "East", 31: "West"}))
    step = regression("East", "site") | {"predictors": ["S2", "site", "age"]}
    first = build(sav, step)["specs"][0]["indicators"]
    for name in first:
        ds.variables.append(Variable(name.lower()))
        ds.frame[name.lower()] = 0
    spec, = build(sav, step)["specs"]
    assert list(spec["indicators"].values()) == [("site", -5), ("site", 31)]
    assert not {x.lower() for x in spec["indicators"]}.intersection(ds.frame)
    assert len(spec["indicators"]) == 2
    with pytest.raises(plan.PlanError):
        build(sav, step | {"predictors": ["S2", "site", "grade"]})


@pytest.mark.parametrize("damage", ["duplicate", "unlabelled", "unsafe", "missing", "absent", "alias", "mixed"])
def test_rejects_ambiguous_levels_or_nonestimable_designs(sav, damage):
    ds = sav[0].ds
    labels = ds.var("grade").value_labels
    if damage == "duplicate":
        labels[2] = "大一"
    elif damage == "unlabelled":
        del labels[3]
    elif damage == "unsafe":
        labels[2] = "Other.\nEXECUTE."
    elif damage == "missing":
        ds.frame.loc[ds.frame.grade == 1, "Q1"] = np.nan
    elif damage == "absent":
        ds.frame.loc[ds.frame.grade == 4, "grade"] = 1
    elif damage == "alias":
        ds.frame["age"] = ds.frame.grade * 5
    else:
        ds.var("age").value_labels[19] = "Young"
    with pytest.raises(plan.PlanError):
        build(sav, regression())


def simulated_oms(sav, spec, reference):
    """Construct the four required native tables from an independent least-squares fit."""
    data = sav[0].ds.frame
    items = data[[f"Q{i}" for i in range(1, 11)]].copy()
    items[["Q3", "Q7"]] = 6 - items[["Q3", "Q7"]]
    clean = data[["gender", "age", "grade"]].replace(999, np.nan)
    clean["y"] = items.sum(axis=1, skipna=False)
    clean["x"] = data[[f"Q{i}" for i in range(11, 23)]].sum(axis=1, skipna=False)
    clean = clean.dropna()
    design = pd.get_dummies(clean.grade, dtype=float).drop(columns=reference)
    names = ["S2_score", "gender", "age", *spec["indicators"]]
    y = clean.y.to_numpy()
    n, p = len(y), len(names)
    x = np.column_stack([np.ones(n), clean.x, clean.gender, clean.age, design])
    b = np.linalg.lstsq(x, y, rcond=None)[0]
    pred = x @ b
    e = y - pred
    df = n - p - 1
    ss, rss = np.sum((y - y.mean()) ** 2), e @ e
    mse = rss / df
    f = (ss - rss) / p / mse
    r2 = 1 - rss / ss
    variance = np.linalg.inv(x.T @ x).diagonal()
    se = np.sqrt(variance * mse)
    root = ET.Element("outputTree", xmlns=results.NS[1:-1])
    command = ET.SubElement(root, "command", command="Regression")

    def pivot(kind):
        return ET.SubElement(command, "pivotTable", subType=kind, text=kind)

    def group(parent, name, **attrs):
        return ET.SubElement(parent, "category", text=name, **attrs)

    def cells(parent, metrics):
        for label, number in metrics.items():
            ET.SubElement(group(parent, label), "cell", text=str(number), number=str(number))

    cells(group(pivot("Model Summary"), "1"), {
        "R": np.sqrt(r2), "R Square": r2, "Adjusted R Square": 1 - mse / y.var(ddof=1),
        "Std. Error of the Estimate": np.sqrt(mse), "Durbin-Watson": np.diff(e) @ np.diff(e) / rss})
    anova = group(pivot("ANOVA"), "1")
    cells(group(anova, "Regression"), {"Sum of Squares": ss - rss, "df": p, "Mean Square": (ss - rss) / p,
                                        "F": f, "Sig.": stats.f.sf(f, p, df)})
    cells(group(anova, "Residual"), {"Sum of Squares": rss, "df": df, "Mean Square": mse})
    cells(group(anova, "Total"), {"Sum of Squares": ss, "df": n - 1})
    coefficients = group(pivot("Coefficients"), "1")
    for i, name in enumerate(["(Constant)", *names]):
        term = group(coefficients, name, **({"varName": name} if i else {}))
        t = b[i] / se[i]
        cells(term, {"B": b[i], "Std. Error": se[i], "t": t, "Sig.": 2 * stats.t.sf(abs(t), df)})
        if i:
            cells(term, {"Beta": b[i] * x[:, i].std() / y.std(), "VIF": n * x[:, i].var() * variance[i]})
    residuals = pivot("Residuals Statistics")
    for name, values in [("Predicted Value", pred), ("Residual", e),
                         ("Std. Predicted Value", stats.zscore(pred, ddof=1)), ("Std. Residual", e / np.sqrt(mse))]:
        cells(group(residuals, name), {"Minimum": values.min(), "Maximum": values.max(), "Mean": values.mean(),
                                        "Std. Deviation": values.std(ddof=1), "N": n})
    return root


def checked(sav, step, built, root):
    out = results.read(ET.tostring(root), built["specs"])
    record = built | dict(setup=sav[2], question=QUESTION, steps=[step], result=out)
    sample_audit.attach(sav[0].ds, record, out)
    sample_audit.verify(sav[0].ds, record)
    return record


@pytest.mark.parametrize("language,code", [("zh", 1), ("en", 3)])
def test_verified_terms_and_reference_in_check_and_word(sav, language, code):
    lang.use(language)
    step = regression(["大一", "大二", "大三", "大四"][code - 1])
    built = build(sav, step)
    spec, = built["specs"]
    record = checked(sav, step, built, simulated_oms(sav, spec, code))
    item, = record["result"]["steps"]
    assert [c["observed"] for c in item["sample_audit"]["counts"]] == [319]
    assert len(item["table"]["rows"]) == 7 and "F(6, 312)" in item["lines"][0]
    assert "−" in item["lines"][1] and "p < .001" in item["lines"][1]
    sections = server._sections(QUESTION, built["steps"][0]["title"], item)
    word = "\n".join(paragraphs(report.build(dict(rows=326, sections=sections))))
    for text in ("\n".join(display.review_output(record)), word, "\n".join(item["lines"])):
        assert lang.L("参照", "reference") in text and all(level in text for level in ["大一", "大二", "大三", "大四"])
        assert not any(name in text for name in spec["indicators"])
    assert all(name in word for name in ("社会支持", "性别", "年龄", "年级"))


@pytest.mark.parametrize("damage", ["wrong_base", "term", "swap", "missing_term", "spurious", "n", "changed_code"])
def test_false_or_incomplete_evidence_cannot_pass(sav, damage):
    step = regression()
    built = build(sav, step)
    spec, = built["specs"]
    root = simulated_oms(sav, spec, 2 if damage == "wrong_base" else 1)
    a, b, c = list(spec["indicators"])
    terms = root.find(".//pivotTable[@subType='Coefficients']/category")
    first = terms.find(f"category[@varName='{a}']")
    if damage == "term":
        first.find("category[@text='B']/cell").set("number", "12.34")
    elif damage == "swap":
        terms.find(f"category[@varName='{b}']").set("varName", a)
        first.set("varName", b)
    elif damage == "missing_term":
        terms.remove(first)
    elif damage == "spurious":
        terms.append(deepcopy(first))
    elif damage == "n":
        for cell in root.findall(".//category[@text='N']/cell"):
            cell.set("number", "318")
    elif damage == "changed_code":
        spec["indicators"][c] = ("grade", 1)
    with pytest.raises(DataError):
        checked(sav, step, built, root)


def test_missing_controls_are_not_encoded_as_reference_or_counted_per_dummy(sav):
    ds, setup = sav[0].ds, sav[2]
    usable = ds.frame.dropna().query("age != 999").index[:3]
    ds.frame.loc[usable, "grade"] = [999, np.nan, 999]
    ds.frame.loc[usable[0], "age"] = 999
    ds.var("grade").value_labels[999] = "Missing"
    setup["missing"].append(dict(variable="grade", value=999))
    step = regression("大四")
    built = build(sav, step)
    assert built["syntax"].count("MISSING VALUES grade") == 1
    record = checked(sav, step, built, simulated_oms(sav, built["specs"][0], 4))
    item, = record["result"]["steps"]
    assert [x["observed"] for x in item["sample_audit"]["counts"]] == [316]
    record["steps"][0]["reference"]["level"] = "大二"
    with pytest.raises(DataError):
        sample_audit.verify(ds, record)


def test_reference_is_bound_to_the_rendered_table(sav):
    step = regression()
    built = build(sav, step)
    record = checked(sav, step, built, simulated_oms(sav, built["specs"][0], 1))
    record["result"]["steps"][0]["table"]["reference"]["level"] = "大四"
    with pytest.raises(DataError):
        sample_audit.verify(sav[0].ds, record)


def test_language_replay_keeps_the_design_and_instruction_for_the_factor(sav):
    step = regression("大三")
    zh = build(sav, step)
    xml = simulated_oms(sav, zh["specs"][0], 3)
    original = checked(sav, step, zh, xml)
    lang.use("en")
    en = build(sav, step)
    assert server._same_analysis(zh["specs"][0], en["specs"][0])
    translated = checked(sav, step, en, xml)
    assert server._complete(original["result"], translated["result"])
    for built, word in [(zh, "指示变量"), (en, "indicator")]:
        details, = built["steps"]
        assert word in " ".join(details["menu"]) and "大三" in str(details["roles"])
        assert "大三" not in details["code"]


def test_cleaning_keeps_transforms_in_one_block(sav):
    sav[2]["clean"] = [dict(id="blank", value=0)]
    step = regression()
    built = build(sav, step)
    syntax = built["syntax"]
    assert syntax.count("TEMPORARY.") == syntax.count("SELECT IF") == 1
    assert syntax.index("SELECT IF") < syntax.index("COMPUTE SS_R") < syntax.index("REGRESSION")
    checked(sav, step, built, simulated_oms(sav, built["specs"][0], 1))


def test_unresolved_or_partial_dictionary_never_silently_becomes_linear(sav):
    del sav[0].ds.var("grade").value_labels[4]
    with pytest.raises(plan.PlanError):
        build(sav, BASE)


@pytest.mark.parametrize("damage", ["duplicate", "case_alias", "variable_label", "type"])
def test_malformed_source_does_not_create_a_plan(sav, damage):
    ds = sav[0].ds
    if damage == "duplicate":
        ds.frame = pd.concat([ds.frame, ds.frame[["grade"]]], axis=1)
    elif damage == "case_alias":
        ds.frame["GRADE"] = ds.frame.grade
        ds.variables.append(Variable("GRADE"))
    elif damage == "variable_label":
        ds.var("grade").label = "Grade\nEXECUTE."
    elif damage == "type":
        ds.var("age").kind = "string"
    with pytest.raises(plan.PlanError):
        build(sav, regression())


def test_string_levels_use_escaped_literals_and_preserve_blank_as_missing(sav):
    ds = sav[0].ds
    ds.var("grade").kind = "string"
    ds.var("grade").value_labels = {}
    ds.frame["grade"] = ds.frame.grade.map({1: "First", 2: "O'Brien", 3: "Third", 4: "Fourth"})
    built = build(sav, regression("First"))
    assert "grade='O''Brien'" in built["syntax"]
    assert built["syntax"].count("MISSING(grade) OR grade=") == 3
    checked(sav, regression("First"), built, simulated_oms(sav, built["specs"][0], "First"))
