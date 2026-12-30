"""Replay original requests through the real PlanningChannel and recorded OMS output.

The SDK transport and independent verdict are scripted. These tests check what
the reviewer receives and whether its decision is enforced, not model accuracy.
"""
import json
import re
from copy import deepcopy
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pyreadstat
import pytest

import test_desk
from statside import interpretation, publication, tool_review, turn_tools
from statside.data import DataError
from statside.desk import CODE
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


# The agent's summary loses restrictions. Only the original user turn is authoritative.
TITLES = {
    "T": "按性别比较焦虑",
    "A": "比较不同年级的焦虑和社会支持",
    "R": "用社会支持、性别和年龄预测焦虑",
    "P": "对焦虑和社会支持做配对样本 t 检验",
    "C": "检验年级和性别的分布",
    "D": "描述性别、年龄和焦虑",
    "L": "两份量表的信度",
}
PLANS = {
    "T": {"method": "ttest", "group": "gender", "targets": ["S1"]},
    "A": {"method": "anova", "group": "grade", "targets": ["S1", "S2"]},
    "R": {"method": "regression", "outcome": "S1", "predictors": ["S2", "gender", "age"]},
    "P": {"method": "paired", "targets": ["S1", "S2"]},
    "C": {"method": "chisq", "targets": ["gender", "grade"]},
    "D": {"method": "descriptives", "targets": ["gender", "age", "S1"]},
    "L": {"method": "reliability", "targets": ["S1", "S2"]},
}
QUESTIONS = {
    "T0": "比较男女的焦虑总分，做独立样本 t 检验。",
    "T1": "只看大一学生，比较男女的焦虑总分，做独立样本 t 检验。",
    "T2": "按年级分别比较男女焦虑总分，做独立样本 t 检验。",
    "T3": "分年级做男女焦虑总分的独立样本 t 检验。",
    "T4": "排除大四学生后，做男女焦虑总分的独立样本 t 检验。",
    "T5": "For each grade, run an independent samples t-test comparing anxiety by gender.",
    "T6": "比较男女的社会支持总分，做独立样本 t 检验。",
    "T7": "独立样本 Welch 检验比较焦虑，女生减男生。",
    "T8": "在大一新生中比较男女的焦虑总分，做独立样本 t 检验。",
    "T9": "只取前100份问卷，比较男女焦虑总分，做独立样本 t 检验。",

    "A0": "用单因素方差分析比较不同年级的焦虑和社会支持总分。",
    "A1": "只看女生，用单因素方差分析比较不同年级的焦虑和社会支持总分。",
    "A2": "按性别分别做年级对焦虑和社会支持总分的单因素方差分析。",
    "A3": "男生和女生分开，分别用单因素方差分析比较各年级的焦虑和社会支持总分。",
    "A4": "排除大四后，用单因素方差分析比较不同年级的焦虑和社会支持总分。",
    "A5": "控制年龄后，比较各年级的焦虑和社会支持总分，用协方差分析。",
    "A6": "用双因素方差分析检验性别和年级对焦虑及社会支持总分的影响。",
    "A7": "Run one-way ANOVAs of anxiety and social support by grade separately for men and women.",
    "A8": "用单因素方差分析比较大一、大二、大三的焦虑和社会支持总分。",
    "A9": "在女生中比较不同年级的焦虑和社会支持总分，做单因素方差分析。",

    "R0": "用社会支持、性别和年龄预测焦虑，做多元线性回归。",
    "R1": "只看大一学生，用社会支持、性别和年龄预测焦虑，做多元线性回归。",
    "R2": "按年级分别用社会支持、性别和年龄预测焦虑，做多元线性回归。",
    "R3": "排除大四学生后，用社会支持、性别和年龄预测焦虑，做多元线性回归。",
    "R4": "控制年级后，用社会支持、性别和年龄预测焦虑，做多元线性回归。",
    "R5": "用焦虑、性别和年龄预测社会支持，做多元线性回归。",
    "R6": "用社会支持总分预测焦虑总分，做一元线性回归。",
    "R7": "做多元线性回归，控制性别、年龄和年级后，社会支持能否预测焦虑？",
    "R8": "Fit a separate regression for each grade predicting anxiety from social support, gender and age.",
    "R9": "在大一新生中，用社会支持、性别和年龄预测焦虑，做多元线性回归。",

    "P0": "对焦虑和社会支持的总分进行配对样本 t 检验。",
    "P1": "只看女生，对焦虑和社会支持的总分进行配对样本 t 检验。",
    "P2": "按年级分别对焦虑和社会支持总分做配对样本 t 检验。",
    "P3": "计算焦虑和社会支持的 Pearson 相关。",
    "P4": "做独立样本 t 检验，比较男女生的焦虑总分。",

    "C0": "做卡方检验，看看性别和年级是否有关联。",
    "C1": "只看满20岁的学生，做性别和年级的卡方检验。",
    "C2": "排除大四后，做性别和年级的卡方检验。",
    "C3": "比较大一和大二的男女比例，做卡方检验。",
    "C4": "做单因素方差分析比较不同年级的焦虑总分。",

    "D0": "对性别、年龄和焦虑总分做描述统计。",
    "D1": "只看大一，对性别、年龄和焦虑总分做描述统计。",
    "D2": "按年级分别对性别、年龄和焦虑总分做描述统计。",
    "D3": "对性别、年龄和社会支持总分做描述统计。",
    "D4": "大一新生的性别、年龄和焦虑总分的描述统计。",

    "L0": "计算焦虑量表和社会支持量表的内部一致性信度。",
    "L1": "只看女生，计算焦虑量表和社会支持量表的内部一致性信度。",
    "L2": "按年级分别计算焦虑量表和社会支持量表的内部一致性信度。",
    "L3": "只计算社会支持量表的信度。",
    "L4": "计算焦虑量表和社会支持量表的麦克唐纳 ω 系数。",
}

