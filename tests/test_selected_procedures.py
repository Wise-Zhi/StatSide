"""Offline selected-procedure tests using the bundled simulated survey and SPSS 27 OMS."""

from copy import deepcopy
from io import BytesIO
from math import erfc, exp, pi, sqrt
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pandas as pd
import pytest

from statside import casework, display, lang, plan, results, sample_audit, server
from statside.data import DataError, Variable

pytestmark = pytest.mark.usefixtures("preserve_ui_language")
OMS = Path(__file__).with_name("spss27")
STEPS = {
    "ttest": dict(group="gender", targets=["S1"], row="welch", order=["女", "男"]),
    "anova": dict(group="grade", targets=["S1", "S2"]),
    "regression": dict(outcome="S1", predictors=["S2", "gender", "age"]),
    "reliability": dict(targets=["S1", "S2"]),
    "descriptives": dict(targets=["gender", "age", "S1"]),
    "paired": dict(targets=["S1", "S2"]),
    "chisq": dict(targets=["gender", "grade"]),
}


def selection(mode="include", field="site", levels=("North",), limit=0):
    return dict(mode=mode, field=field, levels=list(levels), limit=limit, controls=[])


def selected(method, scope=None):
    return dict(method=method, **STEPS[method], selection=selection() if scope is None else scope)


def batch(*methods):
    root = ET.Element(results.NS + "outputTree")
    for method in methods:
        root.extend(ET.parse(OMS / f"sav_{method}.xml").getroot().findall("{*}command"))
    return ET.tostring(root)


@pytest.fixture
def padded(sav):
    # Only the first site matches the recorded output. Use a non-positional index.
    s, _, setup = sav
    ds = s.ds
    ds.frame = pd.concat([ds.frame.assign(site=11), ds.frame.iloc[:7].assign(site=23)], ignore_index=True)
    ds.frame.index = range(1000, 1000 + len(ds.frame))
    ds.variables.append(Variable("site", value_labels={11: "North", 23: "South"}))
    return ds, setup


def run(ds, setup, steps, xml):
    built = plan.build(ds, setup, steps, limit=12)
    (syntax, specs), = built["batches"]
    assert specs == built["specs"]
    out = results.read(xml, specs)
    record = built | dict(setup=setup, steps=steps, result=out)
    sample_audit.attach(ds, record, out)
    sample_audit.verify(ds, record)
    return record


@pytest.mark.parametrize("method,counts", [
    ("ttest", [175, 148]), ("anova", [90, 99, 77, 57, 90, 101, 77, 58]),
    ("regression", [319]), ("reliability", [323, 326]),
    ("descriptives", [326, 322, 323]), ("paired", [323, 323]), ("chisq", [326]),
])
def test_selected_oms_matches_the_original_rows_only(padded, method, counts):
    ds, setup = padded
    record = run(ds, setup, [selected(method)], batch(method))
    spec, = record["specs"]
    assert casework.selected_n(plan.Context(ds, setup), spec) == 326
    item, = record["result"]["steps"]
    audit = item["sample_audit"]
    assert (audit["kept"], audit["total"]) == (326, 333)
    assert [c["expected"] for c in audit["counts"]] == counts
    assert [c["observed"] for c in audit["counts"]] == counts
    assert item["table"]["title"].startswith("site = North · ")
    assert all(line.startswith("site = North · ") for line in item["lines"])
    assert "site = North" in "\n".join(display.review_output(record))
    if method == "ttest":
        assert item["table"]["contrasts"][0]["groups"] == ["女", "男"]
        assert "323/326" in sample_audit.summary(item)


def test_each_procedure_gets_a_fresh_selection_in_the_same_batch(padded):
    ds, setup = padded
    methods = ["descriptives", "reliability", "paired", "ttest", "regression"]
    steps = [selected(m) for m in methods]
    record = run(ds, setup, steps, batch(*methods))
    assert [spec["commands"] for spec in record["specs"]] == [2, 2, 1, 1, 1]
    syntax = record["syntax"]
    prefix = "TEMPORARY.\nSELECT IF (site = 11).\n"
    assert syntax.count(prefix) == syntax.count("TEMPORARY.") == 7
    assert [part.split()[0] for part in syntax.split(prefix)[1:]] == [
        "FREQUENCIES", "DESCRIPTIVES", "RELIABILITY", "RELIABILITY", "T-TEST", "T-TEST", "REGRESSION"]
    assert "FILTER " not in syntax and "SPLIT FILE" not in syntax


