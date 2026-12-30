"""Both terminals share concise output. Users can review the reported figures, warnings, and syntax at any time."""
import pytest

from statside import connect, desk, display, flow, lang, look, term
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed_session


@pytest.fixture
def chat(tmp_path, my_files, preserve_ui_language, monkeypatch):
    yield from typed_session(tmp_path, monkeypatch, confirm=False)


@pytest.fixture
def me(chat):
    return chat.d, chat.f


@pytest.mark.parametrize("cols", [30, 38, 52, 66, 80])
def test_viewer_titles_move_together_in_narrow_syntax(cols):
    names = ["组统计", "独立样本检验", "独立样本效应大小"]
    text = "    原表  " + " · ".join(names)
    lines = desk.wrap(text, cols)
    assert all(any(name in line for line in lines) for name in names)
    assert all(sum(map(desk._width, line)) <= cols for line in lines)
    assert "".join("".join(lines).split()) == "".join(text.split())


PAIR = {"mode": "all", "steps": [{"method": "correlation", "targets": ["S1", "S2"]}]}
GROUPS = {"mode": "all", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]}


def reviewed_analysis(chat, question, proposal):
    offer = chat.propose(question, proposal)
    chat.confirm(offer, allow=True)
    assert chat.d.log[-1][0] == "StatSide"
    return chat.d.log[-1][1]


def test_compact_results_keep_the_numbers_and_open_without_rerunning(chat):
    d, f = chat.d, chat.f
    assert f.text.splitlines()[0] == "数据与对话"
    assert "/* 你  打开 sample.sav */" in f.text.splitlines()
    assert any(row.startswith("● StatSide  sample.sav") for row in f.text.splitlines())
    f.outputs = ["sav_correlation", "sav_ttest"]
    ask(d, f, "确认计分")
    assert d.sure and not f.ran
    reviewed_analysis(chat, "焦虑和社会支持有关系吗", PAIR)
    recent = reviewed_analysis(chat, "男生和女生的焦虑有差别吗", GROUPS)
    assert "差异不显著" in recent[0]
    assert all(x in recent[0] for x in ["t(321) = −1.43", "p = .155", "Cohen's d = −0.16"])
    assert "323/326" in recent[1] and "男 148、女 175" in recent[1]
    assert not any(x in f.text for x in ("论文写法参考", "表格在查看器里", "/paper"))
    # The verified summary includes both group means once, without duplicating the paper.
    assert f.text.count("M = 28.32") == f.text.count("M = 29.51") == 1
    assert "r(321) = −.34" in f.text and "p < .001" in f.text
    # The record reference belongs to navigation. The result, sample and warning stay compact.
    result, sample, missing, warning, ref = [x for x in recent if x.strip()]
    assert missing.strip() == "Q5 缺失 3 份"
    assert result == recent[0] and sample == recent[1] and "莱文检验 p = .198" in warning
    assert ref.strip().startswith("记录 SS-")
    assert len(f.ran) == len(chat.reviews) == sum(d.chat["tests"].values()) == 2
    assert len({r["review_id"] for r in chat.reviews}) == 2
    out = ask(d, f, "/paper").rsplit("/* 你  /paper */", 1)[1]
    assert all(x in out for x in ("论文写法参考", "M = 28.32", "M = 29.51", "r(321) = −.34", "已做 2 项检验"))
    assert len(f.ran) == len(chat.turns) == 2


def test_short_view_still_warns_before_reverse_items_are_confirmed(chat):
    d, f = chat.d, chat.f
    f.outputs = ["sav_correlation"]
    question = "焦虑和社会支持有关系吗"
    response, bad = chat.send(question, "propose_analysis", PAIR)
    assert not bad and response["recorded"] and not response["executed"]
    out = f.text.rsplit(f"/* 你  {question} */", 1)[1]
    assert "尚未运行" in out and "反向题" in out and "Q3, Q7" in out and "p < .001" not in out
    assert d._score_offer and not d._scope_offer and not d.agreed and not f.ran and not chat.reviews
    ask(d, f, "对")
    assert d.sure and not f.ran and not d._scope_offer
    assert "p < .001" in reviewed_analysis(chat, question, PAIR)[0]
    assert "论文写法参考" in ask(d, f, "/paper")
    assert len(f.ran) == len(chat.reviews) == 1


def test_labels_and_long_cjk_lines_fit_even_without_syntax_highlighting(me):
    d, _ = me
    q = "这个问题比较长，要看焦虑与社会支持之间的关系"
    a = "焦虑越高，社会支持越低，接下来要确认计分规则"
    d.log, d.cols = [("我", [q]), ("AI", [a, desk.CODE + "FREQUENCIES age."])], 30
    rows, start, stop, whole = d._lay("")
    assert rows[0] == "数据与对话"
    questions = [row for row in rows[1:start] if row.strip()]
    answers = [row for row in rows[start:stop] if row.strip()]
    assert questions[0].startswith("/* 你  ") and answers[0].startswith("● AI  ")
    assert questions[1].startswith("/*     ") and answers[1].startswith("      ")
    assert all(row.endswith(" */") for row in questions)
    assert "".join(row[3:-3].removeprefix("你  ").strip() for row in questions) == q
    assert all(sum(map(desk._width, x)) <= d.cols for x in rows)
    assert "    FREQUENCIES age." in whole and not rows[stop - 1].strip()
    assert sum("FREQUENCIES" in line for line in rows) == 1
    spoken = [x for x in term.paras(d.log) if x.kind in ("text", "said")]
    assert spoken[0].lead == "❯ 你  " and spoken[1].lead == "● AI  "
    assert spoken[0].text == q and spoken[1].text == a
    assert d.log[0][1] == [q]


