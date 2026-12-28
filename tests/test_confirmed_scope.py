"""User-selected samples must be authorized, model-matched, executed and verified."""
import json
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from statside import naming, plan, server
from statside.data import DataError
from test_desk import ask, me, my_files  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")
OMS = Path(__file__).parent / "oms_scope"
SPLIT = "请把男生和女生分开，分别计算焦虑和社会支持的相关。"
TARGETS = ["S1", "S2"]


def test_nonsignificant_partial_correlation_remains_readable_in_chat(monkeypatch):
    from statside import desk, lang
    monkeypatch.setattr(lang, "now", "zh")
    line = "控制工龄后，精力和睡眠的 Pearson 偏相关不显著，r(117) = .10，p = .291。"
    assert desk.plain(line) == "控制工龄后，精力和睡眠的 Pearson 偏相关不显著"


def proposal(mode="split", field="gender", levels=("男", "女"), limit=0, kind="pearson", controls=()):
    return dict(mode=mode, field=field, levels=list(levels), limit=limit, kind=kind,
                targets=TARGETS, controls=list(controls))


@pytest.fixture
def client(me, monkeypatch):
    d, f = me
    ask(d, f, "对")
    calls = []
    options = {"value": proposal()}

    def quick(house, system, text, *args, **kwargs):
        calls.append(text)
        return json.dumps(options["value"], ensure_ascii=False)

    monkeypatch.setattr(naming, "quick", quick)

    def start(text=SPLIT, output="selected_both"):
        f.outputs = ["../oms_scope/" + output]
        ask(d, f, text)
        msg = " ".join(d.log[-1][1])
        assert not f.ran and not calls and d.s.analysis_hold and not d.s.plans
        assert "确认范围" in msg or "confirm scope" in msg.lower(), msg
        return msg

    return d, f, calls, options, start


def test_conflicting_duplicate_model_fields_cannot_confirm(client, monkeypatch):
    d, f, calls, options, start = client
    start()
    reply = '{"mode":"include",' + json.dumps(proposal())[1:]
    monkeypatch.setattr(naming, "quick", lambda *a, **kw: reply)
    ask(d, f, "确认范围")
    assert d.s.analysis_hold and not d.s.done and not f.ran
    ask(d, f, "/check")
    assert "r(146)" not in " ".join(d.log[-1][1])


@pytest.mark.parametrize("follow_up", ["换成 Spearman 呢？", "再跑一遍", "Now do it again."])
def test_confirmed_groups_are_not_silently_discarded_on_a_followup(client, follow_up):
    d, f, calls, options, start = client
    start()
    ask(d, f, "确认范围")
    assert len(f.ran) == 1 and not d.s.analysis_hold
    with pytest.raises(plan.PlanError):
        kind = "spearman" if "Spearman" in follow_up else "pearson"
        d.s.prepare("计算相关", d.setup, [{"method": "correlation", "targets": TARGETS, "kind": kind}], request=follow_up)
    assert d.s.analysis_hold and not d.s.plans
    ok = d.s.prepare("全样本焦虑和社会支持的相关", d.setup, [{"method": "correlation", "targets": TARGETS}])
    assert ok["id"] in d.s.plans


