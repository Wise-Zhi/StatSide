"""Desktop -> Harness tools -> one-shot review -> recorded SPSS output.

Exercise the real Desk, Brain, Agent.ask and PlanningChannel with a scripted
SDK transport, independent review responses, an in-memory relay and FakeSpss.
"""
import json
import shutil
import socket
import subprocess
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import deepseek_harness
import pytest

from statside import (agent, ai, connect, desk, intent, interpretation, lang, naming,
                      scope, sense, spss, stream, turn_review, turn_tools)
from test_desk import FakeSpss, NoWindow, SAV, ask, my_files  # noqa: F401

FILTER = "只看女生，计算焦虑和社会支持的 Pearson 相关。"
FULL = "计算全样本焦虑和社会支持的 Pearson 相关。"
PAIR = dict(method="correlation", kind="pearson", targets=["S1", "S2"])
FEMALE = dict(PAIR, mode="include", field="gender", levels=["女"], controls=[])
BATCH = dict(mode="all", steps=[PAIR])


def forbidden(name):
    def stop(*args, **kwargs):
        # pytest.fail escapes the desktop and SDK's exception-to-message wrappers.
        pytest.fail(f"Unexpected desktop path: {name}")
    return stop


class Harness:
    """Script tool requests at Session.run, never manufacture a preview or ticket."""

    def __init__(self, d, f):
        self.d, self.f = d, f
        self.turns, self.calls, self.reviews = [], [], []
        self.answer_reviews = []
        self.expected = None
        self.actions = []
        self.failure = None
        self.review = forbidden("unsolicited independent review")

    def run(self, text):
        current = self.d.listening
        channel = current.channel
        if not isinstance(channel, turn_tools.PlanningChannel) or not channel.active or channel.sealed:
            pytest.fail("PlanningChannel.start did not open the SDK turn")
        if self.expected is None or channel.question != self.expected:
            pytest.fail("Unexpected SDK request, including a possible replay during confirmation")
        if channel.question not in text or channel.request_id not in text:
            pytest.fail("SDK input lost the original request or its turn ID")
        if (self.d.setup, self.d.sure) != self.before or self.f.ran or self.d.s.done or self.d.s.plans:
            pytest.fail("Scoring or analysis changed before the SDK received the request")
        self.turns.append((channel.question, channel.request_id, {t["name"] for t in channel.tools}))
        if self.failure == "before":
            raise TimeoutError("synthetic transport failure")
        for name, args in self.actions:
            args = deepcopy(args)
            if name in {"propose_analysis", "propose_scope"}:
                args.setdefault("request_id", channel.request_id)
            reply, bad = channel.call(name, args)
            self.calls.append((name, args, deepcopy(reply), bad))
            if (self.d.setup, self.d.sure) != self.before:
                pytest.fail("Tool applied a scoring change without consent")
            if self.f.ran or self.d.s.done or self.d.s.plans or self.d._scope_offer:
                pytest.fail("A tool call committed before Harness completed")
        if self.failure == "disconnect":
            current.tap.turn.failed(TimeoutError("synthetic stream interruption"))
        reason = "error" if self.failure == "error" else "completed"
        return SimpleNamespace(finish_reason=reason, events=[], final_response="OK")

    def reviewer(self, client, house, instructions, payload):
        request = json.loads(payload)
        assert client is self.d and client.listening is None
        if request.get("purpose") == "answer":
            assert request["review_id"] not in {rid for _, rid, _ in self.turns}
            self.answer_reviews.append(request)
            return json.dumps({"review_id": request["review_id"], "kind": "answer", "citations": []})
        assert not self.f.ran and not self.d.s.done and not self.d.s.plans
        self.reviews.append(request)
        return self.review(request)

    def send(self, question, *actions):
        self.expected, self.actions = question, actions
        self.before = deepcopy(self.d.setup), self.d.sure
        count = len(self.turns)
        try:
            ask(self.d, self.f, question)
        finally:
            self.expected = None
        assert len(self.turns) == count + 1
        received, rid, names = self.turns[-1]
        assert received == question and rid and self.d.brain.live.channel.sealed
        assert {name for name, _ in actions} <= names

    def idle(self):
        assert not self.f.ran and not self.d.s.done and not self.d.s.plans
        assert not self.d.agreed and not self.d.pending and not self.d._reference_choice

    def propose(self, question=FILTER, name="propose_scope", candidate=FEMALE):
        self.send(question, ("inspect_variables", {"fields": ["gender"]}), (name, candidate))
        self.idle()
        assert not self.reviews and self.d.s.analysis_hold
        assert not self.calls[-2][-1] and not self.calls[-1][-1]
        receipt = self.calls[-1][2]
        assert receipt["recorded"] is True and receipt["executed"] is False
        offer = self.d._scope_offer
        assert offer and offer.via_tool and not offer.consumed and offer.question == question
        assert not self.d.brain.live.channel.active
        return offer


