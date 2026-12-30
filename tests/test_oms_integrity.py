"""Modify only in-memory copies of saved OMS output and simulated questionnaires. Check the variable and group associated with each number."""

import xml.etree.ElementTree as ET
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from statside import package, plan, results
from test_results import reject_levene, significant_anova

REAL = Path(__file__).with_name("spss27")
CHISQ = {"method": "chisq", "targets": ["gender", "grade"]}
ANOVA = {"method": "anova", "group": "grade", "targets": ["S1", "S2"]}
SINGLE = ANOVA | {"targets": ["S2"]}
HOMO = "Test of Homogeneity of Variance"
WELCH = "Robust Tests of Equality of Means"
POST = "Multiple Comparisons"
ONEWAY_TABLES = ("Descriptives", HOMO, "ANOVA", WELCH, POST)


def oms(method):
    return ET.fromstring((REAL / f"sav_{method}.xml").read_bytes())


def pivot(root, kind):
    return root.find(f".//{{*}}pivotTable[@subType='{kind}']")


def read(sav, root, step):
    s, _, setup = sav
    specs = plan.build(s.ds, setup, [step])["specs"]
    return results.read(ET.tostring(root, encoding="utf-8"), specs)["steps"][0]


def recode(sav, root, column, codes):
    ds = sav[0].ds
    mapping = dict(enumerate(codes, 1))
    ds.frame[column] = ds.frame[column].map(mapping)
    var = ds.var(column)
    var.value_labels = {mapping[k]: v for k, v in var.value_labels.items()}
    for cat in root.findall(f".//{{*}}category[@varName='{column}'][@number]"):
        cat.set("number", str(mapping[int(cat.get("number"))]))


@pytest.mark.parametrize("column,codes", [
    ("gender", [1000001, 1000002]),
    ("grade", [0.1234567890123456, 0.1234567890123457, 0.1234567890123458, 0.1234567890123459]),
])
def test_distinct_codes_keep_their_own_counts_and_percentages(sav, column, codes):
    root = oms("chisq")
    before = read(sav, root, CHISQ)["table"]["rows"]
    recode(sav, root, column, codes)
    rows = read(sav, root, CHISQ)["table"]["rows"]
    assert [r[-1] for r in rows] == ["151", "175", "326"]
    assert rows[-1][1:] == ["90", "101", "77", "58", "326"]
    assert rows == before


@pytest.mark.parametrize("step,kind", [
    ({"method": "descriptives", "targets": ["gender"]}, "Frequencies"),
    ({"method": "ttest", "group": "gender", "targets": ["S1"]}, "Group Statistics"),
])
def test_group_lookup_is_lossless_and_rejects_duplicate_rows(sav, step, kind):
    root = oms(step["method"])
    before = read(sav, root, step)
    assert before["table"]
    recode(sav, root, "gender", [1000001, 1000002])
    assert read(sav, root, step) == before
    group = pivot(root, kind).find(".//{*}category[@varName='gender']/..")
    group.append(deepcopy(group[0]))
    assert read(sav, root, step)["table"] is None


def test_regression_note_keeps_the_two_codes_distinct(sav):
    root = oms("regression")
    recode(sav, root, "gender", [1000001, 1000002])
    spec = {"method": "regression", "outcome": "S1", "predictors": ["S2", "gender", "age"]}
    assert "男 = 1000001，女 = 1000002" in read(sav, root, spec)["table"]["note"]


def test_unknown_frequency_code_cannot_be_reported_as_a_filtered_group(sav):
    root = oms("descriptives")
    pivot(root, "Frequencies").find(".//{*}category[@varName='gender']").set("number", "3")
    step = read(sav, root, {"method": "descriptives", "targets": ["gender"]})
    assert not step["lines"] and step["table"] is None


