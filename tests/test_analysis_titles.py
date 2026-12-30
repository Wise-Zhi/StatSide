"""Only verified SPSS records may receive a model heading or a record reference."""
from copy import deepcopy

import pytest

from statside import chats, editor_outline, lang
from test_results import STEPS
from test_reword import oms, run

pytestmark = pytest.mark.usefixtures("preserve_ui_language")


def completed(sav, batch, *methods):
    session, _, setup = sav
    names = dict(sex="gender", age="age", grade="grade")
    steps = [STEPS[m](names) if isinstance(m, str) else m for m in methods]
    pid, _ = run(session, setup, steps, oms(batch))
    return session.done[pid]


def labels(session, topic="", *, previous=None):
    question = ("我", chats.Question(["原问题"], "原问题"))
    log = [question, ("StatSide", ["结果"])]
    editor_outline.mark(log, question, session, {} if previous is None else previous, topic)
    assert not editor_outline.heading(question[1])  # The undo snapshot must stay unchanged.
    text = log[0][1]
    assert isinstance(text, chats.Question) and text.original == "原问题" and text == question[1]
    saved = editor_outline.saved(log)
    assert editor_outline.heading(text) == " · ".join(saved.get("0", []))
    return saved.get("0", [])


def assert_rejected(session, damaged):
    key, = session.done
    session.done[key] = damaged
    assert session.review_issue(damaged)
    assert labels(session, "不能发布的题名") == labels(session) == []


def test_two_variables_fit_navigation(sav):
    s, _, _ = sav
    record = completed(sav, "../oms_scope/pairs_all", dict(method="correlation", targets=["S1", "S2"]))
    zh = "全体学生的焦虑与社会支持相关"
    en = "Anxiety and support in all students"
    assert labels(s, zh) == [zh]
    assert labels(s) == [record["record_ref"]]
    lang.use("en")
    assert labels(s, zh) == [zh] and labels(s, en) == [en]
    assert labels(s) == [record["record_ref"]]


def test_bilingual_summary_after_reword(sav):
    s, _, setup = sav
    record = completed(sav, "english_1", "descriptives", "reliability", "correlation",
                       "correlationspearman", dict(method="ttest", group="gender", targets=["S1", "S2"]))
    assert [step["method"] for step in record["steps"]] == [
        "descriptives", "reliability", "correlation", "correlation", "ttest"]
    assert record["steps"][2]["targets"] == ["S1", "S2", "age"]
    assert record["steps"][3]["kind"] == "spearman"
    assert record["steps"][4]["group"] == "gender"
    topic = "焦虑与支持的描述、信度、相关及性别差异"
    assert labels(s, topic) == [topic]
    lang.use("en")
    assert s.reword(setup)
    current, = s.done.values()
    assert not s.review_issue(current) and len(current["result"]["steps"]) == 5
    assert labels(s, topic) == [topic]
    assert labels(s) == [current["record_ref"]] == [record["record_ref"]]


@pytest.fixture
def multi(sav):
    return completed(sav, "english_2", "anova", "paired", "chisq", "regression")


def test_methods_and_roles(sav, multi):
    s, _, _ = sav
    before = deepcopy(multi)
    anova, paired, chisq, regression = multi["steps"]
    assert anova["group"] == "grade" and anova["targets"] == paired["targets"] == ["S1", "S2"]
    assert chisq["targets"] == ["gender", "grade"]
    assert regression["outcome"] == "S1" and regression["predictors"] == ["S2", "gender", "age"]
    topic = "Anxiety by grade and sources of support"
    assert labels(s) == [multi["record_ref"]]
    assert labels(s, topic) == [topic]
    assert multi == before and not s.review_issue(multi)


@pytest.mark.parametrize("row, topic", [("welch", "男生减女生的 Welch t 检验"), ("pooled", "焦虑的等方差独立样本 t 检验")])
def test_verified_row_only(sav, row, topic):
    s, _, _ = sav
    record = completed(sav, "sav_ttest", dict(method="ttest", targets=["S1"], group="gender", row=row))
    table = record["result"]["steps"][0]["table"]
    assert table["contrasts"][0]["row"] == table["selection_stats"][0][1] == row
    assert labels(s, topic) == [topic] and labels(s) == [record["record_ref"]]
    assert_rejected(s, record | dict(question="猜测配对", request="Welch", titles=["回归"]))
    record["result"]["steps"][0]["table"].pop("selection_stats")
    assert_rejected(s, record)


def test_partial_correlation(sav):
    s, _, setup = sav
    s.link = {"name": "Demo"}
    s.runner = lambda *_: oms("../oms_scope/partial_age")
    selection = dict(mode="adjust", field="", levels=[], limit=0, controls=["age"])
    step = dict(method="correlation", targets=["S1", "S2"], kind="pearson", selection=selection)
    s.run(s.prepare_confirmed("控制年龄以后，焦虑和社会支持还有相关吗？", setup, [step]))
    record, = s.done.values()
    assert record["steps"][0]["selection"] == selection and not s.review_issue(record)
    topic = "控制年龄后的焦虑与社会支持偏相关"
    assert labels(s, topic) == [topic]
    lang.use("en")
    assert labels(s) == [record["record_ref"]]


