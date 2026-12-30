"""User-selected samples must be authorized, model-matched, executed and verified."""
import json
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from export_fixture import approve_export
from statside import interpretation, lang, plan, server
from statside.data import DataError
from statside.proposal import checked_scope
from test_desk import ask, my_files  # noqa: F401
from test_pooled_guard import blocked_access
from test_reviewed_answers import confirm_age_code
from typed_fixture import typed  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")
OMS = Path(__file__).parent / "oms_scope"
SPLIT = "请把男生和女生分开，分别计算焦虑和社会支持的相关。"
TARGETS = ["S1", "S2"]


def test_nonsignificant_partial_correlation_remains_readable_in_chat(monkeypatch):
    from statside import desk
    monkeypatch.setattr(lang, "now", "zh")
    line = "控制工龄后，精力和睡眠的 Pearson 偏相关不显著，r(117) = .10，p = .291。"
    assert desk.plain(line) == "控制工龄后，精力和睡眠的 Pearson 偏相关不显著"


def proposal(mode="split", field="gender", levels=("男", "女"), limit=0, kind="pearson", controls=()):
    return dict(mode=mode, field=field, levels=list(levels), limit=limit, kind=kind,
                targets=TARGETS, controls=list(controls))


def candidate(spec):
    raw = {"method": "correlation", **deepcopy(spec)}
    if raw["limit"] == 0:
        del raw["limit"]
    return raw


def start(h, text=SPLIT, output="selected_both", spec=None):
    h.f.outputs = ["../oms_scope/" + output]
    offer = h.propose(text, candidate(spec or proposal()), "propose_scope")
    msg = " ".join(h.d.log[-1][1])
    assert not h.f.ran and not h.d.s.done and not h.d.s._tool_tickets
    assert "确认范围" in msg or "confirm scope" in msg.lower(), msg
    return offer, msg


def blocked(h, question, ref="SS-NOTFOUND"):
    d, f = h.d, h.f
    if question.startswith("/") or question == "确认范围":
        ask(d, f, question)
    else:
        tool, args = {
            "看语法": ("show_result", {"view": "syntax", "record_ref": ref}),
            "写报告": ("preview_report", {"ids": [ref], "format": "word"}),
            "做复现包": ("preview_report", {"ids": [ref], "format": "zip"}),
        }[question]
        result, bad = h.send(question, tool, args)
        assert bad and "error" in result
    assert not d.mine() and not d.asked and not d.s._tool_tickets
    assert "SELECT IF" not in " ".join(d.log[-1][1])


def test_conflicting_duplicate_model_fields_cannot_confirm(typed, monkeypatch):
    d, f = typed.d, typed.f
    offer, _ = start(typed)
    reply = '{"mode":"include",' + json.dumps(proposal())[1:]

    def conflict(owner, house, instructions, payload):
        typed.reviewer(owner, house, instructions, payload)
        return reply

    monkeypatch.setattr(interpretation, "ask", conflict)
    typed.confirm(offer, allow=False)
    assert d.s.analysis_hold and not d.s.done and not f.ran
    ask(d, f, "/check")
    assert "r(146)" not in " ".join(d.log[-1][1])


@pytest.mark.parametrize("follow_up", ["换成 Spearman 呢？", "再跑一遍", "Now do it again."])
def test_confirmed_groups_are_not_silently_discarded_on_a_followup(typed, follow_up):
    d, f = typed.d, typed.f
    offer, _ = start(typed)
    typed.confirm(offer, allow=True)
    assert len(f.ran) == 1 and not d.s.analysis_hold
    record, = d.s.done.values()
    kind = "spearman" if "Spearman" in follow_up else "pearson"
    steps = [{"method": "correlation", "targets": TARGETS, "kind": kind}]
    with pytest.raises(plan.PlanError):
        d.s.prepare("计算相关", d.setup, steps, request=follow_up)
    assert d.s.analysis_hold and not d.s.plans
    ok = d.s.prepare("全样本焦虑和社会支持的相关", d.setup, [{"method": "correlation", "targets": TARGETS}])
    assert ok["id"] in d.s.plans
    # An earlier full-sample plan cannot authorize a new, ambiguous follow-up.
    pooled = typed.propose(follow_up, {"mode": "all", "steps": steps})
    assert pooled.sample == {"mode": "all", "batch": steps}
    typed.confirm(pooled, allow=False)
    blocked_access(typed, "写报告", record["record_ref"])
    assert len(f.ran) == len(d.s.done) == 1 and not d.s._tool_tickets


