"""Exercise the model boundary with synthetic SDK events and loopback traffic only."""

import io
import socket
import traceback
import urllib.error
import urllib.request
from http.client import IncompleteRead
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from statside import agent, ai, connect, lang, stream

URL = "https://provider.invalid/v1"
SECRET = "synthetic-private-request"
NETWORK = {
    "zh": "网络异常，未完成本次分析。请检查网络后重试。",
    "en": "Network error. This analysis did not finish. Check your connection and try again.",
}


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("No external provider requests allowed")

    monkeypatch.setattr(ai, "model_urlopen", unexpected)
    before = lang.now
    lang.use("zh")
    yield
    lang.use(before)


def result(error, finish="error"):
    # A recorded SDK turn also contains system, user, tool and previous attempt data.
    return SimpleNamespace(finish_reason=finish, final_response=SECRET, events=[
        {"type": "user/message", "data": {"message": f"401 participants, 429 connections, {SECRET}"}},
        {"type": "assistant/attempt", "data": {"stream": [{"chunk": {"type": "finish", "reason": {
            "kind": "error", "failure": {"code": "AUTH", "status": 401}}}}]}},
        {"type": "turn/end", "data": {"reason": {"kind": finish, "error": error}}},
    ])


@pytest.fixture
def assistant():
    # Use the production relay and Agent.ask, substituting only the runtime session.
    a = agent.Agent.__new__(agent.Agent)
    a.stopped = False
    a.tap = stream.Tap(URL, Mock())
    a.live = {"test": Mock()}
    try:
        yield a
    finally:
        a.tap.close()


def request(a):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(a.tap.url + "/messages", SECRET.encode())
    try:
        with opener.open(req, timeout=3) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        with error:
            assert SECRET.encode() not in error.read()
            return error.code


def failure(a):
    with pytest.raises(ai.AIError) as caught:
        a.ask("test", SECRET)
    assert SECRET not in "".join(traceback.format_exception(caught.value))
    return str(caught.value)


@pytest.mark.parametrize("language", NETWORK)
def test_network_failure_blocks_sdk_retries_but_allows_the_next_turn(assistant, monkeypatch, language):
    lang.use(language)
    session = assistant.live["test"]
    provider = Mock(side_effect=[
        urllib.error.URLError(socket.gaierror(11001, SECRET)),
        TimeoutError(SECRET),
        urllib.error.HTTPError(URL, 502, SECRET, {}, io.BytesIO(b"Bad Gateway")),
        urllib.error.HTTPError(URL, 401, SECRET, {}, io.BytesIO(b"Bad key")),
    ])
    monkeypatch.setattr(ai, "model_urlopen", provider)

    responses = []

    def run(_):
        responses.extend([request(assistant), request(assistant)])
        # Some SDKs discard the entire response body.
        return result({"message": "DeepSeek Messages request failed (400)", "code": "HTTP_400", "status": 400})

    session.run.side_effect = run
    assert failure(assistant) == NETWORK[language]
    assert responses == [400, 400] and provider.call_count == 1
    assert failure(assistant) == NETWORK[language]
    assert responses == [400] * 4 and provider.call_count == 2

    def provider_error(_):
        status = request(assistant)
        responses.append(status)
        return result({"code": "SERVER", "status": status, "message": SECRET})

    session.run.side_effect = provider_error
    service = failure(assistant)
    assert ("服务" if language == "zh" else "service") in service
    assert "key" in failure(assistant).lower()
    assert responses[-2:] == [502, 401] and provider.call_count == 4


def test_relay_never_prints_or_forwards_wrapped_errors(assistant, monkeypatch, capsys):
    provider = Mock(side_effect=[ai.AIError(ai.network_error()), ai.AIError(SECRET)])
    monkeypatch.setattr(ai, "model_urlopen", provider)
    responses = []

    def run(_):
        responses.append(request(assistant))
        return result({"code": "INVALID_REQUEST", "status": 400})

    assistant.live["test"].run.side_effect = run
    assert failure(assistant) == NETWORK["zh"]
    assert "服务" in failure(assistant)
    assert responses == [400, 400]
    assert SECRET not in capsys.readouterr().err


@pytest.mark.parametrize("error", [ConnectionResetError(SECRET), IncompleteRead(b""), None])
def test_interrupted_stream_cannot_return_partial_success(assistant, monkeypatch, capsys, error):
    class Broken(io.BytesIO):
        status = 200
        headers = {"Content-Type": "text/event-stream"}

        def read1(self, size):
            if chunk := super().read1(size):
                return chunk
            if error is None:
                self.length = 12  # EOF before the declared Content-Length.
                return b""
            raise error

    chunk = b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
    provider = Mock(return_value=Broken(chunk))
    monkeypatch.setattr(ai, "model_urlopen", provider)
    responses = []

    def run(_):
        responses.extend([request(assistant), request(assistant)])
        return result({}, "completed")

    assistant.live["test"].run.side_effect = run
    assert failure(assistant) == NETWORK["zh"]
    assert responses == [chunk, 400]
    provider.assert_called_once()
    assert SECRET not in capsys.readouterr().err


@pytest.mark.parametrize("language", NETWORK)
def test_sdk_exceptions_and_events_are_sanitized(assistant, language):
    lang.use(language)
    session = assistant.live["test"]
    for error in (TimeoutError(SECRET), socket.gaierror(11001, SECRET), ConnectionResetError(SECRET),
                  IncompleteRead(b""), ai.AIError(ai.network_error()), RuntimeError(f"fetch failed: {SECRET}"),
                  ai.AIError(f"getaddrinfo EAI_AGAIN {SECRET}")):
        session.run.side_effect = error
        assert failure(assistant) == NETWORK[language]
    session.run.side_effect = None
    session.run.return_value = result({"code": "TRANSPORT", "message": "Stream ended without finish_reason"})
    assert failure(assistant) == NETWORK[language]
    session.run.return_value = result({"code": "OTHER", "message": SECRET})
    generic = failure(assistant)
    assert generic != NETWORK[language] and "key" not in generic.lower()