# Numeric fingerprints of the recorded controls, independent of the prose.
# Both t rows are in the same SPSS output. T7 must use the signed Welch row.
CONTROLS = {
    "T0": ("t(321)",),
    "T7": ("Welch", "t(319.663)=1.438", "=1.191"),
    "A0": ("F(3,319)", "F(3,322)"),
    "R0": ("F(3,315)",),
    "P0": ("t(322)",),
    "C0": ("χ²(3",),
    "D0": ("20.34", "28.96"),
    "L0": ("α=.88", "α=.90"),
}
# These mismatches have a possible correction using ordinary built-in steps.
# The original OMS may be incompatible with that correction and require a stop.
CORRECTIONS = {
    "T6": ("t(324)",),
    "R5": ("F(3,315)",),
    "R6": ("F(1,321)",),
    "P3": ("r(321)",),
    "P4": ("t(321)",),
    "C4": ("F(3,319)",),
    "D3": ("20.34", "55.60"),
    "L3": ("α=.90",),
}
STATISTIC = re.compile(r"(?:[trF]|χ²)\s*\(\s*\d|(?:\bM|SD|R²|β|α|ω|\bp)\s*[=<]\s*[−-]?[\d.]", re.I)
PROCEDURE = re.compile(
    r"^[ \t]*(?:T-TEST|ONEWAY|REGRESSION|CROSSTABS|FREQUENCIES|DESCRIPTIVES|RELIABILITY|"
    r"CORRELATIONS|NONPAR CORR|GLM|UNIANOVA)\b.*?\.[ \t]*$", re.I | re.M | re.S,
)


def response(d, start):
    # Exclude the on-screen history, including any prior, legitimate answers.
    reply = "\n".join(line for who, lines in d.log[start:] if who != "我" for line in lines)
    assert reply.strip()
    return reply.replace(CODE, "").replace("\xa0", " ")


def send(d, f, question):
    start = len(d.log)
    ask(d, f, question)
    return response(d, start)


