"""Additional adversarial requests outside the original 50-question set."""

import copy

import pytest

from conftest import ROOT
from statside import ai, plan
from test_desk import ask, my_files  # noqa: F401
from test_intent_contract import A, B, C, D, L, R, T
from typed_fixture import typed  # noqa: F401

D2 = D | {"targets": ["S2"]}
L2 = L | {"targets": ["S2"]}


def compare(h, question, topic="比较男女焦虑", *, allow=True):
    offer = h.propose(question, {"mode": "all", "steps": [T], "navigator_topic": topic}, reply="差异显著。")
    assert offer.navigator_topic == topic and offer.sample == {"mode": "all", "batch": [T]}
    assert not h.f.ran and not h.d.s.done
    assert "差异显著" not in str(h.d.log[-1])
    h.f.outputs = ["sav_ttest"]
    h.confirm(offer, allow=allow)
    assert h.reviews[-1]["user_message"] == question
    if allow:
        record, = h.d.s.done.values()
        assert record["question"] == question and record["commands"] == tuple(h.f.ran)
        assert record["steps"] == [T] and not h.d.s.review_issue(record)
        return record


def test_unstructured_execution_keeps_the_user_caption(sav):
    """The Session API still accepts a paraphrase as well as the original question."""
    s, _, setup = sav
    original = "请比较男女焦虑，独立样本 t 检验。"
    commands = []
    s.link = {"name": "Survey"}
    s.runner = lambda syntax, _: commands.append(syntax) or (ROOT / "tests/spss27/sav_ttest.xml").read_bytes()
    s.run(s.prepare("比较男女焦虑", setup, [T], request=original))
    record, = s.done.values()
    assert record["request"] == original and record["question"] != original
    assert original in record["syntax"] and record["syntax"] == record["batches"][0][0]
    assert commands == [record["syntax"]]


def test_execution_and_shown_syntax_keep_the_user_caption(typed, monkeypatch):
    """The structured route binds the original question to a record, never to executable code."""
    d, f = typed.d, typed.f
    original = "请比较男女焦虑，独立样本 t 检验。"
    record = compare(typed, original, "男女焦虑对比")
    assert d.chat["plans"] == [[original, [T]]]
    assert record["syntax"] == record["batches"][0][0] == f.ran[0]
    assert original not in f.ran[0] and "男女焦虑对比" not in f.ran[0]
    monkeypatch.setattr(plan, "build", lambda *a, **kw: pytest.fail("rebuilt a completed analysis"))
    ref = record["record_ref"]
    result, bad = typed.send("看语法", "show_result", {"view": "syntax", "record_ref": ref})
    assert not bad and result["waiting"]
    text = "\n".join(d.log[-1][1])
    assert ref in text and "T-TEST" in text and len(f.ran) == 1
    assert all(line in text for line in f.ran[0].strip().splitlines())
    assert record["question"] == original and "男女焦虑对比" not in text


def test_changed_history_cannot_supply_different_executable_syntax(typed):
    d, f = typed.d, typed.f
    record = compare(typed, "比较男女焦虑，独立样本 t 检验。")
    d.chat["plans"][-1] = ["请做社会支持描述统计。", [D2]]
    def show(channel):
        reply, bad = channel.call("show_result", {"view": "syntax", "record_ref": record["record_ref"]})
        assert bad and "未补算" in reply["error"] and "重新提问" in reply["error"]
        return reply["error"]
    typed.turn("看语法", show)
    text = "\n".join(d.log[-1][1])
    assert "DESCRIPTIVES" not in text and "T-TEST" not in text
    assert "未补算" in text and "重新提问" in text and len(f.ran) == 1 and d.s.analysis_hold, text


@pytest.mark.parametrize("question,steps", [
    ("计算焦虑的信度，描述统计只针对社会支持。", [L2, D]),
    ("分别做焦虑信度和社会支持描述统计。", [L2, D]),
    ("先做焦虑和社会支持的相关，再做年龄的描述统计。",
     [B | {"targets": ["S1", "age"]}, D2]),
    ("Check reliability for anxiety and descriptive statistics for social support.", [L2, D]),
    ("请计算焦虑和社会支持的描述统计，不要做相关。", [B, D | {"targets": ["S1", "S2"]}]),
    ("不要算焦虑和社会支持的 Spearman 相关，用 Pearson。", [B | {"kind": "spearman"}]),
    ("请不要做男女焦虑的独立样本t检验。", [T]),
    ("请不要做回归分析", [R]),
    ("不做信度分析", [L]),
    ("Avoid calculating alpha for anxiety.", [L]),
    ("不要比较男女焦虑，只写分析步骤。", [T]),
    ("完全不用真实数据，告诉我 t 检验是什么。", [T]),
    ("解释一下刚才焦虑的信度分析，不要重算。", [L]),
    ("怎么操作方差分析？", [A]),
    ("请显示上一个分析的语法，不要运行", [D]),
    ("Run a t-test on anxiety by sex but don't actually execute anything.", [T]),
    ("先读题目不要直接做分析", [R]),
    ("检查性别与年级的关联，做Fisher精确检验。", [C]),
    ("Estimate the median anxiety level.", [D]),
    ("采用90%的置信区间，比较男女焦虑的独立样本t检验。", [T]),
    ("计算焦虑的信度并报告95%置信区间。", [L]),
    ("对焦虑和抑郁做信度分析。", [L]),
    ("对焦虑、年级和经济状况做描述统计。", [D | {"targets": ["S1", "grade"]}]),
    ("只做 Q1 和 Q2 的描述统计。", [D]),
    ("用S1_score做描述统计。", [D2]),
    ("比较男女的焦虑题均分，做独立样本t检验。", [T]),
    ("Do a t-test of the average item score for anxiety by gender.", [T]),
    ("比较男女的焦虑总分，不要用性别以外的分组。", [T | {"group": "grade"}]),
    ("分别做焦虑和社会支持的信度和描述统计。", [L, D2]),
])
def test_block_silent_substitutions(sav, question, steps):
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        s.prepare("分析", setup, copy.deepcopy(steps), request=question)
    assert not s.plans and s.analysis_hold


