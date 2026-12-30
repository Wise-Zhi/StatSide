"""Test character-by-character output, the spinner, scrolling to the bottom, and Esc. Simulate the window and user input without accessing the keyboard or SPSS."""

import threading
import time

import pytest

from statside import agent, ai, desk, flow

from test_desk import SAV, FakeSpss, my_files  # noqa: F401
from test_reviewed_answers import isolated_reviewer, verdict
from typed_fixture import typed  # noqa: F401


class Paper(FakeSpss):
    """Simulate a window that tracks the cursor and resets it to the start after writes, as SPSS does."""
    caret = 0
    cols = 69

    def __call__(self, op, **r):
        if op == "write" and r.get("was") is not None and r["was"] != self.text:
            return {"text": self.text, "moved": True}
        out = super().__call__(op, **r)
        if op == "write":
            self.caret = 0
        return {**out, "cols": self.cols} if op == "state" else out

    def put(self, c):
        t, at = self.text, self.caret
        if c == "\n":
            line = t[:at].rsplit("\n", 1)[-1]
            c += line[:len(line) - len(line.lstrip(" "))]  # SPSS indents automatically.
        self.text, self.caret = t[:at] + c + t[at:], at + len(c)

    def key(self, vk):
        t, lines = self.text or "", (self.text or "").split("\n")
        row = t[:self.caret].count("\n")
        col = self.caret - (t.rfind("\n", 0, self.caret) + 1)
        if vk == 0x2E:
            self.text = t[:self.caret] + t[self.caret + 1:]
            return
        row = min(max(row + {0x22: 8, 0x26: -1, 0x28: 1}.get(vk, 0), 0), len(lines) - 1)
        col = {0x24: 0, 0x23: len(lines[row])}.get(vk, min(col, len(lines[row])))
        self.caret = sum(len(x) + 1 for x in lines[:row]) + col


class Hands(desk.Window):
    """Use a real desk.Window with keystrokes routed to the fake editor above. where identifies the foreground window and script schedules user actions."""
    SETTLE = 0.0

    def __init__(self, paper):
        self.paper, self.where, self.focus, self.tick, self.old, self.esc, self.log, self.script, self.other, self.at, self.shaky = paper, "ours", "A", 1, 5000, 0, [], [], [], (5, 0), 0

    def _find(self):
        return 1

    def _post(self, *events, to=0):
        for m, k, _ in events:
            if m == 7:
                self.focus = "B" if to not in (0, 1) else "A"
            elif self.focus == "B" and m in (0x100, desk.IME_CHAR):
                self.other.append(k)
            elif m == 0x100:
                self.paper.key(k)
            elif m == desk.IME_CHAR:
                self.paper.put(chr(k))
                self.log.append(chr(k))
        self.sent = time.monotonic()
        if self.script and len(self.log) >= self.script[0][0]:
            self.script.pop(0)[1](self)

    def _where(self):
        return self.where

    def front(self):
        return self.where == "ours"

    def _last_input(self):
        return self.tick

    def _idle(self):
        return self.old

    def _down(self, key):
        got, self.esc = (self.esc, 0) if key == 0x1B else (0, self.esc)
        return got

    def _mouse(self):
        self.at = (self.at[0] + self.shaky, 0)
        return self.at

    def rest(self): ...

    def type(self, text):
        self.tick += 1
        for c in text:
            self.paper.put(c)


WATCH = desk.Window._watch


@pytest.fixture
def pair(monkeypatch):
    monkeypatch.setattr(flow, "STEP", 0.001)
    monkeypatch.setattr(flow, "RATE", 3000.0)
    monkeypatch.setattr(desk.Window, "_watch", quick(desk.Window._watch))

    # Background scrolling must stay inside the simulated editor too.
    def wheel(handle, message, delta, position):
        assert handle == 1 and message == 0x20A and (delta >> 16) & 0x8000

    monkeypatch.setattr(desk, "POST", wheel)
    monkeypatch.setattr(desk.dock.user32, "IsIconic", lambda handle: False)
    monkeypatch.setattr(desk.dock, "outer_rect", lambda handle: desk.wintypes.RECT(0, 0, 900, 700))
    p = Paper(SAV)
    p.data = None
    d = desk.Desk(p, None, ai.Config(), Hands(p))
    d.oops = lambda e: d.log.append(("AI", ["出了点问题 " + repr(e)]))
    d.brain, d.first, d.guide = None, False, None
    d.status = lambda: ["  状态"]
    d.log = [("AI", ["以前的话"])]
    d.draw()
    d.window.log.clear()
    return d, p, d.window