@pytest.mark.parametrize("kind", ["Group Statistics", "Independent Samples Test"])
def test_multi_target_ttest_needs_a_variable_name_even_when_the_label_matches(sav, kind):
    root = ET.fromstring((REAL / "english_1.xml").read_bytes())
    spec = {"method": "ttest", "group": "gender", "targets": ["S1", "S2"]}
    assert len(read(sav, root, spec)["lines"]) == 2
    cat = pivot(root, kind).find(".//{*}category[@varName='S2_score']")
    cat.set("text", cat.attrib.pop("varName"))
    assert not read(sav, root, spec)["lines"]


@pytest.mark.parametrize("kind,number", [
    ("Crosstabulation", "40"), ("Crosstabulation", "151"), ("Crosstabulation", "90"),
    ("Crosstabulation", "326"), ("Chi Square Tests", "326"), ("Symmetric Measures", "326"),
])
def test_crosstab_checks_counts_margins_and_test_n(sav, kind, number):
    root = oms("chisq")
    pivot(root, kind).find(f".//{{*}}cell[@number='{number}']").set("number", str(int(number) + 1))
    assert read(sav, root, CHISQ)["table"] is None


@pytest.mark.parametrize("number", ["40", "26.490066225166", "151", "90", "326"])
def test_crosstab_never_takes_the_first_of_duplicate_coordinates(sav, number):
    root = oms("chisq")
    category = pivot(root, "Crosstabulation").find(f".//{{*}}cell[@number='{number}']/..")
    category.append(deepcopy(category[0]))
    assert read(sav, root, CHISQ)["table"] is None


def test_numeric_group_does_not_match_a_text_code(sav):
    root = oms("chisq")
    cat = pivot(root, "Crosstabulation").find(".//{*}category[@varName='gender']")
    cat.set("string", cat.attrib.pop("number"))
    assert read(sav, root, CHISQ)["table"] is None


def test_crosstab_cannot_mix_up_the_percentages_while_counts_stay_the_same(sav):
    root = oms("chisq")
    row = pivot(root, "Crosstabulation").find(".//{*}category[@text='占 性别 的百分比']")
    first, second, *_ = row.findall(".//{*}category[@varName='grade']")
    first.set("number", "2")
    second.set("number", "1")
    assert read(sav, root, CHISQ)["table"] is None


@pytest.mark.parametrize("kind", ["Crosstabulation", "Chi Square Tests", "Symmetric Measures"])
def test_crosstab_rejects_ambiguous_tables(sav, kind):
    root = oms("chisq")
    root.find(".//{*}command[@command='Crosstabs']").append(deepcopy(pivot(root, kind)))
    assert not read(sav, root, CHISQ)["lines"]


def test_crosstab_does_not_read_column_names_as_counts_or_totals(sav):
    root = oms("chisq")
    expected = read(sav, root, CHISQ)["table"]
    s, _, setup = sav
    specs = plan.build(s.ds, setup, [CHISQ])["specs"]
    for ref, name in zip(specs[0]["refs"], ("Count", "Total")):
        for node in root.findall(f".//*[@varName='{ref.column}']"):
            node.set("varName", name)
        ref.column = ref.column_used = name
    assert results.read(ET.tostring(root), specs)["steps"][0]["table"] == expected


def outcome(root, kind, name="S2_score"):
    return pivot(root, kind).find(f"./{{*}}dimension/{{*}}category[@varName='{name}']")


@pytest.mark.parametrize("kind", ONEWAY_TABLES)
@pytest.mark.parametrize("spec", [ANOVA, SINGLE], ids=["multiple", "single"])
def test_anova_does_not_borrow_another_outcomes_values(sav, kind, spec):
    root = oms("anova")
    if spec == SINGLE:
        for table in ONEWAY_TABLES:
            pivot(root, table).find("{*}dimension").remove(outcome(root, table, "S1_score"))
    if kind == WELCH:
        reject_levene(outcome(root, HOMO))
    if kind == POST:
        significant_anova(root)
    assert read(sav, root, spec)["lines"]
    outcome(root, kind).set("varName", "S2_unknown")
    step = read(sav, root, spec)
    assert step["lines"] == [] and step["table"] is None


