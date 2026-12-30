"""Exercise chat boundaries by typing into the fake SPSS editor, never a real client."""

from pathlib import Path

import pytest

from statside import ai, chats, desk, word
from test_agent import FakeAgent
from test_desk import NoWindow, ask, my_files  # noqa: F401
from test_history_navigation import archived
from test_live_guard import Experiments, pair  # noqa: F401
from test_privacy import ask_for_edit


@pytest.fixture
def session_pair(pair, monkeypatch, preserve_ui_language):
    """Two live SAV versions share the path, name and dimensions reported by SPSS."""
    d, f = pair
    d.brain = FakeAgent(d)
    monkeypatch.setattr(d, "think", desk.Desk.think.__get__(d))
    monkeypatch.setattr(desk.process, "ready", lambda: False)

    def bridge(op, **kw):
        result = f(op, **kw)
        if op == "open":
            f.live = Path(result["path"]).read_bytes()
        return result

    d.bridge = bridge
    folder = Path(f.data["path"]).parent
    (folder / "问卷.txt").write_text("仅甲可读的问卷内容", encoding="utf-8")
    return d, f, folder


def opens(f):
    return [Path(args["file"]) for op, args in f.calls if op == "open"]


def preview(d, f, folder, *, present=True):
    target = folder / "乙" / Path(f.data["path"]).name
    target.parent.mkdir()
    if present:
        target.write_bytes(f.a)
    old = archived(d, target)
    ask(d, f, "/resume 实验乙")
    out = ask(d, f, "1")
    assert "仅供回看的乙回答" in out and "只读" in out
    assert ("/switch" in out) == present and not opens(f)
    return target, old


@pytest.mark.parametrize("change", ["none", "active", "replacement", "appeared"])
def test_switch_requires_the_source_and_target_shown_in_preview(session_pair, change):
    d, f, folder = session_pair
    initial, chat = dict(f.data), d.chat["id"]
    target, old = preview(d, f, folder, present=change != "appeared")
    if change == "active":
        f.live = f.b
    elif change in {"replacement", "appeared"}:
        replacement = folder / "replacement.sav"
        replacement.write_bytes(f.b)
        replacement.replace(target)
    ask(d, f, "/switch")
    d.tick()
    d.tick()
    assert not d.brain.heard and not f.ran
    if change == "none":
        assert opens(f) == [target] and d.chat["id"] == old["id"]
        assert Path(d.s.link["path"]) == target and not d.chat["session"]
    else:
        assert opens(f) == [] and f.data == initial
        assert d.chat["id"] != old["id"]
        if change != "active":
            assert d.chat["id"] == chat


@pytest.mark.parametrize("changed", [False, True], ids=["unchanged", "changed-live-values"])
@pytest.mark.parametrize("action", ["open", "read", "edit", "undo-word"])
def test_file_permission_belongs_to_live_dataset(session_pair, monkeypatch, action, changed):
    d, f, folder = session_pair
    original = dict(f.data)
    reads = []
    if action in {"open", "read"}:
        target = folder / ("其他.sav" if action == "open" else "问卷.txt")
        if action == "open":
            target.write_bytes(f.a)
        else:
            snapshot = word.snapshot

            def observe(path):
                if path == target:
                    reads.append(path)
                return snapshot(path)

            monkeypatch.setattr(word, "snapshot", observe)
            d.brain.script = [lambda _: "好的。"]
        ask(d, f, "@" + target.name)
        assert d.pending and d.pending.kind == action and not reads and not opens(f)
    else:
        target, before = ask_for_edit(d, f, folder)
        if action == "undo-word":
            ask(d, f, "1")
            assert target.read_bytes() != before and d._word_undo
        previous = target.read_bytes()
    heard = list(d.brain.heard)
    if changed:
        f.live = f.b
    assert f.data == original and d._matches_live(d.setup) is not changed
    ask(d, f, "/undo word" if action == "undo-word" else "1")
    assert not d.pending and not d.asked and not d._read_access and not f.ran
    if changed:
        assert d.brain.heard == heard
        assert not reads and not opens(f) and f.data == original
        if action in {"edit", "undo-word"}:
            assert target.read_bytes() == previous
    elif action == "open":
        assert opens(f) == [target]
    elif action == "read":
        assert reads == [target] and len(d.brain.heard) == len(heard) + 1
    elif action == "edit":
        assert word.read(target)[0]["text"] == "另一个标题"
    else:
        assert target.read_bytes() == before


def test_preview_back_does_not_rearm_edit_or_route_commands_to_either_chat(session_pair):
    d, f, folder = session_pair
    doc, before = ask_for_edit(d, f, folder)
    stale_save = d.asked[0]
    original = d.chat["id"], d.key, list(d.log), list(d.brain.heard), len(d.back)
    preview(d, f, folder)
    for command in ("/new", "/undo", "/undo word", "@问卷.txt", "1", "可以"):
        out = ask(d, f, command)
        assert "只读" in out and "仅供回看的乙回答" in out
    out = ask(d, f, "/back")
    stale_save()
    assert not d.archive and not d.pending and not d.asked and not d._read_access
    assert "仅供回看的乙回答" not in out and "实验乙" not in str(d.log)
    assert original == (d.chat["id"], d.key, d.log, d.brain.heard, len(d.back))
    assert doc.read_bytes() == before and not opens(f) and not f.ran


