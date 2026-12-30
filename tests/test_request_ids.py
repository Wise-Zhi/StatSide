"""Request identity must survive punctuation, session reuse, and repeated tool delivery."""
import json

import pytest

from statside import ai, tools
from test_agent import me, my_files  # noqa: F401
from test_desk import ask
from test_desktop_harness_integrity import confirmed, desktop  # noqa: F401
from test_proposal import PROPOSALS, T3, tool
from test_sdk_recovery import PLAIN, confirm_batch, sdk  # noqa: F401
from test_turn_tools import form, start
from typed_fixture import typed  # noqa: F401


@pytest.mark.parametrize("bad", ["old", "another", "echo", "unknown", "wrong"])
def test_single_turn_receiver_cannot_accept_legacy_or_wrong_request(bad):
    previous = tools.ProposalBox()
    box = tools.ProposalBox()
    assert box.request_id != previous.request_id
    proposal = PROPOSALS[T3] | {"request_id":box.request_id}
    if bad == "old":
        proposal["request_id"] = previous.request_id
    elif bad == "another":
        proposal["request_id"] = tools.ProposalBox().request_id
    elif bad == "echo":
        proposal.pop("request_id")
        proposal["quote"] = T3
    elif bad == "unknown":
        proposal["reference"] = {"field":"grade", "level":"大一"}
    else:
        proposal["request_id"] = box.request_id + " "
    tool(box, proposal)
    with pytest.raises(ai.AIError):
        box.take()


def test_receiver_detaches_the_validated_proposal_from_caller():
    box = tools.ProposalBox()
    args = PROPOSALS[T3] | {"request_id":box.request_id, "levels": ["大一","大二","大三","大四"]}
    assert not tool(box,args)["isError"]
    args["levels"].pop()
    args["request_id"] = "changed"
    captured = box.take()
    assert captured["request_id"] == box.request_id and len(captured["levels"]) == 4
    with pytest.raises(ai.AIError):
        box.take()


@pytest.mark.parametrize("name", ["propose_analysis","propose_syntax"])
def test_channel_rotation_prevents_cross_turn_delivery(me,monkeypatch,name):
    channel,d,f = start(me,monkeypatch)
    old = channel.request_id
    previous = form(channel) if name=="propose_analysis" else dict(
        request_id=old, steps=[dict(method="syntax", syntax="FREQUENCIES gender.")])
    assert not channel.finish()
    channel.start()
    assert channel.request_id != old
    assert channel.call(name,previous)[1]
    with pytest.raises(ai.AIError):
        channel.finish()
    assert not f.ran and not d.s.plans and not channel.box.wants


def test_two_channels_do_not_share_a_request_id(typed):
    d, f = typed.d, typed.f
    f.outputs = ["sav_correlation"]

    def submit(channel):
        args = form(channel)
        assert not channel.call("propose_analysis", args)[1]
        args["steps"][0]["targets"] = ["age", "gender"]
        return "OK"

    typed.turn("相关分析", submit)
    channel = d.brain.live.channel
    current = channel.request_id
    assert not f.ran and not d.s.done and d._scope_offer
    typed.confirm(d._scope_offer, allow=True)
    record, = d.s.done.values()
    assert record['steps'][0]['targets'] == ["S1","S2"]
    assert current not in json.dumps(record["steps"])
    assert typed.reviews[0]["review_id"] != current
    assert not channel.finish() and len(f.ran)==1


def plan_args(channel):
    return {"request_id":channel.request_id, "items":[
        {"question":channel.question, "why":"关联两个量表", "steps":form(channel)["steps"]}]}


@pytest.mark.parametrize("change", ["missing", "previous", "repeated", "empty", "embedded", "dataset", "session"])
def test_plan_cannot_bypass_request_or_choose_a_reference(me, monkeypatch, change):
    channel, d, f = start(me, monkeypatch)
    args = plan_args(channel)
    if change == "missing":
        args.pop("request_id")
    elif change == "previous":
        assert not channel.finish()
        channel.start()
    elif change == "empty":
        args["items"] = []
    elif change == "embedded":
        args["items"][0]["steps"][0]["reference"] = None
    elif change == "repeated":
        assert not channel.call("propose_plan", args)[1]
    _, bad = channel.call("propose_plan", args)
    if change == "dataset":
        monkeypatch.setattr(d, "_proposal_current", lambda:False)
    elif change == "session":
        d.chat["id"] = "another"
    else:
        assert bad
    with pytest.raises(ai.AIError):
        channel.finish()
    assert not f.ran and not d.s.plans and not channel.box.wants


def test_plan_keeps_local_request_and_waits_for_approval(me, monkeypatch):
    channel, d, f = start(me, monkeypatch)
    schema, = [t["inputSchema"] for t in channel.tools if t["name"] == "propose_plan"]
    assert "request_id" in schema["required"]
    args = plan_args(channel)
    assert not channel.call("propose_plan",args)[1]
    args["items"][0]["steps"][0]["targets"] = ["age", "grade"]
    assert not channel.box.wants
    assert not channel.finish()
    assert channel.box.wants[0] == "plan"
    item, = channel.box.wants[1]
    assert item["request"] == channel.question and item["steps"][0]["targets"] == ["S1","S2"]
    assert not f.ran and not d.s.done


def test_syntax_cannot_open_review_on_different_data(me, monkeypatch):
    channel, d, f = start(me, monkeypatch, "做因子分析")
    from test_syntax_consent import step
    args = {"request_id":channel.request_id, "steps":[step()]}
    assert not channel.call("propose_syntax",args)[1]
    monkeypatch.setattr(d, "_proposal_current", lambda:False)
    with pytest.raises(ai.AIError):
        channel.finish()
    assert not f.ran and not d.s.plans and not channel.box.wants