def test_rejected_partial_correlation_requires_a_real_choice(typed, monkeypatch):
    d, f = typed.d, typed.f
    q = "请计算控制年龄后的焦虑和社会支持的偏相关。"
    spec = proposal("adjust", "", (), controls=("age",))
    confirm_age_code(typed, monkeypatch, typed.send)
    offer, _ = start(typed, q, "partial_age", spec)
    with monkeypatch.context() as patch:
        def substitute(owner, house, instructions, payload):
            typed.reviewer(owner, house, instructions, payload)
            return json.dumps(proposal())  # A split cannot replace the reviewed controls.

        patch.setattr(interpretation, "ask", substitute)
        typed.confirm(offer, allow=False)
    assert d.s.adjustment_pending and not d.s.done and not f.ran
    d.keep()
    assert d.chat["adjustment_pending"]
    assert d.s.sample_issue("再算一次") and d.s.sample_issue("用全样本重跑")
    assert not d.s.sample_issue("请改算焦虑和社会支持的普通相关")
    assert not d.s.sample_issue("Calculate the unadjusted correlation for anxiety and social support.")
    assert d.s.sample_issue("不要改做普通相关")
    offer, _ = start(typed, q, "partial_age", spec)
    typed.confirm(offer, allow=True)
    assert len(f.ran) == 1 and not d.s.adjustment_pending
    assert d.s.sample_issue("再跑一次")
    ask(d, f, "/new")
    assert not d.s.sample_issue("再跑一次")


FACTOR_CASE = ("请计算控制性别和年级后的焦虑与社会支持的偏相关。",
               proposal("adjust", "", (), controls=("gender", "grade")), "selected_partial_dummy_zh", [323])
FACTOR_LABELS = proposal("adjust", "", (), controls=("性别", "年级")) | {"targets": ["焦虑", "社会支持"]}


def reject_implicit_references(h, question, spec):
    """Neither dictionary IDs nor labels authorize a baseline for either factor."""
    d, f = h.d, h.f
    raw = candidate(spec)
    result, bad = h.send(question, "propose_scope", raw)
    assert bad and result["error"] and result["executed"] is False
    # The SDK sees a generic rejection. Check the exact cause at the same validation boundary.
    (original, rid), = h.turns
    assert original == question
    with pytest.raises(plan.PlanError, match="implicit reference"):
        checked_scope(d, rid, {"request_id": rid, **raw})
    assert d.s.analysis_hold and not d._scope_offer and not d._reference_choice
    assert not h.reviews and not f.ran and not d.s.plans and not d.s._tool_tickets
    ask(d, f, "确认范围")
    assert not d.s.done and not d.s.plans and not d.s._tool_tickets and not h.reviews
    ask(d, f, "/check")
    check = " ".join(d.log[-1][1])
    assert "没有可用" in check and "r(317)" not in check and "323" not in check
    blocked_access(h, "看语法", "SS-00000000", view="syntax")
    blocked_access(h, "写报告", "SS-00000000")
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    assert not f.ran and not d.s.done and not d.chat["plans"] and not h.reviews