@pytest.mark.parametrize("locale,tag", [("zh", "你  "), ("en", "You ")])
def test_native_question_color_is_local_and_reversible(me, monkeypatch, locale, tag):
    d, f = me
    monkeypatch.setattr(lang, "now", locale)
    for name in ("tidy", "undo"):
        monkeypatch.setattr(look, name, lambda *a: pytest.fail("No global editor changes"))
    q = "Only group 1. 不要全样本。Don't change group 2."
    d.log = [("我", [q]), ("AI", ["OK", "N = 4"])]
    d.cols = 30
    d.draw("下一句")
    rows, start, stop, _ = d._lay("")
    assert rows[0] == ("数据与对话" if locale == "zh" else "Data and discussion")
    first = flow.turn(rows)
    assert 0 < first < start and rows[first].startswith("/* " + tag)
    assert all(x.startswith("/* ") and x.endswith(" */") for x in rows[first:start] if x.strip())
    assert [x for x in rows[start:stop] if x.strip()] == ["● AI  OK", "  N = 4"]
    assert not rows[stop - 1].strip()
    assert d.box(f.text) == "下一句" and f.text.endswith("\n> 下一句\n")
    assert all(sum(map(desk._width, x)) <= d.cols for x in rows)
    before = list(d.log)
    pending = d._scope_offer, d._reference_choice = object(), object()
    d.hear("/view plain")
    assert f.text.splitlines()[first].startswith("▌ " + tag) and "/* " not in f.text
    assert d.box(f.text) == "" and not d.astray(f.text)
    d.hear("/view color")
    assert f.text.splitlines()[first].startswith("/* " + tag) and flow.turn(f.text.splitlines()) == first
    assert (d._scope_offer, d._reference_choice) == pending
    assert d.log == before and d.log[0][1] == [q] and not f.ran


def test_native_code_only_response_has_one_heading_and_pastes_cleanly(me):
    d, f = me
    source = ["TEMPORARY.", "SELECT IF (sex = 1).", "DESCRIPTIVES VARIABLES=score."]
    d.log = [("我", ["语法"]), ("AI", [desk.CODE + s for s in source])]
    rows, start, stop, whole = d._lay("")
    header = rows.index("● AI  SPSS 语法", start, stop)
    assert rows.count("● AI  SPSS 语法") == 1 and not any(x.strip() for x in rows[start:header])
    assert rows[header + 1] == "" and not rows[stop - 1].strip()
    block = rows[header + 2:stop - 1]
    assert [x.strip() for x in block] == source and whole == set(block)
    assert all(x.startswith("        ") for x in block)
    d.draw("我还没发")
    assert d.box(f.text) == "我还没发"
    assert d.box("> 旧格式\n────────────\n") == "旧格式"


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


def test_english_has_short_prompts_and_access_to_full_results(chat):
    d, f = chat.d, chat.f
    lang.use("en")
    f.outputs = ["sav_correlation"]
    ask(d, f, "correct")
    assert d.sure and not f.ran
    question = "Is there a relationship between 焦虑 and 社会支持?"
    reviewed_analysis(chat, question, PAIR)
    out = f.text
    assert out.splitlines()[0] == "Data and discussion" and f"/* You {question} */" in out.splitlines()
    assert any(row.startswith("● StatSide  ") for row in out.splitlines())
    assert "r(321) = −.34" in out and "p < .001" in out
    assert "Suggested wording" not in out and "/paper" not in out
    assert "Suggested wording" in ask(d, f, "/paper")
    assert len(f.ran) == len(chat.turns) == 1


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


def test_paper_remains_available_without_a_permanent_shortcut(chat):
    d, f = chat.d, chat.f
    f.outputs = ["sav_correlation"]
    ask(d, f, "确认计分")
    reviewed_analysis(chat, "焦虑和社会支持有关系吗", PAIR)
    assert "/paper" in dict(d.complete("/pa")) and "/paper" not in d.status()[0]
    assert "论文写法参考" in ask(d, f, "/paper") and len(f.ran) == 1


def test_offline_status_is_not_duplicated(chat, monkeypatch):
    d, f = chat.d, chat.f
    monkeypatch.setattr(connect, "house", lambda *_: None)
    ask(d, f, "/new")
    ask(d, f, "确认计分")
    assert not d.sure and not f.ran and not chat.turns
    assert d.status()[0].count("/model") == 1
    assert not any("/model" in x for x in d.overview(offer=False))


def test_preview_keeps_long_identifiers_inside_the_editor(me):
    d, f = me
    identifier = "Var_" + "a" * 114
    d.log = [("我", ["比较 " + identifier]), ("AI", ["只有一个很长的文件名 " + identifier])]
    d.cols = 30
    rows, *_ = d._lay("")
    assert all(sum(map(desk._width, x)) <= d.cols for x in rows)
    start = flow.turn(rows)
    assert start > 0 and rows[start].startswith("/* 你  ")
    prompts = [x for x in rows[start:] if x.startswith("/* ")]
    assert all(x.endswith(" */") for x in prompts)
    assert "".join(x[3:-3].strip() for x in prompts).count(identifier) == 1
    assert "".join(x.strip() for x in rows[start:] if not x.startswith("/* ")).count(identifier) == 1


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