def test_explicit_split_contrasts_and_group_labels_are_per_step(sav):
    s, _, setup = sav
    ctx = plan.Context(s.ds, setup)
    levels = ctx.ref("grade").level_names
    steps = [selected("ttest", selection("split", "grade", [level])) for level in levels]
    built = plan.build(s.ds, setup, steps, "Compare women minus men using Welch within each grade")
    assert len(built["batches"]) == 1
    for code, (label, stage, spec) in enumerate(zip(levels, built["steps"], built["specs"], strict=True), 1):
        assert stage["title"].endswith("grade = " + label)
        assert stage["rows"][0][1] == spec["scope_label"] == "grade = " + label
        assert spec["contrast"] == {"row": "welch", "order": [2, 1]}
        assert f"SELECT IF (grade = {code}).\nT-TEST GROUPS=gender(1 2)" in stage["code"]
        assert casework.selected_n(ctx, spec) == (s.ds.frame.grade == code).sum()


def test_selected_chisq_projects_only_observed_levels_of_its_own_factor(padded):
    ds, setup = padded
    ds.frame.loc[ds.frame.site == 23, "grade"] = 9
    ds.var("grade").value_labels[9] = "Other"
    levels = ["大一", "大二", "大三", "大四"]
    scope = selection("include", "grade", levels[::-1])
    record = run(ds, setup, [selected("chisq", scope)], batch("chisq"))
    assert record["specs"][0]["refs"][1].level_names == levels
    assert record["result"]["steps"][0]["table"]["head"][1:-1] == levels
    assert plan.Context(ds, setup).ref("grade").level_names == levels + ["Other"]
    assert "ANY(grade, 4, 3, 2, 1)" in record["syntax"]


@pytest.mark.parametrize("mode", ["first", "last"])
def test_original_order_precedes_listwise_exclusion(padded, mode):
    ds, setup = padded
    if mode == "last":
        ds.frame = pd.concat([ds.frame.iloc[-7:], ds.frame.iloc[:-7]])
    step = selected("regression", selection(mode, "", [], 326))
    record = run(ds, setup, [step], batch("regression"))
    assert ("$CASENUM <= 326" if mode == "first" else "$CASENUM > 7") in record["syntax"]
    assert record["result"]["steps"][0]["sample_audit"]["counts"][0]["observed"] == 319


@pytest.mark.parametrize("change", [
    {"mode": "split", "levels": ["大一", "大二"]}, {"levels": ["大一", "大一"]},
    {"levels": ["1"]}, {"levels": ["大一.\nEXECUTE."]}, {"limit": True},
    {"field": "age", "levels": ["20"]}, {"controls": ["gender"]},
    {"mode": "adjust", "controls": ["age"]}, {"mode": "threshold"}, {"operator": ">"},
    {"mode": "last", "limit": 40}, {"levels": []}, {"levels": "大一"},
])
def test_selection_is_a_closed_schema(sav, change):
    s, _, setup = sav
    scope = selection("include", "grade", ["大一"]) | change
    with pytest.raises(plan.PlanError):
        plan.build(s.ds, setup, [selected("paired", scope)])


@pytest.mark.parametrize("method", STEPS)
def test_equal_size_wrong_numeric_output_is_blocked(padded, method):
    ds, setup = padded
    # Preserve all valid counts, and change only values in the selected site.
    if method == "chisq":
        i = ds.frame.index[0]
        ds.frame.loc[i, "grade"] = 1 + ds.frame.loc[i, "grade"] % 4
    else:
        ds.frame.loc[ds.frame.site == 11, "Q1"] = 3
    with pytest.raises(DataError):
        run(ds, setup, [selected(method)], batch(method))


@pytest.mark.parametrize("method,missing", [
    ("reliability", b"Case Processing Summary"), ("regression", b"Residuals Statistics"),
    ("paired", b"Paired Samples Statistics"), ("chisq", b"Crosstabulation"),
])
def test_missing_n_or_table_is_never_replaced_by_inferred_counts(padded, method, missing):
    ds, setup = padded
    with pytest.raises(DataError):
        run(ds, setup, [selected(method)], batch(method).replace(missing, b"Missing"))


