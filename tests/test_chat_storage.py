"""A Windows reader can temporarily prevent publication of the next chat snapshot."""
import json
import threading
from pathlib import Path

import pytest

from statside import ai, chats, desk
from test_desk import me, ask, NoWindow  # noqa: F401


def complete_correlation(d, f):
    """Exercise a completed structured tool call, independent of the model transport."""
    question = "焦虑和社会支持有关系吗"
    steps = [{"method": "correlation", "targets": ["S1", "S2"], "kind": "pearson"}]
    f.outputs = ["sav_correlation"]
    d.work("SPSS", lambda: d.do(question, steps), question)
    return f.text


def initial(tmp_path):
    chat = chats.new(str(tmp_path / "demo.sav"))
    chat.update(title="test", plans=[["older", [{"method":"descriptives","targets":["age"]}]]],
                log=[["StatSide", ["old answer"]]], session="old", sure=True)
    chats.save(tmp_path, chat)
    path, = tmp_path.glob("chats/*/*.json")
    return chat, path


def test_temporarily_locked_chat_retries_publication_without_losing_hold(tmp_path, monkeypatch):
    chat, path = initial(tmp_path)
    original = Path.replace
    attempts = []
    def replace(src, dest):
        if dest == path:
            attempts.append(json.loads(src.read_bytes()))
            if len(attempts) <= 2:
                raise PermissionError(13, "sharing violation")
        return original(src, dest)
    monkeypatch.setattr(Path, "replace", replace)
    chat.update(analysis_hold=True, log=[["我", ["/check"]], ["StatSide", ["current answer"]]])
    chats.save(tmp_path, chat)
    assert len(attempts) == 3 and all(a == attempts[0] for a in attempts)
    assert chats.latest(tmp_path, chat["data"])["log"] == chat["log"]
    assert chats.latest(tmp_path, chat["data"])["analysis_hold"] and not path.with_suffix(".tmp").exists()


def test_real_locked_destination_is_retried_on_windows(tmp_path):
    import os
    if os.name != "nt":
        pytest.skip("Windows file sharing")
    chat, path = initial(tmp_path)
    reader = path.open("rb")
    timer = threading.Timer(.1, reader.close)
    timer.start()
    try:
        chat["log"] = [["StatSide", ["answer after lock"]]]
        chats.save(tmp_path, chat)
    finally:
        timer.join()
        reader.close()
    assert json.loads(path.read_bytes())["log"] == chat["log"]
    assert not path.with_suffix(".tmp").exists()


@pytest.mark.parametrize("valid", [False, True])
def test_uncommitted_snapshot_never_reopens_older_analysis(tmp_path, valid):
    chat, path = initial(tmp_path)
    raw = json.dumps(chat | {"analysis_hold":True}) if valid else "{"
    path.with_suffix(".tmp").write_text(raw, encoding="utf8")
    latest = chats.latest(tmp_path, chat["data"])
    assert latest["save_interrupted"] and latest["analysis_hold"]
    assert not latest["plans"] and not latest["session"] and not latest["log"]
    assert not chats.everything(tmp_path)[0]["plans"]
    assert json.loads(path.read_bytes())["session"] == "old"


def test_pending_first_save_cannot_fall_back_to_an_older_chat(tmp_path):
    chat, path = initial(tmp_path)
    pending = chats.new(chat["data"]) | {"title":"new question", "analysis_hold":True}
    pending["time"] = chat["time"] + 1
    (path.parent / (pending["id"]+".tmp")).write_text(json.dumps(pending), encoding="utf8")
    latest = chats.latest(tmp_path,chat["data"])
    assert latest.get("save_interrupted") and not latest["plans"]
    assert chats.latest(tmp_path,str(tmp_path/"other.sav")) is None


def test_persistent_lock_is_visible_without_losing_in_memory_results(me, monkeypatch):
    d, f = me
    ask(d, f, "对")
    def failed(*args):
        raise PermissionError(13, "must not expose private path")
    monkeypatch.setattr(chats, "save", failed)
    text = complete_correlation(d, f)
    assert "聊天记录未能保存" in text and "must not expose" not in text
    assert len(f.ran) == 1 and d.s.done
    text = ask(d, f, "/check")
    assert "聊天记录未能保存" in text and len(f.ran) == 1


def test_corrupt_or_orphan_temp_files_are_never_a_source_of_instructions(tmp_path):
    chat, path = initial(tmp_path)
    path.with_name("other.tmp").write_text(json.dumps(chat | {"plans":[["evil",[]]]}),encoding="utf8")
    path.with_name("broken.tmp").write_text("{",encoding="utf8")
    assert chats.latest(tmp_path,chat["data"])["session"] == "old"
    assert len(chats.everything(tmp_path)) == 1


def test_restart_preserves_interrupted_hold_and_cannot_reuse_previous_numbers(me, tmp_path):
    d, f = me
    ask(d, f, "对")
    complete_correlation(d, f)
    assert d.s.done and len(f.ran) == 1
    previous, = d.s.done.values()
    record = previous["record_ref"]
    file, = (d.home/"chats").glob("*/*.json")
    interrupted = file.with_suffix(".tmp")
    interrupted.write_text(json.dumps(d.chat | {"analysis_hold":True}),encoding="utf8")
    fresh = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow())
    for _ in range(3):
        fresh.tick()
    assert fresh.s.analysis_hold and "没有保存完整" in f.text
    assert not fresh.chat["plans"] and not fresh.s.done and fresh.chat["id"] != d.chat["id"]
    for cmd in ("/check", "/paper", "写报告"):
        assert record not in ask(fresh, f, cmd)
        assert fresh.s.analysis_hold and len(f.ran) == 1
    assert not list(tmp_path.glob("*.docx")) and interrupted.is_file()


def test_repeated_lock_retains_a_single_pending_snapshot_then_recovers(tmp_path,monkeypatch):
    chat, path = initial(tmp_path)
    chat["analysis_hold"] = True
    chat["log"].append(["我", ["only this group"]])
    old = path.read_bytes()
    calls=[]
    with monkeypatch.context() as m:
        def denied(*a):
            calls.append(1)
            raise PermissionError("file in use")
        m.setattr(Path, "replace", denied)
        with pytest.raises(PermissionError):
            chats.save(tmp_path,chat)
    assert len(calls)==len(chats._RETRY_DELAYS)
    assert path.read_bytes()==old
    assert chats.latest(tmp_path,chat["data"])["save_interrupted"]
    chats.save(tmp_path,chat)
    restored = chats.latest(tmp_path,chat["data"])
    assert restored["log"]==chat["log"] and not restored.get("save_interrupted")


@pytest.mark.parametrize("case", ["folded_text", "clarification_missing", "clarification_replaced"])
def test_stale_dialog_index_cannot_restore_withdrawn_text(tmp_path, case):
    chat = chats.new(str(tmp_path / "survey.sav"))
    visible = "保留这个问题"
    marker = "WITHDRAWN_DETAIL"
    chat.update(title=visible, log=[["我", [visible]]], dialog={"0": ["", marker]})
    if case == "folded_text":
        chat["dialog"]["0"] = [visible + marker * 50, ""]
    if case == "clarification_replaced":
        chat["log"].append(["AI", ["另一条回复"]])
    chats.save(tmp_path, chat)
    stored = chats.latest(tmp_path, chat["data"])
    transcript = stored["log"]
    chats.restore_dialog(transcript, stored)
    context = chats.recap(transcript)
    assert marker not in context and "另一条回复" not in context
    assert marker not in str(chats.dialog(transcript))
    if case != "folded_text":
        assert visible in context
