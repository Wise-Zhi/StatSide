"""Exercise the verifier on native SPSS 27 recordings, without opening a dataset."""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from scipy.special import fdtrc

from statside import adjusted, inference, results
from statside.plan import Ref


def _ref(name, size=0):
    codes = list(range(1, size + 1))
    return Ref(name, name, name, not size, codes, list(map(str, codes)), column_used=name)


def _recording(method, source="sav", index=0):
    a, b = _ref("S1_score"), _ref("S2_score")
    sex, grade, age = ("Q1", "Q2", "Q3") if source == "xlsx" else ("gender", "grade", "age")
    group, levels = _ref(sex, 2), _ref(grade, 4)
    scoped = source not in {"sav", "xlsx", "english"}
    refs = {
        "ttest": [group, a, b] if source == "english" else [group, a],
        "paired": [a, b], "anova": [levels, a, b], "chisq": [group, levels],
        "correlation": [a, b] if scoped else [a, b, _ref(age)],
        "spearman": [a, b], "partial": [a, b],
    }[method]
    spec = {"method": "correlation" if method in {"spearman", "partial"} else method, "refs": refs}
    if method == "spearman":
        spec["kind"] = "spearman"
    if method == "partial":
        controls = ["SS_G1_2", "SS_G2_2", "SS_G2_3", "SS_G2_4"] if "dummy" in source else [age]
        spec["controls"] = list(map(_ref, controls))
    if scoped:
        file = f"oms_scope/{source}"
    elif source == "english":
        file = "spss27/english_" + ("1" if method in {"ttest", "correlation", "spearman"} else "2")
    else:
        file = f"spss27/{source}_" + ("correlationspearman" if method == "spearman" else method)
    root = ET.parse(Path(__file__).parent / f"{file}.xml")
    command = {"correlation": "Correlations", "spearman": "Non Par Corr", "partial": "Partial Corr",
               "ttest": "T-Test", "paired": "T-Test", "anova": "Oneway", "chisq": "Crosstabs"}[method]
    block = [c for c in root.iter(results.NS + "command") if c.get("command") == command][index]
    return spec, [results.Table(t, command) for t in block.iter(results.NS + "pivotTable")]


def _read(spec, tabs):
    if spec.get("controls"):
        return adjusted.read(tabs, spec["refs"], spec["controls"])[3]
    extra = spec.get("contrast") or spec.get("kind")
    return results.READERS[spec["method"]](tabs, spec["refs"], extra)[3]


def _edit(tabs, kind, index, value, text=None):
    """Change the OMS source too, since readers slice tables by variable before reading."""
    t = results._only_table(tabs, kind)
    cell = list(t.element.iter(results.NS + "cell"))[index]
    if value is None:
        cell.attrib.pop("number", None)
    else:
        cell.set("number", str(value))
    cell.set("text", str(value) if text is None else text)
    tabs[tabs.index(t)] = results.Table(t.element, t.command)


def _integrated(spec, tabs):
    block = ET.Element(results.NS + "command", command=tabs[0].command)
    block.extend(t.element for t in tabs)
    for ref in spec["refs"]:
        if ref.column == "gender":
            ref.level_names = ["男", "女"]
        if ref.column == "grade":
            ref.level_names = ["大一", "大二", "大三", "大四"]
    spec = dict(spec, commands=1, control_titles=[c.title for c in spec.get("controls", [])])
    return results.read(ET.tostring(block), [spec])["steps"][0]


@pytest.mark.parametrize("method,kind,positions", [
    ("ttest", "Independent Samples Test", [4]),
    ("paired", "Paired Samples Test", [7]),
    ("anova", "ANOVA", [4]),
    ("correlation", "Correlations", [3, 11]),
    ("spearman", "Correlations", [3, 8]),
    ("partial", "Correlations", [3, 8]),
    ("chisq", "Chi Square Tests", [2]),
])
def test_results_read_blocks_wrong_native_p_after_a_readable_recording(method, kind, positions):
    spec, tabs = _recording(method, "partial_age" if method == "partial" else "sav")
    assert _integrated(spec, tabs)["lines"]
    for i in positions:
        _edit(tabs, kind, i, 0.42, ".420")
    assert _read(spec, tabs)
    step = _integrated(spec, tabs)
    assert step["table"] is None and step["lines"] == []