def test_single_target_in_named_tables_uses_its_own_groups_and_welch(sav):
    root = oms("anova")
    reject_levene(outcome(root, HOMO))
    step = read(sav, root, SINGLE)
    rows = step["table"]["rows"]
    assert [r[2] for r in rows] == ["90", "101", "77", "58"]
    assert rows[0][5:] == ["1.34", "3, 167.69", ".262"]


@pytest.mark.parametrize("welch", [False, True])
def test_only_single_outcome_can_omit_the_variable_layer(sav, welch):
    root = oms("anova")
    if welch:
        reject_levene(outcome(root, HOMO))
    recorded = read(sav, root, SINGLE)
    assert recorded["table"]["rows"][0][5:8] == (["1.34", "3, 167.69", ".262"] if welch else ["1.28", "3, 322", ".283"])
    significant_anova(root, welch=welch)
    named = read(sav, root, SINGLE)
    for kind in ONEWAY_TABLES:
        table = pivot(root, kind)
        inner = outcome(root, kind)
        table.remove(table.find("{*}dimension"))
        table.extend(inner)
    step = read(sav, root, SINGLE)
    assert step == named
    assert step["table"]["rows"][0][5:8] == (["3.90*", "3, 167.69", ".010"] if welch else ["3.84*", "3, 322", ".010"])
    assert ("Games-Howell" if welch else "Tukey") in step["lines"][0]
    assert not read(sav, root, ANOVA)["lines"]
    pivot(root, "ANOVA").set("varName", "S2_score")
    assert read(sav, root, SINGLE) == step
    pivot(root, "ANOVA").set("varName", "S1_score")
    assert not read(sav, root, SINGLE)["lines"]


def test_anova_cross_checks_within_df_against_the_matching_groups(sav):
    root = oms("anova")
    first, second = outcome(root, "ANOVA", "S1_score"), outcome(root, "ANOVA")
    first.set("varName", "S2_score")
    second.set("varName", "S1_score")
    assert not read(sav, root, ANOVA)["lines"]


def test_posthoc_preserves_pair_direction_and_uses_the_named_method(sav):
    root = oms("anova")
    significant_anova(root)
    tests = outcome(root, POST).find("{*}dimension")
    tukey = tests[0]
    recode(sav, root, "grade", [1000001, 1000002, 1000003, 1000004])
    tests[:] = reversed(tests)
    step = read(sav, root, ANOVA)
    assert step["table"]["rows"][4][8] == "①>③"
    assert "大一高于大三" in step["lines"][1]
    assert "Tukey" in step["lines"][1] and "p = .010" in step["lines"][1]
    tests.remove(tukey)
    assert not read(sav, root, ANOVA)["lines"]


@pytest.mark.parametrize("change", ["missing", "duplicate"])
def test_posthoc_does_not_infer_no_difference_from_incomplete_or_duplicate_pairs(sav, change):
    root = oms("anova")
    significant_anova(root)
    assert read(sav, root, ANOVA)["table"]["rows"][4][8] == "①>③"
    sig = outcome(root, POST).find(".//{*}category[@text='显著性']")
    if change == "missing":
        sig.remove(sig[0])
    else:
        sig.append(deepcopy(sig[0]))
    assert not read(sav, root, ANOVA)["lines"]


@pytest.mark.parametrize("kind", ONEWAY_TABLES)
def test_duplicate_outcome_is_ambiguous(sav, kind):
    root = oms("anova")
    significant_anova(root, welch=True)
    assert read(sav, root, ANOVA)["table"]["rows"][4][8] == "①>③"
    pivot(root, kind).find("{*}dimension").append(deepcopy(outcome(root, kind)))
    assert not read(sav, root, ANOVA)["lines"]


