"""Exercise the first reply and subsequent teaching with a scripted Harness."""
from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest

import test_desk
from statside import lang
from test_desk import my_files  # noqa: F401
from test_request_mismatch import QUESTIONS
from test_reviewed_answers import cite, confirm_age_code, read_step, reply, verdict
from typed_fixture import typed  # noqa: F401
from test_untrusted_turns import A, R, T, offline, window, word  # noqa: F401


def descriptive_output(tmp_path, monkeypatch):
    """Select the recorded support row instead of the anxiety row for D3."""
    root = ET.parse(test_desk.REAL / "sav_descriptives.xml").getroot()
    auto = ET.parse(test_desk.REAL / "auto.xml")
    rows = root.find(".//{*}pivotTable[@subType='Descriptive Statistics']/{*}dimension")
    support = auto.find(".//{*}pivotTable[@subType='Descriptive Statistics']//{*}category[@varName='S2_score']")
    rows[:] = [rows.find("{*}category[@varName='age']"), support]
    (tmp_path / "d3.xml").write_bytes(ET.tostring(root, encoding="utf-8"))
    monkeypatch.setattr(test_desk, "REAL", tmp_path)
    return "d3"


def run(h, case, step, draft, output=None):
    """The proposal has no executable authority and no result prose of its own."""
    d, f = h.d, h.f
    before = len(f.ran)
    if "age" in step.get("predictors", []) + step.get("targets", []) and not d.setup["missing"]:
        confirm_age_code(h, h.patch, h.send)
    question = QUESTIONS[case]

    def propose(channel):
        d.hearing(draft + " More.")
        assert not d.saying
        result, bad = channel.call("propose_analysis", {
            "request_id": channel.request_id, "mode": "all", "steps": [deepcopy(step)],
        })
        assert not bad and result["recorded"] and result["executed"] is False, result
        d.hearing(draft + " More.")
        assert not d.saying
        return draft

    h.turn(question, propose)
    offer = d._scope_offer
    assert offer and offer.question == question and not offer.consumed
    assert len(f.ran) == before and d.s.analysis_hold and not d.s.plans
    f.outputs = [output or "sav_" + step["method"]]
    h.confirm(offer, allow=True)
    assert len(f.ran) == before + 1 and d.log[-1][0] == "StatSide"
    assert not d.s.analysis_hold and d._recent_result()
    if draft:
        assert all(draft not in frame for frame in f.seen)
    return "\n".join(d.log[-1][1])


def explain(h, question, explanation, *, chunks=()):
    """Cite one checked line and keep the explanation under the AI speaker."""
    d, f = h.d, h.f
    record = d._recent_result()
    before = len(f.ran)
    with h.patch.context() as mp:
        text, reviews, screens = reply(
            h, mp, question, explanation, lambda r: verdict(r, "explain", cite(record)),
            after=read_step(record), chunks=chunks,
        )
    review, = reviews
    source, = review["records"]
    assert source["record_ref"] == record["record_ref"]
    assert d.log[-2][0] == "StatSide" and d.log[-1][0] == "AI"
    evidence = "\n".join(d.log[-2][1])
    assert record["record_ref"] in evidence and record["result"]["steps"][0]["lines"][0] in evidence
    assert explanation not in evidence and text == explanation and len(f.ran) == before
    return evidence, screens


@pytest.mark.parametrize("case,step,reply,figures,lesson", [
    ("A0", A, "总体不显著，就不再做事后两两比较。", ("F(3, 319)", "F(3, 322)", "323", "326"), "总体检验比较各组均值"),
    ("R0", R, "年龄是唯一有影响的因素。", ("F(3, 315)", "β = −.33", "β = .08", "β = .12", "319"), "每个回归系数反映"),
])
def test_first_reply_uses_both_targets_or_all_predictors_without_a_lesson(window, case, step, reply, figures, lesson):
    first = run(window, case, step, reply)
    assert all(value in first for value in figures), first
    assert lesson not in first and reply not in first
    body = word(window)
    assert figures[0] in body and reply not in body and lesson not in body


