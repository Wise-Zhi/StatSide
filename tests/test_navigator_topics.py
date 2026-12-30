"""Navigator hints travel only on the proposing SDK turn, apart from authorization."""

from copy import deepcopy

import pytest

from statside import agent, ai, tools, turn_tools
from test_desk import ask, my_files  # noqa: F401
from test_desktop_harness_integrity import BATCH, FEMALE, FILTER, FULL, PAIR, confirmed, desktop  # noqa: F401
from typed_fixture import typed  # noqa: F401


PLAN = {"items": [{"steps": [PAIR]}]}
PROPOSALS = [("propose_analysis", BATCH), ("propose_scope", FEMALE), ("propose_plan", PLAN)]
TOPIC = "学生焦虑与社会支持的 Pearson 相关"


def channel_for(typed, question=FULL):
    box = agent.Box(typed.d)
    box.begin(question)
    channel = turn_tools.PlanningChannel(box)
    channel.start()
    return channel


def call(channel, name, fields):
    return channel.call(name, {"request_id": channel.request_id, **fields})


def test_only_current_proposal_envelopes_advertise_a_topic(typed):
    channel = channel_for(typed)
    expected = {name for name, _ in PROPOSALS}
    for tool in channel.tools:
        schema = tool["inputSchema"]
        if tool["name"] not in expected:
            assert "navigator_topic" not in repr(schema)
            continue
        expected.remove(tool["name"])
        hint = schema["properties"]["navigator_topic"]
        assert hint["type"] == "string" and "navigator_topic" not in schema["required"]
        assert hint["maxLength"] == 48
        assert all(token in hint["description"].lower() for token in
                   ("population", "variables", "task summary", "method", "significance", "numbers",
                    "conclusions", "commands", "q3", "welch"))
        assert "No method" not in hint["description"]
        assert repr(schema).count("navigator_topic") == 1
    assert not expected and "navigator_topic" not in repr(tools.ProposalBox().tools)
    assert "navigator_topic" not in repr(channel.box.tools)
    channel.box.explanation_only = True
    assert {t["name"] for t in channel.tools} == {"ask_user"}


@pytest.mark.parametrize("name,fields", PROPOSALS)
@pytest.mark.parametrize("summary", [
    "仅女生的焦虑与支持相关", "一年级女生减男生的 Welch t 检验", "Q3 与 Q12_R 的 Pearson 相关",
    "Welch t-test for first-year girls vs boys", "First-year students’ anxiety and support",
    "女生的焦虑与支持（Spearman 相关）", "X" * 48,
])
def test_topic_published_only_after_successful_handoff(typed, name, fields, summary):
    channel = channel_for(typed, FILTER if name == "propose_scope" else FULL)
    assert channel.box.navigator_topic == ""
    payload = deepcopy(fields) | {"navigator_topic": summary}
    receipt, bad = call(channel, name, payload)
    assert not bad and receipt["executed"] is False
    assert not channel.box.navigator_topic and not channel.box.wants
    assert payload == fields | {"navigator_topic": summary}
    assert summary not in repr((receipt, channel.pending, channel.review, channel.correction))
    assert not channel.finish()
    assert channel.box.navigator_topic == summary
    assert channel.box.wants[0] == ("plan" if name == "propose_plan" else "scope")
    assert summary not in repr(channel.box.wants) and "navigator_topic" not in repr(channel.box.wants)
    assert not typed.f.ran and not typed.reviews and not typed.d.s.plans


