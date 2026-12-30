"""Script the SDK and its independent reviewer across multiple desktop turns."""

import json
import shutil
import socket
import subprocess
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import deepseek_harness
import pytest
from scipy import special  # noqa: F401  Load NumPy's Windows platform probe before blocking Popen.

from statside import agent, ai, connect, desk, interpretation, naming, spss, stream
from test_desk import SAV, FakeSpss, NoWindow, ask
from test_desktop_harness_integrity import forbidden


class TypedSession:
    """Keep real turn IDs, previews, consent, live checks and recorded OMS reads."""

    def __init__(self, d, f):
        self.d, self.f = d, f
        self.turns, self.inputs, self.reviews, self.answer_reviews = [], [], [], []
        self.export_reviews = []
        self.approve_selection = True
        self.preview_reviews = []
        self.approve_plan = True
        self.action = None
        self.allow = False

    def send(self, question, tool, args, *, reply="OK", entry="editor"):
        supplied, calls = deepcopy(args), []

        def script(channel):
            if tool not in {item["name"] for item in channel.tools}:
                pytest.fail(f"Tool not offered to the SDK: {tool}")
            data = supplied
            if tool in {"propose_analysis", "propose_scope", "propose_plan", "propose_syntax"}:
                data = {"request_id": channel.request_id, **supplied}
            calls.append(channel.call(tool, data))
            return reply

        self.turn(question, script, entry=entry)
        assert supplied == args
        result, = calls
        return result

    def turn(self, question, script, *, entry="editor"):
        """Run a single SDK turn, including failed calls or a dropped connection."""
        before = list(self.f.ran), list(self.d.s.done), deepcopy(self.d.setup), self.d.sure
        self.action = (question, script)
        count = len(self.turns)
        try:
            if entry == "editor":
                ask(self.d, self.f, question)
            else:
                assert entry in {"hear", "answer", "ask", "think"}
                getattr(self.d, entry)(question)
        finally:
            self.action = None
        assert len(self.turns) == count + 1 and self.turns[-1][0] == question
        assert self.d.brain.live.channel.sealed
        assert (self.f.ran, list(self.d.s.done), self.d.setup, self.d.sure) == before

    def run(self, text):
        channel = self.d.listening.channel
        if not channel.active or channel.sealed or channel.request_id not in text:
            pytest.fail("No live SDK turn for this request")
        self.turns.append((channel.question, channel.request_id))
        self.inputs.append(text)
        if self.action is None:
            # A plan can ask the SDK to summarise the newly recorded output.
            if not self.d.s.done or '"completed_this_turn"' not in text:
                pytest.fail("Unexpected SDK turn during a local action")
            assert channel.box.explanation_only and {t["name"] for t in channel.tools} == {"ask_user"}
            reply = "OK"
        else:
            question, script = self.action
            if channel.question != question or f"<user_message>\n{question}\n</user_message>" not in text:
                pytest.fail("The SDK did not receive the original message")
            reply = script(channel)
        return SimpleNamespace(finish_reason="completed", events=[], final_response=reply)

    def reviewer(self, client, house, instructions, payload):
        if client is not self.d or house != self.d._scope_provider():
            pytest.fail("Unexpected reviewer context")
        request = json.loads(payload)
        if request["review_id"] in {rid for _, rid in self.turns}:
            pytest.fail("The model's request ID cannot authorize a review")
        if request.get("purpose") == "answer":
            self.answer_reviews.append(request)
            kind = "clarify" if request["clarification"] else "answer"
            return json.dumps({"review_id": request["review_id"], "kind": kind, "citations": []})
        if "export" in request["proposal"]:
            from statside import tool_review
            assert instructions == tool_review._EXPORT_REVIEW
            self.export_reviews.append(request)
            return request["review_id"] if self.approve_selection else "REJECT"
        if "plan_preview" in request["proposal"]:
            self.preview_reviews.append(request)
            return request["review_id"] if self.approve_plan else "REJECT"
        self.reviews.append(request)
        return request["review_id"] if self.allow else "REJECT"

    def propose(self, question, candidate, tool="propose_analysis", *, reply="OK", entry="editor"):
        count = len(self.reviews)
        result, bad = self.send(question, tool, candidate, reply=reply, entry=entry)
        assert not bad and result["recorded"] and result["executed"] is False
        assert len(self.reviews) == count and self.d.s.analysis_hold and not self.d.s.plans
        offer = self.d._scope_offer
        assert offer and offer.via_tool and not offer.consumed and offer.question == question
        return offer

    def confirm(self, offer, *, allow):
        turns, reviews, runs = len(self.turns), len(self.reviews), len(self.f.ran)
        original = offer.question, deepcopy(offer.sample)
        self.allow = allow
        try:
            ask(self.d, self.f, "确认范围")
        finally:
            self.allow = False
        assert offer.consumed and self.d._scope_offer is None
        assert len(self.turns) == turns and len(self.reviews) == reviews + 1
        reviewed = self.reviews[-1]
        assert (reviewed["user_message"], reviewed["proposal"]) == original == (offer.question, offer.sample)
        assert reviewed["review_id"] != self.turns[-1][1]
        assert len(self.f.ran) == runs + int(allow)
        assert self.d.s.analysis_hold is (not allow)


@pytest.fixture
def typed(tmp_path, my_files, preserve_ui_language, monkeypatch):
    yield from typed_session(tmp_path, monkeypatch)


def typed_session(tmp_path, monkeypatch, *, confirm=True):
    for module, names in (
        (socket, ("getaddrinfo",)), (socket.socket, ("connect", "bind")), (subprocess, ("Popen",)),
        (spss, ("run", "_call")), (ai, ("model_urlopen", "_post")), (naming, ("quick",)),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden(name))

    house = connect.House("openai-completions", "https://fixture.invalid/v1", "fixture", "dummy", "other")
    monkeypatch.setattr(connect, "house", lambda *_: house)
    monkeypatch.setattr(spss, "home", lambda: None)
    monkeypatch.setattr(desk.process, "ready", lambda: False)
    monkeypatch.setattr(agent, "_quiet", lambda: None)
    monkeypatch.setattr(agent, "serve", lambda *_: (Mock(), "https://tools.invalid", "dummy"))
    monkeypatch.setattr(stream, "Tap", lambda *a, **k: Mock(url=house.url, begin=stream.Turn))

    path = tmp_path / "sample.sav"
    shutil.copyfile(SAV, path)
    f = FakeSpss(path)
    f.outputs = []
    brain = desk.Brain(tmp_path / "home")
    d = desk.Desk(f, brain.home / "settings.json", ai.Config(), NoWindow(), brain=brain)
    h = TypedSession(d, f)
    monkeypatch.setattr(d, "oops", lambda e: pytest.fail(f"Unexpected {type(e).__name__}: {e}"))
    monkeypatch.setattr(interpretation, "ask", h.reviewer)
    client = SimpleNamespace(_proc=SimpleNamespace(poll=lambda: None), close=Mock())
    sdk = SimpleNamespace(client=client, start_session=lambda sid: h, resume_session=lambda sid: h, close=Mock())
    monkeypatch.setattr(deepseek_harness, "DeepSeekHarness", lambda **kwargs: sdk)
    try:
        d.tick()
        d.tick()
        assert d._score_offer and not d.sure
        if confirm:
            ask(d, f, "确认计分")
            assert d.sure and not d._score_offer and not h.turns and not f.ran
        yield h
    finally:
        brain.close()