@pytest.fixture
def desktop(tmp_path, monkeypatch, my_files, preserve_ui_language):
    for module, names in (
        (lang, ("guess", "preference")), (turn_review, ("needs_result",)), (intent, ("read",)),
        (scope, ("issue",)), (sense, ("teaching",)), (connect, ("require_inference",)),
        (ai, ("model_urlopen", "_post")), (naming, ("quick",)), (spss, ("run", "_call")),
        (socket, ("getaddrinfo",)), (socket.socket, ("connect", "bind")), (subprocess, ("Popen",)),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden(f"{module.__name__}.{name}"))

    house = connect.House("openai-completions", "https://fixture.invalid/v1", "fixture", "dummy", "other")
    monkeypatch.setattr(connect, "house", lambda *_: house)
    monkeypatch.setattr(spss, "home", lambda: None)
    monkeypatch.setattr(desk.process, "ready", lambda: False)
    monkeypatch.setattr(desk.process, "fetch", forbidden("PROCESS download"))
    monkeypatch.setattr(agent, "_quiet", lambda: None)
    monkeypatch.setattr(agent, "serve", lambda *_: (Mock(), "https://tools.invalid", "dummy"))

    def relay(*args, **kwargs):
        tap = Mock(url=house.url)

        def begin():
            tap.turn = stream.Turn()
            return tap.turn

        tap.begin = begin
        return tap

    monkeypatch.setattr(stream, "Tap", relay)
    path = tmp_path / "sample.sav"
    shutil.copyfile(SAV, path)
    f = FakeSpss(path)
    f.outputs = []  # Only a positive execution test supplies a matching OMS file.
    brain = desk.Brain(tmp_path / "home")
    d = desk.Desk(f, brain.home / "settings.json", ai.Config(), NoWindow(), brain=brain)
    h = Harness(d, f)
    monkeypatch.setattr(d, "oops", lambda e: pytest.fail(f"Unexpected {type(e).__name__}: {e}"))
    monkeypatch.setattr(interpretation, "ask", h.reviewer)
    client = SimpleNamespace(_proc=SimpleNamespace(poll=lambda: None), close=Mock())
    session = SimpleNamespace(run=h.run)
    sdk = SimpleNamespace(client=client, start_session=lambda sid: session,
                          resume_session=forbidden("unexpected resume"), close=Mock())
    monkeypatch.setattr(deepseek_harness, "DeepSeekHarness", lambda **kwargs: sdk)
    try:
        d.tick()
        d.tick()
        assert d.key and d.s.ds is not None and not h.turns and not f.ran
        yield h
    finally:
        brain.close()


@pytest.fixture
def confirmed(desktop):
    h = desktop
    assert h.d._score_offer and not h.d.sure
    ask(h.d, h.f, "确认计分")
    assert h.d.sure and not h.d._score_offer and not h.turns
    return h


@pytest.mark.parametrize("question", [
    "Q3是反向题吗？", "Q3不是反向题，先别改", "Q3 Q5", "请将 Q3 设为反向题", "反向题是 Q3", "没有反向题",
    "Is Q3 reverse scored?", "reverse items are Q3", "no reverse items",
    "全部分析", "重新分析", "写报告", "导出 ZIP", "做个复现包", "安装 PROCESS", "改回去",
    "剔除", "不剔除", "看语法", "看详细结果", "量表1是压力", "只换成等方差行",
    "run everything", "run again", "write the report", "download PROCESS", "show the syntax",
    "show details", "details", "remove suspicious responses", "Make a replication package",
    "Do not export anything, just explain it.",
    "不要导出，只算相关", "不用PROCESS做中介分析", FILTER,
    "For women only, correlate anxiety and social support.", "只看前100行，算焦虑和社会支持的相关",
    "控制年龄后焦虑和社会支持的偏相关", "解释一下什么是相关？", "Explain correlation.",
    "只看女生，算焦虑和社会支持的相关并解释结果。", "For women only, calculate and explain the correlation.",
    "Please reply in English.", "请用中文回答",
])
def test_plain_messages_reach_harness_first(confirmed, monkeypatch, question):
    h = confirmed
    for name in ("report", "pack", "get_process", "put_back", "syntax", "detail", "paper",
                 "run_plan", "redo", "load", "check"):
        if hasattr(h.d, name):
            monkeypatch.setattr(h.d, name, forbidden(name))
    before = deepcopy(h.d.setup), h.d.sure, h.d.stamp, h.d.chat["id"]
    h.send(question)
    assert not h.calls and not h.reviews and not h.d._scope_offer and not h.d._score_offer
    assert (h.d.setup, h.d.sure, h.d.stamp, h.d.chat["id"]) == before
    assert not h.d.brain.live.channel.active and not h.d.brain.live.box.explanation_only
    assert {"inspect_variables", "propose_analysis", "propose_scope"} <= h.turns[0][2]
    assert "analyse" not in h.turns[0][2]
    h.idle()