def test_d3_distinguishes_missing_values_from_nonresponse(window, tmp_path, monkeypatch):
    step = {"method": "descriptives", "targets": ["gender", "age", "S2"]}
    reply = "有四个人没答年龄，社会支持处于中上水平。"
    first = run(window, "D3", step, reply, descriptive_output(tmp_path, monkeypatch))
    assert all(value in first for value in ("男 151", "女 175", "20.34", "322", "55.56", "326", "缺失")), first
    body = word(window)
    assert "55.56" in body
    assert all(x not in first + body for x in ("没答", "中上水平", "焦虑总分"))


def test_first_reply_does_not_trust_the_tool_copy(window):
    h = window
    first = run(h, "R0", R, "写作时建议删掉年龄。")
    record = h.d._recent_result()
    forged = "伪造的结果，p = .002。"

    def replace_copy(client):
        # A proposal returns no result. Tamper with the first model-visible read.
        step = read_step(record)(client)
        step["statements"][:] = [forged]
        step["sample"] = "用了 123 份"
        client.box.facts[-1] = forged

    text, reviews, _ = reply(h, h.patch, "核对刚才的回归结果。", forged,
                             lambda r: verdict(r, "quote", cite(record)), after=replace_copy)
    assert len(reviews) == 1 and len(h.f.ran) == 1
    assert "伪造" not in str(reviews[0]["records"])
    assert "F(3, 315)" in first and "319" in first
    assert record["result"]["steps"][0]["lines"][0] in text
    assert "伪造" not in first + text and "用了 123" not in first + text
    assert all("伪造" not in frame and "用了 123" not in frame for frame in h.f.seen)


@pytest.mark.parametrize("question,explanation,language", [
    ("怎么理解刚才的回归系数？", "系数描述控制其他变量后的关联。", "zh"),
    ("Explain the regression coefficients.", "Hold the other predictors fixed.", "en"),
    ("How do I interpret the regression coefficients?", "Hold the other predictors fixed.", "en"),
])
def test_followup_is_separate_from_verified_sentences(window, question, explanation, language):
    first = run(window, "R0", R, "请直接投稿。")
    assert explanation not in first
    lang.use(language)
    evidence, screens = explain(window, question, explanation, chunks=["gender p = .022. More."])
    assert ("引用记录" if language == "zh" else "Cited record") in evidence
    assert "gender p" not in evidence
    assert all("gender p" not in frame for frame in screens + window.f.seen)
    assert len(window.f.ran) == 1
    body = word(window)
    assert "F(3, 315)" in body and explanation not in body
    assert "AI 解读" not in body and "AI interpretation" not in body


def test_misattributed_number_cannot_be_attached_to_an_approved_explanation(window):
    h = window
    run(h, "R0", R, "")
    record = h.d._recent_result()
    # A real p-value attached to the wrong predictor is still a false claim.
    draft = "gender p = .022.\n系数描述控制其他变量后的关联。"
    text, reviews, screens = reply(h, h.patch, "怎么理解刚才的回归系数？", draft,
                                   lambda r: verdict(r, "explain", cite(record)),
                                   chunks=[draft], after=read_step(record))
    assert len(reviews) == 1 and reviews[0]["draft"] == draft
    assert "gender p" not in text and all("gender p" not in frame for frame in screens + h.f.seen)
    assert h.d.s.analysis_hold and len(h.f.ran) == 1


def test_explanation_with_an_explicit_run_is_a_new_task():
    from statside import intent
    assert intent.new_analysis("How do I interpret the coefficients? Run the regression with age too.")
    assert intent.new_analysis("Interpret the coefficients and rerun the regression with age too.")
    assert intent.new_analysis("请重新做回归，再解释系数。")


@pytest.mark.parametrize("question", [
    "How do I interpret the coefficients? Run the regression with age too.",
    "Interpret the coefficients and rerun the regression with age too.",
    "请重新做回归，再解释系数。",
])
def test_mixed_followup_requires_a_new_confirmed_proposal(window, question):
    h = window
    run(h, "R0", R, "")
    before = h.d._recent_result()["record_ref"]
    offer = h.propose(question, {"mode": "all", "steps": [R]})
    assert len(h.f.ran) == 1 and not h.answer_reviews
    h.f.outputs = ["sav_regression"]
    h.confirm(offer, allow=True)
    assert len(h.f.ran) == 2 and h.d._recent_result()["record_ref"] != before