@pytest.mark.parametrize("mode,sign,op", [("at_least", 1, ">="), ("at_most", -1, "<=")])
def test_numeric_scope_uses_original_column_and_all_missing_rules(padded, mode, sign, op):
    ds, setup = padded
    ds.frame["age"] = 20 + sign * (ds.frame.index % 3).astype(float)
    ds.frame.loc[ds.frame.site == 23, "age"] = [20-sign, 999, sign*888, float("nan"), 20-sign, 999, 20-sign]
    ds.var("age").missing_ranges = [(sign*888, sign*888)]
    step = selected("chisq", selection(mode, "age", [], 20))
    built = plan.build(ds, setup, [step])
    assert built["missing_variables"] == ["age"]
    assert "MISSING VALUES age" in built["head"]
    assert f"SELECT IF (NOT MISSING(age) AND age {op} 20)." in built["syntax"]
    spec, = built["specs"]
    assert casework.selected_n(plan.Context(ds, setup), spec) == 326
    record = run(ds, setup, [step], batch("chisq"))
    assert record["result"]["steps"][0]["sample_audit"]["kept"] == 326
    ds.frame.loc[ds.frame.index[0], "age"] = 20-sign
    with pytest.raises(DataError):
        sample_audit.verify(ds, record)


@pytest.mark.parametrize("change", [
    {"limit": -1000001}, {"limit": 1000001}, {"limit": 25}, {"limit": 20.0},
    {"limit": True}, {"field": ""}, {"field": "gender"}, {"field": "S1"},
    {"field": "unknown"}, {"field": "age) OR 1=1"}, {"controls": ["age"]},
    {"levels": ["20"]}, {"op": "<"},
])
def test_numeric_scope_rejects_unsafe_or_empty_selection(sav, change):
    s, _, setup = sav
    scope = selection("at_least", "age", [], 20) | change
    with pytest.raises(plan.PlanError):
        plan.build(s.ds, setup, [selected("paired", scope)])


def test_numeric_scope_rejects_nonfinite_text_and_correlation(sav):
    s, _, setup = sav
    scope = selection("at_most", "age", [], 20)
    with pytest.raises(plan.PlanError):
        plan.build(s.ds, setup, [dict(method="correlation", targets=["S1", "S2"], selection=scope)])
    s.ds.frame.loc[0, "age"] = float("inf")
    with pytest.raises(plan.PlanError):
        plan.build(s.ds, setup, [selected("paired", scope)])
    s.ds.frame["age"] = s.ds.frame["age"].astype(str)
    s.ds.var("age").kind = "string"
    with pytest.raises(plan.PlanError):
        plan.build(s.ds, setup, [selected("paired", scope)])


@pytest.mark.parametrize("method,field,labels,kind", [
    ("ttest", "grade", ["大一", "大二"], "Group Statistics"),
    ("anova", "gender", ["男", "女"], "Descriptives"),
])
def test_equal_size_split_commands_are_bound_to_their_own_rows(sav, method, field, labels, kind):
    s, _, setup = sav
    # Shift all S1 scores by one in the second group. Counts, SDs and test statistics stay equal.
    setup["scales"][0].update(min=0, max=6)
    first = s.ds.frame.assign(**{field: 1})
    second = s.ds.frame.assign(**{field: 2}, Q1=s.ds.frame.Q1 + 1)
    s.ds.frame = pd.concat([first, second], ignore_index=True)
    steps = [selected(method, selection("split", field, [level])) for level in labels]
    tree = ET.fromstring(batch(method, method))
    stats = tree[1].find(f".//{{*}}pivotTable[@subType='{kind}']")
    score = stats.find(".//{*}category[@varName='S1_score']")
    means = score.findall(".//{*}category[@text='平均值']/{*}cell")
    assert len(means) == (2 if method == "ttest" else 5)
    for cell in means:
        cell.set("number", str(float(cell.get("number")) + 1))
    # Native numbers cannot disagree with the Viewer, even at the correct N.
    with pytest.raises(DataError):
        run(s.ds, setup, steps, ET.tostring(tree))
    # Translation shifts every location statistic, including the total and its interval.
    for metric in ("平均值", "下限", "上限", "最小值", "最大值"):
        for cell in score.findall(f".//{{*}}category[@text='{metric}']/{{*}}cell"):
            value = float(cell.get("number")) + (metric != "平均值")
            precision = len(cell.get("text").partition(".")[2])
            cell.set("number", str(value))
            cell.set("text", f"{value:.{precision}f}")
    record = run(s.ds, setup, steps, ET.tostring(tree))
    review = "\n".join(display.review_output(record))
    for label, item in zip(labels, record["result"]["steps"], strict=True):
        assert item["sample_audit"]["kept"] == 326
        assert review.count(f"{field} = {label}") == 1
    tree[:] = list(reversed(tree))
    with pytest.raises(DataError):
        run(s.ds, setup, steps, ET.tostring(tree))