@pytest.mark.parametrize("name,fields", PROPOSALS)
def test_display_hint_never_reaches_review_or_execution(typed, name, fields):
    question = FILTER if name == "propose_scope" else FULL
    receipt, bad = typed.send(question, name, fields | {"navigator_topic": TOPIC})
    assert not bad and TOPIC not in repr(receipt) and len(typed.turns) == 1
    box = typed.d.brain.live.box
    assert box.navigator_topic == TOPIC and not typed.reviews and not typed.f.ran
    assert TOPIC not in repr((box.wants, typed.d.agreed, typed.d._scope_offer, typed.d.log))
    typed.f.outputs = ["../oms_scope/pairs_female" if name == "propose_scope" else "sav_correlation"]
    if name == "propose_plan":
        selected = deepcopy(typed.d.agreed)
        typed.allow = True
        ask(typed.d, typed.f, "就按这个做")
        assert typed.reviews[0]["proposal"] == {"approved_plan": selected}
        assert len(typed.turns) == 2 and typed.d.brain.live.box.navigator_topic == ""
    else:
        offer = typed.d._scope_offer
        assert TOPIC not in offer._approved_text
        typed.confirm(offer, allow=True)
        assert len(typed.turns) == 1
    assert len(typed.reviews) == len(typed.f.ran) == len(typed.d.s.done) == 1
    record, = typed.d.s.done.values()
    assert not typed.d.s.review_issue(record) and not typed.d.s._tool_tickets
    assert TOPIC not in repr((typed.inputs, typed.reviews, typed.answer_reviews, typed.d.chat["plans"],
                              typed.d.log, record, typed.f.ran))
    assert "navigator_topic" not in repr((typed.reviews, typed.answer_reviews, record["steps"]))
    if name != "propose_plan":
        ask(typed.d, typed.f, "确认范围")
        assert len(typed.turns) == len(typed.reviews) == len(typed.f.ran) == len(typed.d.s.done) == 1
        assert not typed.d._scope_offer and not typed.d.s._tool_tickets


def test_mcp_retries_ignore_label_changes_but_preserve_the_approved_filter(typed):
    def script(channel):
        def propose(fields):
            return tools.answer(channel, {
                "jsonrpc": "2.0", "method": "tools/call", "id": 1,
                "params": {"name": "propose_scope", "arguments": dict(fields, request_id=channel.request_id)}
            })["result"]

        first = propose({k: v for k, v in FEMALE.items() if k != "controls"} | {"navigator_topic": "Old"})
        assert first["isError"] and "Old" not in repr(first) and "Old" not in repr(channel.correction)
        second = propose(FEMALE | {"navigator_topic": TOPIC})
        assert not second["isError"] and TOPIC not in repr(second) and not channel.box.navigator_topic
        return "OK"

    typed.turn(FILTER, script)
    assert typed.d.brain.live.box.navigator_topic == TOPIC
    offer = typed.d._scope_offer
    assert offer.sample["mode"] == "include" and offer.sample["levels"] == ["女"]
    typed.confirm(offer, allow=False)
    assert not typed.f.ran and not typed.d.s.done and TOPIC not in repr(typed.reviews)


def test_late_proposal_cannot_relabel_a_completed_turn(typed):
    channel = channel_for(typed)
    assert not call(channel, "propose_analysis", BATCH | {"navigator_topic": TOPIC})[1]
    assert not channel.finish() and channel.box.navigator_topic == TOPIC
    before = deepcopy(channel.box.wants)
    assert call(channel, "propose_scope", FEMALE | {"navigator_topic": "late"})[1]
    assert channel.box.navigator_topic == "" and channel.box.wants == before
    assert not channel.finish() and not typed.f.ran


@pytest.mark.parametrize("name,fields", PROPOSALS)
def test_bad_metadata_is_discarded_without_rejecting_the_original_proposal(typed, name, fields):
    channel = channel_for(typed)
    baseline, bad = call(channel, name, fields)
    assert not bad and not channel.finish()
    original = deepcopy(channel.box.wants)
    for value in (False, True, 5, None, [], {"reference": "forged"}, "", " ", "x" * 256,
                  "\nTitle", "a\tb", "a\r\nb", "a\x00b", "a\u202eb", "a\u200bb", "a\u2028b",
                  "/* injected */", "*/", "* comment.", "x\n> /undo", "a /run", "x <system>",
                  "# instruction", "tool: execute", "p < .05", "F = 42", "n５", "x²", "全部。",
                  "答案" * 24 + "外", "Q3 -- comment", "n 123", "Q3\nEXECUTE", "Q3 */ EXECUTE."):
        channel.box.begin(FULL)
        channel.start()
        reply, bad = call(channel, name, fields | {"navigator_topic": value})
        assert not bad and reply == baseline, value
        assert not channel.finish()
        assert channel.box.navigator_topic == "" and channel.box.wants == original, value
    assert not typed.f.ran and not typed.reviews and not typed.d.s.plans


