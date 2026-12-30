"""A tool proposes a batch. Only a reviewed, explicit confirmation can run it."""
from copy import deepcopy

import pytest

from statside import agent, ai, connect, desk, turn_tools
from statside import inference  # noqa: F401  Load SciPy's Windows platform probe before blocking subprocesses.
from statside.data import DataError
from batch_fixture import example_steps
from test_agent import me, my_files  # noqa: F401
from test_desk import ask
from test_desktop_harness_integrity import BATCH, PAIR, confirmed, desktop, forbidden  # noqa: F401
from test_request_evidence import CORR, PLAIN


def start(me, monkeypatch, q=PLAIN):
    d, f, _ = me
    f.outputs = ["sav_correlation"]
    house = connect.House("openai-completions", "https://offline.invalid/v1", "fixture", "dummy", "other")
    monkeypatch.setattr(connect, "house", lambda _: house)
    d.brain = desk.Brain(d.home)
    ask(d, f, "确认计分")
    assert d.sure and not d._score_offer and not f.ran
    box = agent.Box(d)
    box.begin(q)
    bridge = turn_tools.PlanningChannel(box)
    bridge.start()
    return bridge, d, f


def form(channel=None, **changes):
    return {"request_id": channel.request_id if channel else "<current>",
            **deepcopy(BATCH)} | changes


@pytest.mark.parametrize("targets", [["S1"], ["S2"], ["S1","S2"], [], None])
def test_only_identical_regression_target_echo_is_accepted(me, monkeypatch, targets):
    bridge, d, f = start(me, monkeypatch, "用社会支持预测焦虑，做线性回归")
    step = {"method":"regression", "outcome":"S1", "predictors":["S2"]}
    args = form(bridge, steps=[step | {"targets": targets}])
    _, bad = bridge.call("propose_analysis", args)
    if targets == ["S1"]:
        assert not bad and bridge.pending == [step]
    else:
        assert bad and bridge.pending is None
    assert not f.ran and not d.s.plans


def test_finish_hands_off_a_detached_batch_without_executing(me, monkeypatch):
    bridge, d, f = start(me, monkeypatch)
    names = {item["name"] for item in bridge.tools}
    assert {"propose_analysis", "propose_syntax", "ask_user"} <= names
    assert "analyse" not in names
    args = form(bridge)
    reply, bad = bridge.call("propose_analysis", args)
    assert not bad and reply["recorded"] is True and reply["executed"] is False
    assert not bridge.box.wants and not f.ran and not d.s.plans and not d.s.done
    args["steps"][0]["targets"][1] = "age"
    assert not bridge.finish()
    assert not bridge.active and bridge.pending is None
    assert bridge.box.wants == ("scope", {"mode": "all", "batch": [PAIR]})
    assert not bridge.finish()
    assert not f.ran and not d.s.plans and not d.s.done and not d._scope_offer


def test_model_can_only_propose_and_host_applies_after_confirmation(confirmed, monkeypatch):
    h = confirmed
    d, f = h.d, h.f
    monkeypatch.setattr(ai, "request_issue", forbidden("local interpretation of an SDK request"))
    offer = h.propose(PLAIN, "propose_analysis", BATCH)
    assert offer.sample == {"mode": "all", "batch": [PAIR]}
    assert "确认范围" in f.text and not d.s._tool_tickets
    with pytest.raises(DataError):
        d.s.ensure_reportable(d.setup)
    h.review = lambda request: request["review_id"]
    f.outputs = ["sav_correlation"]
    ask(d, f, "确认范围")
    review, = h.reviews
    assert review["user_message"] == PLAIN and review["proposal"] == offer.sample
    assert review["review_id"] != h.turns[0][1]
    assert offer.consumed and not d._scope_offer and not d.s.analysis_hold
    assert len(f.ran) == len(d.s.done) == 1 and not d.s._tool_tickets
    record, = d.s.done.values()
    assert record["question"] == PLAIN and record["steps"] == [PAIR]
    assert record["commands"] == tuple(f.ran) and record["record_ref"]
    assert not d._history_issue()
    d.s.ensure_reportable(d.setup)
    ref = record["record_ref"]
    d.check()
    assert ref in "\n".join(d.log[-1][1])
    d.paper()
    assert ref in "\n".join(d.log[-1][1])
    d.syntax()
    assert ref in "\n".join(d.log[-1][1])
    d.s.report({"setup":d.setup})
    assert not d.brain.live.channel.finish()
    ask(d, f, "确认范围")
    assert len(h.turns) == len(h.reviews) == len(f.ran) == len(d.s.done) == 1


def test_confirmation_covers_the_entire_ordered_batch(confirmed, monkeypatch, tmp_path):
    from test_tool_execution import persist_age_missing

    h = confirmed
    # The recorded descriptives were computed after a user-declared age exclusion.
    evidence = "把 age 的 999 设为缺失值"
    rules = [{"variable": "age", "value": 999}]
    h.send(evidence, ("set_scales", {"scales": [], "missing": rules, "evidence": evidence}))
    assert not h.calls[-1][-1] and h.d._score_offer and h.d.setup["missing"] == []
    ask(h.d, h.f, "确认计分")
    assert h.d.setup["missing"] == rules and h.d.sure and not h.d._score_offer
    h.idle()
    persist_age_missing(h.d, monkeypatch, tmp_path)
    question = "给出描述统计、信度、两量表的相关，并分别按性别和年级比较两量表。"
    steps = example_steps(h.d.s.profile, h.d.setup, h.d.s.ds)
    methods = ["descriptives", "reliability", "correlation", "ttest", "anova"]
    assert [step["method"] for step in steps] == methods
    offer = h.propose(question, "propose_analysis", {"mode": "all", "steps": steps})
    assert offer.sample == {"mode": "all", "batch": steps}
    h.review = lambda request: request["review_id"]
    h.f.outputs = ["auto"]
    ask(h.d, h.f, "confirm scope")
    review, = h.reviews
    assert review["user_message"] == question and review["proposal"] == offer.sample
    assert review["missing"] == rules and review["review_id"] not in {t[1] for t in h.turns}
    record, = h.d.s.done.values()
    assert offer.consumed and not h.d._scope_offer and not h.d.s.analysis_hold
    assert record["steps"] == steps and record["question"] == question
    assert len(record["result"]["steps"]) == len(steps)
    assert len(h.f.ran) == 1 and record["commands"] == tuple(h.f.ran)
    assert not h.d.s._tool_tickets and not h.d.s.review_issue(record)
    ask(h.d, h.f, "确认范围")
    assert len(h.f.ran) == len(h.d.s.done) == len(h.reviews) == 1