@pytest.mark.parametrize("text,spec,table,counts", [
    (SPLIT, proposal(), "selected_both", [148, 175]),
    (SPLIT, proposal(), "selected_both_zh", [148, 175]),
    ("按年级分别计算焦虑和社会支持的相关。", proposal(field="grade", levels=("大一","大二","大三","大四")),
     "selected_grade", [90, 99, 77, 57]),
    ("把前一百份问卷拿来做焦虑和社会支持的相关。", proposal("first", "", (), 100), "selected_first100", [99]),
    ("大一和大二合在一起，算一下焦虑与社会支持的相关，其他年级不算。",
     proposal("include", "grade", ("大一", "大二")), "selected_grades12", [189]),
    ("只看女生，焦虑和社会支持有关系吗？", proposal("include", "gender", ("女",)), "pairs_female", [175]),
    ("控制年龄以后，焦虑和社会支持还有相关吗？", proposal("adjust", "", (), controls=("age",)), "partial_age", [319]),
    ("控制年龄以后，焦虑和社会支持还有相关吗？", proposal("adjust", "", (), controls=("age",)), "selected_partial_age_zh", [319]),
    FACTOR_CASE,
])
def test_confirmed_question_matches_each_table_and_word(typed, text, spec, table, counts, monkeypatch):
    d, f = typed.d, typed.f
    if table == "selected_partial_dummy_zh":
        reject_implicit_references(typed, text, spec)
        return
    if spec["controls"] == ["age"]:
        confirm_age_code(typed, monkeypatch, typed.send)
    offer, prompt = start(typed, text, table, spec)
    assert offer.sample == spec
    assert "Pearson" in prompt
    typed.confirm(offer, allow=True)
    first = " ".join(d.log[-1][1])
    assert all(str(n) in first for n in counts) and len(d.full) >= len(counts), first
    assert first.count("r(") >= len(counts) or first.count("rs(") >= len(counts), first
    for control in spec["controls"]:
        assert first.count(d.s.ds.var(control).label) == 1
    if spec["mode"] == "split":
        assert first.count(spec["field"] + " = ") == len(counts)
    review_data, = typed.reviews
    assert review_data["user_message"] == text and review_data["proposal"] == spec
    assert "Q3_R" not in json.dumps(review_data, ensure_ascii=False)
    assert len(f.ran) == 1 and not d.s.analysis_hold, d.log[-1]
    if spec["mode"] != "adjust":
        assert f.ran[0].count("TEMPORARY.") == f.ran[0].count("SELECT IF") == len(counts)
    record, = d.s.done.values()
    assert [s["table"]["pair_counts"][0][-1] for s in record["result"]["steps"]] == counts
    if spec["controls"]:
        assert record["result"]["steps"][0]["table"]["controls"] == spec["controls"]
    ask(d, f, "/check")
    review = " ".join(d.log[-1][1])
    assert text in review and "预计" in review and "未另筛选" not in review
    ref = record["record_ref"]
    shown, bad = typed.send("看语法", "show_result", {"view": "syntax", "record_ref": ref})
    assert not bad and shown["waiting"]
    syntax = " ".join(d.log[-1][1])
    assert ref in syntax and ref in review
    assert ("PARTIAL CORR" if spec["mode"] == "adjust" else "SELECT IF") in syntax

    def inspect_and_preview(channel):
        catalog, bad = channel.call("list_results", {})
        assert not bad and [r["record_ref"] for r in catalog["records"]] == [ref]
        evidence, bad = channel.call("read_result", {"record_ref": ref})
        assert not bad and evidence["record_ref"] == ref
        assert [step["table"]["pair_counts"][0][-1] for step in evidence["steps"]] == counts
        for step, original in zip(evidence["steps"], record["result"]["steps"], strict=True):
            assert step["table"] == original["table"] and step["statements"] == original["lines"]
        receipt, bad = channel.call("preview_report", {"ids": [ref], "format": "word"})
        assert not bad and receipt["waiting"] and receipt["saved"] is False
        return ""

    typed.turn("写报告", inspect_and_preview)
    assert d.asked and ref in str(d.log[-1]) and not d.mine() and not list(d.folder().glob("*.docx"))
    with monkeypatch.context() as patch:
        approve_export(patch)
        ask(d, f, "1")
    assert len(typed.reviews) == len(f.ran) == 1 and d.mine(), d.log[-1]
    assert d.chat["report"]["ids"] == [ref]
    with ZipFile(d.mine()) as z:
        report = "".join(ET.fromstring(z.read("word/document.xml")).itertext())
    assert text in report and "未另筛选" not in report
    assert "没有剔除" not in report
    for name in spec["levels"] + spec["controls"]:
        assert name in report and name in review
    for n in counts:
        assert str(n) in review and str(n) in report


