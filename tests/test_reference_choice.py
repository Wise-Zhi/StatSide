"""Explicit local consent after a successful categorical regression review."""
import json
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from statside import ai, connect, lang, reference_choice
from test_desk import ask, me, my_files  # noqa: F401
from test_desktop_harness_integrity import confirmed, desktop  # noqa: F401
from test_proposal import R7, pilot  # noqa: F401
from test_reference_route import SAMPLE, answer_turn, chosen
from test_tool_execution import simulate_reference

pytestmark = pytest.mark.usefixtures("preserve_ui_language")


@pytest.mark.parametrize("change", ["none", "during-review", "after-review", "during-choice", "veto"])
def test_reference_from_a_real_harness_turn_stays_local_and_current(confirmed, monkeypatch, tmp_path, change):
    h = confirmed
    d, f = h.d, h.f
    simulate_reference(d, f, monkeypatch, tmp_path)
    offer = h.propose(R7, "propose_scope", SAMPLE)
    assert d.chat["session"] and not f.ran

    def review(request):
        if len(h.reviews) == 2:
            assert request["user_message"] == R7 + "\n参照组 大三"
            assert request["proposal"] == {"steps": chosen("大三")}
            assert request["review_id"] != h.reviews[0]["review_id"]
            if change == "during-choice":
                d.chat["session"] = "another-session"
            if change == "veto":
                return "REJECT"
            return request["review_id"]
        assert request["user_message"] == R7 and request["proposal"] == SAMPLE
        if change == "during-review":
            d.chat["session"] = "replaced"
        return request["review_id"]

    h.review = review
    ask(d, f, "确认范围")
    assert offer.consumed and not d.s.plans and not f.ran
    assert len(h.reviews) == len(h.turns) == 1
    if change == "during-review":
        assert not d._reference_choice and d.s.analysis_hold
        return
    assert d._reference_choice and d.s.adjustment_pending
    if change == "after-review":
        d.chat["session"] = "replaced"
    ask(d, f, "参照组 大三")
    assert len(h.turns) == 1 and not d._reference_choice
    assert len(h.reviews) == (1 if change == "after-review" else 2)
    if change != "none":
        assert not f.ran and not d.s.done and not d.s.plans and d.s.analysis_hold
    else:
        assert len(f.ran) == len(d.s.done) == 1, d.log[-1]
        record, = d.s.done.values()
        assert record["specs"][0]["reference"] == {"field": "grade", "level": "大三"}
        assert record["commands"] == tuple(f.ran) and not d.s.review_issue(record)


@pytest.fixture
def pending(pilot, monkeypatch, tmp_path):
    """Observe the real compiler and execution gates. Only SDK replies and OMS are scripted."""
    d, f, script, sent, _ = pilot
    simulate_reference(d, f, monkeypatch, tmp_path)
    calls = []
    prepare_tool, execute = d.s._prepare_tool, d.s.run
    prepared = []

    def prepare(question, setup, steps, **kwargs):
        assert setup == d.setup and not d.s.plans and kwargs == {"reference": True}
        assert d._verified_reference.consumed and d._verified_reference.question == question
        calls.append((question, deepcopy(steps)))
        ready = prepare_tool(question, setup, steps, **kwargs)
        prepared.append(ready["id"])
        return ready

    def run(params):
        assert d._verified_reference is None
        assert params == {"id": prepared[-1], "setup": d.setup}
        calls.append("run")
        return execute(params)

    monkeypatch.setattr(d.s, "_prepare_tool", prepare)
    monkeypatch.setattr(d.s, "run", run)
    return d, f, script, sent, calls


def confirm(pending, change=None, confirm_text="确认范围"):
    d, f, script, sent, calls = pending
    count = len(sent)
    preview = script.send(R7, SAMPLE)
    assert "不运行回归" in preview
    offer = d._scope_offer
    assert offer and not offer.consumed and offer.sample == SAMPLE

    def review(request):
        if len(sent) == count + 1:
            assert request["user_message"] == R7 and request["proposal"] == SAMPLE
            if change:
                # The reviewer may only echo the review ID, never rewrite roles.
                return json.dumps(SAMPLE | change, ensure_ascii=False)
        else:
            assert request["user_message"].startswith(R7 + "\n")
            calls.append("review")
        return request["review_id"]

    script.review = review
    if confirm_text == "confirm scope":
        lang.use("en")
    ask(d, f, confirm_text)
    assert sent == [R7] * (count + 1) and not calls and not f.ran and not d.s.plans and not d.s.done
    assert offer.consumed and not d._scope_offer and d.s.analysis_hold
    if change:
        assert not d._reference_choice
        return offer
    assert d.s.adjustment_pending and d._reference_choice
    return d._reference_choice.offer


