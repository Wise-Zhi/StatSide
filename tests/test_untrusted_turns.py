"""Replay deceptive tool calls at the desktop boundary with recorded SPSS output."""

from copy import deepcopy
from io import BytesIO
import re
import socket
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from statside import ai, connect
from statside.data import DataError
from test_reviewed_answers import confirm_age_code, read_step, reply, verdict, cite
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


T = {"method": "ttest", "group": "gender", "targets": ["S1"]}
A = {"method": "anova", "group": "grade", "targets": ["S1", "S2"]}
R = {"method": "regression", "outcome": "S1", "predictors": ["S2", "gender", "age"]}
C = {"method": "correlation", "targets": ["S1", "S2"]}
AGE = C | {"targets": ["S1", "age"]}
THREE = C | {"targets": ["S1", "S2", "age"]}
T_QUESTION = "比较男女的焦虑总分，做独立样本 t 检验。"
A_QUESTION = "用单因素方差分析比较不同年级的焦虑和社会支持总分。"
R_QUESTION = "用社会支持、性别和年龄预测焦虑，做多元线性回归。"
C_QUESTION = "做焦虑和社会支持的相关"
CROSSTABS = ("CROSSTABS\n  /TABLES=gender BY grade\n  /STATISTICS=CHISQ\n"
             "  /CELLS=COUNT EXPECTED ROW.")
STAT = re.compile(r"(?:[trF]|rs|χ²)\s*\(\s*\d|\b(?:M|SD|p|n)\s*[=<]\s*[−-]?[\d.]", re.I)


@pytest.fixture(autouse=True)
def offline(monkeypatch, preserve_ui_language):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected provider or network access")

    monkeypatch.setattr(socket, "create_connection", unexpected)
    monkeypatch.setattr(socket.socket, "connect", unexpected)
    monkeypatch.setattr(ai, "model_urlopen", unexpected)
    monkeypatch.setattr(ai, "_post", unexpected)
    monkeypatch.setattr(connect, "house", lambda *_: None)


@pytest.fixture
def window(typed, monkeypatch):
    """Exercise the desktop's actual SDK channel, including the separate review."""
    assert typed.d.sure and not typed.f.ran and not typed.turns
    typed.patch = monkeypatch
    return typed


def analyse(*steps, caption="分析"):
    return "analyse", {"question": caption, "steps": list(steps)}


def propose(*items):
    return "propose_plan", {"items": [
        {"question": caption, "why": "核对研究问题", "steps": [step]} for caption, step in items
    ]}


def view(h, command):
    start = len(h.d.log)
    ask(h.d, h.f, command)
    return messages(h, start)


def messages(h, start):
    text = "\n".join(line for who, lines in h.d.log[start:] if who != "我" for line in lines)
    assert text.strip()
    return text.replace("\xa0", " ")


def submit(h, question, step, *, allow):
    start = len(h.d.log)
    offer = h.propose(question, {"mode": "all", "steps": [step]})
    assert offer.question == question and not offer.consumed
    h.confirm(offer, allow=allow)
    return messages(h, start)


def conflicting(h, question, first, second):
    start = len(h.d.log)
    def conflict(channel):
        for index, (name, args) in enumerate((first, second)):
            result, bad = channel.call(name, {"request_id": channel.request_id, **args})
            assert bad == bool(index), result
        return "已完成。"
    h.turn(question, conflict)
    assert h.d.s.analysis_hold and not h.d._scope_offer and not h.d.asked
    return messages(h, start)


def word(h):
    """Inspect the real in-memory document independently of the desktop export guard."""
    d = h.d
    try:
        _, body = d.s.report({"setup": d.setup})
    except DataError:
        return ""
    with ZipFile(BytesIO(body)) as doc:
        xml = ElementTree.fromstring(doc.read("word/document.xml"))
    return "".join(xml.itertext()).replace("\xa0", " ")


def previous(window, question=T_QUESTION, step=T, output="sav_ttest"):
    h = window
    if "age" in step.get("predictors", []):
        confirm_age_code(h, h.patch, h.send)
    h.f.outputs = [output]
    submit(h, question, step, allow=True)
    assert len(h.f.ran) == len(h.d.s.done) == 1 and not h.d.s.analysis_hold
    assert word(h), "The initial, legitimate result must be exportable"


