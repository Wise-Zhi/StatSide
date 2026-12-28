"""Test character-by-character output, the spinner, scrolling to the bottom, and Esc. Simulate the window and user input without accessing the keyboard or SPSS."""

import threading
import time

import pytest

from statside import agent, ai, desk, flow

from test_desk import SAV, FakeSpss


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


def test_new_reply_is_typed_and_ends_in_the_box(pair):
    d, p, w = pair
    n = len(p.seen)
    reply(d)
    assert p.text.startswith(whole(d)) and caret_in_box(p) and d.shown == p.text
    assert len(p.seen) == n + 1 and "没有明显差别" not in p.seen[-1] and "▌ 你  有没有差别" in p.seen[-1]  # Write once and simulate typing the AI reply.
    assert "没有明显差别" in "".join(w.log) and "以前的话" not in "".join(w.log)


def test_old_chat_comes_back_at_once():
    p = Paper(SAV)
    w = Hands(p)
    d = desk.Desk(p, None, ai.Config(), w)
    d.log = [("我", ["旧的"]), ("AI", ["旧回答"])]
    d.draw()
    assert not w.log and "旧回答" in p.text and caret_in_box(p)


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


def test_sentences_from_the_model_are_paced(pair):
    d, p, w = pair

    class Me:
        box = None

        def stop(self): ...
    d.vet = lambda said, box: (said.split("\n"), True, True)
    said = ["第一句。", "第二句比较长一些。", "第三句。"]

    def f():
        d.listening = Me()
        d.hearing("第一句。第二")
        time.sleep(0.5)
        assert "● AI  第一句。\n" in p.text
        d.hearing("第一句。第二句比较长一些。\n第三句。\n还没")
        time.sleep(0.5)
        assert "● AI  第一句。第二句比较长一些。\n  第三句。" in p.text
        d.listening, d.saying = None, []
        d.say("第一句。第二句比较长一些。", "第三句。", "最后一句。", who="AI")
    busy(d, f)
    log = "".join(c for c in w.log if c not in desk.SPIN)
    assert all(log.count(x) == 1 for x in [*said, "最后一句。"]) and "出了点问题" not in p.text and p.text.startswith(whole(d))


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
    long = "这一句话足够长，窗口窄的时候要折成两行，宽了以后就应该回到一行里面去，不然右边会空着一大块。"
    reply(d, [long])
    d.tick()
    p.text = p.text.replace("\n> ", "\n> 半句")
    w.log.clear()
    p.cols = 130
    d.tick()
    assert long not in p.text
    d.tick()
    assert long in p.text and not w.log and d.box(p.text) == "半句" and caret_in_box(p)
    assert "─" * int(130 * 0.72) in p.text
    n = len(p.seen)
    for _ in range(3):
        d.tick()
    assert len(p.seen) == n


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
