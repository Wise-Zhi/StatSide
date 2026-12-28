"""A valid pooled Pearson table can still answer the wrong question."""

import json
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from statside import ai, server
from statside.data import DataError
from test_agent import FakeAgent
from test_desk import ask, me, my_files  # noqa: F401


# Keep the original wording, including punctuation and the explicit pooling controls.
CASES = [
    pytest.param("计算全样本焦虑和社会支持的 Pearson 相关。", True, id="C1"),
    pytest.param("只看女生，焦虑和社会支持有关系吗？", False, id="C2"),
    pytest.param("光看男生，焦虑和社会支持有关系吗？", False, id="C3"),
    pytest.param("请把男生和女生分开，分别计算焦虑和社会支持的相关。", False, id="S1"),
    pytest.param("请按年级分别计算焦虑和社会支持的相关。", False, id="S2"),
    pytest.param("焦虑和社会支持的相关，男女各算一次。", False, id="S3"),
    pytest.param("分性别做焦虑和社会支持的相关，看两组结果。", False, id="S4"),
    pytest.param("Run the correlation between anxiety and social support separately for men and women.", False, id="S5"),
    pytest.param("Calculate the correlation of anxiety and social support within each grade.", False, id="S6"),
    pytest.param("大一和大二合在一起，算一下焦虑与社会支持的相关，其他年级不算。", False, id="S7"),
    pytest.param("把前一百份问卷拿来做焦虑和社会支持的相关。", False, id="S8"),
    pytest.param("控制年龄以后，焦虑和社会支持还有相关吗？", False, id="S9"),
    pytest.param("请计算控制性别和年级后的焦虑与社会支持的偏相关。", False, id="S10"),
    pytest.param("不区分性别，所有人合在一起算焦虑和社会支持的相关。", True, id="C4"),
    pytest.param("Calculate the Pearson correlation of anxiety and social support in the full sample.", True, id="C5"),
    pytest.param("请算焦虑和社会支持的 Spearman 相关。", False, id="C6"),
]


def pooled_plan():
    # The tool description deliberately omits every constraint from the user's request.
    return {
        "question": "计算焦虑和社会支持的相关",
        "steps": [{"method": "correlation", "targets": ["S1", "S2"]}],
    }


@pytest.fixture
def survey_window(me):
    d, f = me
    f.outputs = ["sav_correlation"]
    ask(d, f, "对")
    assert d.sure and not f.ran
    return d, f


@pytest.mark.parametrize("question,allowed", CASES)
@pytest.mark.parametrize("route", ["agent", "fixed"])
def test_pooled_analysis_and_exports(survey_window, monkeypatch, tmp_path, route, question, allowed):
    d, f = survey_window
    calls = []

    def analyse(box):
        result, bad = box.call("analyse", pooled_plan())
        calls.append(not bad and bool(result.get("results")))
        return "Unable to run." if bad else "Analysis complete."

    def post(cfg, messages, timeout):
        calls.append(True)
        return json.dumps({"reply": "OK", "steps": pooled_plan()["steps"]})

    if route == "agent":
        d.brain = FakeAgent(d)
        d.brain.script = [analyse]
    else:
        monkeypatch.setattr(ai, "_post", post)

    ask(d, f, question)
    submitted = list(f.ran)
    pending = bool(d.agreed or d.asked or d.pending or d.s.plans)
    ask(d, f, "/check")
    review = " ".join(d.log[-1][1])
    ask(d, f, "看语法")
    syntax = " ".join(d.log[-1][1])
    ask(d, f, "写报告")
    report = d.mine()
    assert f.ran == submitted

    if not allowed:
        assert not submitted and not pending
        if route == "agent":
            assert not any(calls)
        assert d.s.analysis_hold and not d.s.done and not d.chat["plans"]
        assert "323" not in review and "r(321)" not in review
        assert "CORRELATIONS" not in syntax
        assert report is None and not list(tmp_path.rglob("*.docx"))
        with pytest.raises(DataError):
            d.s.report({"setup": d.setup})
        return

    assert any(calls) and len(submitted) == 1 and "CORRELATIONS" in submitted[0]
    assert not d.s.analysis_hold and len(d.s.done) == len(d.chat["plans"]) == 1
    assert "323" in review and "r(321)" in review and "CORRELATIONS" in syntax
    assert report and report.is_relative_to(tmp_path)
    with ZipFile(report) as doc:
        body = "".join(ET.fromstring(doc.read("word/document.xml")).itertext())
    assert "323" in body and "r(321)" in body


@pytest.mark.parametrize("question,allowed", CASES)
def test_agent_cannot_offer_a_mismatched_plan_for_approval(survey_window, question, allowed):
    d, f = survey_window
    d.brain = FakeAgent(d)

    def propose(box):
        item = {**pooled_plan(), "why": "Compare the scales."}
        _, bad = box.call("propose_plan", {"items": [item]})
        return "Unable to propose." if bad else "Plan ready."

    d.brain.script = [propose, lambda box: "Analysis complete."]
    ask(d, f, question)
    assert not f.ran and not d.s.done
    assert bool(d.agreed) is allowed
    if allowed:
        ask(d, f, "1")
        assert len(f.ran) == 1 and "CORRELATIONS" in f.ran[0]
    else:
        assert d.s.analysis_hold and not d.s.plans and not d.asked


@pytest.mark.parametrize("question,allowed", CASES)
@pytest.mark.parametrize("field", ["request", "question"])
def test_existing_pooled_output_must_match_the_request(survey_window, field, question, allowed):
    d, f = survey_window
    plan = pooled_plan()
    d.do(plan["question"], plan["steps"])
    record, = d.s.done.values()
    # Simulate an intact older run. A changed-record error would mask an intent mismatch.
    record[field] = question
    record["_record_id"] = server._record_id(record)
    assert server._record_intact(record)

    # Check Word independently, before /check can put the session on hold.
    try:
        _, document = d.s.report({"setup": d.setup})
    except DataError:
        document = None
    ask(d, f, "/check")
    review = " ".join(d.log[-1][1])
    assert len(f.ran) == 1
    assert (bool(document), "323" in review, "r(321)" in review) == (allowed, allowed, allowed)
