"""A reviewer veto retires the question from model context, not the transcript."""

from dataclasses import replace

import pytest

from statside import chats, connect, free
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


@pytest.mark.parametrize("route", ["whole-plan", "first-item", "syntax-plan", "direct-syntax"])
def test_rejected_question_stays_visible_but_is_never_reseeded(typed, monkeypatch, route):
    h = typed
    d, f = h.d, h.f
    monkeypatch.setattr(free, "_apa", lambda: None)
    prior = "请先解释什么是分组变量。"
    h.turn(prior, lambda _: "分组变量标明每个人属于哪一组。")

    syntax = {"method": "syntax", "title": "性别频数", "syntax": "FREQUENCIES VARIABLES=gender."}
    question = "只统计大一学生的性别频数。"
    if route == "direct-syntax":
        receipt, bad = h.send(question, "propose_syntax", {"steps": [syntax]})
    else:
        steps = [syntax]
        if route != "syntax-plan":
            question = "仅分析大一学生，比较男女焦虑，再算焦虑与社会支持的相关。"
            steps = [{"method": "ttest", "group": "gender", "targets": ["S1"]},
                     {"method": "correlation", "targets": ["S1", "S2"]}]
        receipt, bad = h.send(question, "propose_plan", {"items": [{"steps": [s]} for s in steps]})
    assert not bad and receipt["waiting"] and receipt["executed"] is False
    assert question in h.inputs[-1] and not h.reviews and not f.ran
    if route != "direct-syntax":
        preview, = h.preview_reviews
        assert preview["user_message"] == question and preview["proposal"]["plan_preview"] == d.agreed
        assert len(d.agreed) == len(steps)
        choice = "只做第 1 条" if route == "first-item" else "就按这个做"
        selected = d.agreed[:1] if route == "first-item" else d.agreed
        ask(d, f, str(d.choices.index(choice) + 1))
    if route in ("direct-syntax", "syntax-plan"):
        assert d.asked and syntax["syntax"] in f.text and not h.reviews and not f.ran
        ask(d, f, "1")

    review, = h.reviews
    assert not h.allow and review["user_message"] == question
    if route == "direct-syntax":
        assert review["proposal"]["custom_syntax"][0]["syntax"] == syntax["syntax"]
    else:
        assert review["review_id"] != preview["review_id"]
        assert review["proposal"]["approved_plan"] == selected
    assert "未运行" in str(d.log[-1]) and d.s.analysis_hold and not d.chat["session"]
    assert not d.asked and not d.agreed and not f.ran and not d.s.done and not d.s.plans

    # Inspect the actual new SDK inputs as well as the saved question index.
    row, = [str(i) for i, (who, text) in enumerate(d.log) if who == "我" and text == [question]]
    leaked = [name for name, index in (("dialog", chats.dialog(d.log)), ("saved", d.chat["dialog"]))
              if row in index]
    if question in chats.recap(d.log):
        leaked.append("recap")

    def check_input(stage, followup):
        assert not d.chat["session"] and question in f.text
        h.turn(followup, lambda _: "可以继续讨论方法。")
        assert prior in h.inputs[-1] and followup in h.inputs[-1]
        if question in h.inputs[-1]:
            leaked.append(stage)

    check_input("next turn", "什么是频数？")
    other = replace(d.brain.live.house, model="second-fixture")
    monkeypatch.setattr(connect, "house", lambda *_: other)
    d.brain_changed()
    check_input("new model", "如何理解百分比？")
    assert d.brain.live.house == other
    chat_id = d.chat["id"]
    ask(d, f, "/new")
    assert d.chat["id"] != chat_id
    ask(d, f, "/resume")
    ask(d, f, "1")
    assert d.chat["id"] == chat_id and not d.archive
    check_input("resumed chat", "什么是分类变量？")
    assert not f.ran and not d.s.done and len(h.reviews) == 1
    assert not leaked, f"Rejected question reappeared in {leaked}"