def test_rejected_partial_correlation_requires_a_real_choice(client):
    d, f, calls, options, start = client
    q = "请计算控制年龄后的焦虑和社会支持的偏相关。"
    start(q, "partial_age")
    ask(d, f, "确认范围")  # The stub incorrectly returned a split instead of controls.
    assert d.s.adjustment_pending and not d.s.done and not f.ran
    d.keep()
    assert d.chat["adjustment_pending"]
    assert d.s.sample_issue("再算一次") and d.s.sample_issue("用全样本重跑")
    assert not d.s.sample_issue("请改算焦虑和社会支持的普通相关")
    assert not d.s.sample_issue("Calculate the unadjusted correlation for anxiety and social support.")
    assert d.s.sample_issue("不要改做普通相关")
    options["value"] = proposal("adjust", "", (), controls=("age",))
    ask(d, f, q)
    ask(d, f, "确认范围")
    assert len(f.ran) == 1 and not d.s.adjustment_pending
    assert d.s.sample_issue("再跑一次")
    ask(d, f, "/new")
    assert not d.s.sample_issue("再跑一次")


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
    ("请计算控制性别和年级后的焦虑与社会支持的偏相关。", proposal("adjust", "", (), controls=("gender","grade")), "selected_partial_dummy_zh", [323]),
])
def test_confirmed_question_matches_each_table_and_word(client, text, spec, table, counts):
    d, f, calls, options, start = client
    options["value"] = spec
    prompt = start(text, table)
    assert "Pearson" in prompt
    if len(spec["controls"]) == 2:
        assert all(x in prompt for x in ("参照", "男", "大一", "类别"))
    ask(d, f, "确认范围")
    first = " ".join(d.log[-1][1])
    assert all(str(n) in first for n in counts) and len(d.full) >= len(counts), first
    assert first.count("r(") >= len(counts) or first.count("rs(") >= len(counts), first
    for control in spec["controls"]:
        assert first.count(control) == 1
    if spec["mode"] == "split":
        assert first.count(spec["field"] + " = ") == len(counts)
    assert len(calls) == 1 and text in calls[0] and "Q3_R" not in calls[0]
    assert len(f.ran) == 1 and not d.s.analysis_hold, d.log[-1]
    if spec["mode"] != "adjust":
        assert f.ran[0].count("TEMPORARY.") == f.ran[0].count("SELECT IF") == len(counts)
    elif len(spec["controls"]) == 2:
        assert "TEMPORARY." in f.ran[0] and "BY gender grade" not in f.ran[0]
        assert "SS_G2_4" in f.ran[0] and "SS_G1_2" in f.ran[0]
    record, = d.s.done.values()
    assert [s["table"]["pair_counts"][0][-1] for s in record["result"]["steps"]] == counts
    ask(d, f, "/check")
    review = " ".join(d.log[-1][1])
    assert text in review and "预计" in review and "未另筛选" not in review
    ask(d, f, "看语法")
    syntax = " ".join(d.log[-1][1])
    assert ("PARTIAL CORR" if spec["mode"] == "adjust" else "SELECT IF") in syntax
    ask(d, f, "写报告")
    assert len(calls) == len(f.ran) == 1 and d.mine(), d.log[-1]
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
def test_approval_does_not_authorize_a_different_or_partial_plan(client, change):
    d, f, calls, options, start = client
    start()
    options["value"].update(change)
    ask(d, f, "确认范围")
    assert len(calls) == 1 and not f.ran and not d.s.done and d.s.analysis_hold
    for q in ["/check", "看语法", "写报告", "做复现包", "确认范围"]:
        ask(d, f, q)
        assert not f.ran and not d.mine() and not d.s.plans and len(calls) == 1


@pytest.mark.parametrize("interrupt", ["/new", "/check", "看语法", "写报告", "改动计分", "/undo"])
def test_confirmation_is_ephemeral(client, interrupt):
    d, f, calls, options, start = client
    start()
    if interrupt == "改动计分":
        d.setup["scales"][0]["reverse"] = []
    else:
        ask(d, f, interrupt)
    ask(d, f, "确认范围")
    assert not calls and not f.ran and not d.mine() and not d.s.done


@pytest.mark.parametrize("bad", ["one_table", "swapped", "coefficient", "extra_table"])
def test_invalid_split_output_has_no_partial_result(client, monkeypatch, bad):
    d, f, calls, options, start = client
    start()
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
    d.s.runner = lambda *_: ET.tostring(tree, encoding="utf-8")
    ask(d, f, "确认范围")
    assert d.s.analysis_hold and not d.s.done and not d.s.plans
    ask(d, f, "/check")
    assert "r(146)" not in " ".join(d.log[-1][1])
    ask(d, f, "写报告")
    assert not d.mine()


def test_ordinary_model_input_cannot_inject_confirmation(sav):
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        s.prepare("计算焦虑与社会支持的相关", setup, [
            {"method":"correlation","targets":TARGETS,"selection":proposal()}])
    assert s.analysis_hold and not s.plans


def test_an_intact_but_incomplete_split_cannot_be_reported(client):
    d, f, calls, options, start = client
    start()
    ask(d, f, "确认范围")
    record, = d.s.done.values()
    for key in ("steps","specs","titles","_display_specs"):
        record[key] = record[key][:1]
    record["result"]["steps"] = record["result"]["steps"][:1]
    record["_record_id"] = server._record_id(record)
    with pytest.raises(DataError):
        d.s.report({"setup":d.setup})
    ask(d, f, "写报告")
    assert not d.mine()