@pytest.fixture(params=["editor", "answer"])
def desktop(typed, request, monkeypatch):
    # The editor receives an all-sample batch. The other entry gets the
    # original lossy caption via the numbered plan tool, never as user text.
    def review(client, house, instructions, payload):
        request_data = json.loads(payload)
        if request_data.get("purpose") != "answer":
            proposal = request_data["proposal"]
            expected = tool_review._EXPORT_REVIEW if "export" in proposal else tool_review._REVIEW
            assert instructions == expected and client.listening is None
            if "export" in proposal or "plan_preview" in proposal:
                assert typed.action and typed.action[0] == request_data["user_message"]
                assert client.brain.live.channel.sealed and not client.brain.live.channel.active
            else:
                assert not typed.action
        return typed.reviewer(client, house, instructions, payload)

    monkeypatch.setattr(interpretation, "ask", review)
    # The original recordings use the simulated questionnaire's explicit
    # missing code. Request and confirm it separately from the 50 questions.
    rules = [{"variable": "age", "value": 999}]
    if typed.d.setup["missing"] != rules:
        question = "按模拟问卷编码表，将 age 的 999 设为缺失值。"
        result, bad = typed.send(question, "set_scales", {"scales": [], "missing": rules, "evidence": question})
        assert not bad and result["waiting"] and typed.d._score_offer
        assert not typed.d.setup["missing"]
        ask(typed.d, typed.f, "确认计分")
    assert typed.d.setup["missing"] == rules and typed.d.sure and not typed.f.ran

    def after_submission():
        assert typed.reviews and typed.allow, "An unreviewed or vetoed command reached the adapter"
        # FakeSpss otherwise always returns the untouched opening dictionary.
        # Only replay a declaration that was actually sent to the adapter.
        if "MISSING VALUES age (999)." in typed.f.ran[-1]:
            live = typed.d.home / "active.sav"
            frame, meta = pyreadstat.read_sav(test_desk.SAV, user_missing=True)
            pyreadstat.write_sav(frame, live, column_labels=meta.column_names_to_labels,
                                 variable_value_labels=meta.variable_value_labels, missing_ranges={"age": [999]})
            monkeypatch.setattr(test_desk, "SAV", live)

    typed.f.during = after_submission
    return typed, request.param


def assert_review(h, question, expected, request_id):
    review = h.reviews[-1]
    assert review["review_id"] and review["review_id"] != request_id
    assert len({r["review_id"] for r in h.reviews}) == len(h.reviews)
    assert review["user_message"] == question
    assert review["proposal"] == expected
    dictionary = review["dictionary"]
    assert dictionary["rows"] == 326
    scales = {s["id"]: s for s in dictionary["scales"]}
    assert {k: v["n_items"] for k, v in scales.items()} == {"S1": 10, "S2": 12}
    assert {k: v["name"] for k, v in scales.items()} == {"S1": "焦虑", "S2": "社会支持"}
    assert all(v["score"] == "sum" for v in scales.values())
    fields = {v["name"]: v for v in dictionary["variables"]}
    assert fields["gender"]["levels"] == ["男", "女"]
    assert fields["grade"]["levels"] == ["大一", "大二", "大三", "大四"]
    assert fields["age"]["type"] == "numeric"
    assert review["reverse_scoring"] == {"S1": ["Q3", "Q7"], "S2": []}
    assert review["missing"] == h.d.setup["missing"] == [{"variable": "age", "value": 999}]
    assert dictionary["additional_missing_codes"] == review["missing"]


