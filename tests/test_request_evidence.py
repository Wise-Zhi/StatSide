"""Reject mismatches even if a valid statistical table has the expected N."""
import pytest

from conftest import ROOT
from export_fixture import preview_tool
from statside import package, plan, server
from statside.data import DataError
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")
CORR = {"method": "correlation", "targets": ["S1", "S2"]}
PLAIN = "焦虑和社会支持的相关"
ANOTHER = "计算年龄和焦虑的相关"
DESCRIBE = {"method": "descriptives", "targets": ["S1"]}


def run_correlation(sav):
    s, _, setup = sav
    s.link = {"name": "Survey"}
    s.runner = lambda *_: (ROOT / "tests/spss27/sav_correlation.xml").read_bytes()
    ready = s.prepare(PLAIN, setup, [CORR])
    s.run(ready)
    return s, setup, s.done[ready["id"]]


@pytest.mark.parametrize("q, steps", [
    (ANOTHER, [CORR]),
    ("Calculate the Pearson correlation of age and anxiety", [CORR]),
    ("计算焦虑和社会支持的相关", [DESCRIBE]),
    ("请计算控制年龄后的焦虑与社会支持的相关", [CORR, DESCRIBE]),
    ("请算焦虑和社会支持的 Spearman 相关", [CORR, DESCRIBE]),
    ("计算焦虑和社会支持的相关", [CORR | {"targets": ["S1", "age"]}]),
    ("只计算焦虑和社会支持的相关", [CORR | {"targets": ["S1", "S2", "age"]}]),
    ("给出焦虑和社会支持的相关", [CORR | {"filter": "gender=1"}]),
    ("给出焦虑和社会支持的相关", [CORR | {"selection": {}}]),
    ("给出焦虑和社会支持的相关", [CORR | {"selection": None}]),
    ("Spearman correlation and independent t test", [CORR, {"method": "ttest", "group": "gender", "target": "S1"}]),
    ("Calculate a Pearson correlation", [{"method": "syntax", "syntax": "CORRELATIONS VARIABLES=age Q1."}]),
    ("Give me a correlation for age and anxiety", [CORR | {"group_by": "grade"}]),
])
def test_disagrees_with_original_even_if_tool_title_drops_constraint(sav, q, steps):
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        s.prepare("统计", setup, steps, request=q)
    assert not s.plans and s.analysis_hold


@pytest.mark.parametrize("original", [ANOTHER, "按性别分别算焦虑和社会支持的相关", "控制年龄后焦虑与社会支持的相关"])
def test_old_intact_record_stops_every_export_without_first_needing_check(sav, tmp_path, original):
    s, setup, record = run_correlation(sav)
    record["request"] = original
    record["_record_id"] = server._record_id(record)
    assert server._record_intact(record)
    assert s.review_issue(record)
    with pytest.raises(DataError):
        s.report({"setup": setup})
    with pytest.raises(DataError):
        package.make(s, setup, tmp_path)


@pytest.mark.parametrize("part", ["counts", "settings", "audit", "plan", "evidence"])
def test_unverifiable_correlation_cannot_reach_word(sav, part):
    s, setup, record = run_correlation(sav)
    item = record["result"]["steps"][0]
    if part == "counts":
        item["table"] = None
        item["sample_audit"]["counts"] = []
    elif part == "settings":
        record["result"]["settings"] = ["Filter: OtherSample"]
    elif part == "audit":
        item["sample_audit"]["settings"] = True
    elif part == "plan":
        record["steps"][0]["kind"] = "spearman"
    else:
        record["_oms"], record["_oms_checks"], record["batches"] = (), (), []
    record["_record_id"] = server._record_id(record)
    with pytest.raises(DataError):
        s.report({"setup": setup})


@pytest.fixture
def pearson(typed):
    d, f = typed.d, typed.f
    offer = typed.propose(PLAIN, {"mode": "all", "steps": [CORR | {"kind": "pearson"}]})
    f.outputs = ["sav_correlation"]
    typed.confirm(offer, allow=True)
    record, = d.s.done.values()
    assert len(f.ran) == 1 and record["commands"] == tuple(f.ran)
    assert record["steps"] == [CORR | {"kind": "pearson"}]
    assert record["result"]["steps"][0]["table"]["pair_counts"][0][-1] == 323
    return typed, record


def test_review_states_actual_method_and_scope(pearson):
    h, record = pearson
    d, f = h.d, h.f
    ask(d, f, "/check")
    reply = " ".join(d.log[-1][1])
    assert "实际执行" in reply and "Pearson" in reply and "未分组" in reply and "323" in reply
    assert record["record_ref"] in reply and "r(321)" in reply and len(f.ran) == 1


@pytest.mark.parametrize("step", [
    {"method": "ttest", "group": "gender", "targets": ["S1"]}, DESCRIBE, CORR,
])
def test_first_unreadable_procedure_cannot_enter_a_report(sav, step, tmp_path):
    s, _, setup = sav
    s.link = {"name": "Survey"}
    s.runner = lambda *_: (ROOT / "tests/spss27/sav_paired.xml").read_bytes()
    ready = s.prepare("统计分析", setup, [step])
    with pytest.raises(DataError):
        s.run(ready)
    assert s.analysis_hold and not s.done
    with pytest.raises(DataError):
        s.report({"setup": setup})
    with pytest.raises(DataError):
        package.make(s, setup, tmp_path)