@pytest.mark.parametrize("field", ["gender", "性别"])
def test_dictionary_labels_are_resolved_to_unique_identifiers(client, field):
    d, f, calls, options, start = client
    start()
    options["value"] = proposal(field=field) | {"targets":["焦虑","社会支持"]}
    ask(d, f, "确认范围")
    assert len(f.ran) == len(calls) == 1 and "r(146)" in " ".join(d.log[-1][1])


def test_partial_control_labels_use_actual_dictionary(client):
    d, f, calls, options, start = client
    start("请计算控制性别和年级后的焦虑与社会支持的偏相关。", "selected_partial_dummy_zh")
    options["value"] = proposal("adjust", "", (), controls=("性别","年级")) | {"targets":["焦虑","社会支持"]}
    ask(d, f, "确认范围")
    assert len(f.ran) == len(calls) == 1 and "317" in " ".join(d.log[-1][1])


def test_ambiguous_dictionary_display_names_cannot_authorize_a_plan(client):
    d, f, calls, options, start = client
    start()
    # Introduce a duplicate label only in the model's dictionary.
    options["value"] = proposal() | {"targets":["焦虑", "社会支持"]}
    from statside import ai
    original = ai.describe
    def duplicate(profile, setup):
        desc = original(profile, setup)
        desc["variables"] = [*desc["variables"], {"name": "other", "label":"焦虑"}]
        return desc
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ai, "describe", duplicate)
        ask(d, f, "确认范围")
    assert not f.ran and d.s.analysis_hold


def test_exception_between_execution_and_display_cannot_feed_check_or_word(client, monkeypatch):
    d, f, calls, options, start = client
    start()
    def failed_display(*args):
        raise ValueError("failed display")
    monkeypatch.setattr(d, "tell", failed_display)
    ask(d, f, "确认范围")
    assert len(f.ran) == len(calls) == 1
    assert d.s.analysis_hold and not d.s.done and not d.chat["plans"]
    for prompt in ("/check","看语法","写报告"):
        ask(d, f, prompt)
        assert not d.mine() and "r(146)" not in " ".join(d.log[-1][1]) and len(f.ran) == 1


def test_english_scope_does_not_describe_a_change_in_the_grouping_variable(client):
    d, f, calls, options, start = client
    options["value"] = proposal(field="grade", levels=("大一","大二","大三","大四"))
    start("Calculate the correlation of anxiety and social support within each grade.", "selected_grade")
    ask(d, f, "confirm scope")
    first = " ".join(d.log[-1][1])
    assert first.count("grade = ") == 4
    assert "Higher grade" not in first and "relationship between grade" not in first
    assert "r(55)" in first and "r(75)" in first
    ask(d, f, "/check")
    review = " ".join(d.log[-1][1])
    assert review.count("grade = ") == 4 and "expected 77" in review


def test_unscaled_numeric_variables_do_not_require_nonexistent_scoring_confirmation(me, monkeypatch):
    import pandas as pd
    from statside import scope_review
    from statside.data import Dataset, Variable, to_sav_bytes

    d, f = me
    cols = [Variable("site", value_labels={1: "East", 2: "West"}), Variable("size"), Variable("depth")]
    raw = Dataset("survey.sav", "sav", pd.DataFrame({
        "site": [1,2]*22, "size": [8 + (n*7)%25 for n in range(44)],
        "depth": [12 + (n*5)%29 for n in range(44)],
    }), cols)
    profile = d.s.open(raw.filename, to_sav_bytes(raw), link=f.data)
    d.setup = {"scales": [], "missing": [], "clean": []}
    d.sure = False
    assert not profile["scales"]
    q = "Calculate the correlation between size and depth within each site."
    expected = scope_review.match(q, profile, d.setup)
    assert expected and expected["mode"]=="split"
    offer, preview = scope_review.preview(d, d._scope_provider(), q, expected)
    assert offer and "22/22" in preview
    monkeypatch.setattr(naming, "quick", lambda *a,**kw: json.dumps(expected))
    assert offer.verify(d, d._scope_provider()) == scope_review.steps_for(expected)


def test_selected_spearman_uses_rank_test_not_pearson(client):
    d, f, calls, options, start = client
    q = "只看男生，计算焦虑和社会支持的 Spearman 相关。"
    options["value"] = proposal("include","gender",("男",),kind="spearman")
    assert "Spearman" in start(q, "selected_rank_male")
    ask(d, f, "确认范围")
    assert len(f.ran)==1 and "NONPAR CORR" in f.ran[0] and "rs(146)" in " ".join(d.log[-1][1])
    ask(d, f, "/check")
    assert "Spearman" in " ".join(d.log[-1][1])