def test_inspect_real_dictionary_before_scoring(desktop):
    h = desktop
    before = deepcopy(h.d.setup)
    h.send("Q3是反向题吗？请核对性别编码和人数。",
           ("inspect_variables", {"fields": ["gender", "S1"]}))
    (_, _, result, bad), = h.calls
    gender, scale = result["fields"]
    assert not bad and result["rows"] == gender["nonmissing_n"] == 326
    assert gender["id"] == "gender"
    assert sorted((r["code"], r["label"], r["nonmissing_n"]) for r in gender["coded_levels"]) == [
        (1, "男", 151), (2, "女", 175)]
    assert scale["id"] == "S1" and scale["reversed"] == ["Q3", "Q7"] and not scale["confirmed"]
    assert h.d.setup == before and not h.d.sure and not h.reviews
    h.idle()


@pytest.mark.parametrize("dispute", ["反向题不对", "the reverse items are wrong"])
def test_item_list_after_disputed_scoring_is_a_user_message(desktop, dispute):
    h = desktop
    before = deepcopy(h.d.setup)
    h.send(dispute)
    h.send("Q3 Q5")
    assert [turn[0] for turn in h.turns] == [dispute, "Q3 Q5"]
    assert h.d.setup == before and not h.d.sure and not h.d._score_offer
    assert not h.calls and not h.reviews
    h.idle()


def scoring_tool(h, question):
    scale = h.d.setup["scales"][0]
    changes = [{"id": scale["id"], "name": scale["name"], "reverse": ["Q3"]}]
    return "set_scales", {"evidence": question, "scales": changes}


@pytest.mark.parametrize("question,response,apply", [
    ("Q3不是反向题，先别改", "取消", False),
    ("Q3是反向题，请只把 Q3 设为反向题", "确认计分", True),
    ("反向题是 Q3", "confirm scoring", True),
    ("Reverse only Q3.", "confirm scoring", True),
])
def test_scoring_candidate_is_detached_until_explicit_consent(desktop, question, response, apply):
    h = desktop
    before = deepcopy(h.d.setup)
    h.send(question, scoring_tool(h, question))
    assert not h.calls[-1][-1] and h.calls[-1][2]["reverse_confirmed"] is False
    assert h.d._score_offer and not h.d.sure and h.d.setup == before
    h.idle()
    ask(h.d, h.f, response)
    assert not h.d._score_offer and not h.reviews and len(h.turns) == 1
    if apply:
        assert h.d.sure and h.d.setup["scales"][0]["reverse"] == ["Q3"]
    else:
        assert h.d.setup == before and not h.d.sure
    h.idle()


@pytest.mark.parametrize("interruption", ["disconnect", "new-question"])
def test_stale_scoring_candidate_cannot_be_applied(desktop, interruption):
    h = desktop
    question = "请只将 Q3 设为反向题"
    before = deepcopy(h.d.setup)
    if interruption == "disconnect":
        h.failure = "disconnect"
    h.send(question, scoring_tool(h, question))
    assert not h.calls[-1][-1] and h.calls[-1][2]["reverse_confirmed"] is False
    if interruption == "new-question":
        assert h.d._score_offer and h.d._score_offer[3] is not None
        h.send("标准差是什么？")
    assert not h.d._score_offer and not h.d.sure
    ask(h.d, h.f, "确认计分")
    assert not h.d.sure and h.d.setup == before and not h.reviews
    h.idle()


