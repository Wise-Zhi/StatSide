"""Reuse a real SDK session with a synthetic streaming provider and recorded SPSS output."""
import io
import json
import os
import tempfile
from pathlib import Path

import pytest

from statside import agent, ai, chats, connect, turn_tools
from test_agent import me, my_files  # noqa: F401
from test_desktop_harness_integrity import confirmed, desktop  # noqa: F401
from test_sdk_recovery import sdk  # noqa: F401
from test_turn_tools import PAIR, PLAIN, form, start

EXPLAIN = "What is correlation?"
EXPLANATION = "An association between variables."


def _stream(model, delta):
    finish = "tool_calls" if "tool_calls" in delta else "stop"
    chunk = {"id": "test", "model": model, "object": "chat.completion.chunk", "choices": [
        {"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": finish}]}
    data = io.BytesIO(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())
    data.status, data.headers = 200, {"Content-Type": "text/event-stream"}
    return data


def _check_tools(prompt, question, *, changed_sid=False):
    names = [t["function"]["name"] for t in prompt.get("tools", [])]
    detail = f"{changed_sid=}, advertised tools={names}"
    if question == EXPLAIN:
        assert len(names) == 1 and names[0].endswith("ask_user"), detail
    else:
        assert sum(name.endswith("propose_analysis") for name in names) == 1, detail
        assert not any(name.endswith("analyse") for name in names)


CASES = [
    pytest.param(PLAIN, PLAIN, True, id="previous-id"),
    pytest.param(PLAIN, PLAIN, False, id="current-id"),
    pytest.param(EXPLAIN, EXPLAIN, False, id="repeat-explanation"),
    pytest.param(EXPLAIN, PLAIN, False, id="after-explanation"),
    pytest.param(PLAIN, EXPLAIN, False, id="after-analysis"),
]


