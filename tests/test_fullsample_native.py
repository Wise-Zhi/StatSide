"""Check fixed templates against the survey snapshot using recorded SPSS 27 output."""

from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest

from conftest import opened
from statside import lang, plan, results, sample_audit
from statside.data import DataError
from test_results import REAL, STEPS

pytestmark = pytest.mark.usefixtures("preserve_ui_language")


def step(method):
    return STEPS[method]({"sex": "gender", "grade": "grade", "age": "age"})


def xml(method):
    return (REAL / f"sav_{method}.xml").read_bytes()


def changed(method, old, new, *, once=False):
    before = f'number="{old}"'.encode()
    after = f'number="{new}"'.encode()
    raw = xml(method)
    assert before in raw
    return raw.replace(before, after, 1 if once else -1)


def execute(sav, steps, raw):
    s, _, setup = sav
    s.link = {"name": "demo"}
    s.runner = lambda *_: raw
    return s.run(s.prepare("", setup, steps, limit=12))


def blocked(sav, method, raw):
    s, _, setup = sav
    with pytest.raises(DataError):
        execute(sav, [step(method)], raw)
    assert s.analysis_hold and not s.done
    with pytest.raises(DataError):
        s.report({"setup": setup})


@pytest.mark.parametrize("method", STEPS)
def test_full_sample_verified_at_publication_and_rechecked_on_review(sav, method):
    s, _, setup = sav
    out = execute(sav, [step(method)], xml(method))
    item, = out["steps"]
    assert item["lines"] and item["sample_audit"]["counts"]
    record, = s.done.values()
    assert not s.review_issue(record)
    if method == "chisq":
        # Preserve the group labels, counts and margins while changing the joint cells.
        a = s.ds.frame.query("gender == 1 and grade == 1").index[0]
        b = s.ds.frame.query("gender == 2 and grade == 2").index[0]
        s.ds.frame.loc[[a, b], "grade"] = [2, 1]
    else:
        s.ds.frame.loc[:, "Q1"] = 3
    assert s.review_issue(record)
    with pytest.raises(DataError):
        s.report({"setup": setup})


@pytest.mark.parametrize("method,old,new", [
    ("descriptives", "20.33850931677", "21.111111"),
    ("reliability", "0.87747039544825", "0.214"),
    ("correlation", "-0.34206331436655", "0.34206331436655"),
    ("correlation", "0.15656357426629", "0.1212"),
    ("correlationspearman", "-0.33004038837172", "0.1901"),
    ("ttest", "-1.4257364068815", "-7.11"),
    ("paired", "-31.004062022626", "-28.25"),
    ("anova", "0.75233160253173", "9.12"),
    ("chisq", "1.6629280690022", "12.34"),
    ("regression", "-0.22220799233989", "0.914"),
])
def test_wrong_initial_estimate_with_valid_counts_never_published(sav, method, old, new):
    blocked(sav, method, changed(method, old, new))


@pytest.mark.parametrize("old,new", [
    ("-0.33015383159145", "0.33015383159145"),  # standardized beta
    ("0.035395719460635", "0.073"),  # standard error
    ("-6.2778210395475", "-3.14"),  # t
    ("0.13212837991852", "0.002"),  # predictor p
    ("0.00022475411860111", "0.12"),  # intercept p
    ("1.0110049452315", "14"),  # VIF
    ("16.847662989419", "1.23"),  # F
    ("3.5636415187496e-10", "0.00000001"),  # model p, still printed as <.001
    ("0.37184438796565", "0.411"),  # multiple correlation
    ("0.13006127980309", "0.04"),  # adjusted R squared
    ("1.826422811851", "2.012"),  # serial correlation of the ordered residuals
    ("15494.833734815", "16111"),  # residual sum of squares
    ("49.189948364493", "33.21"),  # residual mean square
    ("-17.536386489868", "-18.1"),  # minimum residual
    ("2.8903756141663", "1.7"),  # maximum standardized residual
    ("28.921630094044", "27.01"),  # mean fitted value
])
def test_regression_requires_independent_ols_evidence(sav, old, new):
    blocked(sav, "regression", changed("regression", old, new))


def test_equal_n_regression_predictor_swap(sav):
    raw = xml("regression")
    raw = raw.replace(b'varName="gender"', b'varName="tmp"').replace(
        b'varName="age"', b'varName="gender"').replace(b'varName="tmp"', b'varName="age"')
    assert raw != xml("regression")
    blocked(sav, "regression", raw)


@pytest.mark.parametrize("method,kind", [
    ("regression", "Residuals Statistics"), ("reliability", "Case Processing Summary"),
])
def test_missing_explicit_n_blocks_first_answer(sav, method, kind):
    blocked(sav, method, xml(method).replace(kind.encode(), b"Unavailable"))