@pytest.mark.parametrize("question,tool,args,output,confirm", [
    (FULL, "propose_analysis", BATCH, "pairs_all", "confirm scope"),
    (FILTER, "propose_scope", FEMALE, "pairs_female", "确认范围"),
])
def test_only_confirmed_and_reviewed_candidate_executes_once(confirmed, question, tool, args, output, confirm):
    h = confirmed
    offer = h.propose(question, tool, args)
    sample = deepcopy(offer.sample)
    if tool == "propose_scope":
        assert sample["field"] == "gender" and sample["levels"] == ["女"] and sample["mode"] == "include"
    else:
        assert sample == {"mode": "all", "batch": [PAIR]}
    h.review = lambda data: data["review_id"]
    h.f.outputs = ["../oms_scope/" + output]
    ask(h.d, h.f, confirm)
    request, = h.reviews
    assert request["user_message"] == question and request["proposal"] == sample
    assert request["review_id"] != h.turns[0][1]
    assert offer.consumed and h.d._scope_offer is None and not h.d.s.analysis_hold
    assert len(h.f.ran) == len(h.d.s.done) == 1 and not h.f.outputs
    record, = h.d.s.done.values()
    assert record["question"] == question and record["record_ref"]
    step, = record["steps"]
    assert all(step[k] == v for k, v in PAIR.items())
    result, = record["result"]["steps"]
    assert result["table"]["pair_counts"][0][-1] == (175 if tool == "propose_scope" else 323)
    if tool == "propose_scope":
        assert step["selection"]["field"] == "gender" and step["selection"]["levels"] == ["女"]
    else:
        assert "selection" not in step
    ask(h.d, h.f, confirm)
    assert len(h.turns) == len(h.reviews) == len(h.f.ran) == 1


def test_wrong_population_output_cannot_be_saved_or_retried(confirmed):
    h = confirmed
    offer = h.propose()
    h.review = lambda data: data["review_id"]
    h.f.outputs = ["../oms_scope/pairs_all"]  # 323 valid pairs instead of the requested 175.
    ask(h.d, h.f, "确认范围")
    assert offer.consumed and not h.d._scope_offer and not h.f.outputs
    assert len(h.f.ran) == 1 and h.d.s.analysis_hold and not h.d.s.done
    ask(h.d, h.f, "确认范围")
    assert len(h.reviews) == len(h.turns) == len(h.f.ran) == 1 and not h.d.s.done


@pytest.mark.parametrize("candidate", ["wrong-group", "omitted-filter"])
def test_reviewer_veto_stops_a_valid_but_wrong_proposal(confirmed, candidate):
    h = confirmed
    if candidate == "wrong-group":
        offer = h.propose(candidate=FEMALE | {"levels": ["男"]})
        assert offer.sample["levels"] == ["男"]
    else:
        offer = h.propose(name="propose_analysis", candidate=BATCH)
        assert offer.sample["mode"] == "all"
    h.review = lambda _: "REJECT"
    ask(h.d, h.f, "确认范围")
    request, = h.reviews
    assert request["user_message"] == FILTER and request["proposal"] == offer.sample
    assert offer.consumed and h.d._scope_offer is None and h.d.s.analysis_hold
    ask(h.d, h.f, "确认范围")
    assert len(h.reviews) == len(h.turns) == 1
    h.idle()


@pytest.mark.parametrize("failure", ["before", "disconnect", "error"])
def test_failed_harness_turn_never_creates_consent(confirmed, failure):
    h = confirmed
    h.failure = failure
    h.send(FILTER, ("propose_scope", FEMALE))
    assert len(h.calls) == int(failure != "before")
    if h.calls:
        assert not h.calls[0][-1] and h.calls[0][2]["executed"] is False
    assert h.d.s.analysis_hold and not h.d._scope_offer and not h.d.chat["session"]
    ask(h.d, h.f, "确认范围")
    assert not h.reviews and len(h.turns) == 1
    h.idle()


@pytest.mark.parametrize("failure", ["network", "wrong-id", "changed-while-reviewing"])
def test_review_failure_consumes_consent(confirmed, failure):
    h = confirmed
    offer = h.propose()

    def review(request):
        if failure == "network":
            raise ai.AIError(ai.network_error())
        if failure == "wrong-id":
            return h.turns[0][1]
        h.d.setup["scales"][0]["reverse"] = ["Q3"]
        return request["review_id"]

    h.review = review
    ask(h.d, h.f, "确认范围")
    assert offer.consumed and not h.d._scope_offer and h.d.s.analysis_hold
    ask(h.d, h.f, "confirm scope")
    assert len(h.reviews) == len(h.turns) == 1
    h.idle()