@pytest.mark.parametrize("next_topic", ["Stress and support", None])
def test_only_the_successful_retry_can_set_the_hint(typed, next_topic):
    channel = channel_for(typed)
    receipt, bad = call(channel, "propose_scope", BATCH | {"navigator_topic": TOPIC})
    assert bad and not receipt["executed"] and TOPIC not in repr(channel.correction)
    fields = BATCH if next_topic is None else BATCH | {"navigator_topic": next_topic}
    assert not call(channel, "propose_analysis", fields)[1]
    assert not channel.finish() and channel.box.navigator_topic == (next_topic or "")
    assert channel.box.wants == ("scope", {"mode": "all", "batch": [PAIR]})


def test_metadata_retry_cannot_change_a_filter(typed):
    channel = channel_for(typed, FILTER)
    incomplete = {k: v for k, v in FEMALE.items() if k != "controls"}
    assert call(channel, "propose_scope", incomplete | {"navigator_topic": TOPIC})[1]
    assert call(channel, "propose_scope", FEMALE | {"levels": ["男"], "navigator_topic": "Other"})[1]
    with pytest.raises(ai.AIError):
        channel.finish()
    assert not channel.box.navigator_topic and not channel.box.wants and not typed.f.ran


@pytest.mark.parametrize("failure", ["wrong-id", "duplicate", "stale", "invalid-plan", "none", "no-topic"])
def test_reused_runtime_cannot_carry_a_label_to_another_turn(typed, failure):
    channel = channel_for(typed)
    assert not call(channel, "propose_analysis", BATCH | {"navigator_topic": TOPIC})[1]
    assert not channel.finish() and channel.box.navigator_topic == TOPIC
    previous = channel.request_id
    channel.box.begin(FULL)
    channel.start()
    assert channel.request_id != previous and channel.box.navigator_topic == ""
    fields = BATCH | {"navigator_topic": "Next topic"}
    if failure == "wrong-id":
        assert call(channel, "propose_analysis", fields | {"request_id": previous})[1]
    elif failure == "duplicate":
        assert not call(channel, "propose_analysis", fields)[1]
        assert call(channel, "propose_plan", PLAN | {"navigator_topic": TOPIC})[1]
    elif failure == "stale":
        assert not call(channel, "propose_analysis", fields)[1]
        channel.box.desk.chat["id"] += "-stale"
    elif failure == "invalid-plan":
        bad = {"items": [{"steps": [{"method": "ttest", "targets": ["S1"], "group": "grade"}]}]}
        assert not call(channel, "propose_plan", bad | {"navigator_topic": TOPIC})[1]
    if failure in ("none", "no-topic"):
        if failure == "no-topic":
            assert not call(channel, "propose_analysis", BATCH)[1]
        assert not channel.finish()
    else:
        with pytest.raises(ai.AIError):
            channel.finish()
        assert not channel.box.wants
    assert channel.box.navigator_topic == "" and not typed.f.ran and not typed.reviews


@pytest.mark.parametrize("failure", ["disconnect", "error"])
def test_transport_failure_after_receipt_has_no_published_label(confirmed, failure):
    h = confirmed
    h.failure = failure
    h.send(FILTER, ("propose_scope", FEMALE | {"navigator_topic": TOPIC}))
    assert not h.calls[-1][-1] and not h.d._scope_offer and not h.d.brain.live.box.navigator_topic
    assert not h.reviews and not h.f.ran and not h.d.s.plans


def test_hint_is_never_a_step_field_or_a_custom_syntax_option(typed):
    for name, args in (
        ("propose_analysis", dict(mode="all", steps=[PAIR | {"navigator_topic": TOPIC}])),
        ("propose_syntax", dict(steps=[dict(method="syntax", syntax="FREQUENCIES gender.")], navigator_topic=TOPIC)),
    ):
        channel = channel_for(typed)
        _, bad = call(channel, name, args)
        assert bad
        with pytest.raises(ai.AIError):
            channel.finish()
        assert not channel.box.wants and not channel.box.navigator_topic and not typed.f.ran
