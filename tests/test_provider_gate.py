"""Check the provider boundary without opening sockets or sending chat requests."""

import json
import urllib.error
import urllib.request
from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
from urllib.response import addinfourl

import pytest

from statside import ai, connect, lang

KEY = "sk-test-1234567890abcdef0123456789abcdef"
BASE = "https://gateway.invalid:8443/v1"
ENV = {"STATSIDE_API_KEY": KEY, "STATSIDE_API_URL": BASE, "STATSIDE_MODEL": "chat-1"}


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(urllib.request.AbstractHTTPHandler, "do_open", unexpected)
    before = lang.now
    yield
    lang.use(before)


def test_explicit_environment_and_saved_choices(tmp_path):
    assert connect.house(tmp_path, {}) is None
    assert connect.house(tmp_path, {"DEEPSEEK_API_KEY": KEY}) is None
    assert connect.house(tmp_path, ENV) == connect.House("openai-completions", BASE, "chat-1", KEY, "other")
    assert connect.house(tmp_path, {"STATSIDE_API_KEY": KEY}).who == "deepseek"
    picked = connect.House("anthropic-messages", connect.url("claude"), "claude-1", KEY, "claude")
    connect.save(tmp_path, picked)
    assert connect.known(tmp_path, {}) and connect.house(tmp_path, ENV) == picked


@pytest.mark.parametrize("endpoint", [
    "http://example.invalid/v1", "http://localhost:11434/v1", "https://LOCALHOST./v1",
    "https://127.0.0.2:8000", "https://[::1]", "https://[::ffff:127.0.0.1]", "https://0.0.0.0",
    "https://user@gateway.invalid", "https://gateway.invalid:bad", "https://[broken", "https://",
])
def test_non_provider_addresses_cannot_be_activated_or_contacted(tmp_path, endpoint):
    assert connect.house(tmp_path, ENV | {"STATSIDE_API_URL": endpoint}) is None
    config = {"use": "other", "firms": {"other": {"key": connect.lock(KEY), "url": endpoint, "model": "chat"}}}
    (tmp_path / connect.FILE).write_text(json.dumps(config), encoding="utf-8")
    assert connect.house(tmp_path, ENV) is None and connect.saved(tmp_path, "other") is None
    with pytest.raises(ai.AIError, match="在线模型|online model"):
        connect.ask_models(connect.House("openai-completions", endpoint, "", KEY, "other"))


@pytest.mark.parametrize("key", ["", "   ", "none", "sk-1\nBad-Header"])
def test_unusable_keys_never_go_to_a_provider(tmp_path, key):
    assert connect.house(tmp_path, ENV | {"STATSIDE_API_KEY": key}) is None
    assert not connect.known(tmp_path, {"STATSIDE_API_KEY": key})
    with pytest.raises(ai.AIError):
        connect.ask_models(connect.House("openai-completions", BASE, "", key, "other"))


@pytest.mark.parametrize("data", [
    {}, {"use": "none"}, {"use": "deepseek", "firms": None}, {"use": []},
    {"use": "other", "firms": {"other": {"url": "http://localhost:11434/v1", "model": "chat", "key": ""}}},
    {"use": "other", "firms": {"other": {"url": BASE, "model": "chat", "key": "broken"}}},
    {"use": "other", "firms": {"other": {"url": BASE, "model": "chat", "key": 123}}},
])
def test_incomplete_selections_need_setup_without_rewriting_settings(tmp_path, data):
    path = tmp_path / connect.FILE
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not connect.known(tmp_path, {}) and connect.house(tmp_path, {}) is None
    assert json.loads(path.read_text(encoding="utf-8")) == data


def test_blank_model_cannot_activate_a_key(tmp_path):
    assert connect.house(tmp_path, ENV | {"STATSIDE_MODEL": " "}) is None
    record = {"url": BASE, "model": "", "key": connect.lock(KEY)}
    (tmp_path / connect.FILE).write_text(json.dumps({"use": "other", "firms": {"other": record}}), encoding="utf-8")
    assert connect.house(tmp_path, ENV) is None


