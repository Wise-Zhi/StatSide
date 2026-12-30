"""Exercise the first reply and subsequent teaching with a scripted Harness."""
from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest

import test_desk
from test_agent import me  # noqa: F401
from test_desk import ask, my_files  # noqa: F401
from test_request_mismatch import QUESTIONS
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


def run(window, case, step, reply, output=None, after=None):
    d, f = window
    before = len(f.ran)
    f.outputs = [output or "sav_" + step["method"]]
    question = QUESTIONS[case]

    def script(box):
        d.hearing(reply + " More.")
        assert not d.saying
        result, bad = box.call("analyse", {"question": question, "steps": [deepcopy(step)]})
        assert not bad, result
        if after:
            after(box)
        d.hearing(reply + " More.")
        assert not d.saying
        return reply

    d.brain.script = [script]
    ask(d, f, question)
    assert len(f.ran) == before + 1 and d.log[-1][0] == "StatSide"
    if reply:
        assert all(reply not in frame for frame in f.seen)
    return "\n".join(d.log[-1][1])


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
    def replace_copy(box):
        box.results[0] = {"sentences": ["伪造的结果，p = .002。"], "people": {"age": 123}}

    first = run(window, "R0", R, "写作时建议删掉年龄。", after=replace_copy)
    assert "F(3, 315)" in first and "319" in first
    assert "伪造" not in first and "用了 123" not in first


@pytest.mark.parametrize("question,explanation,label", [
    ("怎么理解刚才的回归系数？", "系数描述控制其他变量后的关联。", "AI 解读"),
    ("Explain the regression coefficients.", "Hold the other predictors fixed.", "AI interpretation"),
    ("How do I interpret the regression coefficients?", "Hold the other predictors fixed.", "AI interpretation"),
])
def test_followup_is_separate_from_verified_sentences(window, question, explanation, label):
    d, f = window
    first = run(window, "R0", R, "请直接投稿。")
    assert explanation not in first

    def explain(box):
        # A real p-value attached to the wrong predictor is still a false claim.
        claim = "gender p = .022."
        d.hearing(claim + " More.")
        assert not d.saying
        return claim + "\n" + explanation

    d.brain.script = [explain]
    ask(d, f, question)
    answer = "\n".join(d.log[-1][1])
    assert label in answer and explanation in answer and "gender p" not in answer
    assert all("gender p" not in frame for frame in f.seen)
    assert len(f.ran) == 1 and len(d.brain.heard) == 2
    body = word(window)
    assert "F(3, 315)" in body and explanation not in body and label not in body


def test_explanation_with_an_explicit_run_is_a_new_task():
    from statside import intent
    assert intent.new_analysis("How do I interpret the coefficients? Run the regression with age too.")
    assert intent.new_analysis("Interpret the coefficients and rerun the regression with age too.")
    assert intent.new_analysis("请重新做回归，再解释系数。")


def test_no_action_tools_for_first_question_about_a_concept(window):
    d, f = window
    observed = []

    def explain(box):
        observed.append(box.explanation_only)
        return "系数描述其他预测变量不变时的关联。"

    d.brain.script = [explain]
    ask(d, f, "如何理解回归系数？")
    assert observed == [True] and not f.ran


def test_no_unsolicited_tutorial_on_a_routine_test(window):
    first = run(window, "T0", T, "检验已完成。")
    assert "t(321)" in first and "合并标准差" not in first
    assert "不能证明两组相同" in first and "Q5 缺失 3 份" in first
    assert "有效 323/326" in first and "用了 323 份" not in first


def test_real_welch_followup_explains_the_method_without_rerunning(window):
    d, f = window
    first = run(window, "T7", T, "")
    assert "t(319.663) = 1.438" in first and "女 − 男" in first
    explanation = "Welch 检验不要求两组的总体方差相等。"
    d.brain.script = [lambda box: explanation]
    ask(d, f, "为什么用 Welch？")
    assert explanation in d.log[-1][1] and "AI 解读" in d.log[-1][1]
    assert len(f.ran) == 1 and explanation not in word(window)


def test_no_streamed_estimate_before_the_action_is_known(window):
    d, f = window

    def pending(box):
        d.hearing("平均分是 1。还在处理")
        assert not d.saying
        return "请告诉我想了解哪个变量。"

    d.brain.script = [pending]
    ask(d, f, "讲讲这份数据")
    assert all("平均分是 1" not in frame for frame in f.seen)
    assert not f.ran


def test_empty_model_text_is_enough_after_local_verification(window):
    d, _ = window
    first = run(window, "R0", R, "")
    assert "F(3, 315)" in first and d._recent_result()["record_ref"] in first
    assert "不能证明因果" in first and "每个回归系数" not in first


def test_teaching_only_uses_the_latest_checked_result(window):
    d, f = window
    run(window, "T0", T, "")
    run(window, "R0", R, "")
    d.brain.script = [lambda box: "系数反映其他预测变量不变时的关联。"]
    ask(d, f, "怎么理解刚才的回归系数？")
    text = d.brain.heard[-1][1]
    assert "F(3, 315)" in text and "t(321)" not in text
    assert len(f.ran) == 2


def test_invalid_record_is_not_supplied_to_the_tutor(window):
    d, f = window
    run(window, "R0", R, "")
    d._recent_result()["result"]["steps"][0]["lines"][0] = "伪造的结论。"
    d.brain.script = [lambda box: "伪造的结论。"]
    ask(d, f, "解释一下刚才的回归结果。")
    assert len(d.brain.heard) == 1 and len(f.ran) == 1
    assert "伪造" not in str(d.log[-1])