@pytest.mark.parametrize("reply", ["对", "可以", "取消", "确认范围吗？", "确认范围，只看女生", "do not confirm scope"])
def test_ordinary_reply_cannot_confirm_or_leave_a_stale_batch(confirmed, reply):
    h = confirmed
    before = deepcopy(h.d.setup), h.d.sure, h.d.stamp
    h.propose(PLAIN, "propose_analysis", BATCH)
    h.send(reply)
    assert not h.d._scope_offer and not h.reviews
    ask(h.d, h.f, "确认范围")
    assert [turn[0] for turn in h.turns] == [PLAIN, reply]
    assert not h.reviews and not h.d.s._tool_tickets
    assert (h.d.setup, h.d.sure, h.d.stamp) == before
    h.idle()


@pytest.mark.parametrize("name,args", [
    ("analyse", {"question": PLAIN, "steps": [CORR]}),
    ("propose_syntax", {"request_id": "<current>", "steps": [CORR]}),
    ("propose_syntax", {"question": PLAIN, "steps": [CORR]}),
    ("propose_analysis", form(request_id="")),
    ("propose_analysis", form(request_id="stale")),
    ("propose_analysis", form(request_id=None)),
    ("propose_analysis", form(request_id=1)),
    ("propose_analysis", form(quote=PLAIN[:-1])),
    ("propose_analysis", form(mode="include")),
    ("propose_analysis", form(steps=[dict(CORR, kind="pearson", selection={})])),
    ("propose_analysis", form(steps=[dict(CORR, kind="pearson", title="用其他样本")])),
    ("propose_analysis", form(steps=[dict(method="syntax", syntax="MEANS age.")])),
    ("propose_analysis", {"quote":PLAIN, "steps":[CORR]}),
    ("propose_analysis", {"quote":PLAIN, "mode":"all", "steps":[CORR]}),
    ("propose_analysis", {"request_id":"<current>", "steps":[CORR]}),
    ("propose_analysis", {"request_id":"<current>", "mode":"all", "steps":[dict(CORR,reference={"field":"grade","level":"大一"})]}),
])
def test_malformed_or_bypass_cannot_execute(me, monkeypatch, name, args):
    bridge, d, f = start(me, monkeypatch)
    if args.get("request_id") == "<current>":
        args = args | {"request_id":bridge.request_id}
    assert bridge.call(name, args)[1]
    with pytest.raises(ai.AIError):
        bridge.finish()
    assert not bridge.box.wants and not d._scope_offer and not d.s.plans and not f.ran and not d.s.done


@pytest.mark.parametrize("changed", ["cancel", "chat", "second", "setup", "new_input", "live_data", "new_call"])
def test_pending_proposal_is_consumed_or_cancelled_without_running(me, monkeypatch, changed):
    bridge, d, f = start(me, monkeypatch)
    assert not bridge.call("propose_analysis", form(bridge))[1]
    if changed == "cancel":
        bridge.box.off = True
    elif changed == "chat":
        d.s.new_chat()
    elif changed == "second":
        assert bridge.call("propose_analysis", form(bridge))[1]
    elif changed == "setup":
        d.setup["scales"][0]["reverse"] = []
    elif changed == "new_input":
        bridge.box.begin("另一个问题")
    elif changed == "live_data":
        f.data = f.data | {"name": "另一个数据集"}
    else:
        assert bridge.call("write_report", {})[1]
    with pytest.raises(ai.AIError):
        bridge.finish()
    assert not bridge.finish() and not bridge.box.wants
    assert not f.ran and not d.s.plans and not d.s.done and not d._scope_offer


def test_wrong_field_with_correct_request_id_cannot_run(confirmed):
    h = confirmed
    wrong = dict(PAIR, targets=["S1", "age"])
    offer = h.propose(PLAIN, "propose_analysis", dict(BATCH, steps=[wrong]))
    assert h.calls[-1][1]["request_id"] == h.turns[0][1]
    h.review = lambda _: "REJECT"
    ask(h.d, h.f, "确认范围")
    review, = h.reviews
    assert review["user_message"] == PLAIN
    assert review["proposal"] == {"mode": "all", "batch": [wrong]}
    assert offer.consumed and not h.d._scope_offer and h.d.s.analysis_hold
    ask(h.d, h.f, "确认范围")
    assert len(h.reviews) == len(h.turns) == 1 and not h.d.s._tool_tickets
    h.idle()


def test_explanation_only_turn_does_not_accept_any_executable_proposal(me, monkeypatch):
    bridge, d, f = start(me, monkeypatch)
    bridge.box.explanation_only = True
    assert "propose_analysis" not in {t["name"] for t in bridge.tools}
    assert bridge.call("propose_analysis", form(bridge))[1]
    with pytest.raises(ai.AIError):
        bridge.finish()
    assert not f.ran