@pytest.mark.parametrize("first,second,replay", CASES)
def test_request_rotation_on_in_memory_sdk_wire(sdk, first, second, replay):
    """Use real Agent and SDK sessions, with both network and native startup forbidden."""
    d, f = sdk.desktop, sdk.window
    runtime = d.brain(d)
    recap = chats.recap([("我", chats.Question([first], first))])
    ids, schemas, receipts = [], [], []

    def receive(channel, text):
        message, sep, metadata = text.rpartition("\n\nStatSide ")
        assert sep and message.endswith(channel.question)
        ids.append(json.loads(metadata)["request_id"])
        schemas.append(json.dumps(channel.tools))
        if channel.question == EXPLAIN:
            return EXPLANATION
        args = form(request_id=ids[0] if replay else ids[-1])
        receipts.append((len(f.ran), *channel.call("propose_analysis", args)))
        return "OK"

    sdk.respond = receive
    expected = ("scope", {"mode": "all", "batch": [PAIR]})
    runtime.box.begin(first)
    runtime.box.explanation_only = first == EXPLAIN
    sid, reply = runtime.ask("", first)
    session = runtime.live[sid]
    assert reply == (EXPLANATION if first == EXPLAIN else "OK")
    assert runtime.box.wants == (None if first == EXPLAIN else expected)
    assert not f.ran and not d.s.done and not d.s.plans

    runtime.box.begin(second)
    runtime.box.explanation_only = second == EXPLAIN
    if replay:
        with pytest.raises(ai.AIError) as error:
            runtime.ask(sid, second, before=recap)
        assert str(error.value) == turn_tools._invalid()
        assert receipts[-1][2] and "error" in receipts[-1][1] and not runtime.box.wants
    else:
        next_sid, reply = runtime.ask(sid, second, before=recap)
        assert next_sid == sdk.queries[-1][0]
        assert reply == (EXPLANATION if second == EXPLAIN else "OK")
        assert runtime.box.wants == (None if second == EXPLAIN else expected)

    initial, current = sdk.queries
    assert ids == [initial[2], current[2]] and ids[0] != ids[1] == runtime.channel.request_id
    assert not sdk.resumes and all(rid not in schema for rid in ids for schema in schemas)
    assert [n for n, _, _ in receipts] == [0] * (first, second).count(PLAIN)
    for i, (_, receipt, bad) in enumerate(receipts):
        if not (replay and i == 1):
            assert not bad and receipt["recorded"] is True and receipt["executed"] is False
    for question, tools in zip((first, second), sdk.tools, strict=True):
        if question == EXPLAIN:
            assert tools == {"ask_user"}
        else:
            assert {"propose_analysis", "read_result", "list_results"} <= tools and "analyse" not in tools
    if first == second:
        assert current[0] == sid and runtime.live[sid] is session and len(sdk.processes) == 1
        assert recap not in current[1] and ids[0] in initial[1] and ids[0] not in current[1]
    else:
        assert current[0] != sid and sid not in runtime.live and len(sdk.processes) == 2
        assert current[1].count(recap) == 1 and ids[0] not in current[1]
    assert not runtime.channel.finish() and not f.ran and not d.s.plans and not d.s.done


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop SDK")
@pytest.mark.parametrize("first,second,replay", CASES)
def test_request_id_on_reused_session(me, monkeypatch, tmp_path, first, second, replay):
    from deepseek_harness import client

    bridge, d, f = start(me, monkeypatch)
    f.outputs = ["sav_correlation"] * 2
    house = connect.House("openai-completions", "https://example.invalid/v1", "script", "dummy", "other")
    recap = chats.recap([("我", chats.Question([first], first))])
    assert first in recap
    ids, prompts, receipts = [], [], []

    def reply(req, timeout):
        payload = json.loads(req.data)
        last = payload["messages"][-1]
        if last["role"] == "tool":
            receipts.append((len(f.ran), json.dumps(last, ensure_ascii=False)))
            return _stream(house.model, {"content": "OK"})

        # Read only the ID delivered to the model, even when the history contains the same question.
        prompts.append(payload)
        text, _, metadata = last["content"][-1]["text"].rpartition("\n\nStatSide ")
        ids.append(json.loads(metadata or "{}").get("request_id"))
        if text.endswith(EXPLAIN):
            return _stream(house.model, {"content": EXPLANATION})
        methods = [t["function"]["name"] for t in payload.get("tools", [])
                   if t["function"]["name"].endswith("propose_analysis")]
        if len(methods) != 1:
            # Finish the stream normally so a missing tool is reported on the test thread.
            return _stream(house.model, {"content": "No unique analysis tool."})
        args = form(request_id=ids[0] if replay else ids[-1])
        return _stream(house.model, {"tool_calls": [
            {"index": 0, "id": f"call{len(ids)}", "type": "function",
             "function": {"name": methods[0], "arguments": json.dumps(args)}}]})

    monkeypatch.setattr(ai, "model_urlopen", reply)
    monkeypatch.setattr(client, "subprocess", client.subprocess)  # Restore Agent._quiet's override.
    monkeypatch.setattr(agent, "LIMIT", 30)
    monkeypatch.setenv("DSH_RUNTIME_MODE", "exe")
    # Keep native extraction and session logs under pytest's own base, with long-path cleanup.
    with tempfile.TemporaryDirectory(dir="\\\\?\\" + str(tmp_path.parent), prefix="") as folder:
        home = tmp_path.parent / Path(folder).name
        for name in ("TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA"):
            monkeypatch.setenv(name, str(home))
        sdk = agent.Agent(bridge.box, home, house)
        try:
            sdk.box.begin(first)
            sdk.box.explanation_only = first == EXPLAIN
            sid, answer = sdk.ask("", first)
            _check_tools(prompts[0], first)
            assert answer == (EXPLANATION if first == EXPLAIN else "OK")
            assert ids == [sdk.channel.request_id]
            expected = ("scope", {"mode": "all", "batch": [PAIR]})
            assert sdk.box.wants == (None if first == EXPLAIN else expected)
            assert not f.ran and not d.s.done and not d.s.plans
            before = set(d.s.done)
            plans = set(d.s.plans)
            session = sdk.live[sid]

            sdk.box.begin(second)
            sdk.box.explanation_only = second == EXPLAIN
            next_sid = sid
            if replay:
                with pytest.raises(ai.AIError) as error:
                    sdk.ask(sid, second, before=recap)
                assert str(error.value) == turn_tools._invalid()
                assert "error" in receipts[-1][1]
            else:
                next_sid, answer = sdk.ask(sid, second, before=recap)
                assert next_sid

            assert len(ids) == 2 and ids[0] != ids[1] == sdk.channel.request_id
            messages = prompts[1]["messages"]
            if first == second:
                assert next_sid == sid and sdk.live[sid] is session
                assert ids[0] in json.dumps(messages[:-1])
            else:
                # A permission change may start a fresh SDK session with only the desktop recap.
                assert recap in messages[-1]["content"][-1]["text"]
                assert next_sid != sid and sid not in sdk.live and ids[0] not in json.dumps(messages)
            _check_tools(prompts[1], second, changed_sid=next_sid != sid)
            assert all(rid not in json.dumps(p["tools"]) for p in prompts for rid in ids)
            assert [count for count, _ in receipts] == [0] * (first, second).count(PLAIN)
            assert not f.ran and set(d.s.done) == before and set(d.s.plans) == plans
            if replay or second == EXPLAIN:
                assert not sdk.box.wants
                if second == EXPLAIN:
                    assert answer == EXPLANATION
            else:
                assert answer == "OK" and "executed" in receipts[-1][1]
                assert sdk.box.wants == expected and sdk.channel.question == PLAIN
        finally:
            sdk.close()
