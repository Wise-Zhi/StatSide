"""Script the two independent model responses at the SDK and review boundaries."""
import json
import socket
import subprocess
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import deepseek_harness
import pytest

from statside import agent, ai, connect, desk, interpretation, naming, spss, stream, tools, turn_tools
from statside import inference  # noqa: F401  Finish SciPy's Windows platform probe before blocking processes.
from test_desk import ask
from test_desktop_harness_integrity import forbidden
from test_views import say


class ScopeScript:
    """Feed explicit typed candidates, never derive a procedure from the user's text."""

    def __init__(self, d, f, proposals, monkeypatch):
        self.d, self.f, self.proposals = d, f, proposals
        self.turns, self.replies, self.sent, self.reviews = [], [], [], []
        self.review = forbidden("unsolicited independent review")
        for module, names in (
            (ai, ("model_urlopen", "_post")), (connect, ("require_inference",)), (naming, ("quick",)),
            (spss, ("run", "_call")), (socket, ("getaddrinfo",)), (socket.socket, ("connect", "bind")),
            (subprocess, ("Popen",)), (desk.process, ("fetch",)),
        ):
            for name in names:
                monkeypatch.setattr(module, name, forbidden(f"{module.__name__}.{name}"))
        self.house = connect.House("deepseek", "https://fixture.invalid", "model", "dummy", "deepseek")
        monkeypatch.setattr(connect, "house", lambda *_: self.house)
        monkeypatch.setattr(spss, "home", lambda: None)
        monkeypatch.setattr(desk.process, "ready", lambda: False)
        monkeypatch.setattr(agent, "_quiet", lambda: None)
        monkeypatch.setattr(agent, "serve", lambda *_: (Mock(), "https://tools.invalid", "dummy"))
        monkeypatch.setattr(stream, "Tap", lambda *_a, **_k: Mock(url=self.house.url, begin=stream.Turn))
        monkeypatch.setattr(interpretation, "ask", self._review)
        monkeypatch.setattr(d, "oops", lambda e: pytest.fail(f"Unexpected {type(e).__name__}: {e}"))
        client = SimpleNamespace(_proc=SimpleNamespace(poll=lambda: None), close=Mock())
        session = SimpleNamespace(run=self._respond)
        sdk = SimpleNamespace(client=client, start_session=lambda sid: session,
                              resume_session=forbidden("unexpected resume"), close=Mock())
        monkeypatch.setattr(deepseek_harness, "DeepSeekHarness", lambda **_: sdk)
        d.brain = desk.Brain(d.home)
        f.outputs = []
        ask(d, f, "确认计分")
        assert d.sure and not d._score_offer and not self.turns and not f.ran

    def _respond(self, text):
        channel = self.d.listening.channel
        if not self.replies:
            pytest.fail("Unscripted SDK query or replay during confirmation")
        assert isinstance(channel, turn_tools.PlanningChannel) and channel.active and not channel.sealed
        prompt, meta = text.rsplit("\n\nStatSide ", 1)
        rid = json.loads(meta)["request_id"]
        assert rid == channel.request_id and all(rid != turn[1] for turn in self.turns)
        assert f"<user_message>\n{channel.question}\n</user_message>" in prompt
        names = {item["name"] for item in channel.tools}
        assert "propose_scope" in names and "analyse" not in names
        candidate = self.replies.pop(0)
        receipt = None
        if candidate is not None:
            if candidate.get("request_id") == "<current>":
                candidate = candidate | {"request_id": rid}
            receipt = tools.answer(channel, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                            "params": {"name": "propose_scope", "arguments": candidate}})["result"]
            if not receipt["isError"]:
                body = json.loads(receipt["content"][0]["text"])
                assert body["recorded"] is True and body["executed"] is False
        assert not self.d._scope_offer and not channel.box.wants
        self.turns.append((channel.question, rid, candidate, receipt))
        return SimpleNamespace(finish_reason="completed", events=[],
                               final_response="This text must never authorize execution.")

    def _review(self, client, house, instructions, payload):
        assert client is self.d and house == self.house
        data = json.loads(payload)
        assert set(data) == {"review_id", "user_message", "proposal", "dictionary", "reverse_scoring", "missing"}
        assert data["review_id"] and data["review_id"] not in {t[1] for t in self.turns}
        assert all(r["review_id"] != data["review_id"] for r in self.reviews)
        assert data["dictionary"] == ai.describe(client.s.profile, client.setup)
        assert data["reverse_scoring"] == {s["id"]: s["reverse"] for s in client.setup["scales"]}
        assert data["missing"] == client.setup.get("missing", [])
        assert not any(key in payload for key in ('"plans"', '"path"', '"frame"', '"results_so_far"'))
        assert not client.s.plans and not client.s.done and not client.s._tool_tickets
        self.sent.append(data["user_message"])
        self.reviews.append(data)
        return self.review(data)

    def send(self, question, fields, change=None, omit=()):
        candidate = None
        if fields is not None:
            candidate = {"request_id": "<current>"} | deepcopy(fields) | (change or {})
            for key in omit:
                candidate.pop(key)
        self.replies.append(candidate)
        n, reviews, runs = len(self.turns), len(self.reviews), len(self.f.ran)
        before = deepcopy(self.d.setup), self.d.sure
        if self.d.term:
            say(self.d, question)
        else:
            ask(self.d, self.f, question)
        assert len(self.turns) == n + 1 and self.turns[-1][0] == question and not self.replies
        assert len(self.reviews) == reviews and len(self.f.ran) == runs
        assert (self.d.setup, self.d.sure) == before
        assert self.d.brain.live.channel.sealed and not self.d.s._tool_tickets
        return "\n".join(self.d.log[-1][1])

    def preview(self, question, fields, change=None, omit=()):
        text = self.send(question, fields, change, omit)
        offer = self.d._scope_offer
        assert offer and offer.via_tool and not offer.consumed and offer.question == question, text
        assert "确认范围" in text or "confirm scope" in text.lower(), text
        assert not self.sent and not self.f.ran and self.d.s.analysis_hold and not self.d.s.plans
        assert not self.turns[-1][3]["isError"] and "This text" not in text
        sample = deepcopy(offer.sample)

        def match(request):
            assert request["user_message"] == question and request["proposal"] == sample
            return request["review_id"]

        self.review = match
        return text

    def __call__(self, question, change=None, omit=()):
        return self.preview(question, self.proposals[question], change, omit)