@pytest.mark.parametrize("field", ["sources", "table"])
def test_legacy_comparison_without_evidence_cannot_pass_review(sav, field, tmp_path):
    s, _, setup = sav
    s.link = {"name": "Survey"}
    s.runner = lambda *_: (ROOT / "tests/spss27/sav_ttest.xml").read_bytes()
    ready = s.prepare("比较男女的焦虑", setup, [{"method": "ttest", "group": "gender", "targets": ["S1"]}])
    s.run(ready)
    record = s.done[ready["id"]]
    assert not s.review_issue(record)
    item = record["result"]["steps"][0]
    item.pop(field)
    if field == "table":
        item["sample_audit"]["counts"] = []
    record["_record_id"] = server._record_id(record)
    assert s.review_issue(record)
    with pytest.raises(DataError):
        s.report({"setup": setup})
    with pytest.raises(DataError):
        package.make(s, setup, tmp_path)


def blocked(h, record, prompt):
    ref = record["record_ref"]
    def attempt(channel):
        kind = "word" if prompt == "写报告" else "zip"
        calls = [("show_result", {"view": "syntax", "record_ref": ref})] if prompt == "看语法" else [
            ("list_results", {}), ("read_result", {"record_ref": ref}),
            ("preview_report", {"ids": [ref], "format": kind})]
        errors = []
        for tool, args in calls:
            result, bad = channel.call(tool, args)
            assert bad and "error" in result
            errors.append(result["error"])
        assert not channel.box.seen_results
        if h.d.stamp != h.d.chat["stamp"]:
            assert "数据" in errors[0] and "重新分析" in errors[0]
        return errors[0]
    h.turn(prompt, attempt)
    assert not h.d.offer and not h.d.mine() and not list(h.d.folder().glob("*.zip"))
    assert len(h.f.ran) == 1 and h.d.s.analysis_hold
    return " ".join(h.d.log[-1][1])


def test_stale_question_does_not_become_replayable_through_syntax_or_export(pearson):
    h, record = pearson
    d, f = h.d, h.f
    d.chat["plans"][-1][0] = ANOTHER
    assert "CORRELATIONS" not in blocked(h, record, "看语法")
    blocked(h, record, "写报告")
    assert not d.mine() and len(f.ran) == 1


def test_package_must_match_requested_correlation(pearson):
    h, record = pearson
    d, f = h.d, h.f
    def wrong_method(channel):
        ref = record["record_ref"]
        listed, bad = channel.call("list_results", {})
        assert not bad and listed["records"][0]["record_ref"] == ref
        evidence, bad = channel.call("read_result", {"record_ref": ref})
        assert not bad and evidence["steps"][0]["arguments"]["kind"] == "pearson"
        channel.call("preview_report", {"ids": [ref], "format": "zip"})
        return ""
    h.approve_selection = False
    h.turn("做Spearman复现包", wrong_method)
    review, = h.export_reviews
    assert review["user_message"] == "做Spearman复现包"
    export = review["proposal"]["export"]
    assert export["format"] == "zip" and export["ids"] == [record["record_ref"]]
    assert export["selected_steps"][0]["arguments"]["kind"] == "pearson"
    assert len(f.ran) == 1 and not d.mine() and not list(d.folder().glob("*.zip"))
    assert d.s.analysis_hold and not d.offer, d.log[-1]


def test_check_rejects_changed_warning_text(pearson):
    h, record = pearson
    d, f = h.d, h.f
    record["result"]["settings"] = ["not from the Viewer"]
    ask(d, f, "/check")
    review = " ".join(d.log[-1][1])
    assert d.s.analysis_hold and "not from the Viewer" not in review and ".342" not in review
    assert "r(321)" not in review and len(f.ran) == 1


@pytest.mark.parametrize("q", ["导出复现包", "导出 ZIP", "make a ZIP"])
def test_zip_request_does_not_skip_package_review(pearson, q):
    h, record = pearson
    d, f = h.d, h.f
    h.turn(q, preview_tool("zip"))
    shown = " ".join(d.log[-1][1])
    assert all(token in shown for token in ("ZIP", record["record_ref"], "pearson", "323", "data.sav", "analysis.sps"))
    # Format selection now precedes approval. An unsaved ZIP permits only save or cancel.
    assert len(d.offer) == 2 and "完整原始数据" in shown and "重跑" in shown
    assert not d.mine() and not list(d.folder().glob("*.zip")) and len(f.ran) == 1
    ask(d, f, "2")
    assert not d.offer and not list(d.folder().glob("*.zip"))
    assert not d.mine() and len(f.ran) == 1


@pytest.mark.parametrize("prompt", ["看语法","写报告","导出复现包"])
def test_changed_data_cannot_export_the_old_session(pearson, prompt):
    h, record = pearson
    d, f = h.d, h.f
    d.stamp = "replaced-data"
    reply = blocked(h, record, prompt)
    assert "数据" in reply and "CORRELATIONS" not in reply, reply
    assert not d.mine() and not d.offer and len(f.ran)==1


@pytest.mark.parametrize("prompt", ["/check", "写报告"])
def test_live_case_count_change_invalidates_old_result(pearson, prompt):
    h, record = pearson
    d, f = h.d, h.f
    f.data = f.data | {"cases": 318}
    before = list(h.turns)
    ask(d, f, prompt)
    assert h.turns == before and not d.offer and record["record_ref"] not in str(d.log[-1])
    assert d.s.analysis_hold and not d.mine() and len(f.ran)==1
    assert "r(321)" not in " ".join(d.log[-1][1])