def test_extra_native_procedure_cannot_be_silently_skipped(sav):
    tree = ET.fromstring(xml("ttest"))
    tree.append(deepcopy(tree.find("{*}command")))
    blocked(sav, "ttest", ET.tostring(tree))


def test_changed_scoring_with_identical_counts(sav):
    _, _, setup = sav
    setup["scales"][0]["score"] = "mean"
    blocked(sav, "correlation", xml("correlation"))


def test_english_batches_and_multiple_pairwise_counts(sav):
    s, _, setup = sav
    lang.use("en")
    for batch, methods in enumerate((list(STEPS)[:5], ["anova", "paired", "chisq", "regression"]), 1):
        steps = [step(m) for m in methods]
        if batch == 1:
            steps[-1]["targets"].append("S2")
        built = plan.build(s.ds, setup, steps)
        out = results.read((REAL / f"english_{batch}.xml").read_bytes(), built["specs"])
        record = built | dict(steps=steps, setup=setup, result=out)
        sample_audit.attach(s.ds, record, out)
        sample_audit.verify(s.ds, record)
        if batch == 1:
            counts = out["steps"][2]["sample_audit"]["counts"]
            assert [c["observed"] for c in counts] == [323, 319, 322]
            assert all("measure" in c and "group" in c for c in out["steps"][-1]["sample_audit"]["counts"])


def test_spreadsheet_coded_groups_and_reverse_scored_items():
    s, _, setup = opened(".xlsx")
    names = {"sex": "Q1", "grade": "Q2", "age": "Q3"}
    steps = [make(names) for make in STEPS.values()]
    root = ET.Element(results.NS + "outputTree")
    for method in STEPS:
        root.extend(ET.parse(REAL / f"xlsx_{method}.xml").getroot().findall("{*}command"))
    built = plan.build(s.ds, setup, steps, limit=len(steps))
    out = results.read(ET.tostring(root), built["specs"])
    record = built | dict(steps=steps, setup=setup, result=out)
    sample_audit.attach(s.ds, record, out)
    sample_audit.verify(s.ds, record)
    assert all(x["sample_audit"]["counts"] for x in out["steps"])
    assert "女 = 1，男 = 2" in out["steps"][-1]["table"]["note"]


def test_multiple_frequency_variables_can_occupy_the_column_axis(sav):
    # Unlike a single frequency table, SPSS puts the variable after Valid/Missing.
    s, _, setup = sav
    steps = [dict(method="descriptives", targets=["gender", "grade", "age", "S1", "S2"]),
             step("reliability"), dict(method="correlation", targets=["S1", "S2"]),
             dict(method="ttest", group="gender", targets=["S1", "S2"]), step("anova")]
    raw = (REAL / "auto.xml").read_bytes()
    out = execute(sav, steps, raw)
    assert [c["observed"] for c in out["steps"][0]["sample_audit"]["counts"]] == [326, 326, 322, 323, 326]
    record, = s.done.values()
    sample_audit.verify(s.ds, record)
    tree = ET.fromstring(raw)
    stat = tree.find(".//{*}pivotTable[@subType='Statistics']")
    stat.find(".//{*}category[@text='缺失']//{*}category[@varName='grade']/{*}cell").set("number", "1")
    with pytest.raises(DataError):
        execute(sav, steps, ET.tostring(tree))


def test_a_reliability_procedure_cannot_supply_another_procedures_count(sav):
    root = ET.fromstring(xml("reliability"))
    first, second = root.findall("{*}command")
    count = first.find(".//{*}pivotTable[@subType='Case Processing Summary']")
    parent = first.find(".//{*}pivotTable[@subType='Case Processing Summary']/..")
    parent.remove(count)
    second.insert(0, count)
    blocked(sav, "reliability", ET.tostring(root))


def test_cleaned_sample_rechecks_only_retained_rows(sav):
    s, _, setup = sav
    frame = s.ds.frame
    frame.loc[[10, 20, 30], [f"Q{i}" for i in range(1, 23)]] = 3
    frame.loc[40, "age"] = 3
    setup["clean"] = [{"id": "same", "value": None}]
    raw = (REAL.parent / "oms_scope" / "dirty_cleaned.xml").read_bytes()
    item, = execute(sav, [step("ttest")], raw)["steps"]
    record, = s.done.values()
    assert item["sample_audit"]["kept"] < len(frame)
    frame.loc[10, "age"] = 19
    sample_audit.verify(s.ds, record)
    frame.loc[0, "Q1"] = 1 + frame.loc[0, "Q1"] % 5
    with pytest.raises(DataError):
        sample_audit.verify(s.ds, record)