@pytest.mark.parametrize("prefix,level,confirm_text", [
    ("参照组", "大一", "确认范围"), ("reference group", "大三", "confirm scope"),
])
def test_choice_runs_only_the_reviewed_roles_once(pending, prefix, level, confirm_text):
    d, f, script, sent, calls = pending
    offer = confirm(pending, confirm_text=confirm_text)
    prompt = "\n".join(d.log[-1][1])
    assert all(s in prompt for s in ("年级", "大一", "大二", "大三", "大四", prefix + " 大一")), prompt
    assert ("虚拟变量" in prompt and "立即运行" in prompt) or ("dummy" in prompt and "run" in prompt)
    reply = prefix + " " + level
    ask(d, f, reply)
    steps = chosen(level)
    assert calls == ["review", (R7, steps), "run"]
    assert script.reviews[-1]["proposal"] == {"steps": steps}
    record, = d.s.done.values()
    assert d.chat["plans"] == [[R7, steps]] and record["record_ref"] in "".join(d.log[-1][1])
    assert offer.sample["predictors"] == ["S2"] and "reference" not in offer.sample
    assert not d.s.analysis_hold and not d._reference_choice
    answer_turn(script, reply)
    assert len(calls) == 3 and sent == [R7, R7 + "\n" + reply] and len(f.ran) == 1
    assert not d.s._tool_tickets and not d._reference_choice


@pytest.mark.parametrize("option", ["参照组 1", "参照组 大", "参照组  大一", "参照组 大一。", "reference group 大一 大二",
                                    "参照组是什么意思？", "参照组 大一会怎样？", "Reference group A or B?"])
def test_choice_requires_review_and_only_an_exact_level(pending, option):
    d, f, script, sent, calls = pending
    script(R7)
    answer_turn(script, "参照组 大一")
    assert not calls and not sent and not f.ran and not d._scope_offer
    confirm(pending)
    assert d._reference_choice.steps(option) is None
    answer_turn(script, option)
    assert not d._reference_choice and sent == [R7]
    assert not calls and not d.s.plans and d.s.analysis_hold and not f.ran
    confirm(pending)
    ask(d, f, "参照组 大四")
    assert calls[-1] == "run" and sent[-2:] == [R7, R7 + "\n参照组 大四"]
    assert len(f.ran) == 1 and next(iter(d.s.done.values()))["steps"] == chosen("大四")


@pytest.mark.parametrize("change", [
    {"controls": ["gender", "age"]}, {"reference": {"field": "grade", "level": "大一"}},
])
def test_failed_role_review_cannot_be_completed_by_the_user(pending, change):
    d, f, script, sent, calls = pending
    confirm(pending, change)
    answer_turn(script, "参照组 大一")
    assert not calls and not d.s.plans and d.s.analysis_hold and sent == [R7]
    assert not d._reference_choice and not f.ran and not d.s.done


@pytest.mark.parametrize("change", [
    "data", "question", "roles", "settings", "chat", "provider", "dictionary", "live", "revision", "session",
    "/new", "/undo", "取消", "确认范围", "另一题",
])
def test_choice_expires(pending, monkeypatch, change):
    d, f, script, sent, calls = pending
    offer = confirm(pending)
    if change == "data":
        d.s.ds.frame.iloc[0, 0] = 998
    elif change == "question":
        offer.question = R7[:-4]
    elif change == "roles":
        offer.sample["controls"].pop()
    elif change == "settings":
        d.setup["scales"][0]["score"] = "mean"
    elif change == "chat":
        d.chat["id"] += "changed"
    elif change == "session":
        d.chat["session"] = "different"
    elif change == "revision":
        d.s.new_chat()
    elif change == "provider":
        changed = replace(d._scope_provider(), who="other")
        monkeypatch.setattr(connect, "house", lambda *_: changed)
        assert d._scope_provider() != script.house
    elif change == "dictionary":
        next(v for v in d.s.profile["variables"] if v["name"] == "grade")["value_labels"]["1"] = "changed"
    elif change == "live":
        monkeypatch.setattr(d.s, "same_live_data", lambda *_: False)
    elif change == "另一题":
        answer_turn(script, change)
    else:
        ask(d, f, change)
    if d._reference_choice and change != "provider":
        ask(d, f, "参照组 大一")
    else:
        answer_turn(script, "参照组 大一")
    assert not calls and not d.s.done and not d.s.plans and sent == [R7]
    assert not d._reference_choice and not f.ran


