"""Dataset-bound history navigation. All files, histories and bridge replies are fixtures."""
from copy import deepcopy
from pathlib import Path
import shutil

import pytest

from statside import chats
from test_agent import me
from test_desk import SAV, ask, my_files  # noqa: F401
from test_desktop_harness_integrity import confirmed, desktop  # noqa: F401
from test_sdk_recovery import EXPLAIN, PLAIN, confirm_batch, sdk  # noqa: F401


def archived(d, path, *, stamp=None):
    c = chats.new(str(path))
    c.update(title="实验乙", setup=deepcopy(d.setup), stamp=d.stamp if stamp is None else stamp,
             session="only-in-beta", sure=True, lang="zh",
             log=[["我", ["测试问题乙"]], ["AI", ["仅供回看的乙回答"]]])
    chats.save(d.home, c)
    return c


def other(d, folder, **kwargs):
    dest = folder.parent / "第二份" / "焦虑问卷.sav"
    dest.parent.mkdir()
    shutil.copyfile(SAV, dest)
    return archived(d, dest, **kwargs)


def watch(d, f, callback=None):
    events = []
    def send(op, **kw):
        events.append((op, kw))
        if callback:
            out = callback(op, kw)
            if out is not None:
                return out
        return f(op, **kw)
    d.bridge = send
    return events


def test_history_displays_the_saved_model_topic_without_mutating_saved_text(me):
    d, f, folder = me
    old = other(d, folder)
    old["title"] = "确认计分"
    old["outline"] = {"0": ["大一焦虑的性别差异"]}
    old["log"].append(["AI", ["一段要换行的结果" * 18 + "*/ 后半段 /*"]])
    chats.save(d.home, old)
    out = ask(d, f, "/history 性别差异")
    assert "○  1  大一焦虑的性别差异" in out and "确认计分" not in out
    out = ask(d, f, "1")
    assert out.splitlines()[0] == "大一焦虑的性别差异"
    comments = [row.strip() for row in out.splitlines() if row.strip().startswith("/*")]
    assert all(row.endswith("*/") and row.count("/*") == row.count("*/") == 1 for row in comments)
    joined = "".join(row[2:-2].strip() for row in comments)
    assert "大一焦虑的性别差异" in out and "后半段" in joined and "*/ 后半段 /*" not in out
    assert not any(not line for line in out.splitlines()[:-1])
    assert all(len(line) <= 69 for line in out.splitlines() if "一段" in line)
    assert chats.latest(d.home, old["data"])["title"] == "确认计分"
    assert not f.ran and not d.brain.heard


def test_two_distinct_keyboard_selections_are_required_to_activate_other_data(me):
    from test_editor_keyboard import arrow

    d, f, folder = me
    original = d.key, d.chat["id"]
    target = other(d, folder)
    events = watch(d, f)
    ask(d, f, "/resume")
    assert d._picker and d._picked == -1
    ask(d, f, "")
    assert d.archive and not d.archive.selected
    arrow(d, f, 1)
    assert "▶  1  实验乙" in f.text
    ask(d, f, "")
    assert d.archive.selected and "只读预览" in f.text and "/switch" in f.text
    assert "▶" not in f.text and d._picked == -1
    ask(d, f, "")
    assert original == (d.key, d.chat["id"])
    arrow(d, f, -1)
    assert "▶  0  返回原聊天" in f.text
    ask(d, f, "")
    assert not d.archive and original == (d.key, d.chat["id"])
    ask(d, f, "/resume")
    arrow(d, f, 1)
    ask(d, f, "")
    arrow(d, f, 1)
    assert "▶  切换到" in f.text and not any(op == "open" for op, _ in events)
    ask(d, f, "")
    assert d.chat["id"] == target["id"] and not d.archive
    assert [args["file"] for op, args in events if op == "open"] == [Path(target["data"]).as_posix()]
    assert not f.ran and not d.brain.heard


def test_no_switch_choice_for_a_missing_preview_target(me):
    from test_editor_keyboard import arrow

    d, f, folder = me
    archived(d, folder / "missing.sav")
    ask(d, f, "/history")
    ask(d, f, "1")
    assert "文件不见了" in f.text and "/switch" not in f.text
    arrow(d, f, 1)
    assert "▶  回到目录" in f.text
    ask(d, f, "")
    assert d.archive and not d.archive.selected and not f.ran and not d.brain.heard


