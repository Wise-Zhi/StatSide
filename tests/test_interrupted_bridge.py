"""A vanished SPSS Python client must not cause a second submission or stale report."""
from types import SimpleNamespace
from unittest.mock import Mock
import queue
import urllib.error
import urllib.request

import pytest

from statside import ai, chats, desk, stream
from test_agent import me  # noqa: F401
from test_desk import ask, my_files  # noqa: F401


def test_a_briefly_hidden_spss_window_does_not_invalidate_a_live_request(monkeypatch):
    b = desk.Bridge.__new__(desk.Bridge)
    b.p = SimpleNamespace(stdin=Mock(), poll=lambda: None)
    b.answers = Mock()
    b.answers.get.side_effect = [queue.Empty, queue.Empty, {"done":True}]
    monkeypatch.setattr(desk.spss, "home", lambda: None)
    assert b(op="run") == {"done":True}
    assert b.p.stdin.write.call_count == 1


def test_closed_channel_interrupts_current_turn_and_survives_restart(me):
    d, f, folder = me
    q = "请计算焦虑和社会支持的 Pearson 相关"
    args = {"question":q,"steps":[{"method":"correlation","targets":["S1","S2"]}]}
    ask(d, f, "对")
    f.outputs=["sav_correlation"]
    d.brain.script = [lambda box: str(box.call("analyse", args)[1])]
    ask(d, f, q)
    assert d.s.done and len(f.ran)==1
    first = len(d.s.done)
    submitted = []
    def bridge(**kwargs):
        if kwargs["op"]=="run":
            submitted.append(kwargs["op"])
            raise ConnectionError("private bridge details")
        return f(**kwargs)
    d.bridge = bridge
    calls = []
    def script(box):
        for _ in range(3):
            calls.append(box.call("analyse", args))
        calls.append(box.call("write_report",{}))
        return "r(321) = −.34"
    d.brain.script = [script]
    ask(d, f, q)
    assert submitted == ["run"] and len(calls)==4 and all(bad for _, bad in calls)
    assert all("private bridge details" not in str(response) for response, _ in calls)
    assert d.s.analysis_hold and len(d.s.done)==first and not d.s.plans
    assert chats.latest(d.home,d.data["path"])["analysis_hold"]
    assert chats.latest(d.home,d.data["path"])["bridge_interrupted"]
    answer = " ".join(d.log[-1][1])
    assert "SPSS" in answer and "r(321)" not in answer
    for command in ("/check", "看语法", "写报告", "复现包"):
        ask(d, f, command)
        assert "r(321)" not in " ".join(d.log[-1][1]) and not d.mine()
    assert submitted==["run"]


@pytest.mark.parametrize("changed", ["none", "session", "dataset", "unknown", "live", "terminal"])
def test_restore_only_the_editor_channel_after_a_dead_worker(me, monkeypatch, tmp_path, changed):
    d, f, _ = me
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
    else:
        assert new is None and (not opened or opened[0].closed)
    assert not f.ran and d.s.analysis_hold and not d.s.plans


def test_closed_turn_cannot_forward_another_provider_request(monkeypatch):
    forward=Mock(side_effect=TimeoutError)
    monkeypatch.setattr(ai, "model_urlopen", forward)
    stopped=[True]
    tap=stream.Tap("https://service.invalid", lambda _: None, blocked=lambda:stopped[0])
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def invoke():
            req=urllib.request.Request(tap.url+"/v1/messages", b"{}")
            with pytest.raises(urllib.error.HTTPError) as info:
                opener.open(req, timeout=4)
            assert info.value.code==400
            info.value.close()
        invoke()
        invoke()
        assert not tap.turn.disconnected
        forward.assert_not_called()
        stopped[0]=False
        tap.begin()
        invoke()
        assert forward.call_count==1 and tap.turn.disconnected
    finally:
        tap.close()