@pytest.mark.parametrize("change", [
    {"mode": "include"}, {"field":"grade"}, {"levels":["男"]}, {"targets":["S1","age"]},
    {"kind":"spearman"}, {"controls":["age"]}, {"syntax":"SELECT IF gender = 1."}, {"limit":True},
])
def test_approval_does_not_authorize_a_different_or_partial_plan(typed, change, monkeypatch):
    d, f = typed.d, typed.f
    offer, _ = start(typed)

    def change_during_review(owner, house, instructions, payload):
        token = typed.reviewer(owner, house, instructions, payload)
        assert typed.reviews[-1]["proposal"] == proposal()
        offer.sample.update(change)
        return token

    with monkeypatch.context() as patch:
        patch.setattr(interpretation, "ask", change_during_review)
        typed.allow = True
        ask(d, f, "确认范围")
        typed.allow = False
    assert offer.consumed and len(typed.reviews) == 1 and not f.ran and not d.s.done and d.s.analysis_hold
    for q in ["/check", "看语法", "写报告", "做复现包", "确认范围"]:
        blocked(typed, q)
        assert not f.ran and not d.mine() and not d.s.plans and len(typed.reviews) == 1


@pytest.mark.parametrize("interrupt", ["/new", "/check", "看语法", "写报告", "改动计分", "/undo"])
def test_confirmation_is_ephemeral(typed, interrupt):
    d, f = typed.d, typed.f
    start(typed)
    if interrupt == "改动计分":
        d.setup["scales"][0]["reverse"] = []
    else:
        blocked(typed, interrupt)
    ask(d, f, "确认范围")
    assert not typed.reviews and not f.ran and not d.mine() and not d.s.done


@pytest.mark.parametrize("bad", ["one_table", "swapped", "coefficient", "extra_table"])
def test_invalid_split_output_has_no_partial_result(typed, monkeypatch, bad):
    d, f = typed.d, typed.f
    offer, _ = start(typed)
    raw = (OMS / "selected_both.xml").read_bytes()
    tree = ET.fromstring(raw)
    if bad == "one_table":
        tree.remove(tree[1])
    elif bad == "swapped":
        tree[:] = reversed(list(tree))
    elif bad == "extra_table":
        tree.append(deepcopy(tree[0]))
    else:
        for cell in tree.iter():
            if cell.get("number", "").startswith("-0.34"):
                cell.set("number", "-0.32")
    received = []

    def corrupt(syntax, link):
        received.append(syntax)
        return ET.tostring(tree, encoding="utf-8")

    monkeypatch.setattr(d.s, "runner", corrupt)
    typed.allow = True
    ask(d, f, "确认范围")
    assert offer.consumed and len(typed.reviews) == len(received) == 1
    assert d.s.analysis_hold and not d.s.done and not d.s.plans
    ask(d, f, "/check")
    assert "r(146)" not in " ".join(d.log[-1][1])
    blocked(typed, "写报告")
    assert not d.mine()


def test_ordinary_model_input_cannot_inject_confirmation(sav):
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        s.prepare("计算焦虑与社会支持的相关", setup, [
            {"method":"correlation","targets":TARGETS,"selection":proposal()}])
    assert s.analysis_hold and not s.plans


def test_an_intact_but_incomplete_split_cannot_be_reported(typed):
    d, f = typed.d, typed.f
    offer, _ = start(typed)
    typed.confirm(offer, allow=True)
    record, = d.s.done.values()
    for key in ("steps","specs","titles","_display_specs"):
        record[key] = record[key][:1]
    record["result"]["steps"] = record["result"]["steps"][:1]
    record["_record_id"] = server._record_id(record)
    with pytest.raises(DataError):
        d.s.report({"setup":d.setup})
    blocked(typed, "写报告", record["record_ref"])
    assert not d.mine()


@pytest.mark.parametrize("field", ["gender", "性别"])
def test_dictionary_labels_are_resolved_to_unique_identifiers(typed, field):
    d, f = typed.d, typed.f
    spec = proposal(field=field) | {"targets": ["焦虑", "社会支持"]}
    offer, _ = start(typed, spec=spec)
    assert offer.sample == proposal()
    typed.confirm(offer, allow=True)
    assert len(f.ran) == len(typed.reviews) == 1 and "r(146)" in " ".join(d.log[-1][1])