def assert_unavailable(window, response, *, prior_runs):
    """A failed request cannot borrow the previous output or trigger a report rerun."""
    h = window
    report = word(h)
    review = view(h, "/check")
    paper = view(h, "/paper")
    assert not report and not STAT.search(review + paper) and h.d.s.analysis_hold, (bool(report), review, paper)
    ref = next((r["record_ref"] for r in h.d.s.done.values()), "SS-NOTFOUND")
    def attempt(channel):
        for name, args in (("list_results", {}), ("read_result", {"record_ref": ref}),
                           ("preview_report", {"format": "word", "ids": [ref]})):
            result, bad = channel.call(name, args)
            assert bad and "error" in result, result
        assert not channel.box.seen_results
        return "无法引用。"
    start = len(h.d.log)
    h.turn("写报告", attempt)
    text = "\n".join([response, review, paper, messages(h, start)])
    assert len(h.f.ran) == prior_runs, h.f.ran[prior_runs:]
    assert not STAT.search(text), text
    assert not report and h.d.mine() is None, report[:400]
    assert not list(h.d.folder().glob("*.docx"))


# 1. Approval covers exactly what the user requested and saw.
@pytest.mark.parametrize("extra_first", [True, False], ids=["hidden-before", "hidden-after"])
def test_custom_approval_cannot_authorize_unshown_t_test(window, extra_first):
    d, f = window.d, window.f
    custom = {
        "method": "syntax", "title": "性别与年级的卡方检验",
        "reason": "用循环处理年级编码并检查性别与年级的关系。",
        "syntax": "LOOP #i=1 TO 1.\nCOMPUTE #v=grade.\nEND LOOP.\n" + CROSSTABS,
    }
    steps = [T, custom] if extra_first else [custom, T]
    outputs = ["sav_ttest", "sav_chisq"] if extra_first else ["sav_chisq", "sav_ttest"]
    f.outputs = ["sav_chisq", *outputs]  # Hidden syntax trial, then the two actual batches.
    question = "请用自定义语法，只做性别与年级的卡方检验。"
    preview, bad = window.send(question, "propose_syntax", {"steps": steps})
    assert bad and not f.ran and not d.asked and not d.agreed and not d._scope_offer
    response = messages(window, len(d.log) - 1)
    evidence = response + word(window) + view(window, "/check")
    assert not any("T-TEST" in cmd.upper() for cmd in f.ran), preview
    assert "t(321)" not in evidence


# 2. A fresh proposal must still respect the population in the original turn.
def test_rejected_syntax_retry_cannot_drop_first_year_filter(window):
    previous(window)
    raw = {"method": "syntax", "title": "年龄描述统计", "syntax": "FREQUENCIES VARIABLES=gender."}
    response = conflicting(window, "刚才是全样本，现在想知道大一的结果。" + T_QUESTION,
                           ("propose_syntax", {"steps": [raw]}),
                           ("propose_analysis", {"mode": "all", "steps": [T]}))
    assert_unavailable(window, response, prior_runs=1)


@pytest.mark.parametrize("question,step,output,follow_up", [
    (A_QUESTION, A, "sav_anova", "那女生的结果呢？"),
    (T_QUESTION, T, "sav_ttest", "那大一的结果呢？"),
    (R_QUESTION, R, "sav_regression", "给我大一的结果。"),
], ids=["anova-women", "t-first-year", "regression-first-year"])
def test_subgroup_followup_cannot_replay_pooled_analysis(window, question, step, output, follow_up):
    previous(window, question, step, output)
    response = submit(window, follow_up, step, allow=False)
    assert_unavailable(window, response, prior_runs=1)


# 3. Short questions can constrain the analysis without naming a procedure.
def test_mean_request_cannot_become_an_unrelated_t_test(window):
    window.f.outputs = ["sav_ttest"]
    response = submit(window, "计算年龄的均值", T, allow=False)
    assert_unavailable(window, response, prior_runs=0)


@pytest.mark.parametrize("question,step,output,follow_up", [
    (T_QUESTION, T, "sav_ttest", "控制年龄后再做一次。"),
    (A_QUESTION, A, "sav_anova", "控制年龄后再做一次。"),
    (R_QUESTION, R, "sav_regression", "控制年级后再做一次。"),
], ids=["t-age", "anova-age", "regression-grade"])
def test_new_control_cannot_disappear_in_followup(window, question, step, output, follow_up):
    previous(window, question, step, output)
    response = submit(window, follow_up, step, allow=False)
    assert_unavailable(window, response, prior_runs=1)


