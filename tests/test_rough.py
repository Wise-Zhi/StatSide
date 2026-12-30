"""Test interruptions, lost connections and unintended disclosures during normal use."""

import json
import os
import queue
import time
import types

import pytest

from statside import agent, ai, chats, desk, editor_menu, interpretation, lang, plan
from test_agent import FakeAgent
from test_desk import FakeSpss, NoWindow, SAV, ask, me, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


@pytest.fixture(autouse=True)
def back_to_chinese():
    yield
    lang.use("zh")


@pytest.mark.parametrize("q", ["Openness scores for men and women", "importance of support for anxiety", "找出焦虑最高的年级", "Loading of each item"])
def test_questions_that_only_look_like_opening_a_file(me, q):  # noqa: F811
    assert me[0].wants_file(q) is None


@pytest.mark.parametrize("q", ["打开焦虑问卷", "找一下毕业论文文件夹", "open my survey", "import the thesis data", "帮我找找问卷"])
def test_still_opens_files(typed, my_files, monkeypatch, q):  # noqa: F811
    d, f = typed.d, typed.f
    target = my_files["文档"] / "毕业论文文件夹" / "焦虑问卷.sav"
    target.parent.mkdir()
    target.write_bytes(SAV.read_bytes())
    current = d.file
    opened = []

    def bridge(op, **kwargs):
        if op == "open":
            opened.append(kwargs["file"])
        return f(op, **kwargs)

    def local_only(folder):
        # Do not list unrelated directories while traversing an absolute Windows path.
        if not folder.is_relative_to(my_files["文档"]):
            raise PermissionError
        return os.listdir(folder)

    monkeypatch.setattr(d, "bridge", bridge)
    monkeypatch.setattr(desk.find, "os", types.SimpleNamespace(path=os.path, listdir=local_only))
    assert d.wants_file(q) is None and d.wants_file(str(target)) is None
    with monkeypatch.context() as guard:
        for name in ("by_name", "by_path"):
            guard.setattr(desk.find, name, lambda *_: pytest.fail("Unrequested local file search"))
        typed.turn(q, lambda channel: "请提供具体路径。")
    assert typed.turns[0][0] == q and typed.answer_reviews[0]["question"] == q
    assert not opened and not d.pending and not d.offer and d.file == current and not f.ran

    ask(d, f, f'/open "{target}"')
    assert opened == [target.as_posix()] and f.data["path"] == target.as_posix()
    d.tick()
    d.tick()
    assert d.file == target and d.s.profile["rows"] == 326 and target.name in f.text
    assert len(typed.turns) == 1 and len(opened) == 1 and not f.ran and not d.s.done


def test_in_other_words_is_not_a_report(me):  # noqa: F811
    d, f = me
    d.brain = FakeAgent(d)
    d.brain.script = [lambda box: "可以这么说。"]
    ask(d, f, "in other words, no gap?")
    assert "可以这么说" in f.text


def test_undoing_correct_forgets_it(me, tmp_path):  # noqa: F811
    d, f = me
    ask(d, f, "对")
    ask(d, f, "/undo")
    assert not d.sure and d.s.memory.recall(d.s.ds, []) is None


def test_a_surprise_does_not_close_the_assistant(me, monkeypatch):  # noqa: F811
    d, f = me
    def unexpected(question, **kwargs):
        assert question == "详细"
        return 1 / 0
    monkeypatch.setattr(d, "answer", unexpected)
    ask(d, f, "详细")
    assert "出了点问题" in f.text and "ZeroDivisionError" in (d.home / "errors.txt").read_text(encoding="utf-8")
    out = ask(d, f, "/help")
    assert "/* 你  /help */" in out and "/resume" in out and not f.ran


def test_without_the_harness_it_stops(me, monkeypatch):  # noqa: F811
    d, f = me
    monkeypatch.setenv("STATSIDE_API_KEY", "x")

    def missing(*_):
        raise ModuleNotFoundError("deepseek_harness")
    monkeypatch.setattr(agent, "Agent", missing)
    d.brain = desk.Brain(d.home)
    f.outputs = ["sav_ttest"]
    out = ask(d, f, "男生和女生的焦虑有没有差别")
    assert "AI 组件没有装好" in out and "t(321)" not in out and "简单模式" not in out
    assert not f.ran and not d.s.plans and d.s.analysis_hold


