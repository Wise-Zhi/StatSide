"""Exercise the actual proposal channel with recorded native output and no live services."""

from xml.etree import ElementTree as ET

import pyreadstat
import pytest
import test_desk

from statside import plan, results, tool_review
from test_desk import ask, my_files  # noqa: F401
from test_results import REAL
from typed_fixture import typed  # noqa: F401


ALL = dict(mode="all", field="", levels=[])
CHI = dict(method="chisq", targets=["gender", "grade"])
REG = dict(method="regression", outcome="S1", predictors=["S2"], controls=["gender", "age"])
ANOVA = dict(method="anova", group="grade", targets=["S1", "S2"])
T = dict(method="ttest", group="gender", targets=["S1", "S2"], row="welch", order=["女", "男"])
TOOLS = ["propose_scope", "propose_analysis"]


def candidate(tool, step):
    return (ALL | step) if tool == "propose_scope" else dict(mode="all", steps=[step])


def confirm_regression_dictionary(typed, tmp_path, monkeypatch, *, observed=999):
    """The recorded regression excludes age 999 only after explicit scoring consent."""
    question = "把年龄 age 的 999 设为缺失值。"
    rules = [{"variable": "age", "value": 999}]
    assert typed.d.setup["missing"] == []
    receipt, bad = typed.send(question, "set_scales", dict(scales=[], missing=rules, evidence=question))
    assert not bad and receipt["waiting"] and typed.d._score_offer
    assert typed.d.setup["missing"] == [] and not typed.f.ran
    ask(typed.d, typed.f, "确认计分")
    assert typed.d.sure and typed.d.setup["missing"] == rules and not typed.d._score_offer
    assert not typed.f.ran and not typed.reviews
    frame, meta = pyreadstat.read_sav(str(test_desk.SAV), user_missing=True)
    after = tmp_path / "after.sav"
    pyreadstat.write_sav(frame, str(after), column_labels=meta.column_names_to_labels,
                         variable_value_labels=meta.variable_value_labels, missing_ranges={"age": [observed]})

    def update_snapshot():
        if len(typed.f.ran) == 1:
            assert "MISSING VALUES age (999)." in typed.f.ran[0]
            monkeypatch.setattr(test_desk, "SAV", after)

    typed.f.during = update_snapshot


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("step,recording", [(CHI, "sav_chisq"), (REG, "sav_regression")])
def test_full_sample_preserves_roles_and_executes_once(typed, tool, step, recording, tmp_path, monkeypatch):
    if step == REG:
        confirm_regression_dictionary(typed, tmp_path, monkeypatch)
    offer = typed.propose("Preserve the specified fields", candidate(tool, step), tool)
    text = "\n".join(typed.d.log[-1][1])
    assert tool_review.steps_for(offer.sample) == [step]
    if step == REG:
        assert all(s in text for s in ("S2 → S1", "控制", "gender", "age", "999"))
    else:
        assert "行 gender" in text and "列 grade" in text
    typed.f.outputs = [recording]
    typed.confirm(offer, allow=True)
    saved, = typed.d.s.done.values()
    assert saved["steps"] == [step] and not typed.d.s.review_issue(saved)
    if step == REG:
        assert typed.reviews[0]["missing"] == [{"variable": "age", "value": 999}]
        assert "/METHOD=ENTER S2_score gender age" in saved["syntax"]
        assert saved["specs"][0]["regression_controls"] == ["gender", "age"]
    else:
        assert "/TABLES=gender BY grade" in saved["syntax"]
    ask(typed.d, typed.f, "确认范围")
    assert len(typed.f.ran) == len(typed.reviews) == 1


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("allow", [True, False])
def test_multi_target_welch_reads_two_native_outcomes_in_the_reviewed_order(typed, tool, allow, tmp_path):
    offer = typed.propose("两项目都做 Welch，女生减男生", candidate(tool, T), tool)
    text = "\n".join(typed.d.log[-1][1])
    assert all(name in text for name in ("焦虑", "社会支持", "Welch", "女 − 男"))
    steps = tool_review.steps_for(offer.sample)
    built = plan.build(typed.d.s.ds, typed.d.setup, steps, structured=True)
    assert "/VARIABLES=S1_score S2_score" in built["syntax"]
    source = ET.parse(REAL / "english_1.xml")
    block, = [node for node in source.iter(results.NS + "command") if node.get("command") == "T-Test"]
    table = results.read(ET.tostring(block), built["specs"])["steps"][0]["table"]
    assert [(c["outcome"], c["row"], c["groups"]) for c in table["contrasts"]] == [
        (key, "welch", ["女", "男"]) for key in T["targets"]]
    (tmp_path / "welch.xml").write_bytes(ET.tostring(block))
    typed.f.outputs = [str(tmp_path / "welch")]
    typed.confirm(offer, allow=allow)
    if allow:
        saved, = typed.d.s.done.values()
        assert not typed.d.s.review_issue(saved)
        assert saved["result"]["steps"][0]["table"]["contrasts"] == table["contrasts"]
    else:
        assert not typed.f.ran and not typed.d.s.done