@pytest.mark.parametrize("source", ["sav", "xlsx", "english"])
@pytest.mark.parametrize("method", ["ttest", "paired", "anova", "correlation", "spearman", "chisq"])
def test_recorded_results(method, source):
    spec, tabs = _recording(method, source)
    assert inference.verify(spec, tabs, _read(spec, tabs)) is None


@pytest.mark.parametrize("source", ["dirty_all", "dirty_cleaned"])
def test_other_recorded_t_samples(source):
    spec, tabs = _recording("ttest", source)
    inference.verify(spec, tabs, _read(spec, tabs))


@pytest.mark.parametrize("method,source,index", [
    ("correlation", "selected_both", 0), ("correlation", "selected_both_zh", 1),
    ("correlation", "selected_grade", 3), ("spearman", "selected_rank_male", 0),
    ("correlation", "pairs_all", 0), ("correlation", "pairs_female", 0),
    ("correlation", "selected_first100", 0), ("correlation", "selected_grades12", 0),
    ("partial", "partial_age", 0), ("partial", "selected_partial_age_zh", 0),
    ("partial", "selected_partial_dummy_zh", 0),
])
def test_selected_and_partial_correlations(method, source, index):
    spec, tabs = _recording(method, source, index)
    inference.verify(spec, tabs, _read(spec, tabs))
    matrix = results._only_table(tabs, "Correlations")
    positions = [i for i, c in enumerate(matrix.cells)
                 if c.path[-3] != c.path[-1] and ("Sig" in c.path[-2] or "显著" in c.path[-2])]
    assert len(positions) == 2
    for i in positions:
        _edit(tabs, "Correlations", i, 0.43)
    table = _read(spec, tabs)
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, table)


@pytest.mark.parametrize("method,kind,positions", [
    ("ttest", "Independent Samples Test", (4,)),
    ("ttest", "Independent Samples Test", (11,)),
    ("ttest", "Independent Samples Test", (1,)),
    ("paired", "Paired Samples Test", (7,)),
    ("paired", "Paired Samples Correlations", (2,)),
    ("anova", "ANOVA", (4,)),
    ("anova", "Robust Tests of Equality of Means", (3,)),
    ("anova", "Test of Homogeneity of Variance", (3,)),
    ("correlation", "Correlations", (3, 11)),
    ("spearman", "Correlations", (3, 8)),
    ("chisq", "Chi Square Tests", (2,)),
    ("chisq", "Symmetric Measures", (3,)),
])
def test_wrong_p_even_with_correct_counts_and_matching_display(method, kind, positions):
    spec, tabs = _recording(method)
    for index in positions:
        _edit(tabs, kind, index, 0.417, ".417")
    table = _read(spec, tabs)
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, table)


