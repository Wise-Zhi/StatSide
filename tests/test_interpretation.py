"""Exercise the scope boundary with synthetic settings, SDK sessions and relay turns."""

import io
import json
import logging
import os
import threading
import traceback
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import deepseek_harness as sdk
import deepseek_harness_runtime
import pytest
from deepseek_harness import client as sdk_client

from statside import agent, ai, connect, desk, interpretation, lang, stream


HOUSE = connect.House("deepseek", "https://provider.invalid/v1", "chosen-model", "synthetic-credential", "deepseek")
RELAY = "http://127.0.0.1:12345/private"
INSTRUCTIONS = "Interpret the scope. Return only JSON."
PAYLOAD = '{"question":"比较两个组","labels":["private-label"]}'
ANSWER = ' \n{"scope":"unvalidated"}\n'
PRIVATE = "hidden reasoning and private diagnostics"


@pytest.fixture
def scope(monkeypatch, tmp_path, preserve_ui_language):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected tool, provider, settings lookup or runtime launch")

    monkeypatch.setattr(agent, "_quiet", lambda: None)
    monkeypatch.setattr(agent, "serve", forbidden)
    monkeypatch.setattr(agent, "Box", forbidden)
    monkeypatch.setattr(connect, "house", forbidden)
    monkeypatch.setattr(ai, "model_urlopen", forbidden)
    monkeypatch.setattr(sdk.HarnessClient, "start", forbidden)
    monkeypatch.setattr(deepseek_harness_runtime, "resolve_bundled_launch_args", lambda: ("mock-runtime",))
    brain = desk.Brain(tmp_path)
    chat = brain.live = object()
    d = SimpleNamespace(brain=brain, stage=Mock(), hearing=forbidden, say=forbidden,
                        listening=None, halt=False, log=["private-history"], chat={"session": "old-session"})
    turn = stream.Turn()
    tap = Mock(url=RELAY)
    tap.begin.return_value = turn
    relay = Mock(return_value=tap)
    monkeypatch.setattr(stream, "Tap", relay)
    reply = SimpleNamespace(finish_reason="completed", final_response=ANSWER, events=[{"type": "thinking", "data": PRIVATE}])
    session = Mock()
    session.run.return_value = reply
    start, interrupt, close = Mock(return_value=session), Mock(), Mock()
    roots, patches, clients = [], [], []
    harness = sdk.DeepSeekHarness

    def create(**options):
        # Use the installed SDK's config validation and argv builder, never its process or network.
        h = harness(**options)
        h.start_session, h.resume_session, h.close = start, forbidden, close
        h.client.close = interrupt
        clients.append(h.client)
        root, work = Path(options["dsh_home"]), Path(options["cwd"])
        roots.append(root)
        assert work.parent == root and not list(work.iterdir())
        assert root != tmp_path and not root.is_relative_to(Path.cwd())
        patch, = options["patches"]
        assert Path(patch).parent == root
        patches.append(json.loads(Path(patch).read_text(encoding="utf-8")))
        return h

    factory = Mock(side_effect=create)
    monkeypatch.setattr(sdk, "DeepSeekHarness", factory)
    yield SimpleNamespace(d=d, relay=relay, tap=tap, turn=turn, reply=reply, start=start, run=session.run,
                          interrupt=interrupt, close=close, factory=factory, roots=roots, patches=patches, clients=clients)
    assert all(not root.exists() for root in roots)
    assert d.listening is None and brain.live is chat
    assert d.chat == {"session": "old-session"} and d.log == ["private-history"]
    assert tap.close.call_count == relay.call_count
    assert close.call_count == len(clients)


def ask(scope, house=HOUSE):
    return interpretation.ask(scope.d, house, INSTRUCTIONS, PAYLOAD)


