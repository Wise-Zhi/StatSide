"""Switching between the standalone terminal and the syntax editor preserves the same conversation."""

import re

import pytest

from statside import ai, desk
from test_desk import FakeSpss, NoWindow, ask  # noqa: F401


class FakeTerminal:
    def __init__(self):
        self.box, self.sent, self.seen, self.on, self.esc, self.fronts, self.busy = "", [], [], True, False, 0, []

    def open(self, rect=None): self.at = rect
    def rect(self): return (300, 200, 700, 500)
    def on_menu(self, f): self.menu = f
    def on_switch(self, f, label): self.switch = f
    def alive(self): return self.on
    def close(self): self.on = False
    def front(self): self.fronts += 1
    def take(self): return self.sent.pop(0) if self.sent else None
    def typed(self): return self.box
    def stopped(self): return self.esc

    def show(self, entries, busy="", early=None, menu=(), status="", typing=None):
        self.entries, self.status = [(w, list(t)) for w, t in entries], status
        self.busy.append(busy)
        if typing is not None:
            self.box = typing

    @property
    def text(self): return "\n".join(x for _, t in self.entries for x in t)


class Spss(FakeSpss):
    def __call__(self, op, **r):
        if op == "clear":
            self.closed = getattr(self, "closed", 0) + 1
            self.text = None
            return {"closed": 1}
        return super().__call__(op, **r)


@pytest.fixture
def me(tmp_path, scripted_model):
    from test_desk import SAV
    f = Spss(SAV)
    d = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow())
    scripted_model(d.s, lambda: d.setup)
    d.terminal = FakeTerminal
    d.enter()
    d.tick(), d.tick()
    return d, f


def say(d, q):
    d.term.sent.append(q)
    d.tick()
    return d.term.text


def test_talks_in_the_terminal_and_leaves_the_editor_alone(me):
    d, f = me
    assert "反向题对吗？" in d.term.text and f.closed == 1 and f.text is None
    f.outputs = ["sav_ttest"]
    assert "t(321)" in say(d, "男生和女生的焦虑有差别吗") and f.text is None
    assert "正在想" in d.term.busy and d.term.busy[-1] == ""


def test_network_failure_stays_blocked_across_both_windows(me, monkeypatch):
    d, f = me
    f.outputs = ["sav_ttest", "sav_correlation"]
    assert "t(321)" in say(d, "男生和女生的焦虑有差别吗")

    def interrupted(*_):
        raise ai.AIError(ai.network_error())

    monkeypatch.setattr(ai, "_post", interrupted)
    say(d, "焦虑和社会支持有关系吗")
    assert d.term.entries[-1] == ("StatSide", [ai.network_error()])
    assert len(f.ran) == 1 and d.s.analysis_hold
    desk.ask_for(d.home, False)
    d.tick()
    assert "StatSide  网络异常" in f.text
    ask(d, f, "/check")
    assert "没有可用结果" in "".join(d.log[-1][1])
    desk.ask_for(d.home, True)
    d.tick()
    say(d, "写报告")
    assert "没有可用结果" in d.term.entries[-1][1][0]
    assert not d.mine() and len(f.ran) == 1


def test_both_places_show_the_same_chat(me):
    d, f = me
    f.outputs = ["sav_ttest", "sav_correlation"]
    say(d, "男生和女生的焦虑有差别吗")
    old = d.term
    old.box = "没写完的"
    desk.ask_for(d.home, False)
    d.tick()
    assert not old.on and d.term is None and "▌ 你  男生和女生的焦虑有差别吗" in f.text and "t(321)" in f.text and "\n> 没写完的" in f.text
    f.text = f.text.replace("> 没写完的", "> ")
    d.draw()
    assert "r(321)" in ask(d, f, "焦虑和社会支持有关系吗")
    desk.ask_for(d.home, True)
    d.tick()
    assert f.text is None and "男生和女生的焦虑有差别吗" in d.term.text and "焦虑和社会支持有关系吗" in d.term.text
    d.tick(), d.tick()
    assert d.term.on  # Closing the syntax window does not necessarily mean the user is finished.