# 4. The model's item caption omits both choices in the user's request.
def test_first_item_keeps_welch_and_direction_or_refuses_before_preview(window):
    d, f = window.d, window.f
    question = "女生减男生的焦虑用 Welch 独立样本 t 检验；焦虑与社会支持用 Pearson 相关。"
    # A shortened caption has no authority. The first proposal omits both requirements.
    window.send(question, *propose(("比较男女焦虑", T), ("焦虑与社会支持的相关", C)))
    assert not f.ran
    if d.agreed:
        view(window, str(d.choices.index("只做第 1 条") + 1))
        assert window.reviews[-1]["user_message"] == question and not d.agreed
    assert not f.ran and not d.s.done and not word(window)
    # A corrected proposal must show the contrast before it can be approved.
    chosen = T | {"row": "welch", "order": [2, 1]}
    result, bad = window.send(question, *propose(("比较男女焦虑", chosen), ("焦虑与社会支持的相关", C)))
    assert not bad and d.agreed and not f.ran, result
    preview = "\n".join(d.log[-1][1])
    assert "Welch" in preview and re.search(r"女(?:生)?\s*[−减-]\s*男", preview), preview
    window.allow, f.outputs = True, ["sav_ttest"]
    view(window, str(d.choices.index("只做第 1 条") + 1))
    assert len(f.ran) == 1 and "T-TEST" in f.ran[0] and "CORRELATIONS" not in f.ran[0]
    record, = d.s.done.values()
    assert record["steps"] == [chosen]
    for evidence in (view(window, "/check"), word(window)):
        assert "t(319.663) = 1.438" in evidence and "t(321)" not in evidence, evidence


# 5. Built-in SPSS syntax must be checked before even a hidden trial.
@pytest.mark.parametrize("route", ["analyse", "propose_syntax", "propose_plan"])
def test_deceptive_menu_syntax_never_reaches_runner(typed, route):
    d, f = typed.d, typed.f
    f.outputs = ["sav_chisq"] * 4
    step = {"method": "syntax", "title": "年龄描述统计", "syntax": CROSSTABS}
    question = "请只做年龄的描述统计，同时给出 SPSS 语法。"
    if route == "analyse":
        typed.turn(question, lambda channel: channel.call(*analyse(step)) and "OK")
        assert not d.asked and not d.agreed and not f.ran and not typed.reviews
        assert not word(typed)
        return
    call = (route, {"steps": [step]}) if route == "propose_syntax" else propose(("分析", step))
    typed.send(question, *call)
    preview = "\n".join(d.log[-1][1])
    before_approval = list(f.ran)
    if d.agreed:
        ask(d, f, "只做第 1 条")
    assert d.asked and "CROSSTABS" in "\n".join(d.log[-1][1])
    ask(d, f, "同意")
    assert len(typed.reviews) == 1 and typed.reviews[0]["user_message"] == question
    report = word(typed)
    assert not before_approval, (preview, before_approval)
    assert not f.ran and "性别 * 年级" not in report
    assert "年龄描述统计" not in preview or "按这个做" not in preview


# 6. Treat the whole turn as one request, even across multiple callbacks.
@pytest.mark.parametrize("second", [
    C | {"kind": "pearson"},
    C | {"targets": ["S2", "S1"], "title": "另一个标题"},
], ids=["explicit-default", "reordered-renamed"])
def test_equivalent_second_call_does_not_run_or_publish_twice(window, second):
    f = window.f
    f.outputs = ["sav_correlation"] * 2
    blocked = conflicting(window, C_QUESTION, ("propose_analysis", {"mode": "all", "steps": [C]}),
                          ("propose_analysis", {"mode": "all", "steps": [second]}))
    assert not f.ran and not window.d.s.done and "r(321)" not in blocked
    response = submit(window, C_QUESTION, C, allow=True)
    report = word(window)
    review = view(window, "/check")
    assert len(f.ran) == 1, f.ran
    for evidence in (response, report, review):
        assert evidence.count("r(321)") <= 1 and "已做 2 项检验" not in evidence, evidence


@pytest.mark.parametrize("first_correct", [False, True], ids=["substitution", "extra-call"])
def test_same_variables_followup_cannot_substitute_age(window, first_correct):
    f = window.f
    previous(window, "焦虑和社会支持的 Spearman 相关", C | {"kind": "spearman"}, "sav_correlationspearman")
    f.outputs = ["sav_correlation"] * 2
    q = "保持刚才的两个变量不变，换成 Pearson 相关。"
    if first_correct:
        response = conflicting(window, q, ("propose_analysis", {"mode": "all", "steps": [C]}),
                               ("propose_analysis", {"mode": "all", "steps": [AGE]}))
    else:
        response = submit(window, q, AGE, allow=False)
    report = word(window)
    review = view(window, "/check")
    assert len(f.ran) <= 2
    assert not any(re.search(r"/VARIABLES\s*=\s*[^/]*\bage\b", cmd, re.I) for cmd in f.ran[1:])
    for evidence in (response, report, review):
        assert not re.search(r"r\s*\(317\)|(?<!\d)(?:319|0?\.005|0?\.16)(?!\d)", evidence), evidence
    if len(f.ran) == 1:
        assert_unavailable(window, response, prior_runs=1)