@pytest.mark.parametrize("change", [None, ALL, dict(levels=["男"]), dict(request_id="stale"), dict(targets=["age","S2"])])
def test_unrecorded_correction_can_fill_only_missing_scope_fields(typed, change):
    receipts = []
    def script(channel):
        args = dict(request_id=channel.request_id, method="correlation", mode="include", field="gender",
                    levels=["女"], kind="pearson", targets=["S1", "S2"])
        result, bad = channel.call("propose_scope", args)
        receipts.append((result, bad))
        assert bad and "controls" in result["error"] and result["executed"] is False
        assert not channel.review and not channel.box.wants
        result, bad = channel.call("propose_scope", args | dict(controls=[]) | (change or {}))
        receipts.append((result, bad))
        assert bad == bool(change)
        if not bad:
            assert result["recorded"] and not result["executed"]
        return "OK"

    typed.turn("仅限女生", script)
    assert [bad for _, bad in receipts] == [True, bool(change)]
    offer = typed.d._scope_offer
    if change:
        assert not offer and not typed.d.s.plans and not typed.f.ran and not typed.reviews
    else:
        assert offer.sample["levels"] == ["女"] and offer.sample["mode"] == "include"
        typed.f.outputs = ["../oms_scope/pairs_female"]
        typed.confirm(offer, allow=True)
        assert "SELECT IF" in typed.f.ran[0] and len(typed.f.ran) == 1


@pytest.mark.parametrize("tool,other", [TOOLS, TOOLS[::-1]])
def test_wrong_envelope_can_be_retried_once_under_the_same_request(typed, tool, other):
    receipts = []

    def script(channel):
        args = candidate(other, CHI) | dict(request_id=channel.request_id)
        receipts.append(channel.call(tool, args))
        receipts.append(channel.call(other, args))
        return "OK"

    typed.turn("性别为行，年级为列", script)
    assert [bad for _, bad in receipts] == [True, False] and other in receipts[0][0]["error"]
    assert not typed.f.ran and not typed.reviews
    typed.f.outputs = ["sav_chisq"]
    typed.confirm(typed.d._scope_offer, allow=True)
    assert len(typed.f.ran) == 1


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("controls", [["S1"], ["S2"], ["gender", "gender"], [True], ["unknown"]])
def test_control_collision_never_becomes_an_unadjusted_run(typed, tool, controls):
    typed.send("控制年龄", tool, candidate(tool, REG | dict(controls=controls)))
    assert not typed.d._scope_offer and not typed.f.ran and not typed.reviews


@pytest.mark.parametrize("tool", TOOLS)
def test_explicit_anova_reaches_the_original_table(typed, tool):
    step = ANOVA | dict(omnibus="welch", posthoc="games_howell")
    offer = typed.propose("指定 Welch 和 Games-Howell", candidate(tool, step), tool)
    text = "\n".join(typed.d.log[-1][1])
    assert "Welch" in text and "Games-Howell" in text
    typed.f.outputs = ["sav_anova"]
    typed.confirm(offer, allow=True)
    saved, = typed.d.s.done.values()
    assert saved["steps"] == [step] and not typed.d.s.review_issue(saved)
    result, = saved["result"]["steps"]
    assert all("Welch F" in line and "Games-Howell" in line for line in result["lines"])
    assert all(row[1] is True for row in result["table"]["selection_stats"])
    assert result["table"]["rows"][0][6] == "3, 163.55"
    assert "方差不齐" not in result["table"]["note"]
    assert "/POSTHOC=GH " in saved["syntax"]
    saved["steps"][0]["omnibus"] = "classic"
    assert typed.d.s.review_issue(saved)


@pytest.mark.parametrize("omnibus,posthoc", [("a", "none"), ("welch", "lsd"), (True, "auto"),
                                           (None, "tukey"), ("classic", []), ("auto", "")])
def test_invalid_choices_fail_before_any_preview(typed, omnibus, posthoc):
    step = ANOVA | dict(omnibus=omnibus, posthoc=posthoc)
    for name in TOOLS:
        typed.send("检验各组", name, candidate(name, step))
        assert not typed.d._scope_offer and not typed.f.ran and not typed.reviews
    with pytest.raises(plan.PlanError):
        plan.build(typed.d.s.ds, typed.d.setup, [step], structured=True)


def test_syntax_schema_and_prompt_have_no_builtin_only_arguments(typed):
    offered = {}

    def collect(channel):
        offered.update({tool["name"]: tool["inputSchema"] for tool in channel.tools})
        return "OK"

    typed.turn("语法工具支持什么字段", collect)
    schema = offered["propose_syntax"]["properties"]["steps"]["items"]
    assert not schema["additionalProperties"]
    assert set(schema["required"]) == {"method", "syntax"}
    assert set(schema["properties"]) == {"method", "title", "syntax", "reason", "look", "outcome", "predictors"}
    fields = offered["propose_analysis"]["properties"]["steps"]["items"]["properties"]
    scoped = offered["propose_scope"]["properties"]
    for key in ("posthoc", "omnibus"):
        assert fields[key]["enum"] == scoped[key]["enum"]


