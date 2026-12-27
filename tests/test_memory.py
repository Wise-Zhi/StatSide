"""Test that saved settings apply only to the same questionnaire, corrupt files are handled gracefully and no responses are stored."""


from conftest import make_sample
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
    assert [(x["name"], x["reverse"], x["score"]) for x in back["scales"]] == [("焦虑水平", ["Q3"], "mean"), ("社会支持", [], None)]
    assert back["clean"] == setup["clean"]
    assert back["missing"] == []  # Keep 999 unchecked because the user explicitly deselected it last time.


def test_new_missing_code_is_still_offered(tmp_path):
    confirmed(tmp_path / "r.json")

    def add(ds):
        ds.frame.loc[:2, "Q1"] = 99.0
        return ds
    assert reopen(tmp_path / "r.json", add)["missing"] == [{"variable": "Q1", "value": 99}]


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