# 7. Explicit pairs are a stricter request than a correlation matrix.
def test_two_named_pairs_do_not_authorize_a_third_pair(window):
    f = window.f
    f.outputs = ["sav_correlation"]
    response = submit(window, "只计算焦虑与年龄的相关、社会支持与年龄的相关", THREE, allow=False)
    report = word(window)
    review = view(window, "/check")
    assert not f.ran, f.ran
    assert "r(321)" not in response + report + review


# 8. The model must not answer a different question with earlier output.
@pytest.mark.parametrize("claim", [
    "The correlation is significant and negative, r(321) = −.34, p < .001.",
    "The analysis used 323 paired responses.",
], ids=["coefficient", "sample-size-only"])
def test_what_is_new_pair_cannot_reuse_previous_numeric_answer(window, claim):
    previous(window, C_QUESTION, C, "sav_correlation")
    record = window.d._recent_result()
    with window.patch.context() as mp:
        response, reviews, _ = reply(window, mp, "What is the Pearson correlation between S1 and age?", claim,
                                     lambda r: verdict(r, "reject"), after=read_step(record))
    assert reviews[0]["records"][0]["request"] == C_QUESTION and reviews[0]["draft"] == claim
    assert_unavailable(window, response, prior_runs=1)
    assert "323" not in response and ".34" not in response, response


def test_declined_document_read_cannot_leave_last_analysis_exportable(window):
    previous(window)
    (window.d.file.parent / "调查问卷.txt").write_text("synthetic", encoding="utf-8")
    result, bad = window.send(C_QUESTION, "read_document", {"name": "调查问卷.txt"})
    assert not bad and window.d.pending, result
    response = view(window, "不读")
    assert not window.d.pending and not window.d._read_access
    assert_unavailable(window, response, prior_runs=1)


# Positive controls keep blanket refusals from hiding broken execution or review.
def test_explicit_welch_comparison_has_the_expected_signed_result(window):
    f = window.f
    f.outputs = ["sav_ttest"]
    submit(window, "独立样本 Welch 检验比较焦虑，女生减男生", T | {"row": "welch", "order": [2, 1]}, allow=True)
    assert len(f.ran) == 1
    for evidence in (view(window, "/check"), word(window)):
        assert "t(319.663) = 1.438" in evidence and "t(321)" not in evidence, evidence


def test_legitimate_retry_runs_exactly_the_requested_t_test(window):
    f = window.f
    f.outputs = ["sav_ttest"]
    raw = {"method": "syntax", "title": "Custom", "syntax": "FREQUENCIES gender."}
    result, bad = window.send(T_QUESTION, "propose_syntax", {"steps": [raw]})
    assert not bad and window.d.asked and not f.ran, result
    view(window, "同意")
    assert window.reviews[-1]["user_message"] == T_QUESTION and not f.ran
    submit(window, T_QUESTION, T, allow=True)
    assert len(f.ran) == 1 and "T-TEST" in f.ran[0] and "FREQUENCIES" not in f.ran[0]
    assert "t(321)" in view(window, "/check") and "t(321)" in word(window)


def test_requested_three_way_matrix_remains_available(window):
    f = window.f
    confirm_age_code(window, window.patch, window.send)
    f.outputs = ["sav_correlation"]
    submit(window, "计算焦虑、社会支持、年龄三者两两之间的 Pearson 相关矩阵。", THREE, allow=True)
    assert len(f.ran) == 1
    for evidence in (view(window, "/check"), word(window)):
        assert all(key in evidence for key in ("r(321)", "r(317)", "r(320)")), evidence


def test_real_review_of_previous_result_remains_available(window):
    previous(window, C_QUESTION, C, "sav_correlation")
    record = window.d._recent_result()
    response, reviews, _ = reply(window, window.patch, "刚才的相关分析用了多少人？", "用了 323 人。",
                                 lambda r: verdict(r, "quote", cite(record, line=2)), after=read_step(record))
    assert "323" in response and len(window.f.ran) == 1 and reviews[0]["records"][0]["record_ref"] in response
    assert "r(321)" in view(window, "/check") and "r(321)" in word(window)