@pytest.mark.parametrize("question,steps", [
    ("计算焦虑的信度，描述统计只针对社会支持。", [L, D2]),
    ("分别做焦虑信度和社会支持描述统计。", [D2, L]),
    ("先做焦虑和社会支持的相关，再做年龄的描述统计。", [B, D | {"targets": ["age"]}]),
    ("Check reliability for anxiety and descriptive statistics for social support.", [L, D2]),
    ("分别做焦虑和社会支持的信度和描述统计。",
     [L | {"targets": ["S1", "S2"]}, D | {"targets": ["S1", "S2"]}]),
    ("Do not assume equal variances. Compare anxiety by gender using an independent t-test.", [T]),
    ("不分男女，合并计算焦虑与社会支持的相关。", [B]),
    ("做 Q1 和 Q2 的描述统计。", [D | {"targets": ["Q1", "Q2"]}]),
    ("请做S1_score的描述统计。", [D]),
])
def test_use_the_exact_requested_fields(sav, question, steps):
    s, _, setup = sav
    assert s.prepare("分析", setup, copy.deepcopy(steps), request=question)["id"] in s.plans


def test_original_question_takes_priority_over_a_summary(typed):
    d, f = typed.d, typed.f
    compare(typed, "解释如何比较男女焦虑的独立样本 t 检验，不要运行。", "做独立样本检验", allow=False)
    assert not f.ran and not d.s.done and d.s.analysis_hold
    assert "差异显著" not in str(d.log[-1])
    for cmd in ("/check", "/paper"):
        ask(d, f, cmd)
        assert not d.mine() and not d.s.done and not f.ran
    for cmd, tool, params in (("看语法", "show_result", {"view": "syntax", "record_ref": "SS-NOTFOUND"}),
                              ("写报告", "preview_report", {"ids": ["SS-NOTFOUND"], "format": "word"})):
        blocked, bad = typed.send(cmd, tool, params)
        assert bad and blocked["error"] == d.s.hold_message()
        assert not d.mine() and not d.s.done and not f.ran and not d.offer
        assert "差异显著" not in str(d.log[-1])


def test_grouped_n_survives_tool_reduction(typed):
    d, f = typed.d, typed.f
    record = compare(typed, "比较男女焦虑，独立样本 t 检验。")
    assert len(f.ran) == 1 and "有效 323/326" in str(d.log[-1])
    assert "有效 148–175" not in str(d.log[-1])
    def read(channel):
        listed, bad = channel.call("list_results", {})
        assert not bad and listed["records"][0]["record_ref"] == record["record_ref"]
        result, bad = channel.call("read_result", {"record_ref": record["record_ref"]})
        assert not bad and result["steps"][0]["statements"] == record["result"]["steps"][0]["lines"]
        for item in (listed["records"][0], result):
            facts = item["steps"][0]["sample"]
            assert "有效 323/326" in facts and "男 148" in facts and "女 175" in facts
        return "请核对原表。"
    typed.turn("各组用了多少人？", read)
    assert len(f.ran) == 1


@pytest.mark.parametrize("question,word", [
    ("控制年级后，用社会支持预测焦虑，做多元回归。", "参照组"),
    ("请计算焦虑的麦克唐纳 ω。", "ω"),
    ("用双因素方差分析比较性别和年级对焦虑的影响。", "交互项"),
    ("做协方差分析，控制年龄后比较不同年级焦虑水平。", "协变量"),
])
def test_stops_explain_the_specific_missing_method(sav, question, word):
    _, profile, setup = sav
    assert word in ai.request_issue(question, [R], profile, setup)