def test_grade_regression_and_unrestricted_regression_keep_binary_reference(padded):
    ds, setup = padded
    ds.frame["grade"] = ds.frame.site.map({11: 1, 23: 2})
    step = selected("regression", selection("include", "grade", ["大一"]))
    record = run(ds, setup, [step], batch("regression"))
    assert "SELECT IF (grade = 1)." in record["syntax"]
    assert "/METHOD=ENTER S2_score gender age" in record["syntax"]
    assert record["specs"][0]["refs"][2].level_names == ["男", "女"]
    ds.var("gender").value_labels = {1: "女", 2: "男"}
    with pytest.raises(DataError):
        sample_audit.verify(ds, record)
    # Remove the padding and restore the original dictionary for the full-sample template.
    ds.frame = ds.frame.iloc[:326]
    ds.var("gender").value_labels = {1: "男", 2: "女"}
    plain = dict(method="regression", **STEPS["regression"])
    full = run(ds, setup, [plain], batch("regression"))
    assert "SELECT IF" not in full["syntax"]
    assert full["result"]["steps"][0]["sample_audit"]["counts"][0]["expected"] == 319


def test_restricted_regression_cannot_introduce_a_new_categorical_predictor(sav):
    s, _, setup = sav
    step = selected("regression", selection("include", "grade", ["大一", "大二"]))
    with pytest.raises(plan.PlanError):
        plan.build(s.ds, setup, [step | dict(predictors=["S2", "grade", "age"])])


@pytest.mark.parametrize("method", ["ttest", "anova", "descriptives", "chisq"])
def test_conflicting_native_value_label_is_rejected(padded, method):
    ds, setup = padded
    tree = ET.fromstring(batch(method))
    tree.find(".//{*}category[@number='1'][@varName]").set("label", "Wrong")
    with pytest.raises(DataError):
        run(ds, setup, [selected(method)], ET.tostring(tree))


def test_unchanged_rounded_alpha_does_not_hide_a_wrong_sample(padded):
    ds, setup = padded
    xml = batch("reliability")
    wrong = xml.replace(b'number="0.87747039544825"', b'number="0.8773"')
    assert xml != wrong
    with pytest.raises(DataError):
        run(ds, setup, [selected("reliability")], wrong)


@pytest.mark.parametrize("bad", ["extra", "missing", "reordered"])
def test_bad_repeated_procedures_do_not_partially_certify_a_batch(padded, bad):
    ds, setup = padded
    steps = [selected("descriptives"), selected("reliability")]
    tree = ET.fromstring(batch("descriptives", "reliability"))
    if bad == "extra":
        tree.append(deepcopy(tree[-1]))
    elif bad == "missing":
        tree.remove(tree[-1])
    else:
        tree[2], tree[3] = tree[3], tree[2]
    built = plan.build(ds, setup, steps)
    out = results.read(ET.tostring(tree), built["specs"])
    with pytest.raises(DataError):
        sample_audit.attach(ds, built | dict(setup=setup, steps=steps), out)
    assert all("sample_audit" not in item for item in out["steps"])


