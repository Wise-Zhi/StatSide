"""Test terminal windows on a separate Windows desktop (see away.py) without touching the user's clipboard."""
import queue
import threading
import time

import away
import pytest

from statside import dock, term
from statside.term import CODE, Gone, Pace, Terminal, choices, colours, fold, joined, paras

away.move_terminals(term)
AT = (0, 0, 1000, 700)
DATA = ("AI", ["survey.sav · 312 份"])
ASK = ("AI", ["选哪个？", "", "  1  对", "  2  不对", "     重新选变量", "  3  其他"])


def on(t, f):
    """Run an action on the UI thread and return its result."""
    out = queue.Queue()
    def do(ui):
        try:
            out.put((f(ui), None))
        except Exception as e:
            out.put((None, e))
    t._do(do)
    value, e = out.get(timeout=5)
    if e:
        raise e
    return value


def until(f, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if f():
            return True
        time.sleep(0.02)
    return False


def text(t):
    return on(t, lambda ui: ui.view.get("1.0", "end-1c"))


def write(t, s, send=False):
    on(t, lambda ui: (ui.fill(s), ui.enter() if send else None))


@pytest.fixture(scope="module")
def window():
    x = Terminal()
    yield x
    x.close()
    assert not x.alive()


@pytest.fixture
def t(window):
    """Share one window because opening it on that desktop takes two seconds. Clear it after each use."""
    if not window.alive():
        window.open(AT, focus=False)
    window.on_menu(None)

    def clean(ui):
        ui.pasted, ui.back = {}, 0
        ui.root.geometry("1000x700+0+0")
        ui.fill("")
        ui.past = []
    on(window, clean)
    while window.take():
        pass
    window.show([])
    assert window.wait_shown(3)
    yield window


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(term, "SPEED", 5000.0)


# ---------- Without a window ----------

W = lambda s: sum(2 if term.wide(c) else 1 for c in s)


def test_fold_keeps_words_and_punctuation():
    lines = fold("越高的人，焦虑得分越低；相关不代表 causation here。", 12, 0, 0, W)
    assert "".join(lines).replace(" ", "") == "越高的人，焦虑得分越低；相关不代表causationhere。"
    assert all(W(x) <= 12 and x[0] not in "，；。" for x in lines) and any("causation" in x for x in lines)
    assert fold("a" * 30, 10, 0, 0, W) == ["a" * 10] * 3
    assert fold("", 10, 0, 0, W) == [""]


@pytest.mark.parametrize("room", range(12, 60, 7))
def test_quotes_next_to_chinese_are_counted_wide(room):
    """Quotes next to Chinese text render two cells wide. Count both cells when wrapping to avoid clipping the right edge."""
    real = lambda s: sum(2 if zh else 1 for zh in term.chinese(s))
    text = "最低的是“我感到心跳加快”，最高的是“我感到坐立不安”。因为只抽出一个因子，写一句“单维结构”即可…"
    drawn = term.Para("text", "● ", text).draw(room, real, 1)
    rows, n = [], 0
    for c, tags in drawn:
        if c == "\n":
            rows, n = [*rows, n], 0
        elif "hid" not in tags:
            n += 2 if "zh" in tags else 1
    assert max(rows) <= room


@pytest.mark.parametrize("room", [16, 23, 40, 200])
def test_drawing_loses_nothing(room):
    for x in ["  1  Spearman 相关 · 分布偏斜时用，按名次算", "D:\\论文\\很长很长的文件夹\\a_very_long_file_name_here.sav  末尾", "a  b   c " * 9, "“引号”和（括号）😀 ok"]:
        for kind, lead in (("text", "● "), ("said", "❯ "), ("code", "  ")):
            out = term.Para(kind, lead, x).draw(room, W, 1)
            assert "".join(c for c, tags in out if "soft" not in tags) == lead + x + "\n"


def test_syntax_colours():
    def ink(line, start=True):
        c = colours(line, start)
        return {w: c[line.index(w)] for w in line.replace("=", " ").replace(".", " ").split()}
    assert ink("VARIABLE LABELS q1 'BY x'.") == {"VARIABLE": "command", "LABELS": "command", "q1": "fg", "'BY": "text", "x'": "text"}
    assert ink("SORT CASES BY g.")["BY"] == "key"
    assert ink("  /MISSING=PAIRWISE.", False) == {"/MISSING": "sub", "PAIRWISE": "key"}
    assert set(colours("* 说明 COMPUTE.", True)) == {"note"} and ink("COMPUTE Q1=2.")["Q1"] == "fg"


def test_log_is_joined():
    a, b, c, d = (("AI", (x,)) for x in "abcd")
    assert joined([], [a, b]) == ([a, b], True) and joined([], [a]) == ([a], False)
    assert joined([a, b], [a, b, c]) == ([a, b, c], False)
    assert joined([a, b, c], [b, c, d]) == ([a, b, c, d], False)  # Older entries trimmed from history remain on screen.
    assert joined([a, b], [c, d]) == ([c, d], True)
    assert joined([a, b], []) == ([], True)


def test_keyboard_zoom_preserves_question_and_draft(t, fast):
    t.show([DATA, ("我", ["长问题" * 30]), ("AI", ["结果", "  └ r(321) = -.34"])])
    assert t.wait_shown(4)
    write(t, "没发完")
    before = on(t, lambda ui: (ui.cell, ui.tall, ui.t.size))
    try:
        on(t, lambda ui: ui.zoom(2))
        assert t.typed() == "没发完"
        assert on(t, lambda ui: ui.tall > before[1] and ui.t.size == before[2] + 2)
        assert "r(321)" in text(t)
        on(t, lambda ui: ui.zoom(500))
        assert t.size <= 28
        on(t, lambda ui: ui.zoom(-500))
        assert t.size >= 11
    finally:
        on(t, lambda ui: ui.zoom(0))
    assert t.size == term.SIZE and t.typed() == "没发完"


def test_options_only_at_the_end():
    assert [n for _, n in choices(paras([ASK]))] == ["1", "2", "3"]
    assert [n for _, n in choices(paras([("AI", ["？", "  1. 对", "  2. 不对", "", "  1-2 选择 · esc 取消"])]))] == ["1", "2"]
    assert not choices(paras([ASK, ("我", ["1"])])) and not choices(paras([("AI", ["  1  对", "  2  不对", "都行。"])]))


@pytest.mark.parametrize("count,busy", [(0, ""), (2, ""), (3, ""), (3, "Working")])
def test_rendered_numbers_need_a_matching_live_menu_without_opening_a_window(count, busy):
    ui = term._Window.__new__(term._Window)
    ui.t, ui.entries, ui.all, ui.busy = Terminal(), [], [], ""
    ui.t.choice_count = count
    ui.change = lambda content, *_: setattr(ui, "all", content)
    ui.pick = lambda index: setattr(ui, "picked", index)
    ui.layout = ui.spin = lambda: None
    ui.show([ASK], busy, (), (), "", None)
    assert [n for _, n in ui.options] == (["1", "2", "3"] if count == 3 and not busy else [])
    assert ui.picked == -1
    ui.t.choice_count = 0
    ui.show([ASK], "", (), (), "", None)
    assert not ui.options and ui.picked == -1


def test_pace():
    def took(n):
        p, now, left = Pace(), 0.0, n
        p.more(n, 0.0, True)
        while left > 0:
            now += 0.02
            left -= p.due(now, 0.02)
        return now
    assert took(120) == pytest.approx(2, abs=0.1) and took(6000) == pytest.approx(term.CAP, abs=0.5)


# ---------- With a window ----------

def test_types_out_and_only_adds(t):
    log = [DATA, ("我", ["有关系吗"])]
    t.show(log)
    assert t.wait_shown(3)
    new = "社会支持越高的人焦虑越低" * 4
    start = time.monotonic()
    t.show([*log, ("AI", [new])], busy="想")
    assert not t.wait_shown(0.3) and 0 < len(text(t).split("● AI  ")[-1]) < len(new)
    t.show([*log, ("AI", [new])], busy="想")  # Repeated calls do not restart output.
    assert t.wait_shown(5) and 0.6 < time.monotonic() - start < 2
    assert text(t).replace("\n      ", "").count(new) == 1


def test_growing_answer_keeps_what_is_there(t):
    t.show([DATA])
    t.wait_shown(3)
    t.show([DATA], early=["焦虑和社会支持"], busy="写")
    assert t.wait_shown(3)
    t.show([DATA], early=["焦虑和社会支持呈负相关", "第二行"], busy="写")
    time.sleep(0.05)
    assert "焦虑和社会支持" in text(t)
    t.show([DATA, ("AI", ["焦虑和社会支持呈负相关", "第二行"])])
    assert t.wait_shown(3) and text(t).endswith("● AI  焦虑和社会支持呈负相关\n  第二行\n")


def test_history_at_once_and_syntax_block(t):
    start = time.monotonic()
    t.show([DATA, ("我", ["算"]), ("AI", [CODE + "CORRELATIONS", CODE + "  /VARIABLES=a b.", "  ⎿  完成", "", "结果" * 200])])
    assert t.wait_shown(2) and time.monotonic() - start < 1
    got = text(t)
    assert "  CORRELATIONS\n    /VARIABLES=a b.\n  ⎿  完成\n" in got and "\x01" not in got
    assert on(t, lambda ui: {"block", "command"} <= set(ui.view.tag_names(ui.view.search("CORRELATIONS", "1.0"))))


def test_esc_stops_and_shows_the_rest(t):
    t.show([DATA])
    t.wait_shown(3)
    t.show([DATA, ("AI", ["很长" * 300])], busy="运行")
    assert not t.stopped()
    on(t, lambda ui: ui.escape())
    assert t.stopped() and t.wait_shown(0.5)
    t.show([DATA])
    t.show([DATA], busy="又运行")
    assert not t.stopped()


def test_sending_and_queue(t):
    t.show([DATA], busy="运行")
    write(t, "第一句", True)
    write(t, "第二句", True)
    write(t, "没发的")
    assert t.typed() == "没发的" and on(t, lambda ui: ui.wait.get("1.0", "end-1c")) == "❯ 第一句\n❯ 第二句"
    assert [t.take(), t.take(), t.take()] == ["第一句", "第二句", None]
    t.show([DATA, ("我", ["第一句"])])
    assert until(lambda: on(t, lambda ui: ui.waiting()) == 0) and t.typed() == "没发的"
    t.show([DATA], typing="换掉")
    assert until(lambda: t.typed() == "换掉")
    on(t, lambda ui: ui.fill(""))
    on(t, lambda ui: (ui.updown(-1), ui.updown(-1)))
    assert t.typed() == "第一句"
    on(t, lambda ui: (ui.updown(1), ui.updown(1)))
    assert t.typed() == ""


@pytest.mark.parametrize("secret", ["sk-" + "dummy789" * 5, "key = sk-" + "dummy456" * 4, "note " * 210 + "sk-" + "a12" * 8])
def test_credentials_never_reappear_in_pending_rows_or_history(t, secret):
    write(t, "普通提问", send=True)
    assert t.take() == "普通提问"
    write(t, secret, send=True)
    assert "sk-" not in on(t, lambda ui: ui.wait.get("1.0", "end-1c"))
    assert t.take() == secret
    assert "sk-" not in str(t.taken)
    assert "sk-" not in on(t, lambda ui: str(ui.past) + str(ui.pasted))
    on(t, lambda ui: ui.updown(-1))
    assert t.typed() == "普通提问"


def test_automatic_and_manual_key_entry_reset_input_undo(t):
    def enter_secret(ui):
        ui.fill("sk-" + "dummy123" * 4)
        ui.inp.edit_separator()
        ui.fill("")
        return ui.inp.tk.call(ui.inp._w, "edit", "canundo")
    assert not int(on(t, enter_secret))


def test_enter_that_ends_pinyin_does_not_send(t, monkeypatch):
    write(t, "焦虑")
    on(t, lambda ui: setattr(ui, "composing", lambda: True))
    on(t, lambda ui: (ui.enter(), ui.escape()))
    assert t.take() is None and t.typed() == "焦虑"
    on(t, lambda ui: (delattr(ui, "composing"), ui.enter()))
    assert t.take() == "焦虑"


def test_pick_an_option(t, fast):
    t.show([DATA, ASK])
    t.wait_shown(3)
    on(t, lambda ui: ui.enter())
    assert t.take() is None  # Ignore the choice if none is selected.
    on(t, lambda ui: (ui.updown(1), ui.updown(1)))
    assert "❯ 2  不对\n" in text(t) and text(t).count("❯") == 1
    on(t, lambda ui: ui.root.geometry("500x700+0+0") or ui.enter())
    assert t.take() == "2" and "❯" not in text(t)
    t.show([DATA, ASK, ("我", ["2"])])
    on(t, lambda ui: ui.updown(1))
    assert text(t).count("❯") == 1


def test_menu(t):
    t.on_menu(lambda s: [(x, "说明") for x in ("/new", "/undo") if x.startswith(s)] if s[0] == "/" else [("@a.sav", "")])
    write(t, "/")
    assert until(lambda: on(t, lambda ui: len(ui.menu)) == 2)
    on(t, lambda ui: (ui.updown(1), ui.enter()))
    assert t.take() == "/undo"
    write(t, "@a")
    assert until(lambda: on(t, lambda ui: len(ui.menu)) == 1)
    on(t, lambda ui: (ui.updown(1), ui.enter()))
    assert t.take() is None and t.typed() == "@a.sav "
    write(t, "/n")
    assert until(lambda: on(t, lambda ui: len(ui.menu)) == 1)
    on(t, lambda ui: ui.escape())
    assert not on(t, lambda ui: ui.menu) and t.typed() == "/n"


def test_scrolled_up_stays_until_back_at_the_bottom(t, fast):
    log = [("AI", [f"第 {i} 条"]) for i in range(60)]
    t.show(log)
    t.wait_shown(3)
    where = lambda: on(t, lambda ui: (ui.root.update_idletasks(), ui.view.yview())[1])
    assert where()[1] > 0.999
    on(t, lambda ui: ui.page(-1))
    top = on(t, lambda ui: ui.view.index("@0,0"))
    t.show([*log, ("AI", ["新的" * 100])])
    t.wait_shown(3)
    assert on(t, lambda ui: ui.view.index("@0,0")) == top and where()[1] < 0.999
    on(t, lambda ui: ui.bottom())
    t.show([*log, ("AI", ["新的" * 100]), ("AI", ["更新的"])])
    t.wait_shown(3)
    assert where()[1] > 0.999
    on(t, lambda ui: ui.page(-1))
    write(t, "发一句", True)
    assert where()[1] > 0.999


def test_width_changes_reflow_and_copy_is_clean(t, fast, monkeypatch):
    long = "社会支持越高的人，焦虑得分越低，with some English words in between。" * 3
    t.show([DATA, ("我", ["问"]), ("AI", [long])])
    t.wait_shown(3)
    n = text(t).count("\n")
    on(t, lambda ui: ui.root.geometry("450x700"))
    assert until(lambda: text(t).count("\n") > n)
    board = []
    def grab(ui):
        ui.root.clipboard_clear, ui.root.clipboard_append = lambda: None, board.append
        ui.view.tag_add("sel", "1.0", "end")
        ui.copy()
    on(t, grab)
    assert board and board[0].split("\n")[-1] == "● AI  " + long
    assert on(t, lambda ui: all(ui.width(ui.view.get(f"{i}.0", f"{i}.end")) <= ui.room for i in range(1, 30) if "hid" not in str([ui.view.tag_names(f"{i}.{j}") for j in range(80)])))


def test_paste_long_text_and_box_grows(t):
    def paste(ui, s):
        ui.root.clipboard_get = lambda: s
        ui.paste()
    on(t, lambda ui: paste(ui, "D:\\论文\\survey.sav\r\n第二行\r\n"))
    assert until(t.typed)
    assert t.typed() == "D:\\论文\\survey.sav\n第二行"
    on(t, lambda ui: paste(ui, "很长的一段" * 3000))
    assert until(lambda: len(t.typed()) > 15000)
    high = lambda: on(t, lambda ui: (ui.root.update_idletasks(), ui.inp.winfo_height() / ui.tall)[1])
    assert high() == 2 and "[粘贴的文字 #1 · 15000 字]" in on(t, lambda ui: ui.inp.get("1.0", "end"))
    on(t, lambda ui: ui.enter())
    assert t.take() == "D:\\论文\\survey.sav\n第二行" + "很长的一段" * 3000 and high() == 1
    write(t, "字" * 790)
    assert high() == term.MOST


def test_close_reopen_and_errors(t):
    assert t.rect() == AT
    write(t, "没发的")
    on(t, lambda ui: ui.root.after(0, ui.quit))
    assert until(lambda: not t.alive())
    t.thread.join(3)
    with pytest.raises(Gone):
        t.show([DATA])
    assert t.rect() == AT and t.wait_shown(1)
    t.open(AT, focus=False)
    t.show([DATA])
    assert t.wait_shown(3) and t.alive() and t.typed() == on(t, lambda ui: ui.text()) == "没发的"
    t._do(lambda ui: ui.root.after(0, lambda: 1 / 0))
    assert until(lambda: not t.alive())
    with pytest.raises(Gone, match="ZeroDivision"):
        t.show([DATA])


def test_called_from_many_threads(t, fast):
    def work(k):
        for i in range(30):
            t.show([DATA, ("AI", [f"{k} {i}"])], busy="x" if i % 2 else "")
            t.typed(), t.take(), t.stopped()
    some = [threading.Thread(target=work, args=(k,)) for k in range(4)]
    start = time.monotonic()
    [x.start() for x in some], [x.join(5) for x in some]
    assert time.monotonic() - start < 1 and t.wait_shown(5) and t.alive()


def test_opens_in_the_middle_and_remembers_where_it_was():
    """A regular window stays undocked and remembers where the user moved it."""
    t = Terminal()
    try:
        t.open()
        x, y, w, h = t.rect()
        a = on(t, lambda ui: dock.work_area(t.hwnd))  # Measure on the UI thread to get physical pixels on high-DPI displays.
        assert abs((x + w / 2) - (a.left + a.right) / 2) <= 1 and abs((y + h / 2) - (a.top + a.bottom) / 2) <= 1 and w < a.right - a.left
        on(t, lambda ui: ui.root.geometry("700x500+300+200"))
        assert until(lambda: t.rect()[:2] == (300, 200))
        was = t.rect()
    finally:
        t.close()
    try:
        t.open(was)
        assert t.rect() == was
    finally:
        t.close()
