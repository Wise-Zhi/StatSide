"""Legacy, approved and interrupted operations obey the same evidence rules."""
from copy import deepcopy
import json

import pytest

from statside import ai, desk, plan
from test_agent import me  # noqa: F401
from test_desk import ask, my_files  # noqa: F401
from test_intent_contract import B, T
from test_reviewed_answers import confirmed, desktop, reply, verdict  # noqa: F401


@pytest.mark.parametrize("caption", ["焦虑", "S1", "Anxiety"])
def test_an_abbreviated_tool_caption_is_not_a_second_user_request(sav, caption):
    s, _, setup = sav
    original = "比较男女的焦虑总分，做独立样本 t 检验。"
    p = s.prepare(caption, setup, [T], request=original)
    assert original in p["syntax"] and "GROUPS=gender" in p["syntax"]
    with pytest.raises(plan.PlanError):
        s.prepare(caption, setup, [T], request="计算年龄的描述统计")
    with pytest.raises(plan.PlanError):
        s.prepare("社会支持", setup, [T], request=original)


def test_reject_truncated_instruction_before_inference(sav, monkeypatch):
    s, _, setup = sav
    s.configure({"api_key": "test", "base_url": "https://testing.invalid", "model": "fixture"})
    question = "比较男女焦虑，做独立样本 t 检验。" + "这是背景说明。" * 500 + "必须用 Welch，女生减男生。"
    monkeypatch.setattr(ai, "_post", lambda *_: pytest.fail("The last clause would be truncated"))
    answer = s.ask({"question": question, "setup": setup})
    assert "2000" in answer["reply"] and not answer["steps"] and not s.plans and s.analysis_hold


@pytest.mark.parametrize("steps", [[], [B]])
def test_model_result_cannot_be_the_plan(sav, monkeypatch, steps):
    s, _, setup = sav
    s.configure({"api_key": "test", "base_url": "https://testing.invalid", "model": "fixture"})
    raw = "结果显著，r(321) = .95, p < .001。"
    monkeypatch.setattr(ai, "_post", lambda *_: json.dumps({"reply": raw, "steps": steps}))
    answer = s.ask({"question": "焦虑与社会支持的相关", "setup": setup})
    assert ".95" not in answer["reply"] and "显著" not in answer["reply"]
    if not steps:
        assert s.analysis_hold and not answer["steps"]
    else:
        assert "CORRELATIONS" in answer["syntax"] and not s.done


def test_sidebar_does_not_offer_substituted_syntax(sav, monkeypatch):
    s, _, setup = sav
    s.configure({"api_key": "test", "base_url": "https://testing.invalid", "model": "fixture"})
    custom = {"method": "syntax", "title": "描述年龄", "syntax": "CROSSTABS /TABLES=gender BY grade."}
    monkeypatch.setattr(ai, "_post", lambda *_: json.dumps({"reply": "描述年龄。", "steps": [custom]}))
    answer = s.ask({"question": "只计算年龄的描述统计并给出语法。", "setup": setup})
    assert not answer.get("syntax") and not s.plans and s.analysis_hold


@pytest.mark.parametrize("change", ["plan", "setup", "stamp"])
def test_approval_cannot_authorize_a_different_proposal(me, change):
    d, f, _ = me
    ask(d, f, "确认计分")
    d.show_plan([dict(question="比较男女焦虑", steps=[deepcopy(T)], why="比较", titles=["独立样本 t 检验"])], [])
    if change == "plan":
        d.agreed[0]["steps"][0]["targets"] = ["S2"]
    elif change == "setup":
        d.setup["scales"][0]["reverse"] = ["Q3"]
    else:
        d.stamp = "different"
    assert d.follow(desk.GO[0])
    assert d.s.analysis_hold and not f.ran and not d.agreed


@pytest.mark.parametrize("location", ["question", "option"])
def test_clarification_cannot_assert_a_statistic_that_was_never_computed(confirmed, monkeypatch, location):
    d, f = confirmed.d, confirmed.f
    claim = "已经算出 r(320) = .68。"
    prompt = {"question": (claim if location == "question" else "") + "需要继续吗？",
              "options": [claim if location == "option" else "继续", "不用"]}
    _, reviews, _ = reply(confirmed, monkeypatch, "计算社会支持和焦虑的相关", claim,
                          lambda request: verdict(request, "reject"),
                          actions=[("ask_user", prompt)], chunks=[claim])
    assert ".68" not in str(d.log[-1][1]) and d.s.analysis_hold and not f.ran
    assert reviews[0]["clarification"] == prompt and reviews[0]["draft"] == ""
    assert not d.choices and all(".68" not in x for x in f.seen)


def test_options_cannot_be_substituted_after_independent_review(confirmed, monkeypatch):
    d, f = confirmed.d, confirmed.f
    prompt = {"question": "采用哪种方法？", "options": ["Pearson", "Spearman"]}
    replacement = "已计算 r = .95。"
    def change(request):
        assert request["clarification"] == prompt
        d._turn_box.wants[2][0] = replacement
        return verdict(request, "clarify")
    reply(confirmed, monkeypatch, "比较一下方法", "", change, actions=[("ask_user", prompt)])
    assert d.s.analysis_hold and not d.choices and not f.ran
    assert replacement not in str(d.log) and all(replacement not in frame for frame in f.seen)