def test_custom_manual_syntax_still_uses_the_original_output(sav):
    request = {"method": "syntax", "syntax": "FREQUENCIES VARIABLES=gender."}
    raw = xml("descriptives")
    item, = execute(sav, [request], raw)["steps"]
    assert item["free"] and item["tables"]
    assert not item["sample_audit"]["counts"]


@pytest.mark.parametrize("method,kind,variable", [
    ("ttest", "Group Statistics", "gender"),
    ("anova", "Descriptives", "grade"),
    ("descriptives", "Frequencies", "gender"),
    ("chisq", "Crosstabulation", "grade"),
])
def test_native_category_cannot_be_silently_relabelled(sav, method, kind, variable):
    tree = ET.fromstring(xml(method))
    table = tree.find(f".//{{*}}pivotTable[@subType='{kind}']")
    category = table.find(f".//{{*}}category[@varName='{variable}'][@number='1']")
    category.set("label", "Unknown group")
    blocked(sav, method, ET.tostring(tree))


@pytest.mark.parametrize("method,kind,number", [
    ("descriptives", "Descriptive Statistics", "20.33850931677"),
    ("regression", "Coefficients", "-0.33015383159145"),
    ("regression", "Residuals Statistics", "319"),
    ("reliability", "Reliability Statistics", "0.87747039544825"),
    ("paired", "Paired Samples Statistics", "28.962848297214"),
])
def test_ambiguous_duplicate_native_metric(sav, method, kind, number):
    tree = ET.fromstring(xml(method))
    table = tree.find(f".//{{*}}pivotTable[@subType='{kind}']")
    parent = table.find(f".//{{*}}cell[@number='{number}']/..")
    cell = parent.find(f"{{*}}cell[@number='{number}']")
    parent.append(deepcopy(cell))
    blocked(sav, method, ET.tostring(tree))


@pytest.mark.parametrize("method,old,new", [
    ("descriptives", "18", "15"),
    ("descriptives", "46.319018404908", "45.3"),
    ("correlation", "28.962848297214", "29.001"),
    ("reliability", "2.8544891640867", "3.93"),
    ("reliability", "0.90365377164201", "0.904"),
    ("regression", "3.5636415187496e-10", "3.564e-10"),
])
def test_unrounded_ancillary_evidence(sav, method, old, new):
    blocked(sav, method, changed(method, old, new))


def test_wrong_reverse_item_identity_with_equal_item_count_and_alpha(sav):
    tree = ET.fromstring(xml("reliability"))
    table = tree.find(".//{*}pivotTable[@subType='Item Statistics']")
    table.find(".//{*}category[@varName='Q3_R']").set("varName", "Q3")
    blocked(sav, "reliability", ET.tostring(tree))


def test_malformed_last_step_cannot_publish_a_valid_first_step(sav):
    tree = ET.fromstring(xml("ttest"))
    tree.extend(ET.fromstring(xml("regression").replace(b"Residuals Statistics", b"Unknown")))
    with pytest.raises(DataError):
        execute(sav, [step("ttest"), step("regression")], ET.tostring(tree))
    assert sav[0].analysis_hold and not sav[0].done


def test_attach_is_atomic_when_the_last_table_is_unreadable(sav):
    s, _, setup = sav
    steps = [step("descriptives"), step("reliability")]
    tree = ET.fromstring(xml("descriptives"))
    tree.extend(ET.fromstring(xml("reliability").replace(b"Case Processing Summary", b"Unknown")))
    saved = plan.build(s.ds, setup, steps) | dict(steps=steps, setup=setup)
    out = results.read(ET.tostring(tree), saved["specs"])
    assert out["steps"][0]["table"] and not out["steps"][1]["table"]
    with pytest.raises(DataError):
        sample_audit.attach(s.ds, saved, out)
    assert all("sample_audit" not in item for item in out["steps"])


def test_disagreeing_displayed_group_and_native_label(sav):
    tree = ET.fromstring(xml("ttest"))
    category = tree.find(".//{*}category[@varName='gender'][@number='1']")
    category.set("text", "女")
    blocked(sav, "ttest", ET.tostring(tree))


def test_spearman_requires_finite_observations_before_ranking(sav):
    s, _, setup = sav
    items = plan.Context(s.ds, setup).scales["S2"]["items"]
    total = s.ds.frame[items].sum(axis=1)
    # Use a raw numeric field and preserve the ranks, including any ties at the maximum.
    s.ds.frame["age"] = total.mask(total == total.max(), float("inf"))
    raw = xml("correlationspearman").replace(b'varName="S2_score"', b'varName="age"')
    request = step("correlationspearman") | {"targets": ["S1", "age"]}
    with pytest.raises(DataError):
        execute(sav, [request], raw)