def test_in_place_replacement_cannot_be_hidden_by_restoring_the_file_timestamp(me):
    import os
    d, f, folder = me
    old = other(d, folder)
    path = Path(old["data"])
    ask(d, f, "/history")
    assert "/switch" in ask(d, f, "1")
    st = path.stat()
    with path.open("r+b") as stream:
        stream.write(b"X")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    events = watch(d, f)
    ask(d, f, "/switch")
    assert not any(op == "open" for op, _ in events)
    assert d.chat["id"] != old["id"] and not f.ran and not d.brain.heard


def test_late_number_cannot_resume_the_next_chat_after_an_entry_disappears(me):
    d, f, _ = me
    one, two = archived(d, f.data["path"]), archived(d, f.data["path"])
    initial = d.chat["id"]
    ask(d, f, "/history 实验乙")
    first = d.archive.rows[0]
    removed = next(c for c in (one, two) if c["id"] == first["id"])
    removed["title"] = "另一个窗口已经修改"
    chats.save(d.home, removed)
    f.just = "1\n"
    ask(d, f, "1")
    d.tick()
    d.tick()
    assert d.archive and not d.archive.selected and d.chat["id"] == initial
    assert len(d.archive.rows) == 1 and d.archive.rows[0]["id"] != first["id"]
    assert not d.next and not f.ran and not d.brain.heard


def test_preview_is_local_neither_a_turn_nor_an_open(me):
    d, f, folder = me
    other(d, folder)
    d.brain.script = [lambda box: "甲的回答。"]
    ask(d, f, "当前实验问题甲")
    before = deepcopy((d.chat, d.log, d.setup, d.data, d.key, d.stamp, d.s.link, d.s.done))
    events = watch(d, f)
    out = ask(d, f, "/history")
    assert "实验乙" in out and "第二份" in out and "只读" in out
    assert any(row.strip().startswith("○  1  实验乙") for row in out.splitlines())
    out = ask(d, f, "1")
    assert "切换到" in out and "并继续" in out and "/switch" in out and "仅供回看的乙回答" in out
    for unrelated in ("1", "可以", "/check", "写报告", "/paper", "算一下"):
        out = ask(d, f, unrelated)
        assert "只读" in out and not f.ran
    out = ask(d, f, "0")
    assert "甲的回答" in out and "测试问题乙" not in out and "仅供回看的乙回答" not in out
    assert (d.chat, d.log, d.setup, d.data, d.key, d.stamp, d.s.link, d.s.done) == before
    assert not any(k in {"open", "snapshot", "run"} for k, _ in events)
    assert len(d.brain.heard) == 1
    assert "乙回答" not in str(chats.latest(d.home, before[3]["path"]))


def test_confirmed_switch_attaches_only_selected_data_and_expires_actions(me):
    d, f, folder = me
    old = other(d, folder)
    src = dict(f.data)
    events = watch(d, f)
    d.agreed, d.pending = [{"question":"stale"}], ("open", "stale", "")
    ask(d, f, "/resume")
    ask(d, f, "1")
    assert not [r for k,r in events if k == "open"]
    ask(d, f, "/switch")
    d.tick()
    d.tick()
    assert [r["expected"] for k, r in events if k == "open" and r.get("history")] == [
        {"name":src["name"],"path":src["path"]}]
    assert d.chat["id"] == old["id"] and old["session"] == "only-in-beta"
    assert not d.chat["session"] and not d.chat["read"] and not d.sure
    assert d.key == (f.data["path"], f.data["name"]) and Path(d.s.link["path"]) == Path(old["data"])
    assert not d.agreed and not d.pending and not d.s.done and not d.next and not f.ran and not d.brain.heard
    assert "仅供回看的乙回答" in f.text
    assert "/switch" not in str(d.log)


