"""Test cleaning, analysis and reporting together using recorded output from a real SPSS run."""

import io
import re
import zipfile

import numpy as np
import pandas as pd
import pyreadstat
import pytest

from conftest import ROOT, make_sample
from statside import ai, connect, spss
from statside.data import DataError
from statside.server import Session

ASK = "男生和女生的焦虑有差别吗"


def dirty(tmp_path) -> bytes:
    """Add three simulated respondents who chose 3 for every item and one aged 3."""
    df, meta = pyreadstat.read_sav(str(make_sample.HERE / "焦虑问卷_模拟.sav"))
    df.loc[[10, 20, 30], [f"Q{i}" for i in range(1, 23)]] = 3
    df.loc[40, "age"] = 3
    path = tmp_path / "d.sav"
    pyreadstat.write_sav(df, str(path), column_labels=meta.column_names_to_labels, variable_value_labels=meta.variable_value_labels)
    return path.read_bytes()


@pytest.fixture
def live(tmp_path, monkeypatch, scripted_model):
    ran = []
    def recorded(syntax, link):
        ran.append(syntax)
        # A fixture from the unmodified survey is not a valid result for the altered data.
        name = "dirty_cleaned" if "SELECT IF (statside_keep = 1)" in syntax else "dirty_all"
        return (ROOT / "tests/oms_scope" / (name + ".xml")).read_bytes()

    monkeypatch.setattr(spss, "run", recorded)
    s = Session()
    scripted_model(s)
    p = s.open("问卷.sav", dirty(tmp_path), {"path": "", "name": "数据集1", "cases": 326, "variables": 26})
    setup = {"clean": [], "scales": p["scales"], "missing": [{"variable": "age", "value": 999}]}
    return s, setup, ran


def words(docx: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(docx))
    assert z.testzip() is None
    return re.sub(r"<[^>]+>", "", z.read("word/document.xml").decode("utf-8"))


def test_audit_finds_what_was_planted(live):
    s, setup, _ = live
    a = s.audit({"setup": setup})
    same = next(c for c in a["checks"] if c["id"] == "same")
    assert {11, 21, 31} <= {c["row"] for c in same["cases"]}
    assert [(v["variable"], v["value"], v["count"]) for v in a["values"]] == [("age", 3, 1)]
    assert a["applied"]["removed"] == 0 and a["report"] == {"count": 0, "skipped": 0}


def test_report_only_claims_used_missing_codes(live, monkeypatch):
    s, setup, ran = live
    assert {"variable": "age", "value": 999} in setup["missing"]
    r = s.ask({"question": ASK, "setup": setup})
    s.run({"id": r["id"]})
    assert "MISSING VALUES age " not in ran[0]
    assert "年龄的 999" not in words(s.report({"setup": setup})[1])
    # When an age analysis is added to the same report, include this record in both the explanation and the syntax.
    monkeypatch.setattr(spss, "run", lambda syntax, link: (ROOT / "tests/oms_scope/dirty_descriptives.xml").read_bytes())
    r = s.prepare("描述统计", setup, [{"method": "descriptives", "targets": ["gender", "age", "S1"]}])
    s.run({"id": r["id"]})
    body = words(s.report({"setup": setup})[1])
    assert "年龄的 999" in body and "MISSING VALUES age (999)." in body


def test_same_counts_from_the_original_survey_cannot_validate_changed_values(live, monkeypatch):
    s, setup, _ = live
    monkeypatch.setattr(spss, "run", lambda *_: (ROOT / "tests/spss27/sav_descriptives.xml").read_bytes())
    request = s.prepare("描述统计", setup, [{"method": "descriptives", "targets": ["gender", "age", "S1"]}])
    with pytest.raises(DataError):
        s.run({"id": request["id"]})
    assert s.analysis_hold and not s.done


def test_clean_run_report(live):
    s, setup, ran = live
    with pytest.raises(DataError, match="还没有按现在的设置运行"):
        s.report({"setup": setup})
    setup["clean"] = [{"id": "same", "value": None}]
    r = s.ask({"question": ASK, "setup": setup})
    n = r["sample"]["removed"]
    assert n >= 3 and r["sample"]["kept"] == 326 - n
    assert "FILTER" not in r["syntax"] and "TEMPORARY." in r["syntax"]
    assert s.run({"id": r["id"]})["report"] == {"count": 1, "skipped": 0}
    assert ran == [r["syntax"]]
    name, docx = s.report({"setup": setup})
    text = words(docx)
    assert name == "问卷 分析报告.docx"
    assert str(326 - n) in text and "看过结果" not in text
    t = re.search(r"t\(\d+\) = [−\d.]+", s.done[r["id"]]["result"]["steps"][0]["lines"][0]).group()
    flat = lambda x: re.sub(r"\s", "", x)  # The report uses nonbreaking spaces.
    assert flat(t) in flat(text)