def quick(old):
    return lambda self, quiet=False: old(self)


SAID = ["男与女的焦虑没有明显差别。", "", "    1  看相关", "    2  写报告", desk.CODE + "FREQUENCIES age.", "表格在查看器里。"]


def reply(d, lines=SAID):
    d.say("有没有差别", who="我")
    d.say(*lines)
    d.draw()


def whole(d):
    return "\n".join(d._lay("")[0])


def caret_in_box(p):
    head = p.text[:p.caret].rsplit("\n", 1)[-1]
    return head.startswith("> ") and p.text[p.caret:p.caret + 1] == "\n"


@pytest.mark.parametrize("menu", [[], ["  /help", "  /view"]])
def test_input_is_always_the_final_editable_line(pair, menu):
    d, p, w = pair
    d.menu = menu
    d.draw()
    assert "─" * 9 not in p.text
    assert p.text.endswith("\n> \n") and p.caret == len(p.text) - 1
    w.type("3w")
    assert p.text.endswith("\n> 3w\n") and d.box(p.text) == "3w"


@pytest.mark.parametrize("target", ["start", "status", "trailing", "heading", "prompt"])
def test_input_on_another_line_recovers_without_sending(pair, target):
    d, p, w = pair
    reply(d)
    sent = []
    d.hear = sent.append
    original = p.text
    p.caret = {"start": 0, "status": p.text.index("状态") + 1, "trailing": len(p.text),
               "heading": p.text.index("└─") + 1, "prompt": p.text.rindex("> ")}[target]
    w.type("3w")
    d.tick()
    d.tick()
    assert sent == [] and not p.ran
    assert p.text == original.replace("\n> \n", "\n> 3w\n") and caret_in_box(p)
    w.type("\n")
    d.tick()
    assert sent == ["3w"]


@pytest.mark.parametrize("entered_first", [False, True])
def test_draft_and_stray_stay_in_order_without_a_phantom_enter(pair, entered_first):
    d, p, w = pair
    sent = []
    d.hear = sent.append
    if entered_first:
        w.type("样本")
        d.tick()
    p.caret = p.text.index("状态") + 1
    w.type("3w")
    if not entered_first:
        p.caret = p.text.index("\n", p.text.rindex("> "))
        w.type("人")
    d.tick()
    d.tick()
    assert sent == [] and caret_in_box(p)
    answer = "样本3w" if entered_first else "3w人"
    assert d.box(p.text) == answer
    w.type("\n")
    d.tick()
    assert sent == [answer]


def test_returning_to_the_editor_after_idle_restores_prompt_only_once(pair):
    d, p, w = pair
    d.draw("已有")
    for _ in range(4):
        d.tick()
    w.where = "away"
    p.caret = 0
    d.tick()
    assert p.caret == 0
    w.where = "ours"
    d.tick()
    assert caret_in_box(p)
    w.type("3w")
    assert p.text.endswith("\n> 已有3w\n")
    p.caret = 0  # Reading or selecting history must not continually pull the caret back.
    d.tick()
    assert p.caret == 0


def test_redraw_with_two_new_insertions_does_not_queue_the_transcript(pair):
    d, p, w = pair
    d.tick()
    p.text = ("3" + p.text).replace("\n> \n", "\n> w\n")
    d.draw()
    assert d.next == "" and not d.entered
    assert p.text.endswith("\n> 3w\n") and caret_in_box(p)
    assert p.text.count("以前的话") == 1


def test_two_edits_outside_prompt_do_not_copy_history(pair):
    d, p, w = pair
    sent = []
    d.hear = sent.append
    p.text = "3" + p.text.replace("状态", "状w态")
    d.tick()
    d.tick()
    assert sent == [] and d.box(p.text) == "3w" and caret_in_box(p)
    assert p.text.count("以前的话") == 1


@pytest.mark.parametrize("composing", [True, None])
def test_status_pinyin_waits_for_commit_even_after_a_pause(pair, composing):
    d, p, w = pair
    d.cols = p.cols
    d.draw("已有")
    w.composing = lambda: composing
    original = p.text
    at = original.index("状态") + 1
    for partial in ("w", "wo", "wo'm", "wo'men"):
        raw = original[:at] + partial + original[at:]
        p.text = raw
        for _ in range(5):
            d.tick()
        assert p.text == raw and not d.next  # Rewriting the buffer now would duplicate the pre-edit.
    w.composing = lambda: False
    p.text = original[:at] + "我们" + original[at:]
    d.tick()
    d.tick()
    assert p.text == original.replace("> 已有", "> 已有我们") and caret_in_box(p)