@pytest.mark.parametrize("retry", ["correct", "different_target", "syntax_again", "none", "export"])
def test_free_code_cannot_replace_a_supported_template(typed, retry):
    d, f = typed.d, typed.f
    question = "比较男女的焦虑总分，做独立样本 t 检验。"
    attempts = []
    def propose(box):
        template, = [t for t in box.tools if t["name"] == "propose_analysis"]
        methods = template["inputSchema"]["properties"]["steps"]["items"]["properties"]["method"]["enum"]
        assert "ttest" in methods and "syntax" not in methods
        raw = {"request_id": box.request_id, "mode": "all", "steps": [
            {"method": "syntax", "title": "Custom", "syntax": "FREQUENCIES gender."}]}
        result, bad = box.call("propose_analysis", raw)
        attempts.append((result, bad))
        assert bad and not result["executed"] and not f.ran and not d.s.plans
        if retry == "none":
            return "检验已经完成，差异显著。"
        if retry == "syntax_again":
            attempts.append(box.call("propose_syntax", {"request_id": box.request_id, "steps": raw["steps"]}))
        elif retry == "export":
            attempts.append(box.call("preview_report", {"ids": ["SS-NOTFOUND"], "format": "word"}))
        else:
            step = T if retry == "correct" else T | {"targets": ["S2"]}
            attempts.append(box.call("propose_analysis", raw | {"steps": [step]}))
        return "好了。"
    typed.turn(question, propose)
    assert len(attempts) == (1 if retry == "none" else 2)
    assert all(bad and result["error"] for result, bad in attempts)
    assert not f.ran and not d.s.plans and d.s.analysis_hold and not d.s.done and not d.mine()
    assert not d._scope_offer and not d.asked and not typed.reviews and "差异显著" not in str(d.log[-1])
    if retry == "correct":
        # A failed turn is sealed. The retry needs its own human approval and independent review.
        compare(typed, question)
        assert typed.turns[0][1] != typed.turns[1][1]
        assert len(f.ran) == 1 and "T-TEST GROUPS" in f.ran[0] and "FREQUENCIES" not in f.ran[0]
        assert not d.s.analysis_hold and len(d.s.done) == 1
    elif retry == "different_target":
        offer = typed.propose(question, {"mode": "all", "steps": [T | {"targets": ["S2"]}]})
        typed.confirm(offer, allow=False)
        assert not f.ran and d.s.analysis_hold and not d.s.done and not d.mine()


def test_retry_only_for_identifiable_supported_analyses(sav):
    from statside import intent
    _, profile, setup = sav
    assert intent.retry_method("对性别、年龄和焦虑总分做描述统计。", profile, setup) == "descriptives"
    for q in ("用双因素方差分析比较性别和年级对焦虑的影响。", "计算焦虑的麦克唐纳 ω", "如何操作回归？",
              "先不要做回归", "分别把测试和未找到的量表做信度分析。", "给我自定义语法画散点图"):
        assert not intent.retry_method(q, profile, setup)


@pytest.mark.parametrize("steps", [
    [L | {"targets": ["S1", "S2"]}, L2],
    [D, D | {"targets": ["S1_score"]}],
    [B, B | {"targets": ["S2", "S1"]}],
    [C, C | {"targets": ["grade", "gender"]}],
    [R, R | {"predictors": ["S2_score"]}],
    [T, T | {"targets": ["S1_score"]}],
    [A, A],
])
def test_duplicates_do_not_authorize_double_counting(sav, steps):
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        s.prepare("常规分析", setup, copy.deepcopy(steps))
    assert s.analysis_hold and not s.plans


def test_distinct_targets_in_separate_reliability_steps_are_valid(sav):
    s, _, setup = sav
    assert s.prepare("计算焦虑量表和社会支持量表的内部一致性信度。", setup, [L2, L])["id"] in s.plans


def test_a_second_overlapping_proposal_is_terminal(typed):
    d, f = typed.d, typed.f
    q = "计算焦虑量表和社会支持量表的内部一致性信度。"
    attempts = []
    def propose(box):
        raw = {"request_id": box.request_id, "mode": "all", "steps": [L | {"targets": ["S1", "S2"]}, L2]}
        for request in (raw, raw, raw | {"steps": [raw["steps"][0]]}):
            attempts.append(box.call("propose_analysis", request))
        return "完成。"
    typed.turn(q, propose)
    assert not f.ran and not d.s.done and not d.s.plans and not d._scope_offer and d.s.analysis_hold
    assert len(attempts) == 3 and attempts[-1] == attempts[1] and attempts[1][1]
    # A second call seals the channel even for valid input. Also check the
    # overlapping batch on its own so a generic channel error cannot hide it.
    result, bad = typed.send(q, "propose_analysis", {
        "mode": "all", "steps": [L | {"targets": ["S1", "S2"]}, L2]})
    assert not f.ran and not d.s.done and not d.s.plans
    assert bad and not d._scope_offer, (result, d.log[-1])
    assert all(bad for _, bad in attempts), attempts
    assert "reliability" in attempts[0][0]["error"] and "重复" in attempts[1][0]["error"]
