"""Exercise urllib redirect handling with in-memory responses and no network access."""

import socket
import urllib.error
import urllib.request
from email.message import Message
from io import BytesIO
from urllib.response import addinfourl

import pytest

from server import relay
from statside import ai, connect, naming, process
from statside.data import DataError


@pytest.fixture
def exchange(monkeypatch):
    seen, replies = [], []

    def offline(*args, **kwargs):
        pytest.fail("Unexpected network access")

    def send(handler, connection, req, **kwargs):
        seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
        code, target = replies.pop(0) if replies else (200, None)
        headers = Message()
        if target:
            headers["Location"] = target
        response = addinfourl(BytesIO(b'{"data": [{"id": "chat"}]}'), headers, req.full_url, code)
        response.msg = "mock"
        return response

    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(socket, "create_connection", offline)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(urllib.request, "_opener", None)
    monkeypatch.setattr(urllib.request.AbstractHTTPHandler, "do_open", send)
    return seen, replies


@pytest.mark.parametrize("api, header, value", [
    ("openai-completions", "authorization", "Bearer mock"),
    ("anthropic-messages", "x-api-key", "mock"),
    ("google-generative-ai", "x-goog-api-key", "mock"),
])
@pytest.mark.parametrize("target", [
    "https://other.invalid/models", "https://model.invalid:8443/models", "http://model.invalid/models",
    "//other.invalid/models", "https://model.invalid@other.invalid/models",
])
def test_model_credentials_do_not_follow_redirects(exchange, api, header, value, target):
    seen, replies = exchange
    replies.append((302, target))
    with pytest.raises(ai.AIError):
        connect.ask_models(connect.House(api, "https://model.invalid", "m", "mock"))
    assert len(seen) == 1 and seen[0][1][header] == value


@pytest.mark.parametrize("base", ["https://api.deepseek.com", "http://localhost:11434", "http://[::1]:8000"])
def test_model_opener_protects_forwarded_headers(exchange, base):
    seen, replies = exchange
    replies.extend([(307, "/next"), (308, "https://other.invalid/")])
    req = urllib.request.Request(base + "/v1", headers={"aUtHoRiZaTiOn": "Bearer mock", "X-Api-Key": "mock"})
    with pytest.raises(urllib.error.URLError):
        ai.model_urlopen(req, timeout=5)
    assert seen[0][1]["authorization"] == "Bearer mock" and seen[0][1]["x-api-key"] == "mock"
    assert [url for url, _ in seen] == [base + "/v1", base + "/next"]


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_model_posts_cannot_downgrade(exchange, code):
    seen, replies = exchange
    replies.extend([(code, "http://model.invalid/")] * 2)
    with pytest.raises(ai.AIError):
        ai._post(ai.Config("mock", "https://model.invalid"), [], 5)
    with pytest.raises(urllib.error.URLError):
        naming.quick(connect.House("google-generative-ai", "https://model.invalid", "m", "mock"), "s", "t")
    assert len(seen) == 2
    assert seen[0][1]["authorization"] == "Bearer mock" and seen[1][1]["x-goog-api-key"] == "mock"


def test_model_same_origin_keeps_authentication(exchange):
    seen, replies = exchange
    replies.append((301, "https://MODEL.invalid:443/v2/models"))
    assert connect.ask_models(connect.House("openai-completions", "https://model.invalid", "m", "mock")) == ["chat"]
    assert len(seen) == 2 and seen[1][1]["authorization"] == "Bearer mock"


@pytest.mark.parametrize("url", ["http://model.invalid/v1", "https://model.invalid:bad/v1", "https://user@model.invalid/v1"])
def test_model_opener_rejects_invalid_endpoint(exchange, url):
    seen, _ = exchange
    req = urllib.request.Request(url, headers={"Authorization": "Bearer mock"})
    with pytest.raises(urllib.error.URLError):
        ai.model_urlopen(req, timeout=5)
    assert not seen


@pytest.mark.parametrize("target", ["https://other.invalid/", "http://api.deepseek.com/"])
def test_relay_credentials_do_not_follow_redirects(exchange, monkeypatch, target):
    seen, replies = exchange
    monkeypatch.setenv("DEEPSEEK_API_KEY", "mock")
    replies.append((303, target))
    with pytest.raises(urllib.error.URLError):
        relay.forward({})
    assert len(seen) == 1 and seen[0][1]["authorization"] == "Bearer mock"


@pytest.mark.parametrize("base", ["http://localhost:11434", "http://127.0.0.1:8080", "http://[::1]:9000"])
@pytest.mark.parametrize("key", ["", "secret"])
def test_local_endpoint_is_not_a_chat_provider(exchange, base, key):
    seen, _ = exchange
    with pytest.raises(ai.AIError):
        connect.ask_models(connect.House("openai-completions", base, "m", key))
    assert not seen and not ai.Config(key, base).ready


@pytest.mark.parametrize("url", [
    "http://www.afhayes.com/a", "https://notafhayes.com/a", "https://files.afhayes.com/a",
    "https://www.afhayes.com.invalid/a", "https://user@afhayes.com/a", "https://afhayes.com:8443/a",
    "https://afhayes.com:bad/a", "https://[invalid/a", "ftp://afhayes.com/a",
])
def test_download_rejects_untrusted_url_before_opening(exchange, url):
    seen, _ = exchange
    with pytest.raises(DataError):
        process._get(url)
    assert not seen


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("target", ["https://notafhayes.com/a", "http://afhayes.com/a", "//other.invalid/a"])
def test_download_checks_each_hop_before_sending(exchange, code, target):
    seen, replies = exchange
    replies.extend([(302, "/next"), (code, target), (302, process.KNOWN)])
    with pytest.raises(DataError):
        process._get(process.PAGE)
    assert [url for url, _ in seen] == [process.PAGE, "https://www.afhayes.com/next"]


def test_download_allows_official_https_redirects(exchange):
    seen, replies = exchange
    replies.extend([(301, "https://afhayes.com:443/files/"), (302, "processv51.zip")])
    with process._get(process.PAGE) as response:
        assert response.url == "https://afhayes.com:443/files/processv51.zip"
    assert len(seen) == 3
