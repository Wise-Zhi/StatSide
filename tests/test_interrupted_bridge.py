"""A vanished SPSS Python client must not cause a second submission or stale report."""
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlsplit
import queue

import pytest

from statside import ai, chats, desk, stream
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


def test_a_briefly_hidden_spss_window_does_not_invalidate_a_live_request(monkeypatch):
    b = desk.Bridge.__new__(desk.Bridge)
    b.p = SimpleNamespace(stdin=Mock(), poll=lambda: None)
    b.answers = Mock()
    b.answers.get.side_effect = [queue.Empty, queue.Empty, {"done":True}]
    monkeypatch.setattr(desk.spss, "home", lambda: None)
    assert b(op="run") == {"done":True}
    assert b.p.stdin.write.call_count == 1


def test_closed_channel_interrupts_current_turn_and_survives_restart(typed):
    d, f = typed.d, typed.f
    q = "请计算焦虑和社会支持的 Pearson 相关"
    steps = [{"method": "correlation", "targets": ["S1", "S2"], "kind": "pearson"}]
    args = {"mode": "all", "steps": steps}
    offer = typed.propose(q, args)
    f.outputs = ["sav_correlation"]
    typed.confirm(offer, allow=True)
    assert len(d.s.done) == len(f.ran) == 1
    first = list(d.s.done)
    ref = d.s.done[first[0]]["record_ref"]
    submitted = []

    def bridge(**kwargs):
        if kwargs["op"] == "run":
            submitted.append(kwargs["op"])
            raise ConnectionError("private bridge details")
        return f(**kwargs)

    d.bridge = bridge
    offer = typed.propose(q, args)
    channel = d.brain.live.channel
    assert not submitted and channel.sealed
    typed.allow = True
    try:
        ask(d, f, "确认范围")
    finally:
        typed.allow = False
    assert offer.consumed and d._scope_offer is None and len(typed.reviews) == 2
    assert typed.reviews[-1]["user_message"] == q and typed.reviews[-1]["proposal"] == offer.sample
    # The original SDK turn cannot ask the failed connection to rerun or publish.
    calls = [channel.call("analyse", {"question": q, "steps": steps}) for _ in range(3)]
    calls.append(channel.call("write_report", {}))
    calls.append(channel.call("make_package", {}))
    calls.append(channel.call("propose_analysis", {"request_id": channel.request_id, **args}))
    calls.append(channel.call("preview_report", {"ids": [ref], "format": "word"}))
    assert submitted == ["run"] and len(calls) == 7 and all(bad for _, bad in calls)
    assert all("private bridge details" not in str(response) for response, _ in calls)
    assert d.s.analysis_hold and list(d.s.done) == first and not d.s.plans and not d.s._tool_tickets
    saved = chats.latest(d.home, d.data["path"])
    assert saved["analysis_hold"] and saved["bridge_interrupted"]
    assert "private bridge details" not in str(saved) and "private bridge details" not in f.text
    answer = " ".join(d.log[-1][1])
    assert "SPSS" in answer and "中断" in answer and "r(321)" not in answer
    for command in ("确认范围", "/check", "/paper"):
        ask(d, f, command)
        assert ref not in str(d.log[-1]) and "r(321)" not in str(d.log[-1]) and not d.mine()
    # A missing ID must not default to the last record. A valid old ID must
    # also fail on a fresh channel, including every supported export format.
    for command, tool, params in (
        ("看语法", "show_result", {"view": "syntax"}),
        ("看语法", "list_results", {}),
        ("看语法", "read_result", {"record_ref": ref}),
        ("看语法", "show_result", {"view": "syntax", "record_ref": ref}),
        ("写报告", "preview_report", {"ids": [ref], "format": "word"}),
        ("复现包", "preview_report", {"ids": [ref], "format": "zip"}),
        ("复现包", "preview_report", {"ids": [ref], "format": "zip_with_word"}),
    ):
        start = len(d.log)
        result, bad = typed.send(command, tool, params)
        assert bad and result.get("error") and not ({"waiting", "saved", "records", "steps", "table"} & result.keys())
        if tool != "show_result" or "record_ref" in params:
            # A malformed invocation or missing read receipt is not evidence of the interruption guard.
            assert result["error"] == d.s.hold_message()
        assert all(s not in str((result, d.log[start:])) for s in (
            "private bridge details", "r(321)", ref, "CORRELATIONS"))
        assert not d.mine() and not d.asked and not d.offer and not d.s.plans and d.s.analysis_hold
        assert list(d.s.done) == first and not d.s._tool_tickets and not d._scope_offer
    assert submitted == ["run"] and len(typed.reviews) == 2
    assert all("private bridge details" not in frame for frame in [*typed.inputs, *f.seen])
    assert not list(d.folder().glob("*.zip")) and not list(d.folder().glob("*.docx"))

    # Open a new Desk against the persisted chat, without reusing an SDK session.
    restarted = desk.Desk(f, d.s.memory.path, ai.Config(), d.window, brain=desk.Brain(d.home))
    try:
        restarted.tick()
        restarted.tick()
        assert restarted.chat["id"] == saved["id"] and restarted.chat["bridge_interrupted"]
        assert "中断" in str(restarted.log[-1]) and restarted.s.analysis_hold
        assert not restarted.s.done and not restarted.s.plans and not restarted.chat["session"]
        ask(restarted, f, "/check")
        assert ref not in str(restarted.log[-1]) and "r(321)" not in str(restarted.log[-1])
        assert len(f.ran) == 1 and not restarted.mine() and not restarted.s._tool_tickets
    finally:
        restarted.brain.close()