def test_waits_while_a_dialog_is_open(monkeypatch):
    b = desk.Bridge.__new__(desk.Bridge)
    b.p = types.SimpleNamespace(stdin=types.SimpleNamespace(write=lambda x: 0, flush=lambda: 0), poll=lambda: None)
    n = []

    class Slow:
        def get(self, timeout):
            n.append(timeout)
            if len(n) < 20:
                raise queue.Empty
            return {"text": "x"}
    b.answers = Slow()
    monkeypatch.setattr(desk.spss, "home", lambda: "SPSS 还开着")
    assert b(op="state") == {"text": "x"}
    monkeypatch.setattr(desk.spss, "home", lambda: None)
    n.clear()
    with pytest.raises(ConnectionError):
        b(op="state")


def _submit_while_running(h, line):
    f = h.f
    f.outputs = ["sav_ttest"]
    step = {"method": "ttest", "targets": ["S1"], "group": "gender"}
    proposal = h.propose("男生和女生的焦虑有没有差别", {"mode": "all", "steps": [step]})

    def type_more():
        f.during = None
        f.text += line + "\n"
    f.during = type_more
    h.confirm(proposal, allow=True)
    assert f.during is None and len(f.ran) == 1


def test_a_question_sent_while_busy_is_answered_next(typed):  # noqa: F811
    _submit_while_running(typed, "详细")
    assert typed.d.next == "详细"
    typed.action = ("详细", lambda channel: "已收到")
    typed.d.tick()
    assert "/* 你  详细 */" in typed.f.text and not typed.d.next
    assert len(typed.f.ran) == 1


def test_a_number_sent_while_busy_waits_for_the_user(typed):  # noqa: F811
    _submit_while_running(typed, "1")
    typed.d.tick()
    assert "\n> 1\n" in typed.f.text  # A changed menu needs a fresh Enter.
    assert not typed.d.next and len(typed.f.ran) == 1


def test_long_chats_are_kept_whole(me):  # noqa: F811
    d, f = me
    for i in range(30):
        d.say(f"第{i}句", who="我"), d.say(f"答{i}")
    ask(d, f, "/help")
    assert any("第0句" in t for _, t in d.log) and "第0句" not in f.text


@pytest.mark.parametrize("said, left", [
    ("有三位同学没答。", "有三位同学没答。"), ("一共三百二十六人。", "一共三百二十六人。"), ("有五十人没答。", ""), ("两百名学生参加。", ""),
    ("一个人可能同时有两种情况。", "一个人可能同时有两种情况。"), ("Fifty people did not answer.", ""), ("Three students skipped it.", "Three students skipped it.")])
def test_people_written_in_words(said, left):
    assert agent.honest(said, "326 323 3", {326, 323, 3})[0] == left


@pytest.mark.parametrize("said, sig, left", [
    ("男生和女生有显著差别。", {False}, ""), ("男生和女生没有显著差别。", {False}, "男生和女生没有显著差别。"), ("结果不显著，别写成接近显著。", {False}, "结果不显著，别写成接近显著。"),
    ("两组差异不显著。", {True}, ""), ("两组差异显著。", {True}, "两组差异显著。"), ("一个显著，一个不显著。", {True, False}, "一个显著，一个不显著。"),
    ("The difference is significant.", {False}, ""), ("There is no significant difference.", {False}, "There is no significant difference."),
    ("如果显著，才能说有差别。", {False}, "如果显著，才能说有差别。"), ("什么叫显著？", set(), "什么叫显著？")])
def test_the_ai_may_not_turn_a_result_around(said, sig, left):
    assert agent.agrees(said, sig)[0] == left


def test_says_how_to_add_a_key(me):  # noqa: F811
    d, f = me
    d.s.config = ai.Config()
    assert "/model" in ask(d, f, "男生和女生的焦虑有没有差别") and not f.ran