def test_changing_rules_after_seeing_results_is_recorded(live, tmp_path):
    s, setup, _ = live
    a = s.ask({"question": ASK, "setup": setup})
    s.run({"id": a["id"]})
    later = setup | {"clean": [{"id": "same", "value": None}]}
    b = s.ask({"question": ASK, "setup": later})
    assert s.audit({"setup": later})["report"] == {"count": 0, "skipped": 1}
    assert s.run({"id": b["id"]})["report"] == {"count": 1, "skipped": 1}  # Exclude results computed under the old criteria.
    assert s.run({"id": a["id"], "setup": later})["report"] == {"count": 1, "skipped": 1}  # Rerunning an old question still does not count toward the new criteria.
    assert "看过结果" in words(s.report({"setup": later})[1])
    # Reloading the same data must preserve the record.
    s.open("问卷.sav", dirty(tmp_path), {"path": "", "name": "数据集1", "cases": 326, "variables": 26})
    c = s.ask({"question": ASK, "setup": later})
    s.run({"id": c["id"]})
    assert "看过结果" in words(s.report({"setup": later})[1])


def test_new_chat_retains_scoring_baseline_without_charging_internal_runs(live, monkeypatch):
    s, setup, ran = live
    monkeypatch.setattr(connect, "require_inference", lambda h: pytest.fail("Unexpected extra inference check"))
    first = s.ask({"question": ASK, "setup": setup})
    s.run(first)
    steps = s.plans[first["id"]]["steps"]
    s.sample_pending = s.unreadable = True
    s.new_chat()
    assert not s.sample_pending and not s.unreadable and not s.done
    with pytest.raises(DataError):
        s.run(first)
    s.config = ai.Config()
    later = setup | {"clean": [{"id": "same", "value": None}]}
    ready = s.prepare(ASK, later, steps)
    assert s.run(ready)["report"] == {"count": 1, "skipped": 0}
    assert len(ran) == 2 and "看过结果" in words(s.report({"setup": later})[1])


def test_exclusion_with_same_or_smaller_total_can_still_have_wrong_group_counts(live):
    s, setup, _ = live
    setup["clean"] = [{"id": "same", "value": None}]
    wrong = (ROOT / "tests/oms_scope/dirty_all.xml").read_bytes()
    s.runner = lambda *_: wrong
    request = s.ask({"question": ASK, "setup": setup})
    # The stale table has 323 valid observations, exactly as many as the number of
    # retained rows. The intended comparison actually has 320 nonmissing scores.
    assert request["sample"]["kept"] == 323
    with pytest.raises(DataError, match="不一致"):
        s.run(request)
    assert not s.done and s.analysis_hold


def test_renaming_a_scale_is_not_a_rule_change(live):
    s, setup, _ = live
    s.run({"id": s.ask({"question": ASK, "setup": setup})["id"]})
    renamed = setup | {"scales": [setup["scales"][0] | {"name": "焦虑水平"}, setup["scales"][1]]}
    r = s.run({"id": s.ask({"question": "男生和女生的焦虑水平有差别吗", "setup": renamed})["id"]})
    assert r["report"] == {"count": 2, "skipped": 0}
    assert "看过结果" not in words(s.report({"setup": renamed})[1])


def test_model_never_sees_who_was_flagged(live):
    s, setup, _ = live
    sent = str(ai.describe(s.profile, setup | {"clean": [{"id": "same", "value": None}]}))
    assert "row" not in sent.replace("'rows'", "") and "who" not in sent


def test_stops_when_spss_ignored_the_exclusion(live, monkeypatch):
    s, setup, _ = live
    setup["clean"] = [{"id": "same", "value": None}]
    monkeypatch.setattr(spss, "run", lambda *_: (ROOT / "tests/spss27/sav_chisq.xml").read_bytes())  # This output covers 326 respondents.
    r = s.ask({"question": "性别和年级有关系吗", "setup": setup})
    with pytest.raises(DataError, match="剔除没有生效"):
        s.run({"id": r["id"], "setup": setup})
    assert not s.done
    setup["clean"] = []
    assert s.run({"id": s.ask({"question": "性别和年级有关系吗", "setup": setup})["id"], "setup": setup})["report"]["count"] == 1