def test_no_guessing_or_renumbering(sav, multi):
    s, _, _ = sav
    assert labels(s) == [multi["record_ref"]]
    # A damaged step invalidates the record as a whole, including any intact tail.
    missing_table = deepcopy(multi)
    missing_table["result"]["steps"][0]["table"] = None
    assert_rejected(s, missing_table)
    missing_audit = deepcopy(multi)
    missing_audit["result"]["steps"][1].pop("sample_audit")
    assert_rejected(s, missing_audit)
    free = deepcopy(multi)
    free["result"]["steps"][2]["free"] = True
    assert_rejected(s, free)
    unknown = deepcopy(multi)
    unknown["steps"][3]["method"] = "unknown"
    assert_rejected(s, unknown)
    short = deepcopy(multi)
    short["result"]["steps"].pop(0)
    for damaged in (short, {}, multi["result"], multi | {"record_ref": ""}):
        assert_rejected(s, damaged)


def test_bad_batch_and_unknown_kind(sav):
    s, _, _ = sav
    record = completed(sav, "sav_correlationspearman", "correlationspearman")
    assert labels(s) == [record["record_ref"]]
    for field in ("problems", "settings"):
        assert_rejected(s, record | {"result": record["result"] | {field: ["warning"]}})
    record["steps"][0]["kind"] = record["specs"][0]["kind"] = "unknown"
    assert_rejected(s, record)


def test_title_is_a_single_inert_line_without_synthesized_display_names(sav, multi):
    s, _, _ = sav
    multi["_display_specs"] = deepcopy(multi["specs"])
    a, b = multi["_display_specs"][1]["refs"]
    a.scale["name"], b.scale["name"] = "前测\r\n较长的文字*/\x01", "后测"
    ref = multi["record_ref"]
    topic = "Q3 与后测的配对 t 检验"
    assert labels(s, topic) == [topic]
    assert labels(s, "题" * 48) == ["题" * 48]
    for invalid in ("", "题" * 49, "前测\n> /switch", "前测*/", "前测\x01", "执行.", "Q3\u202e",
                    "前测--注释", "样本 325 人", "p = .05", None, 3, ["题名"]):
        assert labels(s, invalid) == [ref]


def test_only_new_intact_records_contribute_in_completion_order(sav, multi):
    s, _, _ = sav
    previous = s.done.copy()
    assert not labels(s, "先前的结果", previous=previous)
    later = completed(sav, "sav_correlationspearman", "correlationspearman")
    assert labels(s, previous=previous) == [later["record_ref"]]
    assert labels(s) == [multi["record_ref"], later["record_ref"]]
    assert labels(s, "两组任务的完整摘要") == ["两组任务的完整摘要"]
    s.hold_analysis()
    assert not labels(s, "失效的题名") and not labels(s)


def test_invalid_record_blocks_the_whole_new_group(sav, multi):
    s, _, _ = sav
    later = completed(sav, "sav_correlationspearman", "correlationspearman")
    later["result"]["steps"].clear()
    assert not s.review_issue(multi) and s.review_issue(later)
    assert not labels(s, "不能只保留第一项") and not labels(s)


def test_mark_uses_turn_identity_and_attach_preserves_dialog(sav, multi):
    s, _, _ = sav
    first = ("我", ["相同问题"])
    second = ("我", ["相同问题"])
    reply = ("StatSide", ["完成"])
    log = [first, reply, second, reply]
    for unavailable in (None, deepcopy(second), reply):
        editor_outline.mark(log, unavailable, s, {}, "不能错挂")
        assert not editor_outline.saved(log)
    editor_outline.mark(log, second, s, {})
    assert type(log[0][1]) is list and isinstance(log[2][1], editor_outline.Section)
    assert editor_outline.saved(log) == {"2": [multi["record_ref"]]}
    assert log[2][1] == ["相同问题"] and not chats.recap(log)
    question = chats.Question(["选哪一组"], "选哪一组", "女生还是男生")
    log = [("我", question), ("AI", ["女生还是男生"])]
    before = chats.recap(log)
    editor_outline.attach(log, 0, ["样本选择"])
    assert not editor_outline.heading(question) and chats.recap(log) == before
    assert editor_outline.heading(log[0][1]) == "样本选择"
    restored = editor_outline.restore({"log": log, "dialog": chats.dialog(log), "outline": editor_outline.saved(log)})
    assert editor_outline.heading(restored[0][1]) == "样本选择"
    assert chats.recap(restored) == before and "女生还是男生" in before