@pytest.mark.parametrize("method,kind,index,value", [
    ("ttest", "Group Statistics", 2, -7.1), ("ttest", "Group Statistics", 0, 148.5),
    ("ttest", "Independent Samples Test", 2, -1.8), ("ttest", "Independent Samples Test", 10, 318),
    ("ttest", "Independent Samples Test", 7, -2.9), ("ttest", "Independent Samples Test", 15, 0.8),
    ("ttest", "Independent Samples Effect Sizes", 1, -0.4),
    ("paired", "Paired Samples Test", 1, 19), ("paired", "Paired Samples Test", 6, 321),
    ("paired", "Paired Samples Test", 5, -30), ("paired", "Paired Samples Correlations", 1, 0.2),
    ("anova", "ANOVA", 3, 2.1), ("anova", "ANOVA", 7, 50), ("anova", "ANOVA", 8, 16000),
    ("anova", "Robust Tests of Equality of Means", 0, 0.3),
    ("anova", "Robust Tests of Equality of Means", 2, 163),
    ("anova", "Descriptives", 9, 29.35), ("correlation", "Correlations", 8, -0.28),
    ("correlation", "Correlations", 5, 310), ("spearman", "Correlations", 4, 1.5),
    ("chisq", "Chi Square Tests", 0, 1.85), ("chisq", "Chi Square Tests", 1, 4),
    ("chisq", "Symmetric Measures", 2, 0.65), ("chisq", "Crosstabulation", 5, 39),
])
def test_incoherent_statistics(method, kind, index, value):
    spec, tabs = _recording(method)
    _edit(tabs, kind, index, value)
    if method == "correlation" and index == 8:
        _edit(tabs, kind, 1, value)
    table = _read(spec, tabs)
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, table)


@pytest.mark.parametrize("row", ["auto", "pooled", "welch"])
def test_reversed_contrast_and_its_interval(row):
    spec, tabs = _recording("ttest")
    spec["contrast"] = {"row": row, "order": [2, 1]}
    table = _read(spec, tabs)
    inference.verify(spec, tabs, table)
    table["contrasts"][0]["ci95"][1] += .2
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, table)


@pytest.mark.parametrize("row", ["pooled", "welch"])
def test_prespecified_row_does_not_require_levene(row):
    spec, tabs = _recording("ttest")
    spec["contrast"] = {"row": row, "order": [1, 2]}
    _edit(tabs, "Independent Samples Test", 1, None, ".")
    inference.verify(spec, tabs, _read(spec, tabs))


def test_unknown_unused_row_and_absent_optional_effects():
    spec, tabs = _recording("ttest")
    tabs = [t for t in tabs if t.kind != "Independent Samples Effect Sizes"]
    spec["contrast"] = {"row": "pooled", "order": [1, 2]}
    test = results._only_table(tabs, "Independent Samples Test")
    for c in test.cells:
        if c.path[1] == "不假定等方差":
            c.path = (c.path[0], "unknown", *c.path[2:])
    inference.verify(spec, tabs, _read(spec, tabs))


def test_valid_welch_selection_and_invalid_reported_p():
    spec, tabs = _recording("anova")
    kind = "Test of Homogeneity of Variance"
    _edit(tabs, kind, 0, 4)
    _edit(tabs, kind, 3, float(fdtrc(3, 319, 4)))
    table = _read(spec, tabs)
    assert table["rows"][0][6] == "3, 163.55"
    inference.verify(spec, tabs, table)
    table["rows"][0][7] = ".001"
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, table)


@pytest.mark.parametrize("source", ["sav", "english"])
@pytest.mark.parametrize("reject_equal", [False, True])
@pytest.mark.parametrize("omnibus", ["auto", "classic", "welch"])
@pytest.mark.parametrize("posthoc", ["auto", "tukey", "games_howell", "none"])
def test_anova_choices_use_native_rows_and_requested_comparisons(source, reject_equal, omnibus, posthoc):
    spec, tabs = _recording("anova", source)
    spec.update(omnibus=omnibus, posthoc=posthoc)
    if reject_equal:
        kind = "Test of Homogeneity of Variance"
        _edit(tabs, kind, 0, 4)
        _edit(tabs, kind, 3, float(fdtrc(3, 319, 4)))
    if posthoc == "none":
        tabs = [t for t in tabs if t.kind != "Multiple Comparisons"]
    result = _integrated(spec, tabs)
    welch = reject_equal if omnibus == "auto" else omnibus == "welch"
    assert result["table"]["rows"][0][6] == ("3, 163.55" if welch else "3, 319")
    assert result["table"]["selection_stats"][0][1] is welch
    assert ("Welch F" in result["lines"][0]) == welch
    assert ("Games-Howell" in result["lines"][0]) == (posthoc == "games_howell")
    assert ("Tukey" in result["lines"][0]) == (posthoc == "tukey")