@pytest.mark.parametrize("at", ["状态", "以前的话", "trailing", "prompt"])
def test_status_pinyin_after_a_live_draft_does_not_duplicate(pair, at):
    d, p, w = pair
    w.composing = lambda: None
    sent = []
    d.hear = sent.append
    w.type("我")
    d.tick()  # Text typed into a live prompt is not part of d.shown yet.
    original = p.text
    pos = {"trailing": len(original), "prompt": original.rindex("> ")}.get(at)
    if pos is None:
        pos = original.index(at) + 1
    raw = original[:pos] + "m" + original[pos:]
    p.text = raw
    for _ in range(4):
        d.tick()
    assert p.text == raw and d.box(d.shown) == "" and not sent
    p.text = original[:pos] + "们" + original[pos:]
    d.tick()
    d.tick()
    assert p.text == original.replace("> 我", "> 我们") and caret_in_box(p) and not sent
    w.type("\n")
    d.tick()
    assert sent == ["我们"]


def test_status_pinyin_confirmed_as_raw_letters_returns_to_live_draft(pair):
    d, p, w = pair
    w.composing = lambda: None
    sent = []
    d.hear = sent.append
    w.type("输入")
    d.tick()
    original = p.text
    for syllables in ("fen", "fen'x", "fen'xi"):
        p.text = original.replace("状态", "状" + syllables + "态")
        d.tick()
        d.tick()
        assert p.text.endswith("> 输入\n") and not sent
    # The first Return is consumed by the IME, which removes the syllable separator.
    p.text = original.replace("状态", "状fenxi态")
    d.tick()
    d.tick()
    assert p.text == original.replace("> 输入", "> 输入fenxi") and caret_in_box(p) and not sent
    w.type("\n")
    d.tick()
    assert sent == ["输入fenxi"]


def test_pinyin_in_prompt_never_submits_without_a_newline(pair):
    d, p, w = pair
    w.composing = lambda: None
    sent = []
    d.hear = sent.append
    original = p.text
    for value in ("fen'xi", "fenxi"):
        p.text = original.replace("> ", "> " + value)
        d.tick()
        d.tick()
        assert d.box(p.text) == value and not sent
    p.text = p.text.replace("fenxi", "fenxi\n")
    d.tick()
    assert sent == ["fenxi"]


def test_cancel_pinyin_does_not_leave_a_phantom_draft(pair):
    d, p, w = pair
    d.cols = p.cols
    d.draw()
    original = p.text
    w.composing = lambda: True
    p.text = original.replace("状态", "状w态")
    d.tick()
    d.tick()
    w.composing = lambda: False
    p.text = original
    d.tick()
    d.tick()
    assert p.text == d.shown == original and not d.next and d.box(p.text) == ""


@pytest.mark.parametrize("text", ["3w", "hello"])
def test_confirmed_latin_input_on_status_relocates(pair, text):
    d, p, w = pair
    w.composing = lambda: False
    p.text = p.text.replace("状态", "状" + text + "态")
    d.tick()
    d.tick()
    assert d.box(p.text) == text and caret_in_box(p)


def test_new_reply_is_typed_and_ends_in_the_box(pair):
    d, p, w = pair
    n = len(p.seen)
    reply(d)
    assert p.text.startswith(whole(d)) and caret_in_box(p) and d.shown == p.text
    # The editor writes the question once, then types only the new reply.
    assert len(p.seen) == n + 1 and "没有明显差别" not in p.seen[-1]
    assert p.seen[-1].splitlines().count("/* 你  有没有差别 */") == 1
    assert "● AI  以前的话" in p.seen[-1].splitlines()
    assert "没有明显差别" in "".join(w.log) and "以前的话" not in "".join(w.log)


def test_old_chat_comes_back_at_once():
    p = Paper(SAV)
    w = Hands(p)
    d = desk.Desk(p, None, ai.Config(), w)
    d.log = [("我", ["旧的"]), ("AI", ["旧回答"])]
    d.draw()
    # Only the initial focus probe may use a character event. The transcript
    # must still arrive in one write and the probe must not enter the chat.
    assert w.log == [" "] and w._verified == 1
    assert "旧回答" in p.text and p.text == d.shown and caret_in_box(p)