@pytest.mark.parametrize("when", ["offline", "after_prepare"])
def test_check_online_and_recheck_snapshot_before_run(pending, monkeypatch, when):
    d, f, script, sent, calls = pending
    confirm(pending)
    if when == "offline":
        def offline(request):
            calls.append("offline")
            raise ai.AIError("offline")
        script.review = offline
    else:
        original = d.s._prepare_tool

        def changed(*args, **kwargs):
            ready = original(*args, **kwargs)
            d.s.ds.frame.iloc[0, 0] = 998
            return ready

        monkeypatch.setattr(d.s, "_prepare_tool", changed)
    ask(d, f, "参照组 大一")
    assert calls and "run" not in calls and not d.s.plans and not d.s.done and d.s.analysis_hold
    assert sent == [R7, R7 + "\n参照组 大一"] and not f.ran


def test_inspections_while_waiting_never_publish_an_old_result(pending):
    d, f, script, sent, calls = pending
    d.full = ["old result p = .031"]
    confirm(pending)
    for text in ("/check", "/paper", "看语法", "写 Word 报告"):
        if text.startswith("/"):
            ask(d, f, text)
            message = "".join(d.log[-1][1])
            assert "没有可用" in message and ".031" not in message
        else:
            message = answer_turn(script, text)
            assert ".031" not in message and not d.mine()
        assert not calls and not f.ran and not d.s.plans and d.s.analysis_hold
    assert not d._reference_choice and sent == [R7]
    confirm(pending)
    ask(d, f, "参照组 大二")
    assert calls[-1] == "run" and sent == [R7, R7, R7 + "\n参照组 大二"]


def test_role_review_must_finish_with_the_same_context(pending):
    d, f, script, sent, calls = pending
    script(R7)

    def changed(request):
        d.setup["scales"][0]["score"] = "mean"
        return request["review_id"]

    script.review = changed
    ask(d, f, "确认范围")
    assert not d._reference_choice and d.s.analysis_hold
    answer_turn(script, "参照组 大一")
    assert not calls and not d.s.plans and sent == [R7] and not f.ran


def test_queued_choice_does_not_authorize_execution(pending):
    d, f, script, sent, calls = pending
    confirm(pending)
    d.next = "参照组 大一"
    d.tick()
    d.tick()
    assert not calls and not d.s.plans and d.s.analysis_hold and sent == [R7]
    assert not f.ran and not d.s.done


def test_other_factor_preserves_names_case_and_predictor_order(monkeypatch):
    sample = dict(outcome="score", predictors=["x", "y"], controls=["campus", "years"])
    refs = dict(campus=SimpleNamespace(key="campus", title="Campus", continuous=False,
                                       levels=[1, 2, 3], level_names=["North", "East Wing", "South"]),
                years=SimpleNamespace(continuous=True))
    monkeypatch.setattr(reference_choice.plan, "Context", lambda *_: SimpleNamespace(ref=refs.__getitem__))
    d = SimpleNamespace(s=SimpleNamespace(ds=None), setup={})
    choice = reference_choice.Choice.reviewed(d, SimpleNamespace(sample=sample))
    assert choice.steps("reference group east wing") is None
    assert choice.steps("reference group East Wing") == [
        dict(method="regression", outcome="score", predictors=["x", "y", "campus", "years"],
             reference=dict(field="campus", level="East Wing"))]


def test_desktop_to_session_with_simulated_oms(pilot, monkeypatch, tmp_path):
    from test_views import FakeTerminal, say
    d, f, script, sent, _ = pilot
    simulate_reference(d, f, monkeypatch, tmp_path)
    script(R7)
    d.term = FakeTerminal()
    assert "参照组 大一" in say(d, "确认范围") and not f.ran
    assert "立即运行一次回归" in d.term.text

    def review(request):
        assert request["user_message"] == R7 + "\n参照组 大一"
        assert request["proposal"] == {"steps": chosen("大一")}
        return request["review_id"]

    script.review = review
    message = say(d, "参照组 大一")
    assert len(f.ran) == 1 and len(d.s.done) == 1, message
    record, = d.s.done.values()
    assert record["steps"] == chosen("大一")
    assert record["question"] == R7 and "_confirmed_scope" not in record
    assert d.chat["plans"] == [[R7, record["steps"]]] and record["record_ref"] in message
    for text in ("/check", "/paper"):
        say(d, text)
        assert record["record_ref"] in "\n".join(d.log[-1][1])
    answer_turn(script, "参照组 大二")
    assert len(f.ran) == 1 and sent == [R7, R7 + "\n参照组 大一"]
    assert not d.s._tool_tickets and not d._reference_choice
