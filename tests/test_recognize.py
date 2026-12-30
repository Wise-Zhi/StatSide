import io

import numpy as np
import pandas as pd
import pyreadstat
import pytest

from statside.data import DataError, clean_names, load, to_sav_bytes
from statside.recognize import recognize


def xlsx(df):
    b = io.BytesIO()
    df.to_excel(b, index=False)
    return b.getvalue()


def test_finds_scales_reverse_items_and_missing_codes(survey):
    _, p, _ = survey
    assert p["rows"] == 326
    assert [len(s["items"]) for s in p["scales"]] == [10, 12]
    expected = [(1, 5), (1, 7)] if p["source"] == "sav" else [(None, None)] * 2
    assert [(s["min"], s["max"]) for s in p["scales"]] == expected
    assert all(s["range_from_labels"] is (p["source"] == "sav") for s in p["scales"])
    a, b = p["scales"]
    assert [a["items"].index(n) + 1 for n in a["reverse"]] == [3, 7]
    assert b["reverse"] == []
    assert [(m["value"], m["count"]) for m in p["missing_codes"]] == [(999, 4)]
    age = next(v for v in p["variables"] if "年龄" in v["label"])
    assert age["max"] == 999 and age["missing"] == 0 and age["valid"] == 326


def test_declared_missing_age_is_not_also_a_candidate(sav, tmp_path):
    session, _, _ = sav
    path = tmp_path / "declared.sav"
    pyreadstat.write_sav(session.ds.frame[["age"]], str(path), missing_ranges={"age": [999]})
    ds = load(path.name, path.read_bytes())
    profile = recognize(ds)
    age, = profile["variables"]
    assert not profile["missing_codes"] and age["valid"] == 322 and age["missing"] == 4
    assert ds.frame["age"].eq(999).sum() == 4 and age["max"] == ds.valid("age").max()


def test_few_complete_cases_are_not_treated_as_evidence_of_no_reverse_items(survey):
    from dataclasses import replace
    from statside import desk
    s, p, _ = survey
    short = recognize(replace(s.ds, frame=s.ds.frame.iloc[:19].copy()))
    assert short["scales"]
    for scale in short["scales"]:
        assert scale["reverse"] == [] and scale["reverse_basis"] == "too_few"
        assert "不足 20" in desk.reverse_hint(scale, False)
        assert desk.reverse_hint(scale, True) == "无反向题"
    assert "未检出候选" in desk.reverse_hint(p["scales"][1], False)
    assert "未判定" in desk.reverse_hint({"reverse": []}, False)


def test_names_become_legal_and_unique():
    assert clean_names(["1、性别", "2、请作答—甲", "2、请作答—乙", "BY", "总 分", "总_分", "3号"]) == [
        "Q1", "Q2_1", "Q2_2", "BY_1", "总_分", "总_分_2", "V7_3号"]
    assert all(len(n.encode()) <= 60 for n in clean_names(["很长" * 60]))


def test_text_options_get_ordered_codes():
    n = 80
    df = pd.DataFrame({"年级": ["大三", "大一", "大四", "大二"] * 20, "姓名": [f"人{i}" for i in range(n)]})
    ds = load("a.xlsx", xlsx(df))
    assert ds.var("年级").value_labels == {1.0: "大一", 2.0: "大二", 3.0: "大三", 4.0: "大四"}
    assert ds.var("姓名").kind == "string"


def test_text_likert_items_are_not_guessed():
    df = pd.DataFrame({f"4、题干—{i}": ["比较符合", "不符合", "一般", "非常符合"] * 20 for i in range(5)})
    ds = load("a.xlsx", xlsx(df))
    assert all(v.kind == "string" for v in ds.variables)
    assert "文字选项" in recognize(ds)["warnings"][0]


def test_real_minus_one_and_99_are_not_flagged():
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"态度": rng.integers(-2, 3, 200), "体重": rng.integers(40, 110, 200)})
    assert recognize(load("a.xlsx", xlsx(df)))["missing_codes"] == []


def test_export_matches_names_and_labels(survey, tmp_path):
    s, p, _ = survey
    out = tmp_path / "x.sav"
    out.write_bytes(to_sav_bytes(s.ds))
    df, meta = pyreadstat.read_sav(str(out))
    assert list(df.columns) == [v["name"] for v in p["variables"]]
    pd.testing.assert_frame_equal(df, s.ds.frame, check_dtype=False)
    g = next(v["name"] for v in p["variables"] if "性别" in v["label"])
    assert set(meta.variable_value_labels[g].values()) == {"男", "女"}


@pytest.mark.parametrize("name,content", [("a.sav", b"junk"), ("a.xlsx", b"junk"), ("a.pdf", b"x"), ("a.csv", b"")])
def test_bad_files_give_readable_errors(name, content):
    with pytest.raises(DataError):
        load(name, content)


def test_gbk_csv():
    text = "性别,年龄\n" + "男,20\n女,21\n" * 10
    ds = load("a.csv", text.encode("gb18030"))
    assert ds.var("性别").value_labels