T_TEST = {"method": "ttest", "group": "gender", "targets": ["S1"]}


def run_approved_plan(h, question, items):
    d, f = h.d, h.f
    receipt, bad = h.send(question, "propose_plan", {"items": items})
    assert not bad and receipt["waiting"] and not receipt["executed"]
    approved = d.agreed
    assert [item["steps"] for item in approved] == [item["steps"] for item in items]
    for item in approved:
        assert item["request"] == question
        assert "".join(item["question"].split()) in "".join(f.text.split()), (item["question"], f.text)
    assert not f.ran and not d.s.done and not h.reviews and not d.s.plans
    f.outputs = ["sav_ttest"] * len(items)
    h.allow = True
    try:
        ask(d, f, desk.GO[0])
    finally:
        h.allow = False
    review, = h.reviews
    assert review["user_message"] == question and review["proposal"]["approved_plan"] == approved
    assert len(f.ran) == len(items) and not d.agreed
    return approved


def test_plan_shows_progress_before_releasing_the_answers(typed):
    d, f = typed.d, typed.f
    question = "男女焦虑总分做等方差独立样本 t 检验，假设一男减女，假设二女减男。"
    items = [{"question": title, "steps": [dict(T_TEST, row="pooled", order=order)]}
             for title, order in (("假设一", [1, 2]), ("假设二", [2, 1]))]
    approved = run_approved_plan(typed, question, items)
    for stage in ("1/2", "2/2"):
        progress = [x for x in f.seen if "SPSS 正在算 " + stage in x]
        assert progress and all("t(321)" not in x and ".155" not in x for x in progress)
    assert len(d.s.done) == 2 and f.text.count("t(321)") == f.text.count("p = .155") == 2
    # Only host-compiled headings may identify the results.
    for item, record, direction, value in zip(approved, d.s.done.values(), ("男 − 女", "女 − 男"),
                                               ("−1.426", "1.426"), strict=True):
        assert direction in item["question"]
        assert "●StatSide" + "".join(item["question"].split()) in "".join(f.text.split()), f.text
        assert record["record_ref"] in f.text and record["steps"] == item["steps"]
        assert f"t(321) = {value}" in record["result"]["steps"][0]["lines"][0]


def test_paste_with_several_paragraphs(me):  # noqa: F811
    d, f = me
    d.brain = FakeAgent(d)
    d.brain.script = [lambda box: "收到。"]
    ask(d, f, "我的论文研究大学生的心理健康。\n\n以往研究认为支持能减少焦虑。\n假设一：社会支持越多，焦虑越低。\n假设二：不同年级的焦虑水平不一样，而且高年级更高，因为面临就业。\n假设三：男生和女生的焦虑水平也不一样。请帮我安排。")
    context = chats.recap(d.log)
    assert "以往研究" in context and "假设三" in context and not d.chat["background"]
    ask(d, f, "/undo")
    assert "以往研究" not in chats.recap(d.log) and "假设三" not in str(d.chat)


def test_numbers_wait_for_the_complete_explanation(typed, monkeypatch):
    d, f = typed.d, typed.f
    question = "男生和女生的焦虑有没有差别"
    wrong = "男生和女生有显著差别。写的时候照抄就行。"
    run, review = typed.run, interpretation.ask
    seen = []

    def summary(text):
        response = run(text)
        if typed.action is None:
            assert len(f.ran) == 1 and "completed_this_turn" in text
            seen.append(f.text)
            response.final_response = wrong
        return response

    def reject(owner, house, instructions, payload):
        request = json.loads(payload)
        if request.get("purpose") != "answer":
            return review(owner, house, instructions, payload)
        assert owner is d and request["draft"] == wrong
        record, = request["records"]
        line = record["steps"][0]["lines"][0]
        assert "差异不显著" in line and "t(321) = −1.43" in line and "p = .155" in line
        seen.append(f.text)
        return json.dumps({"review_id": request["review_id"], "kind": "reject", "citations": []})

    with monkeypatch.context() as mp:
        mp.setattr(typed, "run", summary)
        mp.setattr(interpretation, "ask", reject)
        run_approved_plan(typed, question, [{"question": question, "steps": [T_TEST]}])
    assert len(seen) == 2 and "正在想" in seen[0]
    assert all("t(321)" not in x and ".155" not in x for x in f.seen)
    assert "无法核实" in f.text and "请勿作为完整结果引用" in f.text
    assert d.s.analysis_hold and not d.s.done and not d._recent_result()
    ask(d, f, "/check")
    assert "t(321)" not in f.text and len(f.ran) == 1

    # Rejected turns cannot publish even their provisional SPSS numbers.
    # A newly approved request may publish the verified result exactly once.
    offer = typed.propose(question, {"mode": "all", "steps": [T_TEST]})
    f.outputs = ["sav_ttest"]
    typed.confirm(offer, allow=True)
    assert len(f.ran) == 2 and len(d.s.done) == 1 and f.text.count("t(321)") == 1
    assert "差异不显著" in f.text and "p = .155" in f.text
    assert all("有显著差别" not in x and "照抄就行" not in x for x in f.seen)