@pytest.mark.parametrize("cross_dataset", [False, True], ids=["same-path", "other-path"])
def test_resume_must_not_replay_history_withdrawn_after_listing(session_pair, cross_dataset):
    """A second editor withdraws a question while the first still has the menu open."""
    d, f, folder = session_pair
    target = Path(f.data["path"])
    if cross_dataset:
        target = folder / "乙.sav"
        target.write_bytes(f.a)
    other = Experiments(target, f.a, f.b)
    writer = desk.Desk(other, d.home / "memory.json", ai.Config(), NoWindow())
    writer.brain = FakeAgent(writer)
    writer.brain.script = [lambda _: "撤回前的回答。"]
    writer.tick()
    writer.tick()
    ask(writer, other, "/new")
    marker = "WITHDRAWN_729 这条内容随后撤回"
    ask(writer, other, marker)
    chat_id = writer.chat["id"]
    ask(d, f, "/resume WITHDRAWN_729")
    assert [item["id"] for item in d.archive.rows] == [chat_id]
    if cross_dataset:
        assert "/switch" in ask(d, f, "1")
    ask(writer, other, "/undo")
    assert chat_id == writer.chat["id"] and marker not in str(chats.every(d.home, str(target)))
    ask(d, f, "/switch" if cross_dataset else "1")
    if d.archive:
        ask(d, f, "/back")
    d.brain.script = [lambda _: "新的回答。"]
    ask(d, f, "请概述当前的研究条件")
    assert not f.ran and not other.ran
    leaked = [where for where, content in (
        ("Harness", d.brain.heard), ("saved chat", chats.every(d.home, str(target))),
        ("active chat", d.log),
    ) if marker in str(content)]
    assert not leaked


@pytest.mark.parametrize("cross_dataset", [False, True], ids=["same-path", "other-path"])
def test_resume_never_grants_old_read_or_executes_saved_choices(session_pair, cross_dataset):
    d, f, folder = session_pair
    target = Path(f.data["path"])
    if cross_dataset:
        target = folder / "乙" / target.name
        target.parent.mkdir()
        target.write_bytes(f.a)
    doc = target.with_name("问卷.txt")
    doc.write_text("本次独有内容", encoding="utf-8")
    old = archived(d, target)
    old.update(read=[doc.name], choices=["/new"], background="旧模型私有上下文",
               agreed=[{"question": "旧审批"}])
    chats.save(d.home, old)
    d.brain.script = [lambda _: "甲的回答。"]
    ask(d, f, "仅甲聊天里的原始问题")
    first = d.chat["session"]
    ask(d, f, "/resume 实验乙")
    ask(d, f, "1")
    if cross_dataset:
        ask(d, f, "/switch")
    assert d.chat["id"] == old["id"] and not d.back
    assert not d.agreed and not d.choices and not d.chat["read"] and not d.chat["session"]
    results = []

    def read(box):
        results.append(box.call("read_document", {"name": doc.name})[0])
        return "已收到。"

    d.brain.script = [read, read]
    ask(d, f, "请核对问卷内容")
    assert d.pending and "waiting" in results[0] and "text" not in results[0]
    heard = d.brain.heard[-1]
    assert heard[0] not in {first, old["session"]}
    for secret in ("仅甲聊天里的原始问题", "旧模型私有上下文", "本次独有内容", "旧审批"):
        assert secret not in str(heard)
    ask(d, f, "1")
    assert "本次独有内容" in results[1]["text"] and not d._read_access
    assert not f.ran and opens(f) == ([target] if cross_dataset else [])


def test_undo_new_resume_and_undo_word_do_not_cross_chat_boundaries(session_pair):
    d, f, folder = session_pair
    d.brain.script = [lambda _: "保留回复。", lambda _: "应撤回回复。"]
    ask(d, f, "甲保留的提问")
    old = d.chat["id"]
    ask(d, f, "甲撤回的提问")
    ask(d, f, "/undo")
    assert "甲撤回的提问" not in str(chats.latest(d.home, f.data["path"]))
    doc, original = ask_for_edit(d, f, folder)
    ask(d, f, "1")
    saved = doc.read_bytes()
    assert saved != original and d._word_undo
    ask(d, f, "/new")
    assert d.chat["id"] != old and not d._word_undo and not d.back
    ask(d, f, "/undo word")
    assert doc.read_bytes() == saved
    d.brain.script = [lambda _: "另一聊天的回复。", lambda _: "恢复后的回复。"]
    ask(d, f, "乙独有的另一条提问")
    assert "甲保留的提问" not in str(d.brain.heard[-1])
    ids = {entry[0] for entry in d.brain.heard}
    ask(d, f, "/resume 甲保留")
    ask(d, f, "1")
    assert d.chat["id"] == old and not d.back and not d._word_undo
    ask(d, f, "/undo")
    ask(d, f, "/undo word")
    ask(d, f, "接着刚才的问题继续")
    sid, _, recap = d.brain.heard[-1]
    assert sid not in ids and "甲保留的提问" in recap
    assert "乙独有" not in recap and "甲撤回" not in recap and "应撤回回复" not in recap
    assert doc.read_bytes() == saved and not opens(f) and not f.ran