def test_syntax_review_cannot_use_a_fabricated_result_as_the_command_heading(typed):
    from test_free import FACTOR
    step = dict(method="syntax", title="t = 8.888", reason="p = .0003", syntax=FACTOR)
    typed.send("审阅因子分析", "propose_syntax", {"steps": [step]})
    text = "\n".join(typed.d.log[-1][1])
    assert typed.d.asked and "FACTOR" in text and "8.888" not in text and ".0003" not in text
    ask(typed.d, typed.f, "不用")
    assert not typed.f.ran and not typed.reviews


def test_unconfirmed_selection_cannot_be_smuggled_into_a_research_plan(typed):
    sel = dict(mode="include", field="gender", levels=["女"], limit=0, controls=[])
    step = dict(method="descriptives", targets=["S1"], selection=sel)
    item = dict(question="描述", why="分组", steps=[step])
    _, bad = typed.send("请列分析计划", "propose_plan", {"items": [item]})
    assert bad and not typed.d.agreed and not typed.d.s.plans and not typed.f.ran


@pytest.mark.parametrize("tool", ["propose_analysis", "propose_plan"])
def test_standard_and_plan_share_dictionary_resolution_and_empty_order(typed, tool):
    step = T | dict(order=[], targets=["焦虑", "社会支持"])
    expected = {k: v for k, v in T.items() if k != "order"}
    if tool == "propose_analysis":
        offer = typed.propose("两项都按 Welch", candidate(tool, step))
        assert tool_review.steps_for(offer.sample) == [expected]
    else:
        typed.send("两项都按 Welch", tool, {"items": [{"steps": [step]}]})
        assert [x["steps"] for x in typed.d.agreed] == [[expected]]
    assert "Welch" in "".join(typed.d.log[-1][1]) and not typed.f.ran


@pytest.mark.parametrize("tool", [*TOOLS, "propose_plan"])
@pytest.mark.parametrize("controls", [["age"], ["gender"]])
def test_single_ordinary_control_has_a_distinct_role(typed, tool, controls):
    step = REG | dict(controls=controls)
    if tool == "propose_plan":
        typed.send("按计划做调整回归", tool, {"items": [{"steps": [step]}]})
        assert [x["steps"] for x in typed.d.agreed] == [[step]]
    else:
        offer = typed.propose("调整回归", candidate(tool, step), tool)
        assert tool_review.steps_for(offer.sample) == [step]
    screen = "".join(typed.d.log[-1][1])
    assert "控制" in screen and controls[0] in screen and not typed.f.ran


@pytest.mark.parametrize("controls", ["age", "", False, None, ["age", "age"]])
def test_direct_compiler_does_not_drop_malformed_controls(typed, controls):
    for structured in (True, False):
        with pytest.raises(plan.PlanError):
            plan.build(typed.d.s.ds, typed.d.setup, [REG | dict(controls=controls)], structured=structured)


def test_filtered_anova_keeps_both_choices_and_the_filter(typed):
    request = ANOVA | dict(mode="include", field="gender", levels=["女"], omnibus="welch", posthoc="none")
    offer = typed.propose("仅女性，按年级做 Welch，不做事后比较", request, "propose_scope")
    steps = tool_review.steps_for(offer.sample)
    built = plan.build(typed.d.s.ds, typed.d.setup, steps, structured=True)
    spec, = built["specs"]
    assert spec["omnibus"] == "welch" and spec["posthoc"] == "none"
    assert spec["selection"]["levels"] == ["女"]
    assert "SELECT IF" in built["syntax"] and "/POSTHOC" not in built["syntax"]
    typed.confirm(offer, allow=False)
    assert not typed.f.ran


@pytest.mark.parametrize("missing", [999, 998])
def test_plan_reuses_standard_control_and_anova_fields(typed, tmp_path, monkeypatch, missing):
    confirm_regression_dictionary(typed, tmp_path, monkeypatch, observed=missing)
    model = REG | dict(targets=["S1"])
    step = ANOVA | dict(omnibus="classic", posthoc="none")
    items = [{"steps": [model]}, {"steps": [step]}]
    receipt, bad = typed.send("请列出控制性别和年龄的回归，再做普通方差分析，不做事后比较。",
                              "propose_plan", {"items": items})
    assert not bad and receipt["waiting"]
    assert [x["steps"] for x in typed.d.agreed] == [[REG], [step]]
    screen = "\n".join(typed.d.log[-1][1])
    assert "控制" in screen and "普通 ANOVA" in screen and "不做事后比较" in screen
    typed.allow = True
    typed.f.outputs = ["sav_regression", "sav_anova"]
    ask(typed.d, typed.f, "就按这个做")
    if missing != 999:
        assert len(typed.f.ran) == 1 and typed.d.s.analysis_hold and not typed.d.s.done
        assert "数据已变化" in "".join(typed.d.log[-1][1])
        return
    assert len(typed.f.ran) == 2 and "/POSTHOC" not in typed.f.ran[1]
    assert len(typed.reviews) == 1 and len(typed.d.s.done) == 2
