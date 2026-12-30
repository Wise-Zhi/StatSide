"""One consented question in isolation, with at most a write-once proposal receiver."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from . import agent, ai, connect, stream
from .lang import L


# In the pinned sdk-minimal profile the agent loop needs the empty native tool
# registry. Disable every tool producer and the services that access the host.
# "sessions" is the JSONL backend. Without it session-data-persisted uses RAM.
_OFF = (
    "session-log-deepseek", "plugin-package-inventory-deepseek", "sessions",
    "session-checkpoint-policy", "session-title", "working-directory-context",
    "working-directory", "filesystem", "attachment-local", "image-offload",
    "tool-fs", "mcp-resources", "persistent-pwsh", "persistent-bash",
    "terminal-pwsh", "terminal-bash", "pty", "subprocess", "jobs",
)
_TOKENS = 4000


@contextmanager
def _home():
    # The bundled runtime unpacks a native library over 130 characters below
    # TEMP. Use extended paths for Windows cleanup, normal paths for Harness.
    base = Path(tempfile.gettempdir()).resolve()
    directory = str(base)
    if os.name == "nt" and not directory.startswith("\\\\?\\"):
        directory = "\\\\?\\UNC\\" + directory[2:] if directory.startswith("\\\\") else "\\\\?\\" + directory
    with tempfile.TemporaryDirectory(prefix="statside-scope-", dir=directory) as folder:
        yield base / Path(folder).name


def _patch(house: connect.House, relay: str, work: Path) -> list[dict]:
    patch = [{"id": name, "disabled": True} for name in _OFF]
    patch.append({"id": "sandbox-policy", "config": {"mode": "read-only", "workspaceRoot": work.as_posix()}})
    if house.api != "deepseek":
        patch.extend([{"id": "llm-deepseek", "disabled": True}, {"id": "deepseek-auth", "disabled": True}])
        provider = {
            "displayName": "mine", "api": house.api, "baseURL": relay, "apiKeyEnv": "STATSIDE_AGENT_KEY",
            "models": [{"id": house.model, "contextWindow": 100000, "maxTokens": _TOKENS}],
        }
        patch.append({"insert": [{"id": "llm-pi-ai", "name": "@deepseek-ai/dsh-llm-pi-ai",
                                  "config": {"providers": {"mine": provider}}}]})
    return patch


def _private_client(client, blocked: threading.Event) -> None:
    """Restrict this SDK child without changing the app's environment or logging."""
    # SDK 0.3.0rc2 merges the host environment into a copy before building argv
    # and forwards every stderr line to Python logging. Intercept only this client.
    def launch(env):
        keep = {k: v for k, v in env.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "LANG", "TZ"}}
        env.clear()
        env.update(keep)
        env.update(client.config.env)
        return type(client)._default_launch_args(client, env)

    def drain():
        proc = client._proc
        if proc and proc.stderr:
            with suppress(OSError, ValueError):
                for _ in proc.stderr:
                    pass

    # Esc and Agent.ask's timer can close the client while the caller is
    # unwinding. Serialize shutdown and keep diagnostics off background threads.
    owner, lock, close = threading.current_thread(), threading.Lock(), client.close

    def shutdown():
        blocked.set()
        with lock:
            try:
                close()
            except Exception:
                if threading.current_thread() is owner:
                    raise

    client._default_launch_args = launch
    client._stderr_loop = drain
    client.close = shutdown


def _harness(house: connect.House, instructions: str, root: Path, relay: str, receiver=None):
    from deepseek_harness import DeepSeekHarness

    agent._quiet()
    work = root / "work"
    work.mkdir()
    patch = root / "patch.yml"
    plugins = _patch(house, relay, work)
    if receiver:
        plugins.append(receiver)
    patch.write_text(json.dumps(plugins, ensure_ascii=False), encoding="utf-8")
    env = dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR"), str(root))
    env["DSH_SYSTEM_PROMPT"] = instructions
    official = house.api == "deepseek"
    if official:
        env.update(DEEPSEEK_API_KEY=house.key, DEEPSEEK_BASE_URL=relay.rstrip("/") + "/anthropic")
    else:
        env["STATSIDE_AGENT_KEY"] = house.key
    return DeepSeekHarness(provider="deepseek-official" if official else "mine", model=house.model,
                           max_tokens=_TOKENS, cwd=str(work), dsh_home=str(root), profile="sdk-minimal",
                           patches=(str(patch),), env=env)


