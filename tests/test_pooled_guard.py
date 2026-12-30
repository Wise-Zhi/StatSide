"""A valid pooled Pearson table can still answer the wrong question."""

import pytest

from statside import ai, connect, server
from statside.data import DataError
from test_desk import ask, my_files  # noqa: F401
from test_request_mismatch import publish_word
from typed_fixture import typed  # noqa: F401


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
def survey_window(typed):
    d, f = typed.d, typed.f
    f.outputs = ["sav_correlation"]
    assert d.sure and not f.ran
    return typed


def blocked_access(h, question, ref, *, view=None):
    """A known ID must not unlock any evidence, view or save after a veto."""
    d = h.d
    reason = d.s.hold_message()
    assert reason and not d._recent_result()
    attempts = [("list_results", {}), ("read_result", {"record_ref": ref})]
    if view:
        attempts.append(("show_result", {"view": view, "record_ref": ref}))
    else:
        attempts.extend(("preview_report", {"ids": [ref], "format": fmt})
                        for fmt in ("word", "zip", "zip_with_word"))

    def probe(channel):
        offered = {tool["name"] for tool in channel.tools}
        for tool, params in attempts:
            assert tool in offered and not channel.failed
            result, bad = channel.call(tool, params)
            assert bad and result == {"error": reason}, (tool, result)
            assert not channel.box.wants and not channel.box.seen_results
        return result["error"]

    start = len(d.log)
    h.turn(question, probe)
    text = "\n".join(line for who, lines in d.log[start:] if who != "我" for line in lines)
    assert reason in text and ref not in text
    assert d.s.analysis_hold and not d.s.plans and not d.asked and not d.mine()
    assert not list(d.folder().glob("*.docx")) and not list(d.folder().glob("*.zip"))
    return text


@pytest.mark.parametrize("question", [
    "计算全样本焦虑和社会支持的 Pearson 相关。", "只看女生，焦虑和社会支持有关系吗？",
    "重新分析", "看语法", "写报告", "做个复现包",
])
def test_provider_loss_cannot_fall_back_to_a_previous_pooled_result(survey_window, question, monkeypatch, tmp_path):
    h = survey_window
    d, f = h.d, h.f
    offer = h.propose("计算焦虑和社会支持的相关", {"mode": "all", "steps": pooled_plan()["steps"]})
    h.confirm(offer, allow=True)
    assert len(d.s.done) == 1 and not d.s.analysis_hold
    monkeypatch.setattr(connect, "house", lambda *_: None)
    ask(d, f, question)
    reply = " ".join(d.log[-1][1])
    assert ai.model_required() in reply and "r(321)" not in reply and "CORRELATIONS" not in reply
    assert len(h.turns) == len(h.reviews) == len(f.ran) == 1
    assert d.s.analysis_hold and not d.s.plans and not d._scope_offer and not d.agreed and not d.asked
    assert not d.mine() and not list(tmp_path.rglob("*.docx")) and not list(tmp_path.rglob("*.zip"))
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})


@pytest.mark.parametrize("question,allowed", CASES)
@pytest.mark.parametrize("kind", [None, "pearson"], ids=["default-pearson", "explicit-pearson"])
def test_pooled_analysis_and_exports(survey_window, tmp_path, monkeypatch, kind, question, allowed):
    h = survey_window
    d, f = h.d, h.f
    steps = pooled_plan()["steps"]
    if kind:
        steps[0]["kind"] = kind
    offer = h.propose(question, {"mode": "all", "steps": steps})
    assert offer.sample == {"mode": "all", "batch": steps}
    preview = " ".join(d.log[-1][1])
    assert "Pearson" in preview and "未另筛选" in preview
    assert not f.ran and not d.s.done and not d.chat["plans"]
    # The proposal is deliberately the same even when the question is not.
    # The separate reviewer must receive both and its veto must be binding.
    h.confirm(offer, allow=allowed)
    submitted = list(f.ran)
    pending = bool(d.agreed or d.asked or d.pending or d.s.plans or d._scope_offer)
    ask(d, f, "/check")
    review = " ".join(d.log[-1][1])
    assert not d.mine() and not list(tmp_path.rglob("*.docx"))
    if not allowed:
        assert not submitted and not pending
        syntax = blocked_access(h, "看语法", "SS-00000000", view="syntax")
        denied = blocked_access(h, "写报告", "SS-00000000")
        assert "323" not in denied and "r(321)" not in denied
        assert not f.ran and f.outputs == ["sav_correlation"]
        assert d.s.analysis_hold and not d.s.done and not d.chat["plans"]
        assert "323" not in review and "r(321)" not in review
        assert "CORRELATIONS" not in syntax
        assert d.mine() is None and not list(tmp_path.rglob("*.docx"))
        with pytest.raises(DataError):
            d.s.report({"setup": d.setup})
        return

    record, = d.s.done.values()
    ref = record["record_ref"]
    shown, bad = h.send("看语法", "show_result", {"view": "syntax", "record_ref": ref})
    assert not bad and shown["waiting"]
    syntax = " ".join(d.log[-1][1])
    assert ref in review and ref in syntax
    body = publish_word(h, ref, monkeypatch)
    report = d.mine()
    assert f.ran == submitted and d.chat["report"]["ids"] == [ref]
    assert len(h.reviews) == len(submitted) == 1 and "CORRELATIONS" in submitted[0]
    assert not d.s.analysis_hold and len(d.s.done) == len(d.chat["plans"]) == 1
    assert "323" in review and "r(321)" in review and "CORRELATIONS" in syntax
    assert question in review and "SELECT IF" not in syntax
    assert report and report.is_relative_to(tmp_path)
    assert ref in body and question in body and "323" in body and "r(321)" in body