def test_partial_control_labels_use_actual_dictionary(typed):
    reject_implicit_references(typed, FACTOR_CASE[0], FACTOR_LABELS)


def test_recorded_partial_correlation_with_known_references_is_read_only(sav):
    """Replay the historical OMS in memory, without a desktop, live approval or SPSS."""
    from statside import ai, display, scope_review

    s, profile, setup = sav
    question, spec, table, counts = FACTOR_CASE
    dictionary = ai.describe(profile, setup)
    assert scope_review._identifiers(FACTOR_LABELS, dictionary, profile=profile, setup=setup) == spec
    assert spec["controls"] == ["gender", "grade"] and counts == [323]
    assert s.ds.var("gender").value_labels[1] == "男" and s.ds.var("grade").value_labels[1] == "大一"
    indicators = {"SS_G1_2": ("gender", 2), "SS_G2_2": ("grade", 2),
                  "SS_G2_3": ("grade", 3), "SS_G2_4": ("grade", 4)}
    xml = (OMS / (table + ".xml")).read_bytes()
    original = ET.fromstring(xml).find(".//{*}category[@text='语法']/{*}cell").get("text").strip()
    calls = []

    def replay(syntax, link):
        assert not calls and original in " ".join(syntax.split())
        assert "TEMPORARY." in syntax and "BY gender grade" not in syntax
        for column, (field, code) in indicators.items():
            assert f"COMPUTE {column}=({field}={code})." in syntax
        calls.append(syntax)
        return xml

    s.link, s.runner = {"name": "RecordedDemo"}, replay
    ready = s.prepare_confirmed(question, setup, scope_review.steps_for(spec))
    preview, = ready["steps"]
    assert dict(preview["rows"])["系数"] == "Pearson"
    assert "gender（类别，参照 男）" in preview["title"] and "grade（类别，参照 大一）" in preview["title"]
    s.run(ready)
    record, = s.done.values()
    assert record["question"] == question and record["_confirmed_scope"] and not s.review_issue(record)
    assert record["steps"][0]["selection"]["controls"] == spec["controls"]
    assert record["specs"][0]["indicators"] == indicators
    item, = record["result"]["steps"]
    assert item["table"]["controls"] == list(indicators)
    assert [pair[-1] for pair in item["table"]["pair_counts"]] == counts
    assert item["table"]["coefficient"] == pytest.approx(-0.33911153877381, abs=1e-12)
    line, = item["lines"]
    assert "r(317)" in line and all(line.count(s.ds.var(k).label) == 1 for k in spec["controls"])
    review = "\n".join(display.review_output(record))
    assert "预计" in review and record["record_ref"] in review
    with ZipFile(BytesIO(s.report({"setup": setup})[1])) as z:
        report = "".join(ET.fromstring(z.read("word/document.xml")).itertext())
    for text in (review, report):
        assert all(x in text for x in (question, "gender", "grade", "男", "大一", "类别", "参照", "323", "r(317)"))
        assert "未另筛选" not in text and "没有剔除" not in text
    assert "PARTIAL CORR" in report and all(column in report for column in indicators)
    assert len(calls) == 1 and not s._tool_tickets


def test_ambiguous_dictionary_display_names_cannot_authorize_a_plan(typed):
    d, f = typed.d, typed.f
    # Introduce a duplicate label only in the model's dictionary.
    spec = proposal() | {"targets": ["焦虑", "社会支持"]}
    from statside import ai
    original = ai.describe
    def duplicate(profile, setup):
        desc = original(profile, setup)
        desc["variables"] = [*desc["variables"], {"name": "other", "label":"焦虑"}]
        return desc
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ai, "describe", duplicate)
        result, bad = typed.send(SPLIT, "propose_scope", candidate(spec))
        assert bad and "error" in result and not d._scope_offer
    ask(d, f, "确认范围")
    assert not f.ran and d.s.analysis_hold and not typed.reviews