@pytest.mark.parametrize("api", ["deepseek", "openai-completions", "anthropic-messages", "google-generative-ai"])
def test_provider_uses_only_the_private_relay_and_no_tools(scope, api, capsys, caplog):
    house = replace(HOUSE, api=api, who="deepseek" if api == "deepseek" else "other")

    def run(text):
        assert scope.d.listening and text == PAYLOAD
        assert not scope.relay.call_args.kwargs["blocked"]()
        scope.relay.call_args.args[1](PRIVATE + ANSWER)
        return scope.reply

    scope.run.side_effect = run
    assert ask(scope, house) == ANSWER
    assert scope.relay.call_args.args[0] == house.url
    scope.tap.begin.assert_called_once_with()
    scope.start.assert_called_once()
    scope.run.assert_called_once_with(PAYLOAD)
    cfg = scope.factory.call_args.kwargs
    assert cfg["model"] == house.model and cfg["profile"] == "sdk-minimal"
    assert cfg["env"]["DSH_SYSTEM_PROMPT"] == INSTRUCTIONS
    patch, = scope.patches
    disabled = {x["id"] for x in patch if x.get("disabled")}
    assert {"session-log-deepseek", "plugin-package-inventory-deepseek", "sessions", "session-checkpoint-policy",
            "tool-fs", "mcp-resources", "filesystem", "working-directory", "working-directory-context",
            "persistent-bash", "persistent-pwsh", "terminal-bash", "terminal-pwsh", "subprocess", "pty",
            "attachment-local", "image-offload"} <= disabled
    sandbox, = [x["config"] for x in patch if x.get("id") == "sandbox-policy"]
    assert sandbox == {"mode": "read-only", "workspaceRoot": Path(cfg["cwd"]).as_posix()}
    plugins = [plugin for update in patch for plugin in update.get("insert", [])]
    if api == "deepseek":
        assert not plugins and cfg["provider"] == "deepseek-official"
        assert cfg["env"]["DEEPSEEK_BASE_URL"] == RELAY + "/anthropic"
        assert cfg["env"]["DEEPSEEK_API_KEY"] == house.key
    else:
        assert {"llm-deepseek", "deepseek-auth"} <= disabled
        assert cfg["provider"] == "mine"
        adapter, = plugins
        assert adapter["name"] == "@deepseek-ai/dsh-llm-pi-ai"
        route = adapter["config"]["providers"]["mine"]
        assert route["api"] == api and route["baseURL"] == RELAY
        assert cfg["env"][route["apiKeyEnv"]] == house.key
        assert [m["id"] for m in route["models"]] == [house.model]

    client, = scope.clients
    env = {"SYSTEMROOT": "system", "OTHER_API_KEY": "other", "NODE_OPTIONS": "debug", "DSH_HOME": "old"}
    argv = client._default_launch_args(env)
    assert Path(env.pop("DSH_HOME")) == Path(cfg["dsh_home"])
    assert env == {**cfg["env"], "SYSTEMROOT": "system"}
    assert argv[:-1] == ("mock-runtime", "--profile", "sdk-minimal", "--patch")
    assert Path(argv[-1]) == Path(cfg["patches"][0])
    with caplog.at_level(logging.INFO):
        client._proc = SimpleNamespace(pid=1, stderr=io.StringIO(PRIVATE + house.key + "\n"))
        client._stderr_loop()
        assert not client._stderr_lines
    visible = repr((patch, argv, scope.d.stage.call_args_list, capsys.readouterr(), caplog.text))
    for private in (house.url, house.key, PAYLOAD, INSTRUCTIONS, "private-history", "old-session", PRIVATE, "unvalidated"):
        assert private not in visible


def test_fresh_home_and_session_each_time_and_no_json_repair(scope):
    scope.reply.final_response = "unexpected text around {}"
    for _ in range(2):
        assert ask(scope) == scope.reply.final_response
    assert len(set(scope.roots)) == 2
    first, second = [c.args[0] for c in scope.start.call_args_list]
    assert first and second and first != second and "old-session" not in (first, second)
    assert scope.run.call_args_list == [call(PAYLOAD), call(PAYLOAD)]


@pytest.mark.skipif(os.name != "nt", reason="Exercises the bundled Windows runtime and its native cache")
def test_pinned_runtime_with_in_memory_provider(tmp_path, monkeypatch, caplog, capsys):
    """Launch the real SDK against Tap. Replace the outbound transport before starting it."""
    house = replace(HOUSE, api="openai-completions", who="other")
    seen, homes = [], []
    d = SimpleNamespace(brain=desk.Brain(tmp_path), stage=Mock(), hearing=Mock(), say=Mock(),
                        listening=None, halt=False, chat={"session": "old-session"}, log=["private-history"])

    def fake_provider(req, timeout):
        seen.append((req.full_url, json.loads(req.data), req.get_header("Authorization")))
        chunk = {"id": "fake", "model": house.model, "object": "chat.completion.chunk", "choices": [
            {"index": 0, "delta": {"role": "assistant", "reasoning_content": PRIVATE, "content": ANSWER},
             "finish_reason": "stop"}]}
        response = io.BytesIO(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())
        response.status = 200
        response.headers = {"Content-Type": "text/event-stream"}
        return response

    close = sdk.DeepSeekHarness.close

    def inspect_shutdown(harness):
        home = Path(harness.config.dsh_home)
        homes.append(home)
        close(harness)
        assert harness.client._proc is None
        assert not (home / "sessions").exists()
        for config in home.rglob("*.yml"):
            contents = config.read_text(encoding="utf-8")
            assert all(value not in contents for value in (house.key, INSTRUCTIONS, "private-label", PRIVATE, "unvalidated"))

    monkeypatch.setattr(ai, "model_urlopen", fake_provider)
    monkeypatch.setattr(agent, "LIMIT", 30)
    monkeypatch.setenv("DSH_RUNTIME_MODE", "exe")
    monkeypatch.setattr(sdk_client, "subprocess", sdk_client.subprocess)  # Restore Agent._quiet's SDK override.
    monkeypatch.setattr(sdk.DeepSeekHarness, "close", inspect_shutdown)
    with caplog.at_level(logging.INFO):
        answer = interpretation.ask(d, house, INSTRUCTIONS, PAYLOAD)

    assert answer.strip() == ANSWER.strip()
    (url, request, auth), = seen
    assert url == house.url + "/chat/completions" and auth == "Bearer " + house.key
    assert request["model"] == house.model and not request.get("tools")
    assert request["messages"] == [{"role": "system", "content": INSTRUCTIONS},
                                   {"role": "user", "content": [{"type": "text", "text": PAYLOAD}]}]
    home, = homes
    assert not home.exists() and d.listening is None and d.brain.live is None
    d.hearing.assert_not_called()
    d.say.assert_not_called()
    visible = repr((d.stage.call_args_list, capsys.readouterr(), caplog.text))
    assert all(value not in visible for value in (house.key, INSTRUCTIONS, "private-label", PRIVATE, "unvalidated"))