def test_history_handoff_cannot_read_a_record_from_an_identical_sav(sdk, tmp_path):
    d, f = sdk.desktop, sdk.window
    ask(d, f, PLAIN)
    confirm_batch(sdk)
    record, = d.s.done.values()
    old_id, old_sid = record["record_ref"], d.chat["session"]
    other_chat = other(d, tmp_path / "A")
    events = watch(d, f)
    ask(d, f, "/history")
    ask(d, f, "1")
    assert d.archive.selected["id"] == other_chat["id"]
    assert "仅供回看的乙回答" in f.text
    ask(d, f, EXPLAIN)
    assert len(sdk.queries) == 1 and not any(op in {"snapshot", "open", "run"} for op, _ in events)
    ask(d, f, "/switch")
    d.tick()
    d.tick()
    assert d.chat["id"] == other_chat["id"] and d.stamp == other_chat["stamp"]
    assert not d.chat["session"] and not d.s.done and not d.s.plans
    assert len([op for op, _ in events if op == "open"]) == 1
    results = []

    def read(channel, text):
        results.append(channel.call("read_result", {"record_ref": old_id}))
        return "没有可用记录。"

    sdk.respond = read
    ask(d, f, EXPLAIN)
    (reply, bad), = results
    assert bad and "error" in reply and "steps" not in reply
    sid, text, _ = sdk.queries[-1]
    assert sid not in (old_sid, other_chat["session"]) and not sdk.resumes
    assert "测试问题乙" in text and "仅供回看的乙回答" not in text
    assert PLAIN not in text and old_id not in text and not d.brain.live.box.seen_results
    assert not sdk.harness.answer_reviews[-1]["records"] and len(f.ran) == 1


@pytest.mark.parametrize("problem", ["missing", "unsaved", "changed", "legacy", "unsaved_pair"])
def test_unverifiable_history_only_allows_viewing(me, problem):
    d, f, folder = me
    if problem == "unsaved_pair":
        f.data = f.data | {"path":"", "name":"Unsaved2"}
        d.tick()
        d.tick()
    if problem in {"unsaved", "unsaved_pair"}:
        old = archived(d, "")
    elif problem == "missing":
        old = archived(d, folder / "gone.sav")
    else:
        old = archived(d, f.data["path"], stamp="obsolete" if problem == "changed" else "")
    original = d.chat["id"]
    events = watch(d, f)
    ask(d, f, "/resume")
    out = ask(d, f, "1")
    assert "只读" in out and "仅供回看的乙回答" in out and "/switch" not in out
    ask(d, f, "/switch")
    assert d.chat["id"] == original != old["id"] and d.chat["session"] != old["session"]
    assert not any(op == "open" for op, _ in events) and not f.ran and not d.brain.heard


def test_changed_target_must_not_attach_old_harness_session(me):
    d, f, folder = me
    old = other(d, folder, stamp="different")
    ask(d, f, "/resume")
    ask(d, f, "1")
    ask(d, f, "/switch")
    d.tick()
    d.tick()
    assert d.key == (f.data["path"], f.data["name"]) and Path(d.s.link["path"]) == Path(old["data"])
    assert d.chat["id"] != old["id"] and not d.chat["session"] and not d.s.done
    assert "仅供回看的乙回答" not in f.text and "变化" in f.text
    assert not f.ran and not d.brain.heard


def test_external_active_change_revokes_history_confirmation(me):
    d, f, folder = me
    other(d, folder)
    events = watch(d, f)
    ask(d, f, "/history")
    ask(d, f, "1")
    f.data = f.data | {"path":str(folder/"C.sav"), "name":"C"}
    d.tick()
    d.tick()
    ask(d, f, "/switch")
    assert not any(k=="open" for k, _ in events)
    assert d.s.link["name"] == "C" and "仅供回看的乙回答" not in str(d.log)
    assert not d.brain.heard and not f.ran


@pytest.mark.parametrize("problem", ["snapshot_failed","wrong_name","wrong_path","no_data"])
def test_failed_handoff_cannot_review_or_export_previous_results(me, problem):
    d, f, folder = me
    d.s.done["old"] = {"unrelated":"A"}
    d.full = ["privately computed in A"]
    d.chat["session"] = "previous"
    d.next = "queued from A"
    expected = f.data | {"path":str(folder/"B.sav"), "name":"B"}
    f.data = None if problem=="no_data" else expected
    def reply(op, kw):
        if op == "snapshot":
            if problem=="snapshot_failed":
                return {"done":False}
            response = f(op, **kw)
            response["path" if problem=="wrong_path" else "name"] = "C"
            return response
    events = watch(d, f, reply)
    for _ in range(4):
        d.tick()
    assert not d.key and not d.s.link and d.s.ds is None and not d.s.done and not d.full
    assert not d.next and not d.chat["session"] and not d.brain.heard and not f.ran
    if f.data:
        assert any(k == "snapshot" and r.get("path") == expected["path"] for k,r in events)
        assert not d.s.plans and d.s.analysis_hold
        for text in ["/check", "/paper", "导出报告"]:
            answer = ask(d, f, text)
            assert "privately" not in answer
        assert not d.brain.heard and not f.ran
        assert not list(folder.glob("*.docx"))