def test_one_click_goes_to_the_editor(me):
    d, f = me
    d.term.switch()
    d.tick()
    assert d.term is None and "反向题对吗？" in f.text


def test_closing_while_it_works_stops_the_ai(me):
    d, _ = me
    d.term.on = False
    assert d._escaped()
    d.draw(busy="正在想")  # Must not raise an error.


def test_half_a_line_goes_along(me):
    d, f = me
    desk.ask_for(d.home, False)
    d.tick()
    f.text = f.text.replace("\n> ", "\n> 男生和")
    desk.ask_for(d.home, True)
    d.tick()
    assert d.term.box == "男生和"


def test_opens_where_it_was_left(me):
    d, _ = me
    assert d.term.at is None
    d.leave()
    d.enter()
    assert d.term.at == (300, 200, 700, 500)
    (d.home / "window").write_text("坏的", encoding="utf-8")
    d.enter()
    assert d.term.at is None


def test_calling_again_brings_it_forward(me):
    d, f = me
    desk.ask_for(d.home, True)
    d.tick()
    assert d.term.fronts == 1 and f.closed == 2 and d.term.on


def test_closing_the_terminal_ends_it(me):
    d, _ = me
    d.term.on = False
    with pytest.raises(desk.Closed):
        d.tick()


def test_menus(me):
    d, _ = me
    assert [k for k, _ in d.complete("/")] == list(desk.COMMANDS) and [k for k, _ in d.complete("/re")] == ["/resume"]
    assert d.complete("/resume 焦虑") == []
    assert all(k.startswith("@") for k, _ in d.complete("@"))


def test_switch_views_without_asking_the_model_or_adding_to_chat(me):
    d, f = me
    before = list(d.log)
    assert any(k == "/view" for k, _ in d.complete("/v"))
    d.term.sent.append("/view")
    d.tick()
    assert d.term is None and "> \n" in f.text and d.log == before
    ask(d, f, "/view")
    assert d.term.on and not d.term.typed() and d.log == before and not f.ran


def test_font_size_survives_switch_and_damaged_file_is_ignored(me):
    d, _ = me
    d.term.size = 20
    d.switch(False)
    d.switch(True)
    assert d.term.size == 20
    d.switch(False)
    (d.home / "font-size").write_text("-100", encoding="ascii")
    d.switch(True)
    assert not hasattr(d.term, "size")


@pytest.mark.parametrize("text, ours", [("STATSIDE.", True), ("statside editor.\n", True), ("  STATSIDE EDITOR", True), ("", False),
                                        ("STATSIDE.\nFREQUENCIES age.", False), ("* 我的笔记.\nSTATSIDE.", False)])
def test_only_closes_windows_with_nothing_else_in_them(text, ours):
    from statside.worker import spss_worker

    class Doc:
        closed = False
        def GetDocumentPath(self): return ""
        def GetSyntax(self): return text
        def SetPromptToSave(self, _): ...
        def SetModified(self, _): ...
        def CloseDocument(self): self.closed = True

    class Docs(list):
        def Size(self): return len(self)
        def GetItemAt(self, i): return self[i]

    doc = Doc()

    class Client:
        def GetSyntaxDocuments(self): return Docs(x for x in [doc] if not x.closed)
        def GetDesignatedSyntaxDoc(self): return None if doc.closed else doc
    spss_worker.Chat(Client(), "C:/x/AI Assistant.sps").clear()
    assert doc.closed is ours


def test_the_editor_scrolls_down_even_when_it_is_behind(monkeypatch):
    """SPSS ignores keystrokes when the window is in the background. Send only mouse wheel events and no keystrokes."""
    got = []
    monkeypatch.setattr(desk, "POST", lambda h, m, a, b: got.append((h, m, a >> 16)))
    monkeypatch.setattr(desk.dock, "find_windows", lambda t: [77])
    monkeypatch.setattr(desk.dock, "outer_rect", lambda h: desk.wintypes.RECT(0, 0, 900, 700))
    desk.Window().sink(500)
    assert len(got) == 4 and {m for _, m, _ in got} == {0x20A} and all(h == 77 and 0x8000 & turn for h, _, turn in got)