def test_provider_failures_are_not_network_errors_or_prompt_text(assistant):
    for status, code, hint in [(401, "AUTH", "Key"), (403, "AUTH", "Key"), (402, "QUOTA", "余额"),
                               (429, "QUOTA", "余额"), (429, "RATE_LIMIT", "频繁"), (404, "HTTP_404", "模型"),
                               (503, "SERVER", "服务"), (504, "SERVER", "服务")]:
        assistant.live["test"].run.return_value = result({
            "status": status, "code": code, "message": "connection timed out " + SECRET})
        assert hint in failure(assistant)


@pytest.mark.parametrize("message", [
    "connect ETIMEDOUT", "getaddrinfo ENOTFOUND", "DNS lookup failed", "socket hang up",
    "ConnectTimeoutError: Connect Timeout Error", "ECONNRESET", "Network is unreachable",
    "Temporary failure in name resolution", "UND_ERR_CONNECT_TIMEOUT", "read timed out",
    "Connection refused", "fetch failed", "连接超时",
])
def test_transport_diagnostics(message):
    assert agent.why(message + " " + SECRET) == NETWORK["zh"]


@pytest.mark.parametrize("error", [
    "Successfully connected", "connection count exceeded", "no connection options", "401 participants", FileNotFoundError(SECRET),
    TimeoutError("initialize timed out waiting for DeepSeek Harness runtime"),
    TimeoutError("timed out waiting for an SDK notification"),
    {"status": 502, "message": "connection reset by peer"},
    {"status": 504, "message": "fetch failed"},
])
def test_no_network_or_authentication_guess_from_unrelated_text(error):
    message = agent.why(error)
    assert message != NETWORK["zh"] and "Key" not in message


@pytest.mark.parametrize("error, hint", [
    ({"status": "401", "message": "fetch failed"}, "Key"),
    ({"code": "TRANSPORT", "message": "connection reset"}, NETWORK["zh"]),
    ({"code": "SERVER", "status": 502, "message": "authentication service outage"}, "服务"),
    ({"code": "context_length_exceeded", "status": 400}, "长度"),
    ({"code": "model_not_found", "status": 400}, "模型"),
    ({"status": 429, "message": "insufficient_quota"}, "余额"),
    ("You exceeded your current quota", "余额"),
    ("HTTP 429 Too Many Requests", "频繁"),
])
def test_explicit_service_errors(error, hint):
    assert hint in agent.why(error)


def test_only_the_last_failed_sdk_attempt_is_considered(assistant):
    reply = result({})
    reply.events.insert(-1, {"type": "assistant/attempt", "data": {"stream": [{"chunk": {
        "type": "finish", "reason": {"kind": "error", "failure": {"code": "NETWORK"}}}}]}})
    assistant.live["test"].run.return_value = reply
    assert failure(assistant) == NETWORK["zh"]


def test_stop_wins_over_a_failed_or_completed_sdk_run(assistant):
    def stop(_):
        assistant.stopped = True
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    assistant.live["test"].run.side_effect = stop
    for outcome in (TimeoutError(SECRET), result({"code": "TRANSPORT"}), result({}, "completed")):
        assistant.stopped = False
        with pytest.raises(agent.Stopped, match="停下了"):
            assistant.ask("test", SECRET)
    with pytest.raises(agent.Stopped):
        assistant.ask("test", SECRET)
    assert assistant.live["test"].run.call_count == 3


@pytest.mark.parametrize("language", NETWORK)
@pytest.mark.parametrize("error", [socket.gaierror(11001, SECRET), urllib.error.URLError(SECRET),
                                    TimeoutError(SECRET), ConnectionResetError(SECRET), IncompleteRead(b"")])
def test_simple_request_network_failure_is_final(monkeypatch, language, error):
    lang.use(language)
    provider = Mock(side_effect=error)
    monkeypatch.setattr(ai, "model_urlopen", provider)
    with pytest.raises(ai.AIError) as caught:
        ai.ask_model(ai.Config(SECRET, URL, "mock"), SECRET, {}, [], lambda _: pytest.fail("Unexpected plan"))
    assert str(caught.value) == NETWORK[language]
    provider.assert_called_once()


@pytest.mark.parametrize("code,hint", [(401, "Key"), (403, "无权"), (402, "余额"), (404, "模型"),
                                       (429, "频繁"), (502, "服务"), (503, "服务"), (504, "服务")])
def test_simple_http_error_is_not_a_disconnect(monkeypatch, code, hint):
    provider = Mock(side_effect=urllib.error.HTTPError(URL, code, SECRET, {}, None))
    monkeypatch.setattr(ai, "model_urlopen", provider)
    with pytest.raises(ai.AIError) as caught:
        ai._post(ai.Config(SECRET, URL, "mock"), [], 5)
    assert hint in str(caught.value) and SECRET not in str(caught.value)
    provider.assert_called_once()


@pytest.mark.parametrize("url,key,model", [(URL, "", "mock"), (URL, SECRET, ""), ("http://localhost", SECRET, "mock")])
def test_agent_validates_upstream_before_starting_services(tmp_path, monkeypatch, url, key, model):
    monkeypatch.setattr(agent, "serve", lambda *_: pytest.fail("Unexpected server"))
    with pytest.raises(ai.AIError):
        agent.Agent(None, tmp_path, connect.House("openai-completions", url, model, key))
    assert not (tmp_path / "ai").exists()
