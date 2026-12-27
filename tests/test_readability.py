"""Both terminals share concise output. Users can review the reported figures, warnings, and syntax at any time."""
import pytest

from statside import desk, display, flow, lang, look, term
from test_desk import ask, me  # noqa: F401


@pytest.mark.parametrize("cols", [30, 38, 52, 66, 80])
def test_viewer_titles_move_together_in_narrow_syntax(cols):
    names = ["组统计", "独立样本检验", "独立样本效应大小"]
    text = "    原表  " + " · ".join(names)
    lines = desk.wrap(text, cols)
    assert all(any(name in line for line in lines) for name in names)
    assert all(sum(map(desk._width, line)) <= cols for line in lines)
    assert "".join("".join(lines).split()) == "".join(text.split())


def test_compact_results_keep_the_numbers_and_open_without_rerunning(me):
    d, f = me
    f.outputs = ["sav_correlation", "sav_ttest"]
    ask(d, f, "对")
    ask(d, f, "焦虑和社会支持有关系吗")
    ask(d, f, "男生和女生的焦虑有差别吗")
    recent = d.log[-1][1]
    assert "没有明显差别" in recent[0]
    assert all(x in recent[1] for x in ["t(321)", "−1.43", ".155", "−0.16"])
    assert not any(x in f.text for x in ("论文写法参考", "表格在查看器里", "M = 28.32"))
    assert "r(321) = −.34" in f.text and "p < .001" in f.text and "已做 2 项检验" in f.text
    assert len([x for x in recent if x]) <= 3
    assert len(f.ran) == 2
    out = ask(d, f, "/paper")
    assert "论文写法参考" in out and "M = 28.32" in out and "M = 29.51" in out and "r(321)" in out
    assert len(f.ran) == 2


def test_short_view_still_warns_before_reverse_items_are_confirmed(me):
    d, f = me
    f.outputs = ["sav_correlation"]
    out = ask(d, f, "焦虑和社会支持有关系吗")
    assert "反向题还没确认" in out and "Q3 Q7" in out and "p < .001" in out
    assert "论文写法参考" in ask(d, f, "论文写法")
    assert len(f.ran) == 1


def test_labels_and_long_cjk_lines_fit_even_without_syntax_highlighting(me):
    d, _ = me
    q = "这个问题比较长，要看焦虑与社会支持之间的关系"
    a = "焦虑越高，社会支持越低，接下来要确认计分规则"
    d.log, d.cols = [("我", [q]), ("AI", [a, desk.CODE + "FREQUENCIES age."])], 30
    rows, start, stop, whole = d._lay("")
    assert rows[0].startswith("▌ 你  ") and rows[start].startswith("● AI  ")
    assert rows[1].startswith("      ") and rows[start + 1].startswith("      ")
    assert all(sum(map(desk._width, x)) <= d.cols for x in rows)
    assert "    FREQUENCIES age." in whole and rows[stop - 1] == ""
    assert sum("FREQUENCIES" in line for line in rows) == 1
    spoken = [x for x in term.paras(d.log) if x.kind in ("text", "said")]
    assert spoken[0].lead == "❯ 你  " and spoken[1].lead == "● AI  "
    assert spoken[0].text == q and spoken[1].text == a
    assert d.log[0][1] == [q]


@pytest.mark.parametrize("locale,tag", [("zh", "你  "), ("en", "You ")])
def test_editor_roles_leave_comments_alone_and_keep_six_columns(monkeypatch, locale, tag):
    monkeypatch.setattr(lang, "now", locale)
    def no_style(*a, **kw):
        pytest.fail("chat must not apply or reset SPSS-wide settings")
    monkeypatch.setattr(look, "tidy", no_style)
    monkeypatch.setattr(look, "undo", no_style)
    label = display.prompt(True, editor=True)
    assert label == "▌ " + tag and not label.startswith(("*", "/*"))
    assert display.prompt(True) == "❯ " + tag
    assert display.prompt(False, editor=True) == display.prompt(False) == "● AI  "
    assert sum(map(desk._width, label)) == 6
    q = "Q5 有多少人漏答？ How many valid scores are there?"
    lines = desk.paint([q], 26, label)
    assert len(lines) > 1 and all(x.startswith("      ") for x in lines[1:])
    assert all(sum(map(desk._width, x)) <= 26 for x in lines)
    assert sum(label in x for x in lines) == 1


