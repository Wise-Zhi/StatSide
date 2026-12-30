"""Desktop SDK recovery with in-memory JSON-RPC, no subprocess, sockets or provider."""
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import deepseek_harness
import pytest
from deepseek_harness import DeepSeekHarness, HarnessClient
from deepseek_harness.errors import TransportClosedError

from test_desk import ask, my_files  # noqa: F401
from test_desktop_harness_integrity import PAIR, confirmed, desktop  # noqa: F401
from test_turn_tools import PLAIN, form

EXPLAIN = "解释一下什么是相关？"


@pytest.fixture
def sdk(confirmed, monkeypatch):
    # Use the SDK's actual session and recovery logic with only its JSON-RPC wire replaced.
    d, f = confirmed.d, confirmed.f
    state = SimpleNamespace(desktop=d, window=f, harness=confirmed, processes=[], queries=[],
                            resumes=[], fail="", proposals=[], tools=[])

    def respond(channel, text):
        if channel.question == PLAIN:
            state.proposals.append(channel.call("propose_analysis", form(channel)))
        return "说明。"

    state.respond = respond

    def start(client):
        if client._proc is None:
            proc = Mock(stdin=None, stdout=iter(()))
            proc.poll.return_value = None
            proc.wait.side_effect = lambda **_: setattr(proc.poll, "return_value", 0)
            state.processes.append(proc)
            client._proc = proc
            client._reader_thread = None

    def write(client, message):
        method, params = message["method"], message.get("params", {})
        if method == "session/resume":
            state.resumes.append(params["sessionId"])
            if state.fail == "resume":
                raise TransportClosedError("resume pipe closed")
            if state.fail == "declined":
                return client._handle_message({"id": message["id"], "error": {
                    "code": -32001, "message": "unknown session"}})
        if method != "session/query":
            assert method in {"initialize", "shutdown", "session/resume"}
            return client._handle_message({"id": message["id"], "result": {}})
        sid, text = params["sessionId"], params["contentBlocks"][0]["text"]
        channel = d.brain.live.channel
        state.queries.append((sid, text, channel.request_id))
        state.tools.append({tool["name"] for tool in channel.tools})
        if client._proc.poll() is not None:
            raise TransportClosedError("dead process")
        answer = state.respond(channel, text)
        if state.fail == "query":
            raise TransportClosedError("lost after delivery")
        mid = str(len(state.queries))
        client._handle_message({"id": message["id"], "result": {"kind": "prompt", "messageId": mid}})

        def event(kind, **data):
            client._handle_message({"method": "session.event", "params": {
                "sessionId": sid, "event": {"type": kind, "data": data}}})

        event("agent/inbox/spliced", inserted=[{"id": mid}])
        event("assistant/message", message={"content": [{"type": "text", "text": answer}]})
        event("turn/end", reason={"kind": "completed"})
        client._handle_message({"method": "session.status", "params": {"sessionId": sid, "status": "idle"}})

    monkeypatch.setattr(HarnessClient, "start", start)
    monkeypatch.setattr(HarnessClient, "_write_message", write)
    monkeypatch.setattr(deepseek_harness, "DeepSeekHarness", DeepSeekHarness)
    return state


def confirm_batch(sdk):
    d, f, h = sdk.desktop, sdk.window, sdk.harness
    offer = d._scope_offer
    assert offer and offer.question == PLAIN and offer.sample == {"mode": "all", "batch": [PAIR]}
    assert d.s.analysis_hold and not f.ran and not d.s.done and not d.s.plans and not h.reviews
    count = len(sdk.queries)
    h.review = lambda request: request["review_id"]
    f.outputs = ["sav_correlation"]
    ask(d, f, "确认范围")
    review, = h.reviews
    assert review["user_message"] == PLAIN and review["proposal"] == offer.sample
    assert review["review_id"] not in {q[2] for q in sdk.queries}
    assert len(sdk.queries) == count and offer.consumed and not d._scope_offer
    assert len(f.ran) == len(d.s.done) == 1 and not d.s.analysis_hold


