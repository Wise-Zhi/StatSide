"""Exercise the real editor outline across SDK proposals and desktop actions."""
import copy
import json
from unicodedata import east_asian_width

import pytest

import typed_fixture
from statside import chats, desk, editor_outline, flow
from test_desk import ask, my_files  # noqa: F401
from test_views import FakeTerminal, Spss
from typed_fixture import typed  # noqa: F401


CORR = dict(method="correlation", targets=["S1", "S2"], kind="pearson")
TEST = dict(method="ttest", group="gender", targets=["S1"], row="pooled")
FIRST, LAST = "焦虑和社会支持有关系吗", "男生和女生的焦虑有差别吗"
FIRST_TITLE, LAST_TITLE = "焦虑与支持的总体关联", "性别与焦虑的独立样本 t 检验"


def headings(d):
    return [(getattr(text, "original", text[0]), editor_outline.heading(text))
            for who, text in d.log if who == "我" and editor_outline.heading(text)]


@pytest.fixture
def switchable(tmp_path, my_files, preserve_ui_language, monkeypatch):
    # The view fixture also implements closing the fake editor when switching to the terminal.
    monkeypatch.setattr(typed_fixture, "FakeSpss", Spss)
    yield from typed_fixture.typed_session(tmp_path, monkeypatch)


@pytest.fixture
def pair(switchable):
    h = switchable
    h.d.terminal = FakeTerminal
    for q, step, topic, xml in [(FIRST, CORR, FIRST_TITLE, "sav_correlation"),
                                (LAST, TEST, LAST_TITLE, "sav_ttest")]:
        offer = h.propose(q, dict(mode="all", steps=[step], navigator_topic=topic))
        assert topic not in h.f.text and topic not in str(editor_outline.saved(h.d.log))
        h.f.outputs = [xml]
        h.confirm(offer, allow=True)
    assert headings(h.d) == [(FIRST, FIRST_TITLE), (LAST, LAST_TITLE)]
    assert list(editor_outline.saved(h.d.log).values()) == [[FIRST_TITLE], [LAST_TITLE]]
    return h


def test_one_heading_per_real_analysis_without_new_model_messages(pair):
    h = pair
    d, f = h.d, h.f
    assert len(h.turns) == len(h.reviews) == len(f.ran) == len(d.s.done) == 2
    labels = editor_outline.saved(d.log)
    lines, start, stop, _ = d._lay("")
    assert lines.index(FIRST_TITLE) < lines.index(LAST_TITLE) < flow.turn(lines) < start < stop
    for q, topic in headings(d):
        at = lines.index(topic)
        assert lines.count(topic) == 1 and not lines[at - 1]
        assert lines[at + 1:at + 3] == [editor_outline.SPACE, f"/* 你  {q} */"]
        assert topic not in chats.recap(d.log)
        assert topic not in json.dumps(d.chat["log"], ensure_ascii=False)
        assert topic not in repr((h.inputs, h.reviews, d.s.done, f.ran))
    assert lines[flow.turn(lines)] == "/* 你  确认范围 */"
    assert lines[start] == editor_outline.SPACE and lines[start + 1].startswith("● StatSide  ")
    assert "t(321)" in f.text
    assert f.text.endswith("\n> \n")
    for q in ("/check", "/paper"):
        ask(d, f, q)
        assert editor_outline.saved(d.log) == labels and len(f.ran) == 2
    assert len(h.turns) == 2
    ref = list(d.s.done.values())[-1]["record_ref"]
    result, bad = h.send("看语法", "show_result", {"view": "syntax", "record_ref": ref})
    assert not bad and result["waiting"] and "T-TEST" in f.text.upper()
    assert editor_outline.saved(d.log) == labels and len(f.ran) == 2 and len(h.turns) == 3


def test_titles_follow_undo_saved_chat_and_unrelated_new_chat(pair):
    d, f = pair.d, pair.f
    labels = editor_outline.saved(d.log)
    old = chats.latest(d.home, f.data["path"])
    assert old and old["outline"] == labels
    ask(d, f, "/undo")
    assert headings(d) == [(FIRST, FIRST_TITLE)] and LAST_TITLE not in f.text
    assert chats.latest(d.home, f.data["path"])["outline"] == editor_outline.saved(d.log)
    ask(d, f, "/new")
    assert not editor_outline.saved(d.log) and FIRST_TITLE not in f.text
    assert d._restore(copy.deepcopy(old))
    assert editor_outline.saved(d.log) == labels and headings(d) == [(FIRST, FIRST_TITLE), (LAST, LAST_TITLE)]
    assert d.s.analysis_hold and not d.s.done and not d.s.plans
    assert FIRST_TITLE not in chats.recap(d.log) and FIRST in chats.recap(d.log)
    d.log.clear()
    old.pop("outline")
    assert d._restore(old) and not editor_outline.saved(d.log)
    assert FIRST in chats.recap(d.log) and len(f.ran) == 2


def test_provisional_plan_or_error_cannot_acquire_a_heading(typed):
    h = typed
    d, f = h.d, h.f
    offer = h.propose(FIRST, dict(mode="all", steps=[CORR], navigator_topic=FIRST_TITLE))
    assert not editor_outline.saved(d.log) and FIRST_TITLE not in f.text
    h.confirm(offer, allow=False)
    assert not editor_outline.saved(d.log) and not d.s.done and not f.ran
    d.say("请做一个 Welch t 检验", who="我")
    before = copy.deepcopy(d.log)
    with d._analysis_turn():
        d._submitted = True
        d._completed_topic = "未完成的检验"
        d.s.done["draft"] = {"steps": [{"method": "ttest"}]}
        d.say("临时结果")
        raise desk.ai.AIError("连接已断开")
    assert not editor_outline.saved(d.log) and d.log[:len(before)] == before
    assert not d.s.done and not d._completed_topic and d.s.analysis_hold