def test_confirmed_session_check_word_and_language_replay(padded, sav, monkeypatch):
    ds, setup = padded
    s, _, _ = sav
    s.link = {"name": "demo"}
    steps = [selected("ttest"), selected("regression"), selected("reliability")]
    # Interpretation and consent are outside the execution layer under test.
    monkeypatch.setattr(server.scope_review, "conflict", lambda *args: "")
    s.runner = lambda *_: batch(*(step["method"] for step in steps))
    s.run(s.prepare_confirmed("Survey", setup, steps))
    for language in ("zh", "en"):
        lang.use(language)
        assert s.reword(setup)
        record, = s.done.values()
        assert not s.review_issue(record)
        check = "\n".join(display.review_output(record))
        with ZipFile(BytesIO(s.report({"setup": setup})[1])) as docx:
            word = "".join(ET.fromstring(docx.read("word/document.xml")).itertext())
        for text in (check, word):
            assert "site = North" in text and "326/333" in text and "319" in text
        assert "323/326" in word and "SELECT IF (site = 11)" in word
    ds.frame.loc[ds.frame.site == 11, "Q1"] = 2
    assert s.review_issue(record)
    with pytest.raises(DataError):
        s.report({"setup": setup})


def _cross_command(counts, x2):
    """Synthetic OMS with independent cell counts for the bundled survey's restricted grids."""
    ns = results.NS
    command = ET.Element(ns + "command", command="Crosstabs")
    grid = ET.SubElement(command, ns + "pivotTable", subType="Crosstabulation")
    totals = [sum(pair) for pair in zip(*counts, strict=True)]
    n, df = sum(totals), len(totals) - 1

    def level(parent, variable, number, last):
        attrs = {"text": "Total"} if number == last else {"varName": variable, "number": str(number)}
        return ET.SubElement(parent, ns + "category", attrs)

    for i, row in enumerate([*counts, totals], 1):
        group = level(grid, "gender", i, 3)
        for label in ("Count", "Expected Count", "% within Gender"):
            metric = ET.SubElement(group, ns + "category", text=label)
            for j, value in enumerate([*row, sum(row)], 1):
                column = level(metric, "grade", j, len(totals) + 1)
                if label == "Expected Count":
                    number = sum(row) * (totals + [n])[j - 1] / n
                else:
                    number = value if label == "Count" else 100 * value / sum(row)
                ET.SubElement(column, ns + "cell", number=str(number))
    # Chi-square survival functions for the three small grids below.
    z = sqrt(x2 / 2)
    p = [erfc(z), exp(-z*z), erfc(z) + 2*z*exp(-z*z)/sqrt(pi)][df - 1]
    for name, statistic, entries in [
        ("Chi Square Tests", "Pearson Chi-Square",
         [("Value", x2), ("df", df), ("Asymptotic Significance (2-sided)", p)]),
        ("Symmetric Measures", "Cramer's V", [("Value", sqrt(x2 / n)), ("Approximate Significance", p)]),
    ]:
        table = ET.SubElement(command, ns + "pivotTable", subType=name)
        for row, metrics in [(statistic, entries), ("N of Valid Cases", [("Value", n)])]:
            axis = ET.SubElement(table, ns + "category", text=row)
            for label, value in metrics:
                metric = ET.SubElement(axis, ns + "category", text=label)
                ET.SubElement(metric, ns + "cell", number=str(value), text=str(value))
    return command


def test_actual_age_boundaries_and_two_grade_subset_in_one_checked_report(sav, monkeypatch):
    s, _, setup = sav
    s.link = {"name": "demo"}
    ctx = plan.Context(s.ds, setup)
    scopes = [selection("at_least", "age", [], 20), selection("at_most", "age", [], 20),
              selection("include", "grade", ["大一", "大二"])]
    steps = [selected("chisq", scope) for scope in scopes]
    tree = ET.Element(results.NS + "outputTree")
    tree.extend([
        _cross_command([[13, 26, 37, 30], [20, 42, 39, 27]], 3.421951980355426),
        _cross_command([[40, 29, 16], [49, 37, 11]], 2.0233224558024743),
        _cross_command([[40, 43], [50, 58]], 0.06774316432089439),
    ])
    monkeypatch.setattr(server.scope_review, "conflict", lambda *args: "")
    s.runner = lambda *_: ET.tostring(tree)
    s.run(s.prepare_confirmed("Survey", setup, steps))
    record, = s.done.values()
    assert not s.review_issue(record)
    high, low, _ = [casework.selected_rows(ctx, spec) for spec in record["specs"]]
    age = s.ds.frame.age
    assert set(high.intersection(low)) == set(age[age == 20].index)
    assert len(high.intersection(low)) == 94
    assert set(high.union(low)) == set(age[age != 999].index)
    review = "\n".join(display.review_output(record))
    with ZipFile(BytesIO(s.report({"setup": setup})[1])) as docx:
        word = "".join(ET.fromstring(docx.read("word/document.xml")).itertext())
    for item, n, width in zip(record["result"]["steps"], [234, 182, 191], [4, 3, 2], strict=True):
        audit = item["sample_audit"]
        assert audit["kept"] == audit["counts"][0]["observed"] == n
        assert len(item["table"]["head"]) == width + 2
        for text in (review, word):
            assert audit["scope"] in text and f"{n}/326" in text