def test_plain_questions_keep_the_session_and_tool_set(sdk):
    d, f = sdk.desktop, sdk.window
    for q in (EXPLAIN, EXPLAIN, PLAIN):
        ask(d, f, q)
        _, text, rid = sdk.queries[-1]
        assert f"<user_message>\n{q}\n</user_message>" in text
        assert json.loads(text.rsplit("\n\nStatSide ", 1)[1]) == {"request_id": rid}
    first, repeat, analysis = sdk.queries
    assert first[0] == repeat[0] == analysis[0] and len(sdk.processes) == 1 and not sdk.resumes
    assert len({q[2] for q in sdk.queries}) == 3
    assert '"items"' in first[1] and '"items"' not in repeat[1] and '"items"' not in analysis[1]
    assert sdk.tools[0] == sdk.tools[1] == sdk.tools[2]
    assert {"ask_user", "inspect_variables", "propose_analysis"} <= sdk.tools[0]
    confirm_batch(sdk)


def test_permission_switch_reseeds_only_the_new_session(sdk):
    d, f = sdk.desktop, sdk.window
    ask(d, f, EXPLAIN)
    ask(d, f, EXPLAIN)
    # Only an explicitly restricted SDK channel changes permissions, never the wording.
    runtime = d.brain.live
    runtime.box.begin(EXPLAIN)
    runtime.box.explanation_only = True
    limited, _ = runtime.ask(d.chat["session"], EXPLAIN)
    assert sdk.tools[-1] == {"ask_user"} and len(sdk.processes) == 2
    ask(d, f, PLAIN)
    first, repeat, restricted, analysis = sdk.queries
    assert len(sdk.processes) == 3 and not sdk.resumes
    assert first[0] == repeat[0] != analysis[0]
    assert restricted[0] == limited and limited not in (first[0], analysis[0])
    assert len({q[2] for q in sdk.queries}) == 4 and "propose_analysis" in sdk.tools[-1]
    assert '"items"' in first[1] and '"items"' not in repeat[1]
    assert PLAIN in analysis[1] and analysis[1].count('"reverse_confirmed"') == 1
    assert json.dumps({s["id"]: s["items"] for s in d.setup["scales"]}) in analysis[1]
    confirm_batch(sdk)


def test_followup_explanation_receives_current_verified_results(sdk, monkeypatch):
    from test_reviewed_answers import cite, isolated_reviewer, read_step, verdict
    d, f = sdk.desktop, sdk.window
    ask(d, f, PLAIN)
    confirm_batch(sdk)
    lines = d._verified_lines()
    assert lines
    record, = d.s.done.values()
    observed, reviews = [], []
    def read_current(channel, text):
        assert not d.brain.live.box.seen_results
        observed.append(read_step(record)(d.brain.live))
        return "两者呈负相关，不能由此确定因果关系。"
    def approve(request):
        reviews.append(request)
        return verdict(request, "explain", cite(record))
    isolated_reviewer(d, monkeypatch, approve)
    sdk.respond = read_current
    q = "解释上一条相关分析。"
    ask(d, f, q)
    analysis, explanation = sdk.queries
    assert len(sdk.processes) == 1 and not sdk.resumes
    assert analysis[0] == explanation[0] and analysis[2] != explanation[2]
    assert all("results_so_far" not in turn[1] for turn in (analysis, explanation))
    review, = reviews
    assert record["record_ref"] not in explanation[1] and "−.34" not in explanation[1]
    evidence, = review["records"]
    assert evidence["record_ref"] == record["record_ref"] and evidence["request"] == PLAIN
    assert evidence["steps"][0]["lines"][0] == record["result"]["steps"][0]["lines"][0]
    step, = evidence["steps"]
    assert step["arguments"] == observed[0]["arguments"] and step["sources"] == observed[0]["sources"]
    assert q in explanation[1] and sdk.tools[0] == sdk.tools[1]
    assert d.log[-2][0] == "StatSide" and "−.34" in str(d.log[-2][1])
    assert d.log[-1] == ("AI", [review["draft"]])
    assert len(f.ran) == len(sdk.proposals) == len(sdk.harness.reviews) == 1


