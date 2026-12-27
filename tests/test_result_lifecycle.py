"""Repeat, resume and export must not substitute one analysis for another."""

import json
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pytest

from statside import plan
from statside.data import DataError
from test_agent import me as online  # noqa: F401
from test_desk import ask, me, my_files  # noqa: F401
from test_results import REAL

Q = "焦虑和社会支持有关系吗"
T = "用 Welch 比较男女焦虑，女减男"
PAIR = [{"method": "correlation", "targets": ["S1", "S2"]}]
BLOCK = "只看女生，" + Q


def last(d):
    return " ".join(d.log[-1][1])


def prior(d, f):
    f.outputs = ["sav_correlation"]
    ask(d, f, "对")
    ask(d, f, Q)
    assert "r(321)" in last(d)


def restore(d):
    d.keep()
    assert d._restore(json.loads(json.dumps(d.chat)))


def changed():
    raw = (REAL / "sav_correlation.xml").read_bytes()
    assert raw.count(b"-0.34206331436655") == 2
    return raw.replace(b"-0.34206331436655", b"-0.59206331436655")


@pytest.mark.parametrize("action", ["重新算", "再算一遍", "详细结果", "看语法", "重新分析", "/paper", "/check", "写报告"])
def test_filter_hold_survives_shortcuts(me, action):
    d, f = me
    prior(d, f)
    ask(d, f, BLOCK)
    f.outputs = ["sav_correlation"]
    ask(d, f, action)
    assert len(f.ran) == 1 and d.s.analysis_hold and not d.mine()
    assert "r(321)" not in last(d)


@pytest.mark.parametrize("word", ["把焦虑与社会支持的 Kendall 相关写入报告", "请把焦虑和社会支持的 Spearman 相关写进报告",
                                  "Export a report on the Spearman correlation between anxiety and social support"])
def test_export_with_different_intent_cannot_write_previous_method(me, word):
    d, f = me
    prior(d, f)
    ask(d, f, word)
    assert not d.mine() and not d.asked and len(f.ran) == 1 and d.s.analysis_hold


def test_background_export_does_not_displace_latest_question(me):
    d, f = me
    prior(d, f)
    restore(d)
    f.outputs = ["sav_ttest", "sav_correlation"]
    ask(d, f, T)
    ask(d, f, "/check")
    assert T in last(d)
    d.write()
    assert len(f.ran) == 3 and d.mine()
    d.check()
    assert T in last(d) and Q not in last(d) and "1.438" in last(d)


def test_legacy_plan_with_lost_method_cannot_be_exported(me):
    d, f = me
    prior(d, f)
    d.chat["plans"][0][0] = "焦虑和社会支持的 Spearman 相关"
    restore(d)
    with pytest.raises((DataError, plan.PlanError)):
        d.write()
    assert len(f.ran) == 1 and not d.mine()


def test_repeat_cannot_reorder_recent_syntax(me):
    d, f = me
    prior(d, f)
    f.outputs = ["sav_ttest", "sav_correlation"]
    ask(d, f, T)
    ask(d, f, Q)
    ask(d, f, "看语法")
    assert "CORRELATIONS" in last(d)
    assert len(d.chat["plans"]) == 2
    f.outputs = ["sav_ttest", "sav_correlation"]
    ask(d, f, "重新算")
    ask(d, f, "/check")
    assert Q in last(d) and T not in last(d)


def test_changed_result_for_identical_plan_requires_review(me):
    d, f = me
    prior(d, f)
    d.s.runner = lambda *_: changed()
    with pytest.raises(DataError):
        d.do(Q, PAIR)
    assert d.s.analysis_hold
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})


def test_resumed_report_and_paper_use_the_same_records(me):
    d, f = me
    prior(d, f)
    restore(d)
    d.s.runner = lambda *_: changed()
    try:
        d.write()
    except (DataError, plan.PlanError):
        assert not d.mine()
        return
    with ZipFile(d.mine()) as z:
        body = "".join(ET.fromstring(z.read("word/document.xml")).itertext())
    for cmd in (d.check, d.paper):
        cmd()
        assert ".59" in body and ".59" in last(d) and ".34" not in last(d)


def test_failed_retry_after_filter_cannot_publish_old_results(me):
    d, f = me
    prior(d, f)
    ask(d, f, BLOCK)
    f.outputs = ["sav_correlation"]
    ask(d, f, "用全样本比较男女焦虑，用 Welch，女生减男生")
    ask(d, f, "/paper")
    assert "r(321)" not in last(d)


def test_no_partial_report_after_obsolete_stored_plan(me):
    d, f = me
    prior(d, f)
    d.chat["plans"].append(["旧的分析", [{"method": "regression", "outcome": "S1", "predictors": ["gone"]}]])
    with pytest.raises((DataError, plan.PlanError)):
        d.write()
    assert not d.mine()


def test_agent_cannot_offer_a_conflicting_method(online):
    d, f, _ = online
    box = d.brain.box
    box.begin("请计算焦虑和社会支持的 Spearman 相关")
    _, bad = box.call("propose_plan", {"items": [{"question": Q, "why": "association", "steps": PAIR}]})
    assert bad and not box.wants and not d.s.plans and not f.ran