@pytest.mark.parametrize("omnibus,posthoc,missing", [
    ("welch", "none", "Robust Tests of Equality of Means"),
    ("classic", "none", "ANOVA"), ("welch", "tukey", "Multiple Comparisons"),
])
def test_anova_missing_selected_evidence_never_falls_back(omnibus, posthoc, missing):
    spec, tabs = _recording("anova")
    spec.update(omnibus=omnibus, posthoc=posthoc)
    assert not _integrated(spec, [t for t in tabs if t.kind != missing])["table"]


@pytest.mark.parametrize("method", ["tukey", "games_howell"])
def test_explicit_posthoc_rejects_an_unrelated_method_even_if_overall_is_not_significant(method):
    spec, tabs = _recording("anova")
    spec.update(omnibus="classic", posthoc=method)
    target = results._only_table(tabs, "Multiple Comparisons")
    axis = target.element.find("{*}dimension/{*}category/{*}dimension")
    assert len(axis) == 2
    axis.remove(axis[0 if method == "tukey" else 1])
    assert not _integrated(spec, tabs)["table"]


def test_automatic_t_row_switch_with_consistent_levene_evidence():
    spec, tabs = _recording("ttest")
    assert _integrated(spec, tabs)["table"]["rows"][0][6] == "321"
    _edit(tabs, "Independent Samples Test", 0, 4)
    _edit(tabs, "Independent Samples Test", 1, float(fdtrc(1, 321, 4)))
    assert _integrated(spec, tabs)["table"]["rows"][0][6] == "319.66"
    spec["contrast"] = {"row": "pooled", "order": [1, 2]}
    assert _integrated(spec, tabs)["table"]["rows"][0][6] == "321"


@pytest.mark.parametrize("welch", [False, True])
def test_single_anova_can_omit_outcome_axis(welch):
    spec, tabs = _recording("anova")
    spec["refs"].pop()
    if welch:
        kind = "Test of Homogeneity of Variance"
        _edit(tabs, kind, 0, 4)
        _edit(tabs, kind, 3, float(fdtrc(3, 319, 4)))
    for t in tabs:
        if t.kind in {"Descriptives", "ANOVA", "Test of Homogeneity of Variance",
                      "Robust Tests of Equality of Means", "Multiple Comparisons"}:
            axis = t.element.find("{*}dimension")
            inner = axis.find("{*}category[@varName='S1_score']")
            t.element.remove(axis)
            t.element.extend(inner)
    result = _integrated(spec, tabs)
    assert result["table"]["rows"][0][6] == ("3, 163.55" if welch else "3, 319")


@pytest.mark.parametrize("tukey", [True, False])
@pytest.mark.parametrize("source", ["english", "sav"])
def test_recorded_posthoc_checks_even_if_both_directions_are_changed(source, tukey):
    # The recorded omnibus tests are nonsignificant, so exercise the optional comparisons directly.
    spec, tabs = _recording("anova", source)
    group, y, _ = spec["refs"]
    levels = results._levels(group)
    stats = results._outcome(results._only_table(tabs, "Descriptives"), y.column)
    groups = [inference._Group(*(stats.get(level, last=k) for k in (results.N, results.MEAN, results.SD)))
              for level in levels]
    mse = sum((g.n - 1) * g.sd ** 2 for g in groups) / sum(g.n - 1 for g in groups)
    post = results._outcome(results._only_table(tabs, "Multiple Comparisons"), y.column)
    inference._posthoc(post.cells, levels, groups, mse, tukey)
    for c in post.cells:
        if all(level in c.path for level in levels[:2]) and c.path[-1] in {"Sig.", "显著性"}:
            c.value, c.text = .01, ".010"
    with pytest.raises(ValueError):
        inference._posthoc(post.cells, levels, groups, mse, tukey)