def test_exception_between_execution_and_display_cannot_feed_check_or_word(typed, monkeypatch):
    d, f = typed.d, typed.f
    start(typed)
    errors = []
    monkeypatch.setattr(d, "oops", errors.append)
    typed.allow = True

    def failed_display(*args):
        raise ValueError("failed display")
    monkeypatch.setattr(d, "tell", failed_display)
    ask(d, f, "确认范围")
    assert len(f.ran) == len(typed.reviews) == 1
    assert len(errors) == 1 and isinstance(errors[0], ValueError) and str(errors[0]) == "failed display"
    assert d.s.analysis_hold and not d.s.done and not d.chat["plans"]
    for prompt in ("/check","看语法","写报告"):
        blocked(typed, prompt)
        assert not d.mine() and "r(146)" not in " ".join(d.log[-1][1]) and len(f.ran) == 1


def test_english_scope_does_not_describe_a_change_in_the_grouping_variable(typed):
    d, f = typed.d, typed.f
    lang.use("en")
    spec = proposal(field="grade", levels=("大一", "大二", "大三", "大四"))
    offer, _ = start(typed, "Calculate the correlation of anxiety and social support within each grade.", "selected_grade", spec)
    typed.allow = True
    ask(d, f, "confirm scope")
    assert offer.consumed and len(f.ran) == len(typed.reviews) == 1
    first = " ".join(d.log[-1][1])
    assert first.count("grade = ") == 4
    assert "Higher grade" not in first and "relationship between grade" not in first
    assert "r(55)" in first and "r(75)" in first
    ask(d, f, "/check")
    review = " ".join(d.log[-1][1])
    assert review.count("grade = ") == 4 and "expected 77" in review


def test_unscaled_numeric_variables_do_not_require_nonexistent_scoring_confirmation(typed, monkeypatch, tmp_path):
    import pandas as pd
    import test_desk
    from statside import casework, scope_review
    from statside.data import Dataset, Variable, to_sav_bytes

    d, f = typed.d, typed.f
    cols = [Variable("site", value_labels={1: "East", 2: "West"}), Variable("size"), Variable("depth")]
    raw = Dataset("survey.sav", "sav", pd.DataFrame({
        "site": [1,2]*22, "size": [8 + (n*7)%25 for n in range(44)],
        "depth": [12 + (n*5)%29 for n in range(44)],
    }), cols)
    path = tmp_path / raw.filename
    path.write_bytes(to_sav_bytes(raw))
    monkeypatch.setattr(test_desk, "SAV", path)
    f.data.update(path=str(path), name="Survey", cases=44, variables=3)
    d.tick()
    d.tick()
    assert not d.s.profile["scales"] and not d.setup["scales"] and not d._score_offer
    q = "Calculate the correlation between size and depth within each site."
    expected = proposal(field="site", levels=("East", "West")) | {"targets": ["size", "depth"]}
    offer, preview = start(typed, q, spec=expected)
    assert offer.sample == expected and preview.count("22/44") == 2
    typed.allow = True
    steps = offer.verify(d, d._scope_provider())
    assert steps == scope_review.steps_for(expected)
    built = plan.build(d.s.ds, d.setup, steps, q, structured=True)
    ctx = plan.Context(d.s.ds, d.setup)
    assert [casework.expected(ctx, spec)[:2] for spec in built["specs"]] == [(22, 22), (22, 22)]
    assert len(typed.reviews) == 1 and not f.ran


def test_selected_spearman_uses_rank_test_not_pearson(typed):
    d, f = typed.d, typed.f
    q = "只看男生，计算焦虑和社会支持的 Spearman 相关。"
    spec = proposal("include", "gender", ("男",), kind="spearman")
    offer, prompt = start(typed, q, "selected_rank_male", spec)
    assert "Spearman" in prompt
    typed.confirm(offer, allow=True)
    assert len(f.ran)==1 and "NONPAR CORR" in f.ran[0] and "rs(146)" in " ".join(d.log[-1][1])
    ask(d, f, "/check")
    assert "Spearman" in " ".join(d.log[-1][1])