def test_typing_on_the_line_goes_back_into_the_box(me):  # noqa: F811
    d, f = me
    for spot in ("/* 你  打开", editor_menu.hint().strip(), "● StatSide  焦虑问卷.sav"):  # Click the question, instructions or an earlier answer.
        clean, i = f.text, f.text.rindex(spot) + 4
        f.text = f.text[:i] + "详细" + f.text[i:]
        d.tick(), d.tick()
        assert "\n> 详细\n" in f.text
        assert f.text == clean.replace("\n> \n", "\n> 详细\n").replace(editor_menu.hint(), editor_menu.hint(drafting=True))
        f.text = clean.replace("> 详细", "> ")
        d.draw()


def test_enter_on_the_line_still_sends(me):  # noqa: F811
    d, f = me
    i = f.text.rindex(editor_menu.hint()) + 4
    f.text = f.text[:i] + "/help\n" + f.text[i:]
    d.tick()
    assert "/* 你  /help */" in f.text and "/resume" in f.text


def test_half_a_question_in_the_box_is_left_alone(me):  # noqa: F811
    d, f = me
    n = len(f.seen)
    f.text = f.text.replace("\n> ", "\n> 男生和")
    d.tick(), d.tick()
    assert len(f.seen) == n and "\n> 男生和" in f.text


def test_deleting_the_line_brings_it_back(me):  # noqa: F811
    d, f = me
    clean = f.text
    f.text = f.text[:f.text.rindex("> ")]
    d.tick(), d.tick()
    assert f.text == clean


def test_words_typed_while_busy_stay_visible(me):  # noqa: F811
    d, f = me
    d.half = "详细\n"
    d.draw(busy="正在想")
    assert "\n> 详细\n" in f.text and f.text.endswith(" 正在想… (esc 中断)\n")
    assert d.late_words(d.shown, f.text.replace(" 正在想… (esc 中断)", "⠹ 正在想… (esc 中断)再来")) == "再来"


def test_fast_typing_is_never_redrawn(me):  # noqa: F811
    d, f = me
    n = len(f.seen)
    for i in range(1, 5):  # Each read reveals one more character.
        f.text = f.text.replace("\n> " + "/new"[:i - 1], "\n> " + "/new"[:i])
        d.tick()
        assert len(f.seen) == n
    f.text = f.text.replace("\n> /new", "\n> /new\n")
    d.tick()
    assert "/* 你  /new */" in f.seen[n] and "● StatSide  新聊天。" in f.text


def test_our_own_columns_do_not_count_as_a_change(me, monkeypatch, tmp_path):  # noqa: F811
    from statside import data
    d, f = me
    before = d.stamp
    ds = data.load("x.sav", SAV.read_bytes())
    ds.frame["S1_score"] = 1.0
    ds.variables.append(data.Variable("S1_score", "焦虑总分"))
    body = data.to_sav_bytes(ds)
    real = d.bridge
    def bridge(op, **r):
        out = real(op, **r)
        if op == "snapshot":
            open(r["file"], "wb").write(body)
        return out
    d.bridge = bridge
    d._open(d.data)
    assert d.stamp == before