@pytest.mark.parametrize("error", [urllib.error.URLError("down"), TimeoutError(), ConnectionResetError(), IncompleteRead(b"")])
@pytest.mark.parametrize("language,expected", [
    ("zh", "网络异常，未完成本次分析。请检查网络后重试。"),
    ("en", "Network error. This analysis did not finish. Check your connection and try again."),
])
def test_network_errors_have_one_message(monkeypatch, error, language, expected):
    def fail(req, timeout):
        raise error

    lang.use(language)
    monkeypatch.setattr(ai, "model_urlopen", fail)
    with pytest.raises(ai.AIError) as exc:
        connect.ask_models(connect.House("openai-completions", BASE, "", KEY, "other"))
    assert str(exc.value) == expected


def test_interrupted_error_body_uses_the_network_message(monkeypatch):
    class Interrupted(BytesIO):
        def read(self, size=-1):
            raise IncompleteRead(b"")

    def fail(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 400, KEY, {}, Interrupted())

    monkeypatch.setattr(ai, "model_urlopen", fail)
    with pytest.raises(ai.AIError) as exc:
        connect.ask_models(connect.House("openai-completions", BASE, "", KEY))
    assert str(exc.value) == ai.network_error()


@pytest.mark.parametrize("row", [{"id": "  "}, {"id": "none"}, {"id": "models/"}, {"id": KEY},
                                  {"id": "chat", "supportedGenerationMethods": None}])
def test_invalid_model_records_cannot_complete_setup(monkeypatch, row):
    body = json.dumps({"data": [row]}).encode()
    monkeypatch.setattr(ai, "model_urlopen", lambda *a, **kw: BytesIO(body))
    with pytest.raises(ai.AIError) as exc:
        connect.ask_models(connect.House("openai-completions", BASE, "", KEY))
    assert KEY not in str(exc.value)


@pytest.mark.parametrize("api,path,header", [
    ("deepseek", "/models", "Authorization"),
    ("openai-completions", "/models", "Authorization"),
    ("anthropic-messages", "/v1/models?limit=100", "X-api-key"),
    ("google-generative-ai", "/models?pageSize=200", "X-goog-api-key"),
])
def test_discovery_uses_the_model_transport_and_filters_non_chat_models(monkeypatch, api, path, header):
    def reply(req, timeout):
        assert req.get_method() == "GET" and req.full_url == BASE + path
        assert req.get_header(header) == ("Bearer " if header == "Authorization" else "") + KEY
        return BytesIO(b'{"models":[{"name":"models/chat-1"},{"id":"chat-1"},{"id":"tts-1"},'
                       b'{"id":"other","supportedGenerationMethods":["embedContent"]}]}')

    monkeypatch.setattr(ai, "model_urlopen", reply)
    assert connect.ask_models(connect.House(api, BASE, "", KEY)) == ["chat-1"]


@pytest.mark.parametrize("proxy", [None, "127.0.0.1:8123"])
def test_provider_address_is_distinct_from_the_transport_proxy(monkeypatch, proxy):
    seen = []

    def respond(handler, connection, req, **kwargs):
        seen.append((req.full_url, req.host, req.get_header("Authorization")))
        response = addinfourl(BytesIO(b'{"data":[{"id":"chat-1"}]}'), Message(), req.full_url, 200)
        response.msg = "OK"
        return response

    if proxy:
        monkeypatch.setattr(urllib.request, "getproxies", lambda: {"https": "http://" + proxy})
        monkeypatch.setattr(urllib.request, "proxy_bypass", lambda host: False)
    monkeypatch.setattr(urllib.request.AbstractHTTPHandler, "do_open", respond)
    assert connect.ask_models(connect.House("openai-completions", BASE, "", KEY)) == ["chat-1"]
    assert seen == [(BASE + "/models", proxy or "gateway.invalid:8443", "Bearer " + KEY)]