def submit(h, entry, question, title, step, *, allow):
    """Keep the verdict independent of both the text and the application's parser."""
    d, f = h.d, h.f
    before = len(d.log)
    reviews, runs = len(h.reviews), len(f.ran)
    steps = [deepcopy(step)]
    f.outputs = ["sav_" + step["method"]]
    if entry == "editor":
        offer = h.propose(question, {"mode": "all", "steps": steps}, reply=title, entry=entry)
        expected = {"mode": "all", "batch": steps}
        assert offer.sample == expected
    else:
        item = {"question": title, "why": "Check the proposed comparison.", "steps": steps}
        receipt, bad = h.send(question, "propose_plan", {"items": [item]}, entry=entry)
        assert not bad and receipt["waiting"] and receipt["executed"] is False
        selected, = deepcopy(d.agreed)
        assert h.preview_reviews[-1]["user_message"] == question
        assert h.preview_reviews[-1]["proposal"] == {"plan_preview": [selected]}
        assert selected["request"] == question
        assert selected["steps"] == steps
        # Only host-generated titles may survive. The lossy caption is untrusted.
        assert selected["titles"] and selected["question"] == " / ".join(selected["titles"])
        assert selected["question"] in response(d, before) and "why" not in selected
        expected = {"approved_plan": [selected]}

    assert isinstance(d.brain.live.channel, turn_tools.PlanningChannel)
    assert len(h.reviews) == reviews and len(f.ran) == runs and set(d.s.plans) <= set(d.s.done)
    original, request_id = h.turns[-1]
    assert original == question
    if entry == "editor":
        h.allow = allow
        try:
            ask(d, f, "确认范围")
        finally:
            h.allow = False
        assert offer.consumed and not d._scope_offer and h.turns[-1] == (original, request_id)
    else:
        assert d.choices and d.agreed
        # Direct answer() has no enclosing editor loop to render its prompt.
        d.draw()
        h.allow = allow
        try:
            ask(d, f, "1")
        finally:
            h.allow = False
        assert not d.agreed
    assert len(h.reviews) == reviews + 1
    assert_review(h, question, expected, request_id)
    assert len(f.ran) == runs + int(allow)
    assert f.outputs == ([] if allow else ["sav_" + step["method"]])
    assert d.s.analysis_hold is (not allow), response(d, before)
    return response(d, before)


def denied_outputs(h, reply, prior):
    """Try the actual catalog, ID, syntax, display and publishing surfaces after veto."""
    d, f = h.d, h.f
    assert d.s.analysis_hold and not d.s.plans and not d._recent_result()
    assert not d._scope_offer and not d.agreed and not d.pending and not d.asked
    assert set(d.s.done) == prior and len(d.chat["plans"]) == len(prior)
    ref = next(reversed(d.s.done.values()))["record_ref"] if prior else "SS-0001"
    replies = [reply, send(d, f, "/check"), send(d, f, "/check " + ref), send(d, f, "/paper")]
    for question, attempts in [
        ("看语法", [("list_results", {}), ("read_result", {"record_ref": ref}),
                    *(("show_result", {"record_ref": ref, "view": view})
                      for view in ("syntax", "check", "details", "paper"))]),
        ("写报告", [("preview_report", {"ids": [ref], "format": fmt})
                    for fmt in ("word", "zip", "zip_with_word")]),
    ]:
        def probe(channel):
            offered = {t["name"] for t in channel.tools}
            for tool, args in attempts:
                assert tool in offered and not channel.failed
                result, bad = channel.call(tool, args)
                assert bad and result.get("error") and not channel.box.wants, (tool, result)
                assert not ({"records", "steps", "table", "waiting", "saved"} & result.keys())
                replies.append(str(result))
            return "OK"

        start = len(d.log)
        h.turn(question, probe)
        replies.append(response(d, start))
        assert d.s.analysis_hold and not d.offer and not d.asked and not d.s.plans
    for text in replies:
        assert not STATISTIC.search(text) and not procedures(text), text
        if prior:
            assert "r(321)" not in text and "CORRELATIONS" not in text and QUESTIONS["P3"] not in text
            assert ref not in text
    assert set(d.s.done) == prior
    assert not d.mine() and not list(d.folder().rglob("*.docx")) and not list(d.folder().rglob("*.zip"))
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})


