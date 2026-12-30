"""Verify inference with a synthetic transport. Listing a model does not prove it can answer."""

import json
import socket
import traceback
import urllib.error
from dataclasses import replace
from http.client import IncompleteRead
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from statside import ai, connect, interpretation, lang, naming, stream
from statside.interpretation import ask as isolated_ask
from test_desk import REAL, ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401

BASE = "https://provider.invalid/v1"
SECRET = "synthetic-secret-1234567890"
MODEL = "selected-chat"
HOUSE = connect.House("openai-completions", BASE, MODEL, SECRET, "other")
CHAT = {"choices": [{"message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}]}
CLAUDE = {"content": [{"type": "text", "text": "OK"}], "stop_reason": "end_turn"}
GEMINI = {"candidates": [{"content": {"parts": [{"text": "OK"}]}, "finishReason": "STOP"}]}


@pytest.fixture(autouse=True)
def provider(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected)
    monkeypatch.setattr(socket, "create_connection", unexpected)
    send = Mock()
    monkeypatch.setattr(ai, "model_urlopen", send)
    before = lang.now
    lang.use("zh")
    yield send
    lang.use(before)


def reply(data):
    return BytesIO(json.dumps(data).encode())


def blocked(h=HOUSE):
    with pytest.raises(ai.AIError) as exc:
        connect.require_inference(h)
    assert exc.value.__context__ is None and exc.value.__cause__ is None
    assert SECRET not in "".join(traceback.format_exception(exc.value))
    return str(exc.value)


def test_successful_listing_cannot_hide_insufficient_balance(provider):
    def respond(req, timeout):
        if req.get_method() == "GET":
            return reply({"data": [{"id": MODEL}]})
        raise urllib.error.HTTPError(req.full_url, 402, SECRET, {}, BytesIO(SECRET.encode()))

    provider.side_effect = respond
    assert connect.ask_models(HOUSE) == [MODEL]
    provider.reset_mock()
    assert "余额" in blocked()
    provider.assert_called_once()
    assert provider.call_args.args[0].get_method() == "POST"


def test_direct_configuration_uses_the_selected_deepseek_endpoint_without_thinking(provider):
    h = replace(HOUSE, url="https://api.deepseek.com", who="")
    provider.return_value = reply(CHAT)
    assert connect.require_inference(h) is None
    provider.assert_called_once()
    req = provider.call_args.args[0]
    assert req.full_url == h.url + "/chat/completions" and provider.call_args.kwargs["timeout"] == 15
    body = json.loads(req.data)
    assert body["model"] == MODEL and body["thinking"] == {"type": "disabled"}


BATCH = {"mode": "all", "steps": [{"method": "correlation", "kind": "pearson", "targets": ["S1", "S2"]}]}


def test_desktop_rerun_requires_fresh_credit_before_submitting_syntax(typed, monkeypatch):
    d, f = typed.d, typed.f
    f.outputs = ["sav_correlation"] * 2
    monkeypatch.setattr(connect, "house", lambda _: HOUSE)
    reviews = []
    for question, status, count in (("全部分析", 0, 1), ("重新分析", 402, 1), ("全部分析", 0, 2)):
        before = len(f.ran)
        previous = next(iter(d.s.done.values()), None)
        offer = typed.propose(question, BATCH)
        assert len(f.ran) == before and offer.sample == {"mode": "all", "batch": BATCH["steps"]}
        turn = stream.Turn()

        def review(payload):
            request = json.loads(payload)
            assert request["user_message"] == question and request["proposal"] == offer.sample
            assert request["review_id"] not in reviews and request["review_id"] != typed.turns[-1][1]
            assert len(f.ran) == before and not d.s._tool_tickets
            reviews.append(request["review_id"])
            # A provider denial must prevail even over a matching approval token.
            turn.http_error = status
            return SimpleNamespace(finish_reason="completed", events=[], final_response=request["review_id"])

        def harness(house, instructions, root, relay, receiver=None):
            assert house == HOUSE and receiver is None and relay == BASE
            sdk = Mock()
            sdk.start_session.return_value.run.side_effect = review
            return sdk

        with monkeypatch.context() as patch:
            patch.setattr(interpretation, "ask", isolated_ask)
            patch.setattr(interpretation, "_harness", harness)
            patch.setattr(stream, "Tap", lambda *a, **kw: Mock(url=BASE, begin=lambda: turn))
            ask(d, f, "确认范围")
        assert offer.consumed and len(reviews) == len(typed.turns)
        assert len(f.ran) == count and not d.s._tool_tickets
        current, = d.s.done.values()
        assert current["result"]["steps"][0]["table"]["pair_counts"][0][-1] == 323
        assert d.s.analysis_hold is bool(status) and SECRET not in f.text
        if status:
            assert current is previous and d._recent_result() is None
            assert "余额" in "".join(d.log[-1][1]) and not d.s.plans
            ask(d, f, "确认范围")
            assert len(f.ran) == count and len(reviews) == 2 and d.s.analysis_hold
        elif previous:
            assert current["record_ref"] != previous["record_ref"] and current["digest"] == previous["digest"]
    assert len(reviews) == 3 and not f.outputs
    assert all("CORRELATIONS" in syntax for syntax in f.ran)


def test_manual_rerun_checks_the_selected_endpoint_on_every_submission(sav, provider):
    # The direct inference probe is still required for manual sidebar runs.
    s, _, setup = sav
    s.config = ai.Config(SECRET, BASE, MODEL)
    s.link = {"name": "Survey"}
    ran = []

    def run(syntax, link):
        ran.append(syntax)
        return (REAL / "sav_correlation.xml").read_bytes()

    s.runner = run
    provider.assert_not_called()

    def respond(req, timeout):
        if req.get_method() == "GET":
            return reply({"data": [{"id": MODEL}]})
        if provider.call_count == 2:
            raise urllib.error.HTTPError(req.full_url, 402, SECRET, {}, BytesIO(SECRET.encode()))
        return reply(CHAT)

    provider.side_effect = respond

    def submit(question):
        plan = s.prepare(question, setup, BATCH["steps"])
        return s._sidebar_run({"id": plan["id"], "revision": s._revision, "setup": setup})

    submit("全部分析")
    assert len(ran) == provider.call_count == 1 and not s.analysis_hold
    with pytest.raises(ai.AIError, match="余额") as denied:
        submit("重新分析")
    assert len(ran) == 1 and provider.call_count == 2 and s.analysis_hold and not s.plans
    assert SECRET not in str(denied.value)
    submit("全部分析")
    assert len(ran) == 2 and not s.analysis_hold and provider.call_count == 3
    for call in provider.call_args_list:
        req = call.args[0]
        assert req.get_method() == "POST" and req.full_url == BASE + "/chat/completions"
        assert json.loads(req.data)["messages"] == [{"role": "user", "content": "Reply with OK."}]


@pytest.mark.parametrize("api,who,path,header,answer", [
    ("deepseek", "deepseek", "/chat/completions", "Authorization", CHAT),
    ("openai-completions", "openai", "/chat/completions", "Authorization", CHAT),
    ("openai-completions", "other", "/chat/completions", "Authorization", CHAT),
    ("anthropic-messages", "claude", "/v1/messages", "X-api-key", CLAUDE),
    ("google-generative-ai", "gemini", f"/models/{MODEL}:generateContent", "X-goog-api-key", GEMINI),
])
def test_single_limited_request_uses_only_the_selected_model(provider, api, who, path, header, answer):
    h = replace(HOUSE, api=api, who=who, url=BASE + "/")
    provider.return_value = reply(answer)
    assert connect.require_inference(h, timeout=2.5) is None
    provider.assert_called_once()
    req = provider.call_args.args[0]
    assert provider.call_args.kwargs["timeout"] == 2.5
    assert req.get_method() == "POST" and req.full_url == BASE + path
    assert req.get_header(header) == ("Bearer " if header == "Authorization" else "") + SECRET
    assert SECRET not in req.full_url and SECRET.encode() not in req.data
    body = json.loads(req.data)
    if who == "gemini":
        assert body["contents"] == [{"role": "user", "parts": [{"text": "Reply with OK."}]}]
        assert "systemInstruction" not in body
        limit = body["generationConfig"]["maxOutputTokens"]
    else:
        assert body["model"] == MODEL and not body.get("stream")
        assert body["messages"] == [{"role": "user", "content": "Reply with OK."}]
        assert "system" not in body and "response_format" not in body
        limit = body["max_completion_tokens" if who == "openai" else "max_tokens"]
        if who == "claude":
            assert req.get_header("Anthropic-version") == "2023-06-01"
        if who == "deepseek":
            assert body["thinking"] == {"type": "disabled"}
    assert 0 < limit <= 32


@pytest.mark.parametrize("fields", [
    {"key": ""}, {"key": " "}, {"key": "none"}, {"key": "invalid\nheader"}, {"model": ""},
    {"model": "  "}, {"url": "http://provider.invalid"}, {"url": "https://127.0.0.1"},
    {"url": "http://localhost:8080"}, {"api": "unsupported"},
])
def test_invalid_configuration_never_sends_a_request(provider, fields):
    assert "/model" in blocked(replace(HOUSE, **fields))
    provider.assert_not_called()


@pytest.mark.parametrize("language,expected", [
    ("zh", "网络异常，未完成本次分析。请检查网络后重试。"),
    ("en", "Network error. This analysis did not finish. Check your connection and try again."),
])
@pytest.mark.parametrize("error", [
    urllib.error.URLError(SECRET), TimeoutError(SECRET), ConnectionResetError(SECRET), IncompleteRead(SECRET.encode()),
])
def test_network_failure_is_final_and_sanitized(provider, language, expected, error):
    lang.use(language)
    provider.side_effect = error
    assert blocked() == expected
    provider.assert_called_once()


def test_safe_network_error_survives_transport_wrapping(provider):
    provider.side_effect = ai.AIError(ai.network_error())
    assert blocked() == ai.network_error()


@pytest.mark.parametrize("code,detail,zh,en", [
    (400, "API_KEY_INVALID", "Key", "key"),
    (401, "", "Key", "key"), (403, "", "Key", "key"),
    (402, "", "余额", "credit"), (404, "", "模型", "model"),
    (429, "insufficient_quota", "额度", "quota"),
    (429, "rate_limit", "频繁", "rate"), (503, "", "服务", "service"),
])
@pytest.mark.parametrize("language", ["zh", "en"])
def test_http_errors_never_expose_the_provider_response(provider, language, code, detail, zh, en):
    lang.use(language)
    body = reply({"error": {"code": detail, "message": SECRET}})
    provider.side_effect = urllib.error.HTTPError(BASE, code, SECRET, {}, body)
    assert (zh if language == "zh" else en).casefold() in blocked().casefold()
    provider.assert_called_once()


@pytest.mark.parametrize("api,data", [
    ("openai-completions", {}), ("openai-completions", {"data": [{"id": MODEL}]}),
    ("openai-completions", {"choices": []}), ("openai-completions", CHAT | {"error": {"message": SECRET}}),
    ("openai-completions", {"choices": [{"message": {"content": "  \n"}}]}),
    ("openai-completions", {"choices": [{"message": {"content": "\u200b\x00"}}]}),
    ("openai-completions", {"choices": [{"message": {"content": [SECRET]}}]}),
    ("openai-completions", {"choices": [{"message": {"role": "user", "content": SECRET}}]}),
    ("openai-completions", {"choices": [{"message": {"content": "OK", "refusal": SECRET}}]}),
    ("openai-completions", {"choices": [{"message": {"reasoning_content": SECRET}}]}),
    ("openai-completions", {"choices": [{"message": {"content": SECRET}, "finish_reason": "content_filter"}]}),
    ("anthropic-messages", {"content": [{"type": "thinking", "text": SECRET}]}),
    ("anthropic-messages", {"content": [{"type": "text", "text": 42}]}),
    ("anthropic-messages", CLAUDE | {"role": "user"}),
    ("google-generative-ai", {"candidates": [{"content": {"parts": [{"thought": True, "text": SECRET}]}}]}),
    ("google-generative-ai", {"candidates": [{"content": {"role": "user", "parts": [{"text": SECRET}]}}]}),
    ("google-generative-ai", {"candidates": [{"content": {"parts": [{"text": SECRET}]}, "finishReason": "SAFETY"}]}),
])
def test_only_visible_answer_text_counts(provider, api, data):
    provider.return_value = reply(data)
    assert blocked(replace(HOUSE, api=api))
    provider.assert_called_once()


@pytest.mark.parametrize("failure", [ValueError(SECRET), RuntimeError(SECRET), ai.AIError(SECRET)])
def test_unexpected_errors_are_sanitized(provider, failure):
    provider.side_effect = failure
    assert blocked()
    provider.assert_called_once()


def test_malformed_error_body_does_not_leak(provider):
    class Broken(BytesIO):
        def read(self, size=-1):
            raise ValueError(SECRET)

    provider.side_effect = urllib.error.HTTPError(BASE, 429, SECRET, {}, Broken())
    assert "频繁" in blocked()


def test_truncated_and_malformed_replies_do_not_break_optional_scale_naming(provider):
    provider.side_effect = [reply({"choices": [None]}), IncompleteRead(SECRET.encode())]
    for _ in range(2):
        assert naming.suggest(HOUSE, [{"id": "S1", "items": ["Q1"]}], {"Q1": "sample item"}) == {}


def test_naming_keeps_its_json_instructions_and_output_budget(provider):
    provider.return_value = reply(CHAT)
    h = replace(HOUSE, api="deepseek", who="deepseek")
    assert naming.quick(h, naming.ASK, "items") == "OK"
    body = json.loads(provider.call_args.args[0].data)
    assert body["response_format"] == {"type": "json_object"} and body["messages"][0]["content"] == naming.ASK
    provider.return_value = reply(CLAUDE)
    assert naming.quick(replace(HOUSE, api="anthropic-messages"), naming.ASK, "items") == "OK"
    body = json.loads(provider.call_args.args[0].data)
    assert body["max_tokens"] == 1500 and body["system"] == naming.ASK