@pytest.mark.parametrize("kind", [HOMO, "ANOVA", WELCH])
def test_each_test_uses_the_named_statistics_instead_of_the_first_row_or_cell(sav, kind):
    root = oms("anova")
    if kind == WELCH:
        reject_levene(outcome(root, HOMO))
    before = read(sav, root, ANOVA)
    assert before["table"]
    rows = outcome(root, kind).find("{*}dimension")
    if kind == HOMO:
        reject_levene(rows[1])  # The median-based result differs from the mean-based result.
        rows[0], rows[1] = rows[1], rows[0]
    else:
        stats = rows[0].find("{*}dimension")
        stats[0], stats[-1] = stats[-1], stats[0]
    assert read(sav, root, ANOVA) == before


@pytest.mark.parametrize("method,kind,column,attribute,new", [
    ("anova", "ANOVA", "S2_score", "varName", "S2_unknown"),
    ("chisq", "Crosstabulation", "gender", "number", "1000001"),
])
def test_digest_detects_changed_coordinates_with_unchanged_cells(method, kind, column, attribute, new):
    root = oms(method)
    before = results.digest(ET.tostring(root))
    pivot(root, kind).find(f".//{{*}}category[@varName='{column}']").set(attribute, new)
    assert results.digest(ET.tostring(root)) != before


@pytest.mark.parametrize("where,attribute,new", [
    ("command", "command", "Regression"),
    ("pivotTable", "varName", "other"),
    ("dimension", "axis", "column"),
    ("group", "text", "Other metric"),
    ("category", "string", "B"),
])
def test_digest_keeps_the_command_table_and_ordered_axes(where, attribute, new):
    root = ET.fromstring(f"""<outputTree xmlns="{results.NS[1:-1]}">
        <command command="Frequencies"><pivotTable subType="Frequencies" varName="group">
        <dimension axis="row"><group text="Valid"><category varName="group" string="A">
        <cell number="151" text="151"/></category></group></dimension></pivotTable></command></outputTree>""")
    before = results.digest(ET.tostring(root))
    root.find(f".//{{*}}{where}").set(attribute, new)
    assert results.digest(ET.tostring(root)) != before


def test_digest_survives_batching_notes_and_model_renumbering():
    root = oms("anova")
    other = oms("chisq")
    before = results.digest(ET.tostring(root)) + results.digest(ET.tostring(other))
    root.extend(other)
    pivot(root, "Notes").find(".//{*}cell").set("text", "changed on rerun")
    assert results.digest(ET.tostring(root)) == before
    model = f"""<outputTree xmlns="{results.NS[1:-1]}"><pivotTable subType="Model Description">
        <category text="MOD_1"><cell text="MOD_1"/></category></pivotTable>
        <textBlock text="Text"><line>Model  : 4</line></textBlock></outputTree>"""
    assert results.digest(model.encode()) == results.digest(model.replace("MOD_1", "MOD_7").encode())
    assert results.digest(model.encode())[-1] == "Model  : 4"


@pytest.mark.parametrize("method,command", [("anova", "Oneway"), ("reliability", "Reliability")])
def test_digest_agrees_for_the_same_tables_saved_separately_and_in_a_batch(method, command):
    batch = ET.parse(REAL / "auto.xml")
    runs = batch.findall(f".//{{*}}command[@command='{command}']")
    combined = [item for run in runs for item in results.digest(ET.tostring(run))]
    assert combined and combined == results.digest((REAL / f"sav_{method}.xml").read_bytes())


def test_package_check_detects_a_reassigned_table_with_identical_values():
    root = oms("anova")
    original = results.digest(ET.tostring(root))
    replay = SimpleNamespace(link={"name": "sample"}, quietly=lambda _: ET.tostring(root))
    assert package._check(replay, "", original)[0] is True
    outcome(root, "ANOVA").set("varName", "S2_unknown")
    assert package._check(replay, "", original)[0] is False
    assert len(replay.differs) == 1