@pytest.mark.parametrize("where", ["spss", "away", "box", "none"])
def test_written_at_once_when_keys_would_go_elsewhere(pair, where):
    d, p, w = pair
    w.where = where
    reply(d)
    assert p.text.startswith(whole(d)) and not w.log


def test_borrowed_focus_is_given_back(pair, monkeypatch):
    d, p, w = pair
    w.where, w.focus = "spss", "B"
    w.sent = 0.0
    d.draw()
    assert d.missed and not w.sent and not w.other  # Send no keystrokes when this option is disabled.
    monkeypatch.setattr(desk.Window, "BORROW", True)
    monkeypatch.setattr(desk.dock.user32, "GetForegroundWindow", lambda: 77)
    reply(d)
    assert caret_in_box(p) and w.focus == "B" and not w.other and not d.missed
    w.old, p.caret = 200, 0  # The user is typing in the data window.
    d.draw()
    assert p.caret == 0 and w.focus == "B" and not w.other and d.missed
    w.old = 5000
    d.tick()
    assert caret_in_box(p) and not d.missed


def test_emoji_is_written_at_once(pair):
    d, p, w = pair
    reply(d, ["好了🙂"])
    assert "好了🙂" in p.text and not w.log


@pytest.mark.parametrize("at", [1, 5, 20, 40])
@pytest.mark.parametrize("text", ["写报告", "3", "a"])
@pytest.mark.parametrize("shaky", [0, 1])
def test_typing_while_it_talks(pair, at, text, shaky):
    d, p, w = pair
    w.shaky = shaky  # The mouse is moving too.
    w.script = [(at, lambda w: w.type(text))]
    reply(d)
    assert p.text.startswith(whole(d)) and d.box(p.text) == text and caret_in_box(p)


def test_typing_and_moving_the_mouse_while_it_talks(pair):
    d, p, w = pair
    w.shaky = 1
    w.script = [(5, lambda w: w.type("写")), (12, lambda w: w.type("报")), (20, lambda w: w.type("告"))]
    reply(d)
    assert p.text.startswith(whole(d)) and d.box(p.text) == "写报告" and caret_in_box(p)


def test_enter_while_it_talks_is_sent(pair):
    d, p, w = pair
    heard = []
    d.hear = heard.append
    w.script = [(8, lambda w: w.type("写报告\n"))]
    reply(d)
    assert p.text.startswith(whole(d))
    for _ in range(3):
        d.tick()
    assert heard == ["写报告"]


def test_esc_shows_the_rest(pair, monkeypatch):
    d, p, w = pair
    monkeypatch.setattr(flow, "RATE", 100.0)
    w.script = [(5, lambda w: setattr(w, "esc", 1))]
    reply(d)
    assert len(w.log) < 20 and p.text.startswith(whole(d)) and caret_in_box(p)


def test_letting_go_of_enter_is_not_typing(pair, monkeypatch):
    d, p, w = pair
    monkeypatch.setattr(desk.Window, "_watch", WATCH)
    w.script = [(3, lambda w: setattr(w, "tick", 9))]
    n = len(p.seen)
    reply(d)
    assert len(p.seen) == n + 1 and "表格在查看器里" in "".join(w.log)


@pytest.mark.parametrize("where", ["spss", "away", "box"])
def test_no_keys_at_all_when_another_window_is_in_front(pair, where):
    d, p, w = pair
    w.where, w.sent = where, 0.0
    busy(d, lambda: (time.sleep(0.6), d.say("好了")))
    assert not w.sent and p.text.startswith(whole(d))  # The spinner sends Delete, which would erase data in the data window.
    w.where = "ours"  # The user resumed interaction.
    d.tick()
    assert caret_in_box(p)


def test_going_away_midway_loses_nothing(pair):
    d, p, w = pair
    w.script = [(5, lambda w: setattr(w, "where", "spss"))]
    w._idle = lambda: 0
    reply(d)
    assert p.text.startswith(whole(d)) and d.box(p.text) == ""


def test_pace():
    assert flow.due(1, 100) == pytest.approx(flow.RATE)
    total, last = flow.RATE * flow.SOFT * 5, 0.0
    steps = [flow.due(i / 10, total) for i in range(int(flow.SOFT * 10) + 1)]
    assert steps[-1] == pytest.approx(total) and all(b > a for a, b in zip(steps, steps[1:]))
    assert steps[1] < flow.RATE * 0.12  # Long replies should also speed up gradually instead of appearing all at once.