@pytest.mark.parametrize("restart", [False, True])
def test_clarification_selection_preserves_original_question_for_review(sdk, monkeypatch, restart):
    from test_reviewed_answers import isolated_reviewer, verdict
    d, f = sdk.desktop, sdk.window
    original = "只讲相关检验的假设，不要分析我的数据。"
    choices = ["Pearson", "Spearman"]
    clarification = {"question": "你要了解哪一种方法？", "options": choices}
    ignored = "已执行 p = .005。"
    final = "需要关注线性关系与异常值。"
    reviews = []
    def respond(channel, text):
        if channel.question == original:
            result, bad = channel.call("ask_user", clarification)
            assert not bad and result["waiting"]
            return ignored
        assert channel.question == choices[0]
        return final
    def review(request):
        reviews.append(request)
        return verdict(request, "clarify" if request["clarification"] else "teaching")
    sdk.respond = respond
    isolated_reviewer(d, monkeypatch, review)
    ask(d, f, original)
    assert d.choices == choices and reviews[0]["clarification"] == clarification
    assert not reviews[0]["draft"] and ignored not in str(d.log)
    if restart:
        d.brain.close()
        sdk.fail = "declined"
    ask(d, f, "1")
    assert len(reviews) == len(sdk.queries) == 2 and reviews[-1]["question"] == choices[0]
    context = reviews[-1]["prior_clarification"]
    assert context["question"] == original and clarification["question"] in context["prompt"]
    assert all(option in context["prompt"] for option in choices)
    assert not reviews[-1]["records"] and final in str(d.log[-1]) and not f.ran
    assert all(ignored not in frame for frame in f.seen)
    if restart:
        assert original in sdk.queries[-1][1] and "Spearman" in sdk.queries[-1][1]
        assert sdk.queries[0][0] != sdk.queries[-1][0]
    else:
        assert sdk.queries[0][0] == sdk.queries[-1][0]


@pytest.mark.parametrize("fault", ["exit", "stdout"])
def test_disconnect_between_questions_starts_cleanly(sdk, fault):
    d, f = sdk.desktop, sdk.window
    ask(d, f, EXPLAIN)
    client = d.brain.live.h.client
    if fault == "exit":
        client._proc.poll.return_value = 0
    else:
        client._reader_thread = threading.Thread()  # Reader ended before the process exited.
    client._reader_loop()
    ask(d, f, EXPLAIN)
    first, second = sdk.queries
    assert len(sdk.processes) == 2 and not sdk.resumes
    assert first[0] != second[0] and '"items"' in second[1] and d.chat["session"] == second[0]
    assert not f.ran


def test_lost_reply_never_replays_a_proposal(sdk):
    d, f = sdk.desktop, sdk.window
    sdk.fail = "query"
    ask(d, f, PLAIN)
    assert len(sdk.queries) == 1 and len(sdk.processes) == 1
    assert len(sdk.proposals) == 1 and sdk.proposals[0][0]["executed"] is False
    assert not f.ran and d.s.analysis_hold and not d.chat["session"]
    assert not d._scope_offer and not d.s.plans and not d.s.done
    ask(d, f, "确认范围")
    assert len(sdk.queries) == 1 and not sdk.harness.reviews and not f.ran
    sdk.fail = ""
    ask(d, f, PLAIN)
    first, second = sdk.queries
    assert len(sdk.processes) == 2 and not sdk.resumes
    assert first[0] != second[0] and first[2] != second[2] and '"items"' in second[1]
    assert len(sdk.proposals) == 2 and all(not bad and not r["executed"] for r, bad in sdk.proposals)
    confirm_batch(sdk)


def test_transport_loss_during_resume_cannot_fall_through_to_query(sdk):
    d, f = sdk.desktop, sdk.window
    ask(d, f, EXPLAIN)
    d.brain.close()
    sdk.fail = "resume"
    ask(d, f, EXPLAIN)
    assert sdk.resumes == [sdk.queries[0][0]]
    assert len(sdk.queries) == 1 and not d.chat["session"] and not f.ran
    sdk.fail = ""
    ask(d, f, EXPLAIN)
    first, recovered = sdk.queries
    assert first[0] != recovered[0] and '"items"' in recovered[1]
    assert len(sdk.processes) == 3 and sdk.resumes == [first[0]]
    assert not d._scope_offer and not sdk.proposals and not sdk.harness.reviews and not f.ran


def test_declined_resume_can_start_one_new_query_but_cannot_execute(sdk):
    d, f = sdk.desktop, sdk.window
    ask(d, f, EXPLAIN)
    d.brain.close()
    sdk.fail = "declined"
    ask(d, f, PLAIN)
    first, recovered = sdk.queries
    assert sdk.resumes == [first[0]] and len(sdk.processes) == 2
    assert first[0] != recovered[0] == d.chat["session"] and first[2] != recovered[2]
    assert recovered[1].count('"reverse_confirmed"') == 1 and len(sdk.proposals) == 1
    confirm_batch(sdk)