@pytest.mark.parametrize("method,column", [("ttest", 8), ("paired", 7), ("anova", 4), ("correlation", 1)])
def test_changed_reported_effect_or_moment(method, column):
    spec, tabs = _recording(method)
    table = _read(spec, tabs)
    table["rows"][0][column] = "1.11"
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, table)


def test_changed_crosstab_note():
    spec, tabs = _recording("chisq")
    table = _read(spec, tabs)
    table["note"] = table["note"].replace(".645", ".045")
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, table)


def test_paired_difference_precision_can_come_from_se_or_covariance():
    spec, tabs = _recording("paired")
    _edit(tabs, "Paired Samples Test", 1, None, ".")
    inference.verify(spec, tabs, _read(spec, tabs))
    _edit(tabs, "Paired Samples Test", 2, None, ".")
    inference.verify(spec, tabs, _read(spec, tabs))
    tabs = [t for t in tabs if t.kind != "Paired Samples Correlations"]
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, _read(spec, tabs))


def test_optional_interval_and_unsupported_confidence_level():
    spec, tabs = _recording("ttest")
    for i in (7, 8, 14, 15):
        _edit(tabs, "Independent Samples Test", i, None, ".")
    inference.verify(spec, tabs, _read(spec, tabs))
    spec, tabs = _recording("ttest")
    spec["contrast"] = {"row": "welch", "order": [1, 2]}
    test = results._only_table(tabs, "Independent Samples Test")
    for c in test.cells:
        c.path = tuple(x.replace("95%", "90%") for x in c.path)
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, _read(spec, tabs))


def test_extra_one_sided_significance_does_not_replace_two_sided_test():
    spec, tabs = _recording("ttest", "english")
    test = results._only_table(tabs, "Independent Samples Test")
    p = test.cells[4]
    p.path = (*p.path[:-1], "Significance", "Two-Sided p")
    test.cells.insert(4, results.Cell((*p.path[:-1], "One-Sided p"), p.value / 2, ".077"))
    inference.verify(spec, tabs, _read(spec, tabs))
    p.value, p.text = p.value / 2, ".077"
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, _read(spec, tabs))


@pytest.mark.parametrize("method,index", [("paired", 7), ("correlation", 3), ("spearman", 3)])
def test_hidden_corruption_below_printed_precision(method, index):
    spec, tabs = _recording(method)
    kind = "Paired Samples Test" if method == "paired" else "Correlations"
    for i in [index] + ({"paired": [], "correlation": [11], "spearman": [8]}[method]):
        _edit(tabs, kind, i, 1e-6, ".000")
    table = _read(spec, tabs)
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, table)


def test_optional_tables_and_localized_numeric_text():
    spec, tabs = _recording("paired")
    tabs = [t for t in tabs if t.kind not in {"Paired Samples Correlations", "Paired Samples Effect Sizes"}]
    test = results._only_table(tabs, "Paired Samples Test")
    test.cells[5].text = "−31,004"
    test.cells[7].text = "< ,001"
    inference.verify(spec, tabs, _read(spec, tabs))
    test.cells[7].text = ",200"
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, _read(spec, tabs))


def test_no_crosstab_still_verifies_pearson_significance():
    spec, tabs = _recording("chisq")
    tabs = [t for t in tabs if t.kind != "Crosstabulation"]
    assert _read(spec, tabs) is None
    inference.verify(spec, tabs, None)
    _edit(tabs, "Chi Square Tests", 2, .33)
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, None)


@pytest.mark.parametrize("bad", [None, float("inf"), float("nan")])
def test_unusable_native_significance_is_never_replaced_with_display_text(bad):
    spec, tabs = _recording("paired")
    table = _read(spec, tabs)
    _edit(tabs, "Paired Samples Test", 7, bad, ".000")
    with pytest.raises(ValueError):
        inference.verify(spec, tabs, table)


@pytest.mark.parametrize("method", ["regression", "descriptives", "reliability", "syntax"])
def test_unrelated_readers(method):
    assert inference.verify({"method": method}, [], None) is None