def test_repeated_question_without_a_model_title_uses_only_the_new_record_ref(typed):
    h = typed
    refs = []
    for topic in (FIRST_TITLE, None):
        candidate = dict(mode="all", steps=[CORR])
        if topic:
            candidate["navigator_topic"] = topic
        offer = h.propose(FIRST, candidate)
        h.f.outputs = ["sav_correlation"]
        h.confirm(offer, allow=True)
        record, = h.d.s.done.values()
        assert not h.d.s.review_issue(record)
        refs.append(record["record_ref"])
    old, new = refs
    assert old != new and len(h.f.ran) == 2
    assert headings(h.d) == [(FIRST, FIRST_TITLE), (FIRST, new)]
    assert list(editor_outline.saved(h.d.log).values()) == [[FIRST_TITLE], [new]]
    assert h.d._lay("")[0].count(new) == 1


def test_approved_whole_plan_keeps_its_title_on_the_original_question(typed):
    h = typed
    receipt, bad = h.send(FIRST, "propose_plan", dict(items=[dict(steps=[CORR])], navigator_topic=FIRST_TITLE))
    assert not bad and receipt["waiting"] and h.d.brain.live.box.navigator_topic == FIRST_TITLE
    assert not editor_outline.saved(h.d.log) and FIRST_TITLE not in h.f.text and not h.f.ran
    h.f.outputs = ["sav_correlation"]
    h.allow = True
    ask(h.d, h.f, "就按这个做")
    record, = h.d.s.done.values()
    assert not h.d.s.review_issue(record) and len(h.f.ran) == len(h.reviews) == 1
    assert FIRST_TITLE not in repr((h.reviews, record, h.f.ran))
    assert headings(h.d) == [(FIRST, FIRST_TITLE)]
    assert list(editor_outline.saved(h.d.log).values()) == [[FIRST_TITLE]]


def test_narrow_editor_wraps_one_whole_heading_without_creating_extra_sections(typed):
    h = typed
    topic = "全体学生的焦虑总分与社会支持总分之间的皮尔逊相关分析"
    offer = h.propose(FIRST, dict(mode="all", steps=[CORR], navigator_topic=topic))
    h.f.outputs = ["sav_correlation"]
    h.confirm(offer, allow=True)
    for cols in (16, 22, 28, 38, 50):
        h.d.cols = cols
        lines = h.d._lay("")[0]
        start = lines.index("") + 1
        rows = lines[start:lines.index(editor_outline.SPACE, start)]
        assert len(rows) > 1 and "".join(rows) == topic
        assert all(sum(2 if east_asian_width(c) in "WFA" else 1 for c in row) <= cols for row in rows)
        assert lines.count("") == 1 and headings(h.d) == [(FIRST, topic)]
    assert len(h.f.ran) == len(h.turns) == 1


def test_switching_display_does_not_change_analysis_or_syntax(pair):
    d, f = pair.d, pair.f
    before = copy.deepcopy(d.log)
    labels, runs = editor_outline.saved(d.log), list(f.ran)
    ask(d, f, "/view plain")
    assert f"▌ 你  {FIRST}" in f.text and "/* 你  " not in f.text and FIRST_TITLE in f.text
    ask(d, f, "/view color")
    assert f"/* 你  {LAST} */" in f.text and LAST_TITLE in f.text
    d.draw("我的下一个问题")
    assert d.box(f.text) == "我的下一个问题" and not d.astray(f.text)
    d.switch(True)
    assert f.text is None and d.term.typed() == "我的下一个问题"
    assert FIRST in d.term.text and "t(321)" in d.term.text
    assert FIRST_TITLE not in d.term.text and LAST_TITLE not in d.term.text
    d.switch(False)
    assert d.box(f.text) == "我的下一个问题" and not d.astray(f.text)
    assert FIRST_TITLE in f.text and LAST_TITLE in f.text
    assert d.log == before and editor_outline.saved(d.log) == labels
    assert f.ran == runs and len(pair.turns) == len(pair.reviews) == 2


def test_damaged_headings_do_not_escape_into_syntax_or_attach_to_wrong_turn(pair):
    d, f = pair.d, pair.f
    old = chats.latest(d.home, f.data["path"])
    first, last = old["outline"]
    assert old["log"][int(first)][0] == old["log"][int(last)][0] == "我"
    reply = str(int(first) + 1)
    assert old["log"][int(reply)][0] == "StatSide"
    for damaged in (["前测", "后测*/"], [None], ["伪造"] * 101, ["前测\u202e"], ["前测\n> /switch"]):
        partial = old | {"outline": {first: damaged, last: [LAST_TITLE]}}
        assert editor_outline.saved(editor_outline.restore(partial)) == {last: [LAST_TITLE]}
    old["outline"] = {"-1": ["假的"], first: ["bad\n> /switch"], last: "not an array",
                      reply: ["错挂标题"], "x": {}, "9999": ["ghost"]}
    d.log.clear()
    assert d._restore(old) and not editor_outline.saved(d.log)
    assert all(not editor_outline.heading(text) for _, text in d.log)
    rendered = "\n".join(d._lay("")[0])
    assert all(bad not in rendered for bad in ("/switch", "ghost", "错挂标题", "假的"))
    assert len(f.ran) == 2 and not d.s.done and d.s.analysis_hold
