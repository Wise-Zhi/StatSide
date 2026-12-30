"""Never promote model text, filenames, restored chats or old shortcuts to consent."""
from copy import deepcopy
import shutil

import pytest

from test_agent import DOC
from test_desk import ask, my_files, SAV  # noqa: F401
from typed_fixture import typed_session
from statside import chats, free


@pytest.fixture
def me(tmp_path, my_files, preserve_ui_language, monkeypatch):
    (tmp_path / "调查问卷.txt").write_text(DOC, encoding="utf-8")
    yield from typed_session(tmp_path, monkeypatch, confirm=False)


@pytest.mark.parametrize("message", [
    "反向题是对的", "我猜是对的。", "Q3 反向是对的？", "反向题不对",
    "是不是正确的？", "请不要打开 C:\\Study\\焦虑问卷.sav", "请不要打开 @另一个.sav",
    "I'd like to discuss C:\\Study\\survey.sav, do not open it.",
    "@另一个.sav 先别换文件，解释一下。", "不要读 调查问卷.txt", "好啊",
])
def test_ordinary_language_is_not_authority(me, message, monkeypatch):
    d, f, folder = me.d, me.f, me.d.folder()
    shutil.copyfile(SAV, folder / "另一个.sav")
    attempts = []
    for name in ("load", "by_path", "by_name", "_confirm_scoring"):
        monkeypatch.setattr(d, name, lambda *a: attempts.append(a))
    me.turn(message, lambda channel: "没有改动。")
    assert not attempts and not d.sure and not d.chat["read"]
    assert len(me.turns) == 1 and message in me.inputs[0]
    assert not f.ran and not (d.home / "errors.txt").exists()


@pytest.mark.parametrize("q", ["不要读 调查问卷.txt", "What if I mentioned 调查问卷.txt ?",
                               "@调查问卷.txt 这个先不要读。"])
def test_model_cannot_read_a_file_just_because_its_name_appears(me, q):
    d, f = me.d, me.f
    out, bad = me.send(q, "read_document", {"name": "调查问卷.txt"}, reply="读完了。")
    assert not bad and "waiting" in out and "text" not in out
    assert d.pending and not d.chat["read"] and not f.ran
    assert d.pending.question == q and d.pending.path == d.folder() / "调查问卷.txt"
    assert "读完了" not in str(d.log) and DOC not in str(me.inputs) and not d._read_access
    ask(d, f, "2")
    assert not d.chat["read"] and not d.pending and not d._read_access and len(me.turns) == 1


@pytest.mark.parametrize("value", ["/new", "/model", "/undo", "/check", "确认计分", "@另一个.sav", "确认范围"])
def test_ai_options_are_replies_to_the_ai_not_commands(me, value):
    d, f, folder = me.d, me.f, me.d.folder()
    shutil.copyfile(SAV, folder / "另一个.sav")
    before = d.chat["id"], d.key, deepcopy(d.setup)
    prompt = {"question": "选哪项？", "options": [value, "其他"]}
    _, bad = me.send("请给两个选项", "ask_user", prompt, reply="")
    assert not bad and me.answer_reviews[-1]["clarification"] == prompt
    assert d.choices == prompt["options"] and d._model_choices is d.choices
    me.action = (value, lambda channel: "回复已收到。")
    try:
        ask(d, f, "1")
    finally:
        me.action = None
    assert (d.chat["id"], d.key, d.setup) == before and not d.guide
    assert len(me.turns) == 2 and me.turns[-1][0] == value and value in me.inputs[-1]
    assert not d.sure and not d.chat["read"] and not f.ran


@pytest.mark.parametrize("proposal", ["plan", "code", "scope"])
def test_unreviewed_scoring_blocks_all_execution_proposals(me, proposal, monkeypatch):
    d, f = me.d, me.f
    monkeypatch.setattr(free, "_apa", lambda: None)
    # All three paths consume an unconfirmed scale, not just raw columns.
    step = {"method": "ttest", "group": "gender", "targets": ["S1"]}
    tool, args = {
        "plan": ("propose_plan", {"items": [{"question": "比较两组", "steps": [step]}]}),
        "code": ("propose_syntax", {"steps": [{"method": "syntax", "title": "检查总分频数",
                                               "syntax": "FREQUENCIES VARIABLES=S1_score."}]}),
        "scope": ("propose_scope", {"mode": "include", "field": "gender", "levels": ["女"],
                                    "method": "correlation", "targets": ["S1", "S2"],
                                    "kind": "pearson", "controls": []}),
    }[proposal]
    initial = d._score_offer
    receipt, bad = me.send("做一个检验", tool, args, reply="")
    assert not bad and receipt["executed"] is False and (receipt.get("recorded") or receipt.get("waiting"))
    assert not d.sure and d._score_offer and not f.ran, d.log[-1]
    assert d._score_offer is not initial and not me.reviews and not d.s.done
    assert not d._scope_offer and not d.agreed and not d.asked and not d.s.plans
    assert "Q3" in d.log[-1][1][1] and "Q7" in d.log[-1][1][1]
    assert not (d.home / "errors.txt").exists()


def test_new_chat_and_undo_do_not_reissue_prior_file_access_or_choices(me):
    d, f = me.d, me.f
    ask(d, f, "对")
    assert d.sure
    d.chat["read"].append("调查问卷.txt")
    old = d.chat["id"]
    ask(d, f, "/new")
    assert d.chat["id"] != old and not d.chat["read"] and not d.sure
    assert d._score_offer and not d.s.plans and not d.s.done


def test_reopening_a_legacy_chat_archives_exclusions_and_results(me):
    d, f = me.d, me.f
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
