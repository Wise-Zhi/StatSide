"""Additional adversarial requests outside the original 50-question set."""

import copy

import pytest

from statside import ai, plan, sample_audit
from test_agent import me  # noqa: F401
from test_desk import ask, my_files  # noqa: F401
from test_intent_contract import A, B, C, D, L, R, T

D2 = D | {"targets": ["S2"]}
L2 = L | {"targets": ["S2"]}


def test_execution_and_shown_syntax_keep_the_user_caption(me, monkeypatch):
    """An agent's paraphrase is not the original research question."""
    d, f, _ = me
    ask(d, f, "不用")
    ask(d, f, "对")
    original = "请比较男女焦虑，独立样本 t 检验。"
    f.outputs = ["sav_ttest"]

    def run(box):
        _, bad = box.call("analyse", {"question": "比较男女焦虑", "steps": [T]})
        assert not bad
        return "已完成检验。"

    d.brain.script = [run]
    ask(d, f, original)
    record, = d.s.done.values()
    assert record["request"] == original and record["question"] != original
    assert original in record["syntax"] and record["syntax"] == record["batches"][0][0]
    monkeypatch.setattr(plan, "build", lambda *a, **kw: pytest.fail("rebuilt a completed analysis"))
    ask(d, f, "看语法")
    text = "\n".join(d.log[-1][1])
    assert original in text and "T-TEST" in text and len(f.ran) == 1


def test_changed_history_cannot_supply_different_executable_syntax(me):
    d, f, _ = me
    ask(d, f, "不用")
    ask(d, f, "对")
    f.outputs = ["sav_ttest"]

    def run(box):
        _, bad = box.call("analyse", {"question": "比较男女焦虑", "steps": [T]})
        assert not bad
        return "已完成检验。"

    d.brain.script = [run]
    ask(d, f, "比较男女焦虑，独立样本 t 检验。")
    d.chat["plans"][-1] = ["请做社会支持描述统计。", [D2]]
    ask(d, f, "看语法")
    text = "\n".join(d.log[-1][1])
    assert "DESCRIPTIVES" not in text and "T-TEST" not in text
    assert "重新分析" in text and len(f.ran) == 1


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


def test_original_question_takes_priority_over_a_summary(me):
    d, f, _ = me
    ask(d, f, "不用")
    ask(d, f, "对")
    def propose(box):
        _, bad = box.call("analyse", {"question": "做一次独立样本 t 检验", "steps": [T]})
        assert bad
        return "差异显著。"
    d.brain.script = [propose]
    ask(d, f, "解释如何比较男女焦虑的独立样本 t 检验，不要运行。")
    assert not f.ran and not d.s.done and d.s.analysis_hold
    for cmd in ("/check", "/paper", "看语法", "写报告"):
        ask(d, f, cmd)
        assert not d.mine() and not d.s.done and not f.ran


def test_grouped_n_survives_tool_reduction(me):
    d, f, _ = me
    ask(d, f, "不用")
    ask(d, f, "对")
    f.outputs = ["sav_ttest"]
    def run(box):
        result, bad = box.call("analyse", {"question": "比较男女焦虑", "steps": [T]})
        assert not bad
        facts = sample_audit.summary(result["results"][0])
        assert "有效 323/326" in facts and "男 148" in facts and "女 175" in facts
        return "已完成检验。"
    d.brain.script = [run]
    ask(d, f, "比较男女焦虑，独立样本 t 检验。")
    assert len(f.ran) == 1 and "有效 323/326" in str(d.log[-1])
    assert "有效 148–175" not in str(d.log[-1])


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
def test_free_code_cannot_replace_a_supported_template(me, retry):
    d, f, _ = me
    ask(d, f, "不用")
    ask(d, f, "对")
    f.outputs = ["sav_ttest"]
    attempts = []
    def propose(box):
        raw = {"question": "男女焦虑", "steps": [
            {"method": "syntax", "title": "Custom", "syntax": "FREQUENCIES gender."}]}
        result, bad = box.call("analyse", raw)
        attempts.append((result, bad))
        assert bad and not f.ran and not d.s.plans and d.s.analysis_hold
        if retry == "none":
            return "检验已经完成，差异显著。"
        if retry == "syntax_again":
            attempts.append(box.call("analyse", raw))
        elif retry == "export":
            attempts.append(box.call("write_report", {}))
        else:
            step = T if retry == "correct" else T | {"targets": ["S2"]}
            attempts.append(box.call("analyse", {"question": "男女焦虑", "steps": [step]}))
        return "好了。"
    d.brain.script = [propose]
    ask(d, f, "比较男女的焦虑总分，做独立样本 t 检验。")
    assert attempts[0][1] and "ttest" in attempts[0][0]["error"]
    if retry == "correct":
        assert not attempts[1][1]
        assert len(f.ran) == 1 and "T-TEST GROUPS" in f.ran[0] and "FREQUENCIES" not in f.ran[0]
        assert not d.s.analysis_hold and len(d.s.done) == 1
    else:
        assert retry == "none" or attempts[1][1]
        assert not f.ran and d.s.analysis_hold and not d.s.done and not d.mine()
        assert "差异显著" not in str(d.log[-1])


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


def test_a_second_overlapping_proposal_is_terminal(me):
    d, f, _ = me
    ask(d, f, "不用")
    ask(d, f, "对")
    q = "计算焦虑量表和社会支持量表的内部一致性信度。"
    attempts = []
    def propose(box):
        raw = {"question": q, "steps": [L | {"targets": ["S1", "S2"]}, L2]}
        for request in (raw, raw, {"question": q, "steps": [raw["steps"][0]]}):
            attempts.append(box.call("analyse", request))
        return "完成。"
    d.brain.script = [propose]
    ask(d, f, q)
    assert len(attempts) == 3 and all(bad for _, bad in attempts)
    assert "reliability" in attempts[0][0]["error"]
    assert "重复" in attempts[1][0]["error"] and attempts[-1] == attempts[1]
    assert not f.ran and not d.s.done and not d.s.plans