@pytest.mark.parametrize("changed", ["none", "session", "dataset", "unknown", "live", "terminal"])
def test_restore_only_the_editor_channel_after_a_dead_worker(typed, monkeypatch, tmp_path, changed):
    d, f = typed.d, typed.f
    d.chat["bridge_interrupted"] = True
    d._hold_turn()
    old = desk.Bridge.__new__(desk.Bridge)
    old.p = SimpleNamespace(poll=lambda: None if changed=="live" else 1)
    old.close = Mock()
    home = tmp_path / "SPSS"
    sheet = d.home / "AI Assistant.sps"
    old.home, old.sheet, old.owner = home, sheet, 17 if changed!="unknown" else None
    d.bridge=old
    if changed=="terminal":
        d.term = object()
    data = f.data | ({"name":"other"} if changed=="dataset" else {})
    opened = []
    class New:
        def __init__(self):
            self.closed=False
        def __call__(self, **req):
            assert req["op"] in ("state","write")
            if req["op"]=="state":
                return {"data":data,"text":f.text}
            return f(**req)
        def close(self):
            self.closed=True
    def connect(path, file):
        assert path==home and file==sheet
        opened.append(New())
        return opened[-1]
    monkeypatch.setattr(desk, "_single_spss", lambda home: 123 if changed=="session" else 17)
    new=desk._restore_editor(d, old, connect)
    if changed=="none":
        assert new is opened[0] and d.bridge is new
        assert not new.closed and "中断" in " ".join(d.log[-1][1])
        assert new.owner is None
        old.close.assert_called_once_with()
    else:
        assert new is None and (not opened or opened[0].closed)
        assert d.bridge is old
    assert not f.ran and d.s.analysis_hold and not d.s.plans and not typed.reviews


def test_closed_turn_cannot_forward_another_provider_request(monkeypatch):
    # Pass a real HTTP request through Tap's handler, using only in-memory streams.
    server = SimpleNamespace(server_address=("127.0.0.1", 1), serve_forever=Mock(),
                             shutdown=Mock(), server_close=Mock())

    def bind(address, handler):
        assert address == ("127.0.0.1", 0)
        server.handler = handler
        return server

    monkeypatch.setattr(stream, "ThreadingHTTPServer", bind)
    forward = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(ai, "model_urlopen", forward)
    stopped = [True]
    tap = stream.Tap("https://service.invalid", lambda _: None, blocked=lambda: stopped[0])
    try:
        def invoke():
            path = urlsplit(tap.url).path + "/v1/messages"
            raw = f"POST {path} HTTP/1.0\r\nHost: localhost\r\nContent-Length: 2\r\n\r\n".encode() + b"{}"
            out = BytesIO()
            request = SimpleNamespace(makefile=lambda *_: BytesIO(raw), sendall=out.write)
            server.handler(request, ("127.0.0.1", 2), server)
            assert out.getvalue().split(b"\r\n", 1)[0].split()[1] == b"400"

        invoke()
        invoke()
        assert not tap.turn.disconnected
        forward.assert_not_called()
        stopped[0] = False
        tap.begin()
        invoke()
        assert forward.call_count == 1 and tap.turn.disconnected
        assert forward.call_args.args[0].full_url == "https://service.invalid/v1/messages"
        invoke()
        assert forward.call_count == 1
    finally:
        tap.close()