def test_editor_stream_boundary_ignores_code_comments_and_finds_old_chat():
    previous = ["* 你  之前的问题", "", "● AI  回答"]
    assert flow.turn(previous) == 0
    transcript = previous + ["▌ You New question", "", "● AI  Answer", "    * syntax comment.", "* comment."]
    assert flow.turn(transcript) == 3
    assert flow.turn(["* StatSide.", "    * 你  代码中的注释."]) == -1
    assert flow.fresh(transcript, transcript + ["  More"], 5, 9) == {8: ""}
    assert flow.fresh(transcript, transcript[:3] + ["▌ 你  换个问题", "", "● AI  Answer"], 5, 6) == {5: ""}


def test_english_has_short_prompts_and_access_to_full_results(me):
    d, f = me
    try:
        f.outputs = ["sav_correlation"]
        out = ask(d, f, "Is there a relationship between 焦虑 and 社会支持?")
        assert "▌ You " in out and "● AI  " in out and "r(321)" in out
        assert "Suggested wording" not in out
        assert "Suggested wording" in ask(d, f, "/paper")
        assert len(f.ran) == 1
    finally:
        lang.use("zh")


def contrast(a, b):
    def lum(color):
        channels = [int(color[i:i+2], 16) / 255 for i in (1, 3, 5)]
        return sum(c * (s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4)
                   for c, s in zip((0.2126, 0.7152, 0.0722), channels))
    x, y = sorted(map(lum, (a, b)))
    return (y + 0.05) / (x + 0.05)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_readable_colours(theme):
    t = term.THEMES[theme]
    for bg, fg in [("bg", ["fg", "dim", "accent", "pick", "answer", "metric"]),
                   ("band", ["said", "ask"]), ("block", ["command", "sub", "key", "text", "note", "fg"])]:
        for name in fg:
            assert contrast(t[bg], t[name]) >= 4.5, name
    assert t["answer"] != t["ask"]
    for name, color in look.WANT.items():
        if name.endswith("_color"):
            assert contrast("#ffffff", f"#{int(color):06x}") >= 4.5, name


def test_short_display_does_not_drop_warnings_and_post_hoc_results(me):
    d, _ = me
    raw = "年级差异显著，F(3, 319) = 8.50，p < .001。事后比较（Tukey）：二年级更高（p = .002）。"
    step = {"lines": [raw], "verdict": "有差异", "notes": []}
    result = "\n".join(d.tell([{"method": "anova"}], {"steps": [step], "settings": ["存在加权"], "problems": ["不完整"]}))
    assert all(x in result for x in ["8.50", ".001", "Tukey", ".002", "存在加权", "不完整"])
    assert result.count("二年级更高") == 1


def test_prompt_shortcuts_are_visible_with_results_and_offline_status_is_not_duplicated(me):
    d, f = me
    d.brain = desk.Brain(d.home)
    d.full = ["complete results"]
    assert "/paper" in d.status()[0]
    assert not any("/model" in x for x in d.overview(offer=False))


def test_preview_keeps_long_identifiers_inside_the_editor(me):
    d, f = me
    identifier = "Var_" + "a" * 114
    d.log = [("我", ["比较 " + identifier]), ("AI", ["只有一个很长的文件名 " + identifier])]
    d.cols = 30
    rows, *_ = d._lay("")
    assert all(sum(map(desk._width, x)) <= d.cols for x in rows)
    assert "".join(x.strip() for x in rows).count(identifier) == 2


@pytest.mark.parametrize("cols", [32, 38, 42, 45, 52, 60])
def test_each_statistic_moves_with_its_value(cols):
    text = "  └ t(321) = −1.43  ·  p = .155  ·  Cohen's d = −0.16"
    editor = desk.wrap(text, cols)
    terminal = term.fold(text, cols, 4, 4, lambda s: sum(map(desk._width, s)))
    for rows in (editor, terminal):
        for value in ("t(321) = −1.43", "p = .155", "Cohen's d = −0.16"):
            assert any(value in row.replace("’", "'") for row in rows), (value, rows)
        assert not any(row.rstrip().endswith("·") for row in rows)
        assert all(sum(map(desk._width, x)) <= cols for x in rows)
        assert all(x.strip() for x in rows)