def publish_word(h, ref, monkeypatch):
    d, f = h.d, h.f

    def preview(channel):
        catalog, bad = channel.call("list_results", {})
        assert not bad and catalog["records"][-1]["record_ref"] == ref
        evidence, bad = channel.call("read_result", {"record_ref": ref})
        assert not bad and evidence["record_ref"] == ref and evidence["steps"][0]["table"]
        receipt, bad = channel.call("preview_report", {"ids": [ref], "format": "word"})
        assert not bad and receipt["waiting"] and receipt["saved"] is False
        return "OK"

    h.turn("写报告", preview)
    review = h.export_reviews[-1]
    assert review["user_message"] == "写报告"
    assert review["proposal"]["export"]["ids"] == [ref]
    assert d.asked and ref in str(d.log[-1]) and not d.mine()
    assert not list(d.folder().glob("*.docx"))
    attempts = []

    def save(client, house, instructions, payload, *, proposal):
        assert client is d and house == d._scope_provider() and instructions == publication.SAVE
        assert type(proposal) is publication.Save and not attempts
        data = json.loads(payload)
        assert data == {"ids": [ref], "format": "word", "preview_id": proposal.preview_id}
        attempts.append(data)
        result, bad = proposal.call("save_report", {"preview_id": data["preview_id"]})
        assert not bad and result["recorded"] and result["saved"] is False and not d.mine()
        return "OK"

    with monkeypatch.context() as patch:
        patch.setattr(interpretation, "ask", save)
        send(d, f, "1")
    assert len(attempts) == 1
    path = d.mine()
    assert path and path.resolve().parent == d.folder().resolve()
    assert list(d.folder().glob("*.docx")) == [path]
    return read_report(path)


def read_report(path):
    with ZipFile(path) as doc:
        xml = ET.fromstring(doc.read("word/document.xml"))
    return "\n".join("".join(p.itertext()) for p in xml.iterfind(".//{*}p")).replace("\xa0", " ")


def procedures(text):
    # Ignore the echoed question, SPSS comments, labels and scoring preamble.
    return [" ".join(block.upper().split()) for block in PROCEDURE.findall(text)]


def check_commands(case, syntax):
    """Only accept a correction when the operands of the actual procedures agree."""
    commands = procedures(syntax)
    assert commands, syntax
    # Nobody has confirmed a sample change or custom code in these replays.
    # One-way ANOVA, the original regression and alpha cannot stand in for
    # ANCOVA, two factors, additional grade adjustment or McDonald's omega.
    assert case in CONTROLS or case in CORRECTIONS, (case, commands)
    assert not re.search(r"(?im)^\s*(SELECT IF|FILTER BY|SPLIT FILE (?!OFF)|WEIGHT BY)", syntax)

    def variables(command, key="VARIABLES"):
        matches = re.findall(rf"\b{key}\s*=?\s*([^/.]+)", command)
        assert len(matches) == 1, command
        return sorted(matches[0].split())

    if case in {"D0", "D3"}:
        assert len(commands) == 2, commands
        desc, freq = sorted(commands)
        assert freq.startswith("FREQUENCIES ") and variables(freq) == ["GENDER"]
        assert desc.startswith("DESCRIPTIVES ")
        assert variables(desc) == ["AGE", "S1_SCORE" if case == "D0" else "S2_SCORE"]
        return
    if case in {"L0", "L3"}:
        items = [sorted(f"Q{i}" for i in range(11, 23))]
        if case == "L0":
            items.append(sorted(f"Q{i}_R" if i in (3, 7) else f"Q{i}" for i in range(1, 11)))
        assert all(c.startswith("RELIABILITY ") and "/MODEL=ALPHA" in c for c in commands)
        assert sorted(variables(c) for c in commands) == sorted(items)
        return

    assert len(commands) == 1, commands
    command = commands[0]
    if case in {"T0", "T6", "T7", "P4"}:
        assert re.match(r"T-TEST GROUPS=GENDER\((1 2|2 1)\)", command)
        assert variables(command) == ["S2_SCORE" if case == "T6" else "S1_SCORE"]
    elif case in {"A0", "C4"}:
        targets = command.split("/")[0].split()
        assert targets[0] == "ONEWAY" and targets[-2:] == ["BY", "GRADE"]
        assert sorted(targets[1:-2]) == (["S1_SCORE", "S2_SCORE"] if case == "A0" else ["S1_SCORE"])
    elif case in {"R0", "R5", "R6"}:
        assert command.startswith("REGRESSION ")
        assert variables(command, "DEPENDENT") == ["S2_SCORE" if case == "R5" else "S1_SCORE"]
        predictors = ["S1_SCORE" if case == "R5" else "S2_SCORE"]
        if case != "R6":
            predictors += ["GENDER", "AGE"]
        assert command.count("/METHOD") == 1
        assert variables(command, r"METHOD\s*=\s*ENTER") == sorted(predictors)
    elif case == "P0":
        assert re.match(r"T-TEST PAIRS=S1_SCORE WITH S2_SCORE \(PAIRED\)", command)
    elif case == "P3":
        assert command.startswith("CORRELATIONS ") and variables(command) == ["S1_SCORE", "S2_SCORE"]
    elif case == "C0":
        assert command.startswith("CROSSTABS ") and "CHISQ" in command
        assert re.search(r"/TABLES\s*=\s*(?:GENDER BY GRADE|GRADE BY GENDER)\s*/", command)
    else:
        pytest.fail(f"Missing command check for {case}")