@pytest.mark.parametrize("leave", ["resume", "back"])
@pytest.mark.parametrize("late", ["只在只读目录中出现的文字", "/new", "/undo"],
                         ids=["question", "new", "undo"])
def test_enter_before_history_repaint_cannot_submit_to_the_destination_chat(session_pair, leave, late):
    d, f, folder = session_pair
    d.brain.script = [lambda _: "甲需要保留的回答。", lambda _: "收到。"]
    ask(d, f, "甲需要保留的问题")
    heard = list(d.brain.heard)
    if leave == "resume":
        selected = archived(d, f.data["path"])
        ask(d, f, "/resume 实验乙")
        destination = selected["id"]
        command = "1"
    else:
        preview(d, f, folder)
        destination = d.chat["id"]
        command = "/back"
    # FakeSpss inserts this edit before the first write that replaces the old screen.
    f.sneak = late + "\n"
    ask(d, f, command)
    assert not f.sneak and not d.archive and d.chat["id"] == destination
    log = list(d.log)
    d.tick()
    d.tick()
    assert not opens(f) and not f.ran
    assert d.brain.heard == heard and d.chat["id"] == destination
    assert d.log == log


def test_switch_typed_before_read_only_preview_is_not_confirmation(session_pair):
    d, f, folder = session_pair
    target = folder / "乙.sav"
    target.write_bytes(f.a)
    archived(d, target)
    initial = d.chat["id"], d.key
    ask(d, f, "/resume 实验乙")
    f.sneak = "/switch\n"
    ask(d, f, "1")
    d.tick()
    d.tick()
    assert not f.sneak and not d.next and d.archive and d.archive.selected
    assert initial == (d.chat["id"], d.key) and not opens(f)
    assert not d.brain.heard and not f.ran


def test_changed_values_at_same_path_do_not_restore_or_reopen_a_saved_chat(session_pair):
    d, f, _ = session_pair
    d.brain.script = [lambda _: "旧版本的回答。"]
    ask(d, f, "这是旧版本独有的问题")
    old, initial = d.chat["id"], dict(f.data)
    ask(d, f, "/new")
    ask(d, f, "/resume 旧版本独有")
    assert d.archive.rows[0]["id"] == old
    f.live = f.b
    out = ask(d, f, "1")
    assert "只读" in out and d.chat["id"] != old and not d.chat["session"]
    ask(d, f, "/switch")
    assert f.data == initial and not opens(f) and not f.ran
    assert len(d.brain.heard) == 1 and "旧版本独有" not in str(d.log)
    assert "/switch" not in out


@pytest.mark.parametrize("edge", ["sneak", "just"])
def test_back_keeps_an_unsent_draft_in_the_same_chat(session_pair, edge):
    d, f, _ = session_pair
    archived(d, f.data["path"])
    source = d.chat["id"], d.key
    ask(d, f, "/history")
    marker = "TO_KEEP_01未提交的草稿"
    setattr(f, edge, marker)
    ask(d, f, "/back")
    d.tick()
    assert not getattr(f, edge) and not d.archive
    assert source == (d.chat["id"], d.key)
    assert d.box(f.text) == marker and not d.next
    assert marker not in str(d.log) and not f.ran and not d.brain.heard


@pytest.mark.parametrize("edge", ["sneak", "just", "during-load"])
def test_input_from_a_cannot_submit_to_external_b(session_pair, edge):
    d, f, folder = session_pair
    original = d.chat["id"]
    target = folder / "B.sav"
    target.write_bytes(f.b)
    marker = "ONLY_IN_A_754 甲的输入"
    d.brain.script = [lambda _: "不应送出"]
    f.data = dict(f.data, path=str(target), name="B")
    f.live = f.b
    d.tick()
    assert d.chat["id"] == original
    hits = []
    if edge == "during-load":
        def snapshot(req):
            hits.append("snapshot")
            f.text += marker + "\n"
            Path(req["file"]).write_bytes(f.live)
            f.on_snapshot = None
            return dict(f.data, done=True)
        f.on_snapshot = snapshot
    else:
        setattr(f, edge, marker + "\n")
    d.tick()
    d.tick()
    d.tick()
    assert hits == ["snapshot"] if edge == "during-load" else not getattr(f, edge)
    assert d.chat["id"] != original and d.key == (str(target), "B")
    assert not d.brain.heard and not f.ran and not d.next
    assert marker not in str((d.log, f.text, chats.latest(d.home, str(target))))