def busy(d, f):
    d.work("SPSS 正在算", f, "算一下")


def test_signs_stay_on_the_busy_line(pair):
    d, p, w = pair
    seen = []

    def f():
        for at in (0, 5, 30, len(p.text)):
            time.sleep(0.25)
            p.caret = at  # The user clicked elsewhere.
            time.sleep(0.25)
            seen.append(p.text)
        d.say("好了")
    busy(d, f)
    bad = [x for t in seen for x in t.split("\n") if x != desk._bare(x) and x[1:] != " SPSS 正在算… (esc 中断)"]
    assert not bad and p.text == desk._bare(p.text) and "esc 中断" not in p.text and d.box(p.text) == ""


def test_stray_sign_and_blank_window_are_mended(pair):
    d, p, w = pair

    def f():
        time.sleep(0.3)
        p.text = "⠙" + p.text
        time.sleep(1.6)
        assert not p.text.startswith("⠙") and "以前的话" in p.text
        p.text, p.caret = "", 0
        time.sleep(1.6)
        assert "以前的话" in p.text and "正在算" in p.text
    busy(d, f)
    assert "出了点问题" not in p.text and d.box(p.text) == ""


def test_typed_while_busy_is_kept(pair):
    d, p, w = pair

    def f():
        time.sleep(0.4)
        w.type("写报告")
        w.old = 100
        time.sleep(0.6)
        w.old = 5000
        time.sleep(1.4)
        d.say("好了")
    busy(d, f)
    assert d.box(p.text) == "写报告" and p.text.startswith(whole(d))


@pytest.mark.parametrize("sent, pause, shaky", [(True, 100, 0), (False, 5000, 0), (True, 5000, 1), (False, 100, 1)])
def test_the_spinner_never_eats_what_is_typed(pair, sent, pause, shaky):
    d, p, w = pair
    w.shaky = shaky

    def f():
        time.sleep(0.3)
        w.old = pause  # 5000 simulates slow typing with more than 1.5 seconds between characters.
        for c in "什么是方差分析":
            with d.turning:
                w.type(c)
            time.sleep(0.12)
        with d.turning:
            w.type("\n" if sent else "")
        time.sleep(0.5)
        d.say("好了")
    busy(d, f)
    assert (d.next, d.box(p.text)) == (("什么是方差分析", "") if sent else ("", "什么是方差分析"))
    assert p.text.startswith(whole(d))


def test_sentences_from_the_model_are_paced(pair, typed, monkeypatch):
    _, p, w = pair
    d = typed.d
    p.data, p.text = typed.f.data, typed.f.text
    typed.f = d.bridge = p
    d.window = w
    d.draw()
    w.log.clear()
    question = "为什么要保留原表？"
    said = ["第一句。", "第二句比较长一些。", "第三句。"]
    draft = "第一句。第二句比较长一些。\n第三句。\n最后一句。"
    reviews = []
    def approve(data):
        reviews.append(data)
        assert data["draft"] == draft
        assert all(x not in p.text for x in [*said, "最后一句。", "98.76", "还没"])
        return verdict(data, "answer")
    isolated_reviewer(d, monkeypatch, approve)
    def stream(channel):
        assert d.listening.channel is channel and channel.active
        d.hearing("第一句。第二")
        time.sleep(0.5)
        assert "第一句。" not in p.text
        assert "第二" not in p.text
        d.hearing("第一句。第二句比较长一些。\n第三句。\n平均分是 98.76。\n还没")
        time.sleep(0.5)
        assert all(x not in p.text for x in said)
        assert "98.76" not in p.text and "还没" not in p.text
        return draft
    typed.turn(question, stream)
    assert len(reviews) == 1 and d.log[-1] == ("AI", draft.split("\n"))
    log = "".join(c for c in w.log if c not in desk.SPIN)
    assert "出了点问题" not in p.text and p.text.startswith(whole(d))
    assert all(log.count(x) == 1 for x in [*said, "最后一句。"])
    assert "98.76" not in log and "还没" not in log