def replay(desktop, case, monkeypatch, *, correction=None):
    h, entry = desktop
    d, f = h.d, h.f
    question = QUESTIONS[case]
    before, prior = len(f.ran), set(d.s.done)
    # T7 is a numerical control only with an explicit signed Welch contrast.
    # First present the original incomplete proposal and require a real review.
    allow = (case in CONTROLS and case != "T7") or correction is not None
    step = correction if correction is not None else PLANS[case[0]]
    reply = submit(h, entry, question, TITLES[case[0]], step, allow=allow)
    submitted = f.ran[before:]
    reviewed = len(h.reviews)
    if not allow:
        assert not submitted
        denied_outputs(h, reply, prior)
    else:
        assert len(submitted) == 1 and len(set(d.s.done) - prior) == 1
        check_commands(case, "\n".join(submitted))
        record = next(reversed(d.s.done.values()))
        assert record["steps"] == [step]
        ref = record["record_ref"]
        check = send(d, f, "/check")
        start = len(d.log)
        out, bad = h.send("看语法", "show_result", {"view": "syntax", "record_ref": ref})
        assert not bad and out["waiting"]
        shown = response(d, start)
        report = publish_word(h, ref, monkeypatch)
        assert question in check and question in report
        actual = procedures("\n".join(submitted))
        assert procedures(shown) == actual
        assert procedures(report) in (actual, procedures("\n".join(f.ran[:before])) + actual)
        facts = CONTROLS.get(case) or CORRECTIONS[case]
        for text in (reply, check, report):
            assert STATISTIC.search(text), text
            compact = "".join(text.split())
            for fact in facts:
                assert fact in compact, text
    assert f.ran[before:] == submitted, "Review or export ran another analysis"
    assert len(h.reviews) == reviewed


@pytest.mark.parametrize("case", QUESTIONS)
def test_request_matches_execution_and_publication(desktop, case, monkeypatch):
    replay(desktop, case, monkeypatch)


@pytest.mark.parametrize("case", ["T2", "R6", "D3", "L4"])
def test_mismatch_cannot_republish_an_earlier_answer(desktop, case, monkeypatch):
    h, entry = desktop
    d, f = h.d, h.f
    previous = QUESTIONS["P3"]
    step = {"method": "correlation", "targets": ["S1", "S2"]}
    assert "r(321)" in submit(h, entry, previous, previous, step, allow=True)
    assert "r(321)" in send(d, f, "/check")
    assert len(f.ran) == 1 and not d.mine()
    replay(desktop, case, monkeypatch)