@pytest.mark.parametrize("source,scope,kind,n", [
    ("selected_first100", selection("first", "", [], 100), "pearson", 99),
    ("selected_rank_male", selection("include", "gender", ["男"]), "spearman", 148),
    ("partial_age", selection("adjust", "", []) | {"controls": ["age"]}, "pearson", 319),
    ("selected_partial_dummy_zh", selection("adjust", "", []) | {"controls": ["gender", "grade"]},
     "pearson", 323),
])
def test_existing_correlation_controls_and_samples_remain_verifiable(sav, source, scope, kind, n):
    s, _, setup = sav
    step = dict(method="correlation", kind=kind, targets=["S1", "S2"], selection=scope)
    xml = (OMS.parent / "oms_scope" / (source + ".xml")).read_bytes()
    record = run(s.ds, setup, [step], xml)
    assert record["result"]["steps"][0]["sample_audit"]["counts"][0]["observed"] == n


def test_default_t_row_and_repeated_selected_and_full_procedures_do_not_leak_scope(sav):
    s, _, setup = sav
    # A full-sample procedure following the two selections sees the original 326 cases.
    s.ds.variables.append(Variable("site", value_labels={1: "North", 2: "South"}))
    complete = s.ds.frame.index
    for item in setup["scales"][0]["items"]:
        complete = complete.intersection(s.ds.valid(item).index)
    missing = s.ds.frame.index.difference(complete)
    assert len(missing) == 3
    s.ds.frame["site"] = 1
    s.ds.frame.loc[missing, "site"] = 2
    test = dict(method="ttest", group="gender", targets=["S1"], selection=selection())
    plain = dict(method="ttest", group="gender", targets=["S1"])
    record = run(s.ds, setup, [test, test | {"row": "pooled"}, plain], batch("ttest", "ttest", "ttest"))
    assert record["syntax"].count("TEMPORARY.") == 2
    first, second, full = record["result"]["steps"]
    assert "contrasts" not in first["table"] and second["table"]["contrasts"][0]["row"] == "pooled"
    assert [item["sample_audit"]["kept"] for item in (first, second, full)] == [323, 323, 326]
    assert "scope" not in full["sample_audit"]


@pytest.mark.parametrize("mode", ["frequencies", "continuous"])
def test_single_descriptive_command(padded, mode):
    ds, setup = padded
    tree = ET.fromstring(batch("descriptives"))
    targets = ["gender"] if mode == "frequencies" else ["age", "S1"]
    tree.remove(tree[1 if mode == "frequencies" else 0])
    record = run(ds, setup, [dict(method="descriptives", targets=targets, selection=selection())], ET.tostring(tree))
    assert record["syntax"].count("SELECT IF") == 1
    assert len(record["result"]["steps"][0]["sample_audit"]["counts"]) == len(targets)


def test_unexpected_settings_warnings_and_stale_conditions_block_reverification(padded):
    ds, setup = padded
    record = run(ds, setup, [selected("paired")], batch("paired"))
    for field in ("settings", "problems"):
        changed = deepcopy(record)
        changed["result"][field] = ["Unexpected filter"]
        with pytest.raises(DataError):
            sample_audit.verify(ds, changed)
    record["specs"][0]["condition"] = "site = 23"
    with pytest.raises(DataError):
        sample_audit.verify(ds, record)