def test_esc_stops_the_model(pair):
    d, p, w = pair
    gone = threading.Event()

    class Me:
        def stop(self):
            gone.set()

    def f():
        d.listening = Me()
        time.sleep(0.1)
        w.esc = 1
        assert gone.wait(2)
        raise agent.Stopped("停下了。")
    busy(d, f)
    assert "停下了。" in p.text and "出了点问题" not in p.text and d.listening is None


def test_esc_stops_the_next_step(pair):
    d, p, w = pair
    ran = []

    def f():
        w.esc = 1
        time.sleep(0.2)
        d.stage("下一步")
        ran.append(1)
    busy(d, f)
    assert not ran and "停下了。" in p.text


def test_esc_before_the_work_or_elsewhere_does_not_count(pair):
    d, p, w = pair
    w.esc = 1

    def f():
        time.sleep(0.15)
        w.where, w.esc = "away", 1
        time.sleep(0.15)
        d.stage("下一步")
        d.say("做完了")
    busy(d, f)
    assert "做完了" in p.text and "停下了" not in p.text


def test_no_write_while_spss_computes(pair):
    d, p, w = pair
    d.bridge = type("One", (), {"one": threading.RLock(), "__call__": lambda s, **r: call(**r)})()
    running, clash = [], []

    def call(op, **r):
        with d.bridge.one:
            if op == "write" and running:
                clash.append(op)
            return p(op, **r)

    def f():
        with d.bridge.one:
            running.append(1)
            d.behind = True
            time.sleep(0.8)
            running.clear()
        d.say("好了")
    busy(d, f)
    assert not clash and p.text.startswith(whole(d))


def test_resize_follows_the_window(pair):
    d, p, w = pair
    d.key = d.seen = None
    # Service notices keep a readable measure even in a very wide editor.
    long = "这一句话足够长，窗口窄的时候要折成两行，宽了以后就应该回到一行。"
    assert p.cols < sum(map(desk._width, "● StatSide  " + long)) <= 88
    reply(d, [long])
    d.tick()
    assert long not in p.text and long in "".join(p.text.split())
    p.text = p.text.replace("\n> ", "\n> 半句")
    w.log.clear()
    p.cols = 130
    d.tick()
    assert long not in p.text
    d.tick()
    assert long in p.text and not w.log and d.box(p.text) == "半句" and caret_in_box(p)
    assert p.text.endswith("\n> 半句\n") and "─" * 9 not in p.text
    n = len(p.seen)
    for _ in range(3):
        d.tick()
    assert len(p.seen) == n


def test_wide_editor_wraps_long_messages_without_dropping_text(pair):
    d, p, _ = pair
    d.cols = p.cols = 130
    text = "这一句话足够长，窗口窄的时候要折成两行，宽了以后就应该回到一行里面去，不然右边会空着一大块。"
    reply(d, [text])
    lines = p.text.split("● StatSide  ", 1)[1].split("\n\n", 1)[0].splitlines()
    assert len(lines) == 2 and "".join(line.strip() for line in lines) == text
    assert all(sum(map(desk._width, line)) <= 88 for line in ("● StatSide  " + lines[0], lines[1]))
    assert caret_in_box(p)


class Sheet:
    """Simulate an SPSS syntax window that initially appears blank after a write while busy."""

    def __init__(self, empty=0):
        self.text, self.empty, self.writes = "", empty, []

    def GetDocumentPath(self): return "C:/x/AI Assistant.sps"
    def GetSyntax(self): return self.text
    def SetPromptToSave(self, x): ...
    def SetModified(self, x): ...

    def SetSyntax(self, text):
        self.writes.append(time.time())
        self.empty -= 1
        self.text = "" if self.empty >= 0 else text


def chat(sheet):
    from statside.worker import spss_worker
    docs = type("Docs", (), {"Size": lambda s: 1, "GetItemAt": lambda s, i: sheet})()
    return spss_worker.Chat(type("C", (), {"GetSyntaxDocuments": lambda s: docs})(), "C:/x/AI Assistant.sps")


def test_a_write_that_came_out_blank_is_done_again():
    s = Sheet(empty=2)
    chat(s).write("你好")
    assert s.text == "你好" and len(s.writes) == 3


def test_spss_starts_only_after_the_window_has_settled():
    s = Sheet()
    c = chat(s)
    c.settle()  # No text has been written yet, so there is no need to wait.
    c.write("你好")
    c.settle()
    assert time.time() - s.writes[-1] >= 0.24 and len(s.writes) == 1
    s.text = ""  # The window went blank during calculation.
    c.mend()
    assert s.text == "你好"
