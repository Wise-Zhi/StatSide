"""Test that saved settings apply only to the same questionnaire, corrupt files are handled gracefully and no responses are stored."""

import json

import pytest

from conftest import make_sample
from statside import plan, scoring
from statside.server import Session

SAV = make_sample.HERE / "焦虑问卷_模拟.sav"


def confirmed(store):
    s = Session(store=store)
    p = s.open("问卷.sav", SAV.read_bytes())
    assert p["saved"] is None
    p["scales"][0] |= {"name": "焦虑水平", "reverse": ["Q3"], "score": "mean"}
    setup = {"scales": p["scales"], "missing": [], "clean": [{"id": "blank", "value": 30}]}  # The user deselected 999.
    assert s.remember({"setup": setup})["saved"]
    return setup


def reopen(store, change=None):
    s = Session(store=store)
    if change:
        import statside.server as srv
        real = srv.load
        srv.load = lambda *a: change(real(*a))
        try:
            return s.open("另一个文件名.sav", SAV.read_bytes())["saved"]
        finally:
            srv.load = real
    return s.open("另一个文件名.sav", SAV.read_bytes())["saved"]


def test_same_questionnaire_comes_back_filled_in(tmp_path):
    store = tmp_path / "子 目录" / "r.json"
    setup, back = confirmed(store), None
    back = reopen(store)
    assert [(x["name"], x["reverse"], x["score"]) for x in back["scales"]] == [("焦虑水平", ["Q3"], "mean"), ("社会支持", [], "sum")]
    assert not back["clean"] and back["clean_suggestions"] == setup["clean"]
    assert back["missing"] == []  # Keep 999 unchecked because the user explicitly deselected it last time.


def test_new_missing_code_is_still_offered(tmp_path):
    confirmed(tmp_path / "r.json")

    def add(ds):
        ds.frame.loc[:2, "Q1"] = 99.0
        return ds
    back = reopen(tmp_path / "r.json", add)
    assert back["missing"] == []
    assert back["missing_suggestions"] == [{"variable": "Q1", "value": 99}]


def test_previous_missing_choice_is_not_applied_to_a_different_snapshot(tmp_path):
    store = tmp_path / "r.json"
    s = Session(store=store)
    p = s.open("问卷.sav", SAV.read_bytes())
    codes = [{"variable": "age", "value": 999}]
    assert s.remember({"setup": {"scales": p["scales"], "missing": codes, "clean": []}})["saved"]
    def changed(ds):
        ds.frame.loc[0, "Q1"] = 3 if ds.frame.loc[0, "Q1"] != 3 else 4
        return ds
    back = reopen(store, changed)
    assert back["missing"] == [] and back["missing_suggestions"] == codes


def test_saved_unknown_bounds_stay_unknown_after_reopening(tmp_path):
    store = tmp_path / "r.json"
    source = make_sample.HERE / "焦虑问卷_模拟.xlsx"
    session = Session(store=store)
    p = session.open(source.name, source.read_bytes())
    setup = {"scales": p["scales"], "clean": [], "missing": []}
    assert session.remember({"setup": setup})["saved"]
    reopened = Session(store=store)
    saved = reopened.open(source.name, source.read_bytes())["saved"]
    assert all(s["min"] is None and s["max"] is None for s in saved["scales"])
    assert not saved["clean"] and not saved["missing"]
    assert set(scoring.unresolved(reopened.ds, saved)) == {"S1"}
    ctx = plan.Context(reopened.ds, saved)
    assert ctx.ref("S2").scale["method"] == "sum"
    with pytest.raises(plan.PlanError, match="范围|range"):
        ctx.ref("S1")


@pytest.mark.parametrize("corrupt", [
    {"min": False}, {"min": None, "max": 5}, {"max": float("inf")},
    {"min": None, "max": None, "items": ["Q3", "Q3"]},
    {"min": None, "max": None, "reverse": ["Q3", "Q3"]},
    "reverse", "score",
])
def test_malformed_saved_key_does_not_break_unrelated_analysis(tmp_path, corrupt):
    store = tmp_path / "r.json"
    confirmed(store)
    data = json.loads(store.read_text(encoding="utf-8"))
    entry, = data.values()
    if isinstance(corrupt, str):
        del entry["scales"][0][corrupt]
    else:
        entry["scales"][0].update(corrupt)
    store.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    session = Session(store=store)
    profile = session.open(SAV.name, SAV.read_bytes())
    assert profile["saved"] is None
    setup = {"scales": profile["scales"], "missing": [], "clean": []}
    assert len(plan.Context(session.ds, setup).valid("age")) == 326


def test_changed_questionnaire_is_not_matched(tmp_path):
    confirmed(tmp_path / "r.json")

    def reword(ds):
        ds.var("Q3").label = "焦虑：我觉得心里不平静"  # Changing item text may invalidate reverse scoring.
        return ds

    def rescale(ds):
        ds.frame["Q1"] = ds.frame["Q1"] + 5  # The scoring method changed.
        return ds

    def drop(ds):
        ds.variables, ds.frame = ds.variables[:-1], ds.frame.iloc[:, :-1]
        return ds
    for change in (reword, rescale, drop):
        assert reopen(tmp_path / "r.json", change) is None, change.__name__


def test_no_answers_or_file_names_on_disk(tmp_path):
    confirmed(tmp_path / "r.json")
    text = (tmp_path / "r.json").read_text(encoding="utf-8")
    assert "问卷.sav" not in text and "紧张不安" not in text and len(text) < 2000


def test_broken_file_and_forget(tmp_path):
    f = tmp_path / "r.json"
    for bad in ("{坏了", "[]", '{"x": 1}', "null"):
        f.write_text(bad, encoding="utf-8")
        assert reopen(f) is None
    f.unlink()
    confirmed(f)
    s = Session(store=f)
    assert s.status()["remembered"] == 1
    assert s.forget({})["remembered"] == 0 and not f.exists() and reopen(f) is None


def test_nothing_is_written_without_a_path():
    assert Session().memory.count() == 0
    s = Session()
    p = s.open("a.sav", SAV.read_bytes())
    assert s.remember({"setup": {"scales": p["scales"], "missing": []}}) == {"saved": False}