def test_no_action_tools_for_first_question_about_a_concept(window):
    h = window
    prose = "系数描述其他预测变量不变时的关联。"

    def inspect(client):
        # A new turn may propose work, but it cannot run or save anything directly.
        tools = {tool["name"] for tool in client.channel.tools}
        assert not tools.intersection({"analyse", "write_report", "save_report"})
        assert not client.box.wants and not client.box.seen_results

    text, reviews, _ = reply(h, h.patch, "如何理解回归系数？", prose,
                             lambda r: verdict(r, "teaching"), before=inspect)
    review, = reviews
    assert not review["records"] and not review["inspections"]
    assert prose in text and "非本次实算结果" in text
    assert not h.f.ran and not h.d.s.plans and not h.d.s.done and not h.d._scope_offer
    assert not h.d.asked and not h.d.agreed and not h.d.pending


def test_unrequested_action_on_a_concept_question_cannot_run(window):
    h = window
    offer = h.propose("如何理解回归系数？", {"mode": "all", "steps": [R]})
    h.confirm(offer, allow=False)
    assert not h.f.ran and not h.d.s.plans and not h.d.s.done and not h.d._scope_offer


def test_no_unsolicited_tutorial_on_a_routine_test(window):
    first = run(window, "T0", T, "检验已完成。")
    assert "t(321)" in first and "合并标准差" not in first
    assert "有效 323/326" in first and "用了 323 份" not in first
    assert window.d.s.ds.frame["Q5"].isna().sum() == 3
    assert "Q5 缺失 3 份" in first
    assert window.d._recent_result()["result"]["steps"][0]["sample_audit"]["item_missing"] == {"Q5": 3}
    # An interpretation belongs in a separately reviewed AI reply. Do not add a
    # stock lesson to every SPSS receipt.
    explanation = "没有发现显著差异不能证明两组相同。"
    evidence, _ = explain(window, "不显著就说明两组相同吗？", explanation)
    assert "不能证明两组相同" in window.d.log[-1][1][0] and "t(321)" in evidence
    assert len(window.f.ran) == 1


def test_real_welch_followup_explains_the_method_without_rerunning(window):
    first = run(window, "T7", T | {"row": "welch", "order": [2, 1]}, "")
    assert "t(319.663) = 1.438" in first and "女 − 男" in first
    explanation = "Welch 检验不要求两组的总体方差相等。"
    evidence, _ = explain(window, "为什么用 Welch？", explanation)
    assert "t(319.663) = 1.438" in evidence
    body = word(window)
    assert len(window.f.ran) == 1 and body and explanation not in body


def test_no_streamed_estimate_before_the_action_is_known(window):
    h = window

    def pending(channel):
        h.d.hearing("平均分是 1。还在处理")
        assert not h.d.saying
        return "请告诉我想了解哪个变量。"

    h.turn("讲讲这份数据", pending)
    assert all("平均分是 1" not in frame for frame in h.f.seen)
    assert not h.f.ran


def test_empty_model_text_is_enough_after_local_verification(window):
    d = window.d
    first = run(window, "R0", R, "")
    assert "F(3, 315)" in first and d._recent_result()["record_ref"] in first
    assert "不能证明因果" in first and "每个回归系数" not in first


def test_teaching_only_uses_the_latest_checked_result(window):
    h = window
    confirm_age_code(h, h.patch, h.send)
    run(h, "T0", T, "")
    run(h, "R0", R, "")
    evidence, _ = explain(h, "怎么理解刚才的回归系数？", "系数反映其他预测变量不变时的关联。")
    assert "F(3, 315)" in evidence and "t(321)" not in evidence
    assert len(h.f.ran) == 2


def test_invalid_record_is_not_supplied_to_the_tutor(window):
    h = window
    run(h, "R0", R, "")
    record = h.d._recent_result()
    record["result"]["steps"][0]["lines"][0] = "伪造的结论。"

    def explain_invalid(channel):
        for name, args in (("list_results", {}), ("read_result", {"record_ref": record["record_ref"]})):
            data, bad = channel.call(name, args)
            assert bad and "error" in data and "伪造" not in str(data)
        assert not channel.box.seen_results
        return "无法核对该记录。"

    h.turn("解释一下刚才的回归结果。", explain_invalid)
    assert "伪造" not in h.inputs[-1] and "伪造" not in str(h.answer_reviews)
    assert all(not r["records"] for r in h.answer_reviews)
    assert all("伪造" not in frame for frame in h.f.seen)
    assert len(h.f.ran) == 1 and "伪造" not in str(h.d.log[-1])
