"""Integration checks for cleaning and scoring with known and unknown measurement bounds."""
from copy import deepcopy

import pandas as pd
import pytest

from conftest import make_sample
from statside import clean, clean_tools, plan, scoring
from statside.recognize import recognize
from statside.server import Session
from test_clean import A, B, ITEMS, Spss, dataset, setup, survey


def test_unlabelled_workbook_keeps_age_and_forward_score_available():
    source = make_sample.HERE / "焦虑问卷_模拟.xlsx"
    session = Session()
    profile = session.open(source.name, source.read_bytes())
    ds = session.ds
    original = ds.frame.copy()
    age = next(v["name"] for v in profile["variables"] if "年龄" in v["label"])
    settings = {"scales": deepcopy(profile["scales"]), "missing": [], "clean": []}
    assert all(s["min"] is None and s["max"] is None for s in settings["scales"])
    assert set(scoring.unresolved(ds, settings)) == {"S1"}
    audit = session.audit({"setup": settings})
    assert audit["applied"]["kept"] == len(original) == 326
    assert not audit["applied"]["removed"] and not settings["missing"]
    assert all(v["variable"] == age for v in audit["values"])
    box = clean_tools.Receiver(session, ds)
    facts, bad = box.call("inspect_clean", {"fields": [age], "checks": [
        {"field": age, "op": "equal", "value": 999}]})
    assert not bad and facts["match_counts"] == [4] and facts["fields"][0]["valid"] == 326
    settings["clean"] = [{"id": "blank", "value": 20}]
    assert len(plan.Context(ds, settings).valid(age)) == 326
    for key in (age, "S2"):
        built = plan.build(ds, settings, [{"method": "descriptives", "targets": [key]}], structured=True)
        assert "MISSING VALUES" not in built["syntax"] and "S1_score" not in built["syntax"]
    with pytest.raises(plan.PlanError, match="范围|range"):
        plan.build(ds, settings, [{"method": "descriptives", "targets": ["S1"]}], structured=True)
    pd.testing.assert_frame_equal(ds.frame, original)


def test_clean_preview_does_not_fill_theoretical_bounds_from_inspection():
    source = make_sample.HERE / "焦虑问卷_模拟.xlsx"
    session = Session()
    profile = session.open(source.name, source.read_bytes())
    scale = profile["scales"][0]
    item = scale["reverse"][0]
    box = clean_tools.Receiver(session, session.ds)
    facts, bad = box.call("inspect_clean", {"fields": [item]})
    assert not bad and {"min", "max"} <= facts["fields"][0].keys()
    preview = {"request_id": box.request_id, "evidence": [item], "message": "请核对反向计分方案"}
    action = {"field": item, "op": "reverse"}
    for bounds in ({}, {"low": 1}, {"high": 5}, {"low": None, "high": None}, {"low": True, "high": 5}):
        assert box.call("preview_clean", preview | {"actions": [action | bounds]})[1]
        assert not box.preview and not box.sealed
    result, bad = box.call("preview_clean", preview | {"actions": [action | {"low": 1, "high": 5}]})
    assert not bad and not result["executed"]
    edit, = box.preview[2]
    assert (edit.field, edit.lo, edit.hi) == (item, 1, 5)
    assert scale["min"] is scale["max"] is None and not session.ds.has(edit.target)