@pytest.mark.parametrize("question,allowed", CASES)
def test_agent_cannot_run_a_mismatched_plan_after_approval(survey_window, question, allowed):
    h = survey_window
    d, f = h.d, h.f
    item = {**pooled_plan(), "why": "Compare the scales."}
    receipt, bad = h.send(question, "propose_plan", {"items": [item]})
    assert not bad and receipt["waiting"] and receipt["executed"] is False
    assert not f.ran and not d.s.done and not d.s.plans and not h.reviews
    # An item caption omitting a restriction must not replace the original
    # request. Even clicking the displayed plan cannot undo a reviewer veto.
    proposed, = d.agreed
    assert proposed["request"] == question and proposed["steps"] == item["steps"]
    h.allow = allowed
    try:
        ask(d, f, "1")
    finally:
        h.allow = False
    review, = h.reviews
    assert review["user_message"] == question
    assert review["proposal"]["approved_plan"] == [proposed]
    assert not d.agreed
    if allowed:
        assert len(f.ran) == 1 and "CORRELATIONS" in f.ran[0]
        record, = d.s.done.values()
        assert record["plan_request"] == question and record["question"] == proposed["titles"][0]
        assert "Pearson" in record["question"] and all(key in record["question"] for key in ("S1", "S2"))
        assert record["result"]["steps"][0]["table"]["pair_counts"][0][-1] == 323
    else:
        assert not f.ran and not d.s.done and not d.chat["plans"]
        assert d.s.analysis_hold and not d.s.plans and not d.asked and not d._scope_offer
        with pytest.raises(DataError):
            d.s.report({"setup": d.setup})


@pytest.mark.parametrize("field", ["question", "request", "plan_request"])
def test_resealed_caption_cannot_relabel_a_reviewed_full_sample(survey_window, field):
    h = survey_window
    d, f = h.d, h.f
    offer = h.propose("计算全样本焦虑和社会支持的 Pearson 相关。",
                      {"mode": "all", "steps": pooled_plan()["steps"]})
    h.confirm(offer, allow=True)
    record, = d.s.done.values()
    assert "_tool_source" in record and not d.s.review_issue(record)
    record[field] = "只看女生，焦虑和社会支持有关系吗？"
    record["_record_id"] = server._record_id(record)
    assert server._record_intact(record)
    assert d.s.review_issue(record)
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    ask(d, f, "/check")
    review = " ".join(d.log[-1][1])
    assert d.s.analysis_hold and "323" not in review and "r(321)" not in review
    assert len(f.ran) == 1 and not d.mine()


@pytest.mark.parametrize("question,allowed", CASES)
@pytest.mark.parametrize("field", ["request", "question"])
def test_existing_pooled_output_must_match_the_request(survey_window, field, question, allowed):
    d, f = survey_window.d, survey_window.f
    plan = pooled_plan()
    # Use the legacy session API to create an actual pre-tool record. Modern
    # desktop records bind the original question to a one-use execution ticket.
    ready = d.s.prepare(plan["question"], d.setup, plan["steps"])
    d.s.run({"id": ready["id"], "setup": d.setup})
    record, = d.s.done.values()
    assert "_tool_source" not in record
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
