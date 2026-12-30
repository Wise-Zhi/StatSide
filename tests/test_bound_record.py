"""Completed templates must remain attached to their single validated request."""
from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile

import pytest

from conftest import ROOT
from statside import ai, display, package
from statside.data import DataError
from test_request_evidence import CORR, PLAIN, run_correlation


def test_completed_record_no_longer_reinterprets_original_on_review_or_export(sav, monkeypatch):
    s, setup, record = run_correlation(sav)
    monkeypatch.setattr(ai, "request_issue", lambda *_: pytest.fail("duplicate interpretation"))
    assert not s.review_issue(record)
    assert s.report({"setup": setup})[1].startswith(b"PK")


def test_equal_counts_do_not_authorize_a_different_dataset(sav):
    s, setup, record = run_correlation(sav)
    # Same shape and scores, different case order.
    s.ds.frame = s.ds.frame.iloc[::-1].reset_index(drop=True)
    assert s.review_issue(record)
    with pytest.raises(DataError):
        s.report({"setup": setup})


def test_changed_data_before_submit_rejects_before_runner(sav):
    s, _, setup = sav
    s.link = {"name": "Survey"}
    s.runner = lambda *_: pytest.fail("stale plan reached SPSS")
    ready = s.prepare(PLAIN, setup, [CORR])
    s.ds.frame = s.ds.frame.iloc[::-1].reset_index(drop=True)
    with pytest.raises(DataError):
        s.run(ready)


def test_plan_submission_cannot_race_itself(sav):
    s, _, setup = sav
    s.link = {"name": "Survey"}
    calls = []
    def submit(*args):
        calls.append(args)
        if len(calls) == 1:
            with pytest.raises(DataError):
                s.run(ready)
        return (ROOT / "tests/spss27/sav_correlation.xml").read_bytes()
    s.runner = submit
    ready = s.prepare(PLAIN, setup, [CORR])
    s.run(ready)
    assert len(calls) == 1


def test_capture_binds_original_command_and_source_digest(sav):
    s, setup, record = run_correlation(sav)
    assert record["record_ref"]
    assert record["commands"] == tuple(s._named(c) for c,_ in record["batches"])
    for key in ("commands", "_oms_checks", "record_ref", "digest"):
        altered = deepcopy(record)
        altered[key] = ()
        assert s.review_issue(altered), key


def test_each_source_and_number_remain_visible_in_combined_delivery(sav):
    s, setup, first = run_correlation(sav)
    s.runner = lambda *_: (ROOT / "tests/spss27/sav_ttest.xml").read_bytes()
    ready = s.prepare("比较男女的焦虑", setup, [{"method":"ttest", "group":"gender", "targets":["S1"]}])
    s.run(ready)
    second = s.done[ready["id"]]
    assert first["record_ref"] != second["record_ref"]
    with ZipFile(BytesIO(s.report({"setup":setup})[1])) as doc:
        sheet = doc.read("word/document.xml").decode()
    replication = package._tables([first,second])
    for r in first, second:
        ref = r["record_ref"]
        assert ref in "\n".join(display.review_output(r))
        for output in (sheet, replication):
            assert ref in output and r["question"] in output
    assert "合并重跑" in sheet or "combined rerun" in sheet
    assert sheet.index(first["record_ref"]) < sheet.index(second["record_ref"])
