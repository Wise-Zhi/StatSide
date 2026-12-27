"""Test AI-assisted scale naming. Send only questionnaire items and ignore invalid replies."""

import io
import json

import pytest

from statside import ai, connect, naming

HOUSE = connect.House("deepseek", "https://api.deepseek.com", "m", "sk-x", "deepseek")
SCALES = [{"id": "S1", "name": "量表1", "items": ["Q1", "Q2", "Q3"], "reverse": []}, {"id": "S2", "name": "量表2", "items": ["Q4", "Q5"], "reverse": []}]
LABELS = {"Q1": "我感到紧张", "Q2": "我觉得害怕", "Q3": "我感到平静", "Q4": "朋友会帮我", "Q5": "家人支持我"}


def said(x):
    return lambda h, system, text: x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)


def test_names_and_reversed_items():
    got = naming.suggest(HOUSE, SCALES, LABELS, said({"scales": [{"id": "S1", "name": "焦虑量表", "reverse": ["Q3", "Q99"]}, {"id": "S2", "name": "社会支持", "reverse": []}]}))
    assert got == {"S1": {"name": "焦虑", "reverse": ["Q3"]}, "S2": {"name": "社会支持", "reverse": []}}


@pytest.mark.parametrize("bad", ["", "不知道", "{", "[]", {"scales": None}, {"scales": ["x", {"id": "S9", "name": "焦虑"}, {"id": "S1", "name": 3}, {"id": "S1", "name": "a\nEXECUTE. 'x'"}]}])
def test_nonsense_is_ignored(bad):
    assert naming.suggest(HOUSE, SCALES, LABELS, said(bad)) == {}


def test_same_name_twice_is_used_once():
    assert list(naming.suggest(HOUSE, SCALES, LABELS, said({"scales": [{"id": "S1", "name": "焦虑"}, {"id": "S2", "name": "焦虑"}]}))) == ["S1"]


def test_nothing_to_read_asks_nobody():
    assert naming.suggest(HOUSE, SCALES, {}, lambda *a: 1 / 0) == {}


def test_failure_is_quiet():
    def down(*_):
        raise ai.AIError("x")
    assert naming.suggest(HOUSE, SCALES, LABELS, down) == {}


@pytest.mark.parametrize("api, reply, path, head", [
    ("deepseek", {"choices": [{"message": {"content": "OK"}}]}, "/chat/completions", "Authorization"),
    ("anthropic-messages", {"content": [{"type": "text", "text": "OK"}]}, "/v1/messages", "X-api-key"),
    ("google-generative-ai", {"candidates": [{"content": {"parts": [{"text": "OK"}]}}]}, "/models/m:generateContent", "X-goog-api-key")])
def test_three_kinds_of_service(monkeypatch, api, reply, path, head):
    seen = []

    def fake(req, timeout):
        seen.append(req)
        return io.BytesIO(json.dumps(reply).encode())
    monkeypatch.setattr(ai, "model_urlopen", fake)
    assert naming.quick(connect.House(api, "https://api.example.com", "m", "sk-x"), "s", "t") == "OK"
    assert seen[0].full_url.endswith(path) and "sk-x" in seen[0].get_header(head) and "sk-x" not in seen[0].full_url


def test_only_item_texts_are_sent():
    sent = []
    naming.suggest(HOUSE, SCALES, LABELS | {"age": "年龄"}, lambda h, s, t: sent.append(t) or "")
    assert json.loads(sent[0]) == [{"id": "S1", "items": {k: LABELS[k] for k in ("Q1", "Q2", "Q3")}}, {"id": "S2", "items": {k: LABELS[k] for k in ("Q4", "Q5")}}]