@pytest.mark.parametrize("change", ["chat", "setup", "candidate", "active", "provider", "new-question"])
def test_stale_confirmation_does_not_even_request_review(confirmed, change, monkeypatch):
    h = confirmed
    offer = h.propose()
    if change == "chat":
        h.d.chat["id"] = "other-chat"
    elif change == "setup":
        h.d.setup["scales"][0]["reverse"] = ["Q3"]
    elif change == "candidate":
        offer.sample["levels"][0] = "男"
    elif change == "active":
        h.f.data = h.f.data | {"name": "Other"}
        h.d.tick()
    elif change == "provider":
        other = connect.House("openai-completions", "https://other.invalid/v1", "other", "dummy", "other")
        monkeypatch.setattr(connect, "house", lambda *_: other)
    else:
        h.send("解释一下相关系数的含义。")
    ask(h.d, h.f, "确认范围")
    assert not h.reviews and not h.d._scope_offer
    assert len(h.turns) == 1 + int(change == "new-question")
    h.idle()


@pytest.mark.parametrize("change", [{"levels": ["不存在"]}, {"field": "missing"}, {"request_id": "old"}])
def test_invalid_scope_never_becomes_a_preview(confirmed, change):
    h = confirmed
    h.send(FILTER, ("propose_scope", FEMALE | change))
    assert len(h.calls) == 1 and not h.d._scope_offer
    ask(h.d, h.f, "确认范围")
    assert not h.reviews and len(h.turns) == 1
    h.idle()


@pytest.mark.parametrize("tool", ["propose_analysis", "propose_scope"])
@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize("change", ["roles", "session", "dictionary", "revision"])
def test_regression_review_stays_bound_to_the_preview(confirmed, tool, when, change):
    h = confirmed
    d, f = h.d, h.f
    model = dict(method="regression", outcome="S1", predictors=["S2"], controls=["gender", "age"])
    args = (dict(mode="all", steps=[model]) if tool == "propose_analysis"
            else dict(mode="all", field="", levels=[], **model))
    offer = h.propose("控制性别和年龄后，用社会支持预测焦虑", tool, args)
    preview = deepcopy(offer.sample)
    assert preview == {"mode": "all", "batch": [model]}
    assert "S2 → S1" in "".join(d.log[-1][1])
    f.during = forbidden("stale regression reached the execution adapter")

    def change_context():
        if change == "roles":
            # ENTER would use the same columns in the same order. The roles still differ.
            step, = offer.sample["batch"]
            step["predictors"].append(step["controls"].pop(0))
            assert step["predictors"] + step["controls"] == ["S2", "gender", "age"]
        elif change == "dictionary":
            next(v for v in d.s.profile["variables"] if v["name"] == "age")["label"] = "changed"
        elif change == "session":
            d.chat["session"] = "other-session"
        else:
            d.s.new_chat()

    def review(request):
        assert request["proposal"] == preview and request["review_id"] != h.turns[-1][1]
        change_context()
        return request["review_id"]

    if when == "before":
        change_context()
    else:
        h.review = review
    ask(d, f, "确认范围")
    assert offer.consumed and not d._scope_offer and not d.s._tool_tickets and d.s.analysis_hold
    ask(d, f, "确认范围")
    assert len(h.reviews) == int(when == "during") and len(h.turns) == 1
    h.idle()


def test_second_proposal_invalidates_the_entire_turn(confirmed):
    h = confirmed
    h.send(FILTER, ("propose_scope", FEMALE), ("propose_analysis", BATCH))
    first, second = h.calls
    assert not first[-1] and first[2]["executed"] is False and second[-1]
    assert h.d.s.analysis_hold and not h.d._scope_offer
    ask(h.d, h.f, "确认范围")
    assert not h.reviews and len(h.turns) == 1
    h.idle()


def test_previous_request_id_cannot_authorize_another_turn(confirmed):
    h = confirmed
    h.send(FULL, ("inspect_variables", {"fields": ["gender"]}))
    previous = h.turns[0][1]
    h.send(FILTER, ("propose_scope", FEMALE | {"request_id": previous}))
    assert h.turns[1][1] != previous and h.calls[-1][-1]
    assert not h.d._scope_offer and h.d.s.analysis_hold
    ask(h.d, h.f, "确认范围")
    assert not h.reviews and len(h.turns) == 2
    h.idle()


def test_unconfirmed_scoring_does_not_arm_a_deferred_analysis(desktop):
    h = desktop
    h.send(FULL, ("propose_analysis", BATCH))
    assert not h.calls[-1][-1] and h.calls[-1][2]["executed"] is False
    assert h.d._score_offer and not h.d._scope_offer and not h.d.sure
    ask(h.d, h.f, "确认计分")
    assert h.d.sure and not h.d._scope_offer
    ask(h.d, h.f, "确认范围")
    assert len(h.turns) == 1 and not h.reviews
    h.idle()