@pytest.mark.parametrize("changes", [
    {"url": "http://provider.invalid"}, {"url": "https://127.0.0.1"}, {"url": "https://user@provider.invalid"},
    {"key": ""}, {"key": "bad\nkey"}, {"model": ""}, {"model": HOUSE.key}, {"api": "unknown"},
])
def test_reject_bad_configuration_before_creating_a_relay(scope, changes):
    with pytest.raises(ai.AIError):
        ask(scope, replace(HOUSE, **changes))
    scope.relay.assert_not_called()
    scope.factory.assert_not_called()


@pytest.mark.parametrize("instructions,payload", [(INSTRUCTIONS, "  /resume old-session"), ("", PAYLOAD),
                                                  (HOUSE.key, PAYLOAD), (INSTRUCTIONS, HOUSE.key)])
def test_refuse_command_or_credential_as_input(scope, instructions, payload):
    with pytest.raises(ai.AIError) as error:
        interpretation.ask(scope.d, HOUSE, instructions, payload)
    assert HOUSE.key not in str(error.value)
    scope.relay.assert_not_called()


def test_reject_injected_chat_agent(scope):
    scope.d.brain = Mock()
    with pytest.raises(ai.AIError):
        ask(scope)
    scope.relay.assert_not_called()


@pytest.mark.parametrize("language,stage", [("zh", "正在核对分析范围"), ("en", "Checking the analysis scope")])
def test_relay_failures_override_apparent_success(scope, language, stage):
    lang.use(language)
    scope.turn.disconnected = True
    with pytest.raises(ai.AIError) as error:
        ask(scope)
    assert str(error.value) == ai.network_error()
    scope.d.stage.assert_called_once_with(stage)
    scope.turn.disconnected, scope.turn.http_error = False, 401
    with pytest.raises(ai.AIError, match="/model"):
        ask(scope)


@pytest.mark.parametrize("failure", ["init", "start", "run", "event", "empty", "close", "missing", "wrapped"])
def test_private_diagnostics_never_reach_user_or_traceback(scope, failure, capsys, caplog):
    message = PRIVATE + HOUSE.key + PAYLOAD
    if failure == "event":
        scope.reply.finish_reason = "error"
        scope.reply.events.append({"type": "turn/end", "data": {"reason": {"error": {"status": 429, "message": message}}}})
    elif failure == "empty":
        scope.reply.final_response = "  "
    elif failure == "missing":
        scope.factory.side_effect = ImportError(message)
    elif failure == "wrapped":
        scope.close.side_effect = ai.AIError(message)
    else:
        target = {"init": scope.factory, "start": scope.start, "run": scope.run, "close": scope.close}[failure]
        target.side_effect = RuntimeError(message)
    with pytest.raises(ai.AIError) as error:
        ask(scope)
    shown = "".join(traceback.format_exception(error.value)) + repr(capsys.readouterr()) + caplog.text
    assert not any(x in shown for x in (PRIVATE, HOUSE.key, "private-label", "unvalidated"))
    if failure == "event":
        assert "频繁" in str(error.value)
    if failure == "missing":
        assert "组件" in str(error.value)
    scope.factory.assert_called_once()


def test_stop_before_request_and_during_reply(scope):
    scope.d.halt = True
    with pytest.raises(agent.Stopped):
        ask(scope)
    scope.relay.assert_not_called()
    scope.start.assert_not_called()
    scope.d.halt = False
    interrupted = threading.Event()
    scope.interrupt.side_effect = interrupted.set

    def run(_):
        desk.Desk._interrupt(scope.d)
        assert interrupted.wait(2)
        assert scope.relay.call_args.kwargs["blocked"]()
        return scope.reply

    scope.run.side_effect = run
    with pytest.raises(agent.Stopped):
        ask(scope)
    scope.run.assert_called_once()


def test_sdk_cancelled_and_deadline_abort_without_returning_partial_answer(scope, monkeypatch):
    scope.reply.finish_reason = "cancelled"
    with pytest.raises(agent.Stopped):
        ask(scope)
    interrupted = threading.Event()
    def abort():
        interrupted.set()
        raise RuntimeError(PRIVATE)

    scope.interrupt.side_effect = abort
    monkeypatch.setattr(agent, "LIMIT", 0.02)

    def wait_for_timeout(_):
        assert interrupted.wait(2)
        raise RuntimeError(PRIVATE)

    scope.run.side_effect = wait_for_timeout
    with pytest.raises(ai.AIError, match="太久"):
        ask(scope)
    assert interrupted.is_set()
    assert scope.relay.call_args.kwargs["blocked"]()
