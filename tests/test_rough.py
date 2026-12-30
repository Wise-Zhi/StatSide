"""Test interruptions, lost connections and unintended disclosures during normal use."""

import queue
import time
import types

import pytest

from statside import agent, ai, chats, desk, lang, plan
from test_agent import FakeAgent
from test_desk import FakeSpss, NoWindow, SAV, ask, me, my_files  # noqa: F401


@pytest.fixture(autouse=True)
def back_to_chinese():
    yield
    lang.use("zh")


@pytest.mark.parametrize("q", ["Openness scores for men and women", "importance of support for anxiety", "找出焦虑最高的年级", "Loading of each item"])
def test_questions_that_only_look_like_opening_a_file(me, q):  # noqa: F811
    assert me[0].wants_file(q) is None


@pytest.mark.parametrize("q", ["打开焦虑问卷", "找一下毕业论文文件夹", "open my survey", "import the thesis data", "帮我找找问卷"])
def test_still_opens_files(me, q):  # noqa: F811
    assert me[0].wants_file(q)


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
    monkeypatch.setattr(d, "detail", lambda: 1 / 0)
    ask(d, f, "详细")
    assert "出了点问题" in f.text and "ZeroDivisionError" in (d.home / "errors.txt").read_text(encoding="utf-8")
    assert "▌ 你  /help" in ask(d, f, "/help")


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


def test_a_question_sent_while_busy_is_answered_next(me):  # noqa: F811
    d, f = me
    f.outputs = ["sav_ttest"]

    def type_more():
        f.during = None
        f.text += "详细\n"
    f.during = type_more
    ask(d, f, "男生和女生的焦虑有没有差别")
    d.tick()
    assert "▌ 你  详细" in f.text


def test_a_number_sent_while_busy_waits_for_the_user(me):  # noqa: F811
    d, f = me
    f.outputs = ["sav_ttest"]

    def type_more():
        f.during = None
        f.text += "1\n"
    f.during = type_more
    ask(d, f, "男生和女生的焦虑有没有差别")
    d.tick()
    assert "\n> 1\n" in f.text  # The choices may have changed. Let the user choose.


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


def test_plan_shows_progress_before_releasing_the_answers(me):  # noqa: F811
    d, f = me
    t = {"method": "ttest", "group": "gender", "targets": [d.setup["scales"][0]["id"]]}
    d.show_plan([{"question": q, "why": "", "steps": [t], "titles": ["独立样本 t 检验"]}
                 for q in ("假设一", "假设二")], [])
    f.outputs = ["sav_ttest", "sav_ttest"]
    ask(d, f, desk.GO[0])
    progress = [x for x in f.seen if "2/2" in x]
    assert progress and all("t(321)" not in x and ".155" not in x for x in progress)
    assert "● StatSide  假设一" in f.text and "● StatSide  假设二" in f.text and f.text.count("t(321)") == 2


def test_paste_with_several_paragraphs(me):  # noqa: F811
    d, f = me
    d.brain = FakeAgent(d)
    d.brain.script = [lambda box: "收到。"]
    ask(d, f, "我的论文研究大学生的心理健康。\n\n以往研究认为支持能减少焦虑。\n假设一：社会支持越多，焦虑越低。\n假设二：不同年级的焦虑水平不一样，而且高年级更高，因为面临就业。\n假设三：男生和女生的焦虑水平也不一样。请帮我安排。")
    context = chats.recap(d.log)
    assert "以往研究" in context and "假设三" in context and not d.chat["background"]
    ask(d, f, "/undo")
    assert "以往研究" not in chats.recap(d.log) and "假设三" not in str(d.chat)


def test_numbers_wait_for_the_complete_explanation(me):  # noqa: F811
    d, f = me
    d.brain = FakeAgent(d)
    f.outputs = ["sav_ttest"]
    seen = []

    def script(box):
        box.call("analyse", {"question": "q", "steps": [{"method": "ttest", "group": "gender", "targets": [d.setup["scales"][0]["id"]]}]})
        seen.append(f.text)
        return "男生和女生有显著差别。写的时候照抄就行。"
    d.brain.script = [script]
    out = ask(d, f, "男生和女生的焦虑有没有差别")
    assert "t(321)" not in seen[0] and "正在整理结果" in seen[0]
    assert "有显著差别" not in out and "说反了" in out and "照抄就行" not in out and out.count("t(321)") == 1


def test_typing_on_the_line_goes_back_into_the_box(me):  # noqa: F811
    d, f = me
    for spot in ("▌ 你  打开", desk.HINT.strip(), "● StatSide  焦虑问卷.sav"):  # Click the question, instructions or an earlier answer.
        clean, i = f.text, f.text.rindex(spot) + 4
        f.text = f.text[:i] + "详细" + f.text[i:]
        d.tick(), d.tick()
        assert "\n> 详细\n" in f.text and f.text.replace("> 详细", "> ") == clean.replace("> 详细", "> ")
        f.text = clean.replace("> 详细", "> ")
        d.draw()


def test_enter_on_the_line_still_sends(me):  # noqa: F811
    d, f = me
    i = f.text.rindex(desk.HINT) + 4
    f.text = f.text[:i] + "/help\n" + f.text[i:]
    d.tick()
    assert "▌ 你  /help" in f.text and "/resume" in f.text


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
    assert "▌ 你  /new" in f.seen[n] and "● StatSide  新聊天。" in f.text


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