class _Turn(agent.Agent):
    """Reuse Agent.ask's deadline and failure handling without any execution tools."""

    def __init__(self, house: connect.House, instructions: str, cleanup: ExitStack, proposal=None):
        self.live, self.stopped = {}, False
        self.blocked = threading.Event()
        root = cleanup.enter_context(_home())
        self.tap = stream.Tap(house.url, lambda _: None, blocked=self.blocked.is_set)
        cleanup.callback(self.tap.close)
        receiver = None
        if proposal is not None:
            from .clean_tools import Receiver
            from .tools import ProposalBox
            from .publication import Save
            if type(proposal) not in (ProposalBox, Receiver, Save):
                raise TypeError("Only an isolated proposal receiver is allowed")
            lock = threading.Lock()
            server, url, token = agent.serve(proposal, lock)

            def stop_server():
                with lock:
                    proposal.off = True
                server.shutdown()
                server.server_close()

            cleanup.callback(stop_server)
            receiver = agent.mcp_client(url, token)
        self.h = _harness(house, instructions, root, self.tap.url, receiver)
        cleanup.callback(self.close)
        _private_client(self.h.client, self.blocked)

    def stop(self) -> None:
        self.stopped = True
        self.blocked.set()
        threading.Thread(target=self.h.client.close, daemon=True).start()

    def close(self) -> None:
        self.blocked.set()
        self.h.close()


def ask(desk, house: connect.House, instructions: str, payload: str, *, proposal=None) -> str:
    """Return unvalidated answer text. The caller owns consent, settings matching and strict parsing."""
    from .desk import Brain

    if not isinstance(desk.brain, Brain) or not isinstance(house, connect.House):
        raise ai.AIError(ai.model_required())
    ai.Config(house.key, house.url, house.model).check()
    if (house.api not in {firm[1] for firm in connect.FIRMS.values()} or not connect._usable_key(house.key)
            or not connect._usable_model(house.model, house.key)):
        raise ai.AIError(ai.model_required())
    # Session.run routes leading slash commands separately from ordinary prompts.
    if (not instructions.strip() or not payload.strip() or payload.lstrip().startswith("/")
            or house.key in instructions or house.key in payload):
        raise ai.AIError(L("无法安全地发送范围问题，请检查后重试。", "Check the scope question before sending it again."))
    if desk.listening is not None:
        raise ai.AIError(L("请等当前回答结束后再试。", "Wait for the current reply to finish and try again."))
    if desk.halt:
        raise agent.Stopped(L("停下了。", "Stopped."))
    from . import answers, cleaning, server
    from .clean_tools import Receiver
    source = (cleaning.Source(desk._publication_source(), server._snapshot(proposal.ds), house)
              if type(proposal) is Receiver else None)
    from .publication import Save
    desk.stage(L("正在提交已确认的导出", "Submitting the approved export") if type(proposal) is Save else
               L("正在核对答复与依据", "Checking the reply and its sources") if instructions == answers.REVIEW else
               L("正在核对数据质量", "Reviewing data quality") if source or instructions in (cleaning.REVIEW, cleaning.AUDIT_REVIEW)
               else L("正在核对分析范围", "Checking the analysis scope"))
    failure = None
    try:
        with ExitStack() as cleanup:
            turn = _Turn(house, instructions, cleanup, proposal)
            desk.listening = turn
            try:
                if desk.halt:
                    raise agent.Stopped(L("停下了。", "Stopped."))
                sid, text = turn.ask("", payload)
                if (source and not proposal.sealed and not proposal.off and sid and sid in turn.live
                        and not desk.halt and not turn.stopped and cleaning._ready(desk, source)):
                    # Continue the same completed read-only turn once. Never retry a failed request.
                    sid, text = turn.ask(sid, cleaning.FINISH)
            except ai.AIError as error:
                # Only Agent.ask produces display-safe errors. Treat SDK setup
                # and teardown as untrusted even if they raise the same type.
                failure = error
            finally:
                if desk.listening is turn:
                    desk.listening = None
    except ImportError:
        raise ai.AIError(L("AI 组件没有装好", "The AI component is not installed")) from None
    except Exception as error:
        raise ai.AIError(agent.why(error)) from None
    if turn.stopped or desk.halt:
        raise agent.Stopped(L("停下了。", "Stopped."))
    if failure is not None:
        raise failure
    if proposal is None and (not isinstance(text, str) or not text.strip()):
        if instructions == answers.REVIEW:
            raise answers.unavailable()
        raise ai.AIError(L("AI 没有返回分析范围，请重试。", "The AI returned no analysis scope. Please try again."))
    return text
