"""Check the question at the Harness boundary and the actual side effects separately."""

from copy import deepcopy

import pytest

from test_agent import me  # noqa: F401
from test_desk import ask, my_files  # noqa: F401


@pytest.mark.parametrize("q", [
    "Q3是反向题吗？", "Q3不是反向题，先别改", "如果 Q3 是反向题会怎样", "请不要把Q3改成反向题",
    "Is Q3 a reverse item?", "反向题是 Q3 Q7 吗？", "是不是没有反向题", "No reverse items?",
    "反向题是 Q3，先别改", "反向题是 Q3 还是 Q7", "不要生成报告", "不用PROCESS做中介分析",
    "先不要做复现包", "Do not write the report", "Please don't install PROCESS", "不要导出，只解释一下",
    "全部分析", "run everything", "量表1是焦虑吗？", "如果量表1叫压力会怎样", "Scale 1 is anxiety?",
    "重新分析", "写报告", "导出 ZIP", "做个复现包", "安装 PROCESS", "反向题是 Q3", "没有反向题",
    "剔除", "不剔除", "改回去", "看语法", "看详细结果", "量表1是压力", "只换成等方差行",
    "reverse items are Q3", "no reverse items", "run again", "write the report", "download PROCESS",
    "show the syntax", "show details", "what if I don't want a report?",
])
def test_free_message_reaches_harness_without_local_actions(me, q, monkeypatch):
    d, f, _ = me
    for i, scale in enumerate(d.setup["scales"], 1):
        scale["name"] = f"量表{i}"
    before = deepcopy(d.setup), d.sure
    actions = []
    def intercept(*args, **kwargs):
        actions.append("unexpected local action")
    for operation in ("report", "pack", "get_process", "put_back", "syntax", "detail", "paper"):
        monkeypatch.setattr(d, operation, intercept)
    d.brain.script = [lambda box: "请澄清你的问题。"]
    ask(d, f, q)
    assert not actions and not f.ran
    assert (d.setup, d.sure) == before
    assert len(d.brain.heard) == 1
    assert q in d.brain.heard[0][1]
    assert not (d.home / "errors.txt").exists()


def test_question_is_not_permission_for_the_tool_to_change_scoring(me):
    d, f, _ = me
    before = deepcopy(d.setup), d.sure
    q = "Q3是反向题吗？"
    def rogue(box):
        box.call("set_scales", {"evidence": q, "scales": [
            {"id": d.setup["scales"][0]["id"], "name": "变化", "reverse": ["Q3"]}]})
        return "已经设置。"
    d.brain.script = [rogue]
    ask(d, f, q)
    assert len(d.brain.heard) == 1
    assert (d.setup, d.sure) == before and not f.ran
    assert "已经设置" not in "".join(d.log[-1][1])


def test_followup_to_disputed_scoring_is_a_message_not_an_item_list(me):
    d, f, _ = me
    before = deepcopy(d.setup), d.sure
    d.brain.script = [lambda box: "哪一题？", lambda box: "不做修改。", lambda box: "请核对。"]
    ask(d, f, "反向题不对")
    ask(d, f, "不要")
    ask(d, f, "Q3 Q7")
    assert len(d.brain.heard) == 3 and "反向题不对" in d.brain.heard[0][1]
    assert (d.setup, d.sure) == before and not f.ran


def test_no_stale_correct_after_an_unrelated_turn(me):
    d, f, _ = me
    d.brain.script = [lambda box: "这是其他问题。", lambda box: "请说得更具体一点。"]
    ask(d, f, "什么是标准差？")
    ask(d, f, "对")
    assert not d.sure and not f.ran
