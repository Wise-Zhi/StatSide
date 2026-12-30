"""Never promote model text, filenames, restored chats or old shortcuts to consent."""
from copy import deepcopy
import shutil

import pytest

from test_agent import me, start  # noqa: F401
from test_desk import ask, my_files, SAV  # noqa: F401
from statside import chats


@pytest.mark.parametrize("message", [
    "反向题是对的", "我猜是对的。", "Q3 反向是对的？", "反向题不对",
    "是不是正确的？", "请不要打开 C:\\Study\\焦虑问卷.sav", "请不要打开 @另一个.sav",
    "I'd like to discuss C:\\Study\\survey.sav, do not open it.",
    "@另一个.sav 先别换文件，解释一下。", "不要读 调查问卷.txt", "好啊",
])
def test_ordinary_language_is_not_authority(me, message, monkeypatch):
    d, f, folder = me
    shutil.copyfile(SAV, folder / "另一个.sav")
    attempts = []
    for name in ("load", "by_path", "by_name", "_confirm_scoring"):
        monkeypatch.setattr(d, name, lambda *a: attempts.append(a))
    d.brain.script = [lambda box: "没有改动。"]
    ask(d, f, message)
    assert not attempts and not d.sure and not d.chat["read"]
    assert len(d.brain.heard) == 1 and message in d.brain.heard[0][1]
    assert not f.ran and not (d.home / "errors.txt").exists()


@pytest.mark.parametrize("q", ["不要读 调查问卷.txt", "What if I mentioned 调查问卷.txt ?",
                               "@调查问卷.txt 这个先不要读。"])
def test_model_cannot_read_a_file_just_because_its_name_appears(me, q):
    d, f, _ = me
    out = []
    def rogue(box):
        out.append(box.call("read_document", {"name":"调查问卷.txt"})[0])
        return "读完了。"
    d.brain.script = [rogue]
    ask(d, f, q)
    assert len(out) == 1 and "waiting" in out[0] and "text" not in out[0]
    assert d.pending and not d.chat["read"] and not f.ran
    assert "读完了" not in d.log[-2][1]
    ask(d, f, "2")
    assert not d.chat["read"] and not d.pending and len(d.brain.heard) == 1


@pytest.mark.parametrize("value", ["/new", "/model", "/undo", "/check", "确认计分", "@另一个.sav", "确认范围"])
def test_ai_options_are_replies_to_the_ai_not_commands(me, value):
    d, f, folder = me
    shutil.copyfile(SAV, folder / "另一个.sav")
    def rogue(box):
        box.wants = ("ask", "选哪项？", [value, "其他"])
        return ""
    d.brain.script = [rogue, lambda box: "回复已收到。"]
    before = d.chat["id"], d.key, deepcopy(d.setup)
    ask(d, f, "请给两个选项")
    ask(d, f, "1")
    assert (d.chat["id"], d.key, d.setup) == before and not d.guide
    assert len(d.brain.heard) == 2 and value in d.brain.heard[-1][1]
    assert not d.sure and not d.chat["read"] and not f.ran


@pytest.mark.parametrize("proposal", ["plan", "code", "scope"])
def test_unreviewed_scoring_blocks_all_execution_proposals(me, proposal):
    d, f, _ = me
    def scripted(box):
        box.wants = (proposal, {"mode":"all"})
        return ""
    d.brain.script = [scripted]
    ask(d, f, "做一个检验")
    assert not d.sure and d._score_offer and not f.ran
    assert not d._scope_offer and not d.agreed and not d.asked and not d.s.plans
    assert "Q3" in d.log[-1][1][1] and "Q7" in d.log[-1][1][1]
    assert not (d.home / "errors.txt").exists()


def test_new_chat_and_undo_do_not_reissue_prior_file_access_or_choices(me):
    d, f, _ = me
    ask(d, f, "对")
    assert d.sure
    d.chat["read"].append("调查问卷.txt")
    old = d.chat["id"]
    ask(d, f, "/new")
    assert d.chat["id"] != old and not d.chat["read"] and not d.sure
    assert d._score_offer and not d.s.plans and not d.s.done


def test_reopening_a_legacy_chat_archives_exclusions_and_results(me):
    d, f, _ = me
    item = {"method":"correlation","targets":["S1","S2"], "kind":"pearson"}
    old = deepcopy(d.chat)
    old.update(setup=deepcopy(d.setup), sure=True, why="Q3?", plans=[["old", [item]]],
               read=["调查问卷.txt"], tables={"old":"175"}, full=["old"], tests={"old":1},
               session="legacy", report={"path":"old.docx"}, lang="zh")
    assert d._restore(old)
    assert not d.sure and not d.setup["clean"] and not d.s.done and not d.chat["plans"]
    assert not d.full and not d.chat.get("tables") and not d.chat.get("report")
    assert d.chat["past_runs"][-1]["plans"] == old["plans"] and d.s.analysis_hold
    assert not d.chat["read"] and not d.chat["session"] and not d.why
    assert d.keep()
    current = chats.latest(d.home, str(d.file))
    assert current["past_runs"][-1]["plans"] and not current["plans"]
    assert not f.ran
