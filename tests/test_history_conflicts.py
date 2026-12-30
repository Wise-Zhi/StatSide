"""Two isolated desktop clients can share the same local chat."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from statside import ai, chats, desk
from test_agent import FakeAgent
from test_desk import NoWindow, ask, my_files  # noqa: F401
from test_live_guard import Experiments, pair  # noqa: F401
from test_resume_session_boundaries import session_pair  # noqa: F401


MARKER = "WITHDRAWN_842 这条问题将被撤回"


def writer(d, f, path):
    other = Experiments(path, f.a, f.b)
    peer = desk.Desk(other, d.home / "memory.json", ai.Config(), NoWindow())
    peer.brain = FakeAgent(peer)
    peer.brain.script = [lambda _: "保留的回答。", lambda _: "这是撤回前的回答。"]
    peer.tick()
    peer.tick()
    ask(peer, other, "/new")
    ask(peer, other, "应保留的原始问题")
    ask(peer, other, MARKER)
    return peer, other


@pytest.mark.parametrize("cross", [False, True], ids=["same-data", "switch"])
@pytest.mark.parametrize("when", ["before-save", "before-input", "close"])
def test_withdrawal_wins_over_a_resumed_copy(session_pair, monkeypatch, cross, when):
    d, f, folder = session_pair
    path = folder / "other.sav" if cross else d.file
    if cross:
        path.write_bytes(f.a)
    peer, other = writer(d, f, path)
    chat_id = peer.chat["id"]
    ask(d, f, "/resume WITHDRAWN_842")
    if cross:
        ask(d, f, "1")
    notice = d._resume_notice
    withdrawn = []

    def withdraw():
        ask(peer, other, "/undo")
        saved = chats.latest(d.home, str(path))
        assert saved["id"] == chat_id and MARKER not in str(saved)
        assert "应保留的原始问题" in str(saved)
        withdrawn.append(saved)

    if when == "before-save":
        def race(message):
            monkeypatch.setattr(d, "_resume_notice", notice)
            withdraw()
            notice(message)
        monkeypatch.setattr(d, "_resume_notice", race)
    ask(d, f, "/switch" if cross else "1")
    if when != "before-save":
        assert d.chat["id"] == chat_id and MARKER in str(d.log)
        withdraw()
        if when == "close":
            d.keep()
        else:
            d.brain.script = [lambda _: "这条输入不应发送。"]
            ask(d, f, "继续上一条问题")
    assert len(withdrawn) == 1 and chats.latest(d.home, str(path)) == withdrawn[0]
    assert not d.brain.heard and not f.ran and not other.ran
    assert MARKER not in str(d.log) and "重新选择聊天" in str(d.log)
    assert not d.asked and not d.pending and not d.chat["session"]
    ask(d, f, "/resume 应保留的原始问题")
    ask(d, f, "1")
    assert d.chat["id"] == chat_id and MARKER not in str(d.log)
    d.brain.script = [lambda _: "已收到新问题。"]
    ask(d, f, "新的独立问题")
    assert len(d.brain.heard) == 1 and "应保留的原始问题" in str(d.brain.heard)
    assert MARKER not in str(d.brain.heard) and MARKER not in str(chats.every(d.home, str(path)))
    ask(d, f, "/undo")
    assert "新的独立问题" not in str(chats.latest(d.home, str(path)))
    ask(d, f, "/new")
    assert d.chat["id"] != chat_id and not d.chat["session"]


def test_stale_approval_cannot_run_and_new_chat_is_independent(session_pair):
    d, f, _ = session_pair
    peer, other = writer(d, f, d.file)
    ask(d, f, "/resume WITHDRAWN_842")
    ask(d, f, "1")
    called = []
    d.ways("仅本次授权", [("确认", lambda: called.append(1)), ("取消", d.no)])
    delayed = d.asked[0]
    d.draw()
    ask(peer, other, "/undo")
    ask(d, f, "1")
    delayed()
    assert not called and not d.asked and not d.brain.heard
    assert "重新选择聊天" in str(d.log)
    ask(d, f, "/new")
    d.brain.script = [lambda _: "新聊天的回答。"]
    ask(d, f, "独立聊天的问题")
    assert len(d.brain.heard) == 1 and MARKER not in str(d.brain.heard)
    assert MARKER not in str(chats.every(d.home, str(d.file)))


def test_failed_publication_can_only_be_retried_by_its_writer(session_pair, monkeypatch):
    d, f, _ = session_pair
    peer, other = writer(d, f, d.file)
    ask(d, f, "/resume WITHDRAWN_842")
    ask(d, f, "1")
    path = chats._shelf(d.home, str(d.file)) / (d.chat["id"] + ".json")
    replace = Path.replace

    def deny(src, dst):
        if dst == path:
            raise PermissionError("sharing violation")
        return replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", deny)
        patch.setattr(chats, "_RETRY_DELAYS", (0,))
        ask(peer, other, "/undo")
    pending = path.with_suffix(".tmp")
    snapshot = pending.read_bytes()
    assert MARKER.encode() not in snapshot and chats.latest(d.home, str(d.file))["save_interrupted"]
    d.brain.script = [lambda _: "不应送出"]
    ask(d, f, "继续处理")
    d.keep()
    assert not d.brain.heard and pending.read_bytes() == snapshot
    assert peer.keep() and not pending.exists()
    saved = chats.latest(d.home, str(d.file))
    assert MARKER not in str(saved) and "应保留的原始问题" in str(saved)


def test_only_one_competing_save_can_advance_a_turn(tmp_path):
    data = str(tmp_path / "synthetic.sav")
    chat = chats.new(data) | {"title": "two editors"}
    chats.save(tmp_path, chat)
    ready = Barrier(2)

    def publish(label):
        local = chats.latest(tmp_path, data)
        local["title"] = label
        ready.wait(timeout=5)
        try:
            chats.save(tmp_path, local)
        except chats.Conflict:
            return None
        return label

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, ("first", "second")))
    winner, = [result for result in results if result]
    assert chats.latest(tmp_path, data)["title"] == winner