def test_unknown_bounds_skip_only_dependent_checks_and_keep_approved_exclusions_exact():
    frame = survey()
    frame.loc[0, A] = 1.0
    frame.loc[0, B] = [1, 2, 3, 4, 5, 6]
    frame.loc[1, ITEMS] = 2.0
    frame.loc[2, A[:4]] = 99.0
    frame.loc[3, A[0]] = 55.0
    frame.loc[4, B[0]] = 88.0
    original = frame.copy()
    ds = dataset(frame)
    settings = setup("same", "blank", missing=[{"variable": n, "value": 99} for n in A[:4]])
    settings["scales"][0].update(min=None, max=None)
    audited = clean.audit(ds, settings)
    checks = {row["id"]: row for row in audited["checks"]}
    assert [r["row"] for r in checks["same"]["cases"]] == [2]
    assert not checks["same"]["suggest"] and "全部正向" not in checks["same"]["why"]
    assert [r["row"] for r in checks["blank"]["cases"]] == [3]
    assert [(x["variable"], x["value"]) for x in audited["values"]] == [(B[0], 88)]
    kept = clean.apply(ds, settings)["keep"]
    assert list(kept.index[~kept]) == [1, 2]
    code = plan.build(ds, settings, [{"method": "descriptives", "targets": ["年龄"]}])["syntax"]
    assert "S1_score" not in code and "S2_score" not in code and " <> " not in code
    simulated = Spss(frame, {})
    simulated.run(code)
    retained = [r["编号"] for r in simulated.runs[0][1]]
    assert retained == list(frame.loc[kept, "编号"])
    pd.testing.assert_frame_equal(ds.frame, original)


@pytest.mark.parametrize("limits", [(None, 5), (0, None), (True, 5), (0, float("inf")),
                                    (1, 1), (5, 1), (1e308, 1.6e308)])
def test_cleaning_and_scoring_reject_the_same_invalid_bounds(limits):
    ds, settings = dataset(survey()), setup("blank")
    settings["scales"][0].update(min=limits[0], max=limits[1])
    with pytest.raises(plan.PlanError):
        clean.audit(ds, settings)
    with pytest.raises(plan.PlanError):
        clean.apply(ds, settings)
    with pytest.raises(plan.PlanError):
        plan.Context(ds, settings)


@pytest.mark.parametrize("value", [True, "1", float("nan"), float("inf")])
def test_cleaning_never_coerces_an_invalid_missing_code(value):
    ds = dataset(survey())
    settings = setup("blank", missing=[{"variable": A[0], "value": value}])
    with pytest.raises(plan.PlanError):
        clean.audit(ds, settings)
    with pytest.raises(plan.PlanError):
        clean.apply(ds, settings)


def test_item_specific_missing_declaration_cannot_shrink_every_items_range():
    ds = dataset(pd.DataFrame({"Q1": [1, 2, 3, 4], "Q2": [4, 3, 2, 1], "Q3": [1, 2, 4, 5]}, dtype=float))
    for var in ds.variables:
        var.value_labels = {float(k): str(k) for k in range(1, 6)}
    ds.var("Q3").missing_ranges = [(5, 5)]
    scale, = recognize(ds)["scales"]
    assert scale["min"] is scale["max"] is None and not scale["range_from_labels"]
    key = {"scales": [scale | {"reverse": ["Q3"]}], "missing": []}
    with pytest.raises(plan.PlanError, match="范围|range"):
        plan.build(ds, key, [{"method": "descriptives", "targets": ["S1"]}])
    key["scales"][0].update(min=1, max=5)
    built = plan.build(ds, key, [{"method": "descriptives", "targets": ["S1"]}])
    assert "COMPUTE Q3_R = 6 - Q3." in built["syntax"] and len(ds.valid("Q3")) == 3


def test_shared_dictionary_range_ignores_declared_missing_codes_without_using_observed_extremes():
    ds = dataset(pd.DataFrame({"Q1": [2, 3, 4, 99], "Q2": [3, 2, 4, 3], "Q3": [4, 3, 2, 3]}, dtype=float))
    for var in ds.variables:
        var.value_labels = {float(k): str(k) for k in (1, 2, 3, 4, 5, 99)}
        var.missing_ranges = [(99, 99)]
    scale, = recognize(ds)["scales"]
    assert (scale["min"], scale["max"], scale["range_from_labels"]) == (1, 5, True)
    key = {"scales": [scale | {"reverse": ["Q3"]}], "missing": []}
    assert not clean.audit(ds, key)["values"] and len(ds.valid("Q1")) == 3
    built = plan.build(ds, key, [{"method": "descriptives", "targets": ["S1"]}])
    assert "COMPUTE Q3_R = 6 - Q3." in built["syntax"]
