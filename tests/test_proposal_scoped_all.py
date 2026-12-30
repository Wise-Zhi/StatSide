"""Typed scope tools, independent semantic vetoes and confirmation of exact fields."""
import json
from pathlib import Path

import pytest

from statside import ai, casework, intent, plan, proposal, scope_review, tools
from statside.data import Dataset, Variable, to_sav_bytes
from test_desk import ask, me, my_files  # noqa: F401
from test_desktop_harness_integrity import forbidden
from test_proposal import F1, R7, T3, T7, pilot, tool  # noqa: F401
from typed_fixture import typed  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")
GRADES = ["大一", "大二", "大三", "大四"]
BY_GRADE = dict(mode="split", field="grade", levels=GRADES)
BY_SEX = dict(mode="split", field="gender", levels=["男", "女"])
WOMEN = dict(mode="include", field="gender", levels=["女"])
FIRST = dict(mode="first", field="", levels=[], limit=100)
LAST = FIRST | dict(mode="last")
AGE = dict(mode="at_least", field="age", levels=[], limit=20)
PAIR = ["S1", "S2"]
CORR = dict(method="correlation", targets=PAIR, kind="pearson", controls=[])
T = dict(method="ttest", group="gender", targets=["S1"], row="auto", order=[])
ANOVA = dict(method="anova", group="grade", targets=PAIR)
REG = dict(method="regression", outcome="S1", predictors=["S2", "gender", "age"], controls=[])
ADJUSTED = REG | dict(predictors=["S2"], controls=["gender", "age"])
CHI = dict(method="chisq", targets=["gender", "grade"])
ALPHA = dict(method="reliability", targets=PAIR)
DESCRIBE = dict(method="descriptives", targets=["gender", "age", "S1"])
PARTIAL = CORR | dict(mode="adjust", field="", levels=[], controls=["age"])

CASES = {
    "t": ("只取前100份问卷，比较男女焦虑总分，做独立样本 t 检验。", FIRST | T),
    "welch": ("只看大一学生，独立样本 Welch 检验比较焦虑，女生减男生。",
              dict(mode="include", field="grade", levels=["大一"]) | T | dict(row="welch", order=["女", "男"])),
    "anova": ("按性别分别做年级对焦虑和社会支持总分的单因素方差分析。", BY_SEX | ANOVA),
    "anova_en": ("Run one-way ANOVAs of anxiety and social support by grade separately for men and women.",
                 BY_SEX | ANOVA),
    "reg": ("按年级分别用社会支持、性别和年龄预测焦虑，做多元线性回归。", BY_GRADE | REG),
    "controls": ("按年级分别做多元线性回归，控制性别、年龄后，社会支持能否预测焦虑？", BY_GRADE | ADJUSTED),
    "age": ("只看满20岁的学生，做性别和年级的卡方检验。", AGE | CHI),
    "upper": ("年龄不超过20岁，做性别和年级的卡方检验。", AGE | CHI | dict(mode="at_most")),
    "column_first": ("只看满20岁的学生，做卡方检验，年级为列，性别为行。", AGE | CHI),
    "column_en": ("For the first 100 cases, run a chi-square test with grade as columns and gender as rows.",
                  FIRST | CHI),
    "zero": ("年龄至少0岁，做性别和年级的卡方检验。", AGE | CHI | dict(limit=0)),
    "grades": ("比较大一和大二的男女比例，做卡方检验。",
               dict(mode="include", field="grade", levels=GRADES[:2], method="chisq", targets=["grade", "gender"])),
    "describe": ("只取最后100份问卷，对性别、年龄和焦虑总分做描述统计。", LAST | DESCRIBE),
    "alpha": ("按年级分别计算焦虑量表和社会支持量表的内部一致性信度。", BY_GRADE | ALPHA),
    "one": ("只看女生，计算社会支持量表的信度。", WOMEN | dict(method="reliability", targets=["S2"])),
    "split": ("请把男生和女生分开，分别计算焦虑和社会支持的相关。", BY_SEX | CORR),
    "rank": ("只取最后100份问卷，计算焦虑和社会支持的 Spearman 相关。", LAST | CORR | dict(kind="spearman")),
    "first": ("把前一百份问卷拿来做焦虑和社会支持的相关。", FIRST | CORR),
    "partial": ("控制年龄以后，焦虑和社会支持还有相关吗？", PARTIAL),
    "factors": ("请计算控制性别和年级后的焦虑与社会支持的偏相关。", PARTIAL | dict(controls=["gender", "grade"])),
    "paired": ("只看女生，对前测和后测做配对样本 t 检验。", WOMEN | dict(method="paired", targets=["pre", "post"])),
    "reverse_pair": ("只看女生，做配对样本 t 检验，后测减前测。", WOMEN | dict(method="paired", targets=["post", "pre"])),
}


@pytest.fixture
def scoped(pilot, monkeypatch):
    d, f, script, sent, _ = pilot
    for module, name in ((scope_review, "match"), (intent, "read"), (proposal, "unrestricted"),
                         (proposal, "expected"), (ai, "request_issue")):
        monkeypatch.setattr(module, name, forbidden(f"{module.__name__}.{name}"))

    def preview(key, change=None, omit=()):
        question, fields = CASES[key]
        if fields["method"] == "paired":
            open_paired_data(d, f, monkeypatch)
        text = script.preview(question, fields, change, omit)
        return d._scope_offer, text

    return d, f, preview, sent


def open_paired_data(d, f, monkeypatch):
    import pandas as pd

    frame = pd.DataFrame({"gender": [1] * 151 + [2] * 175, "pre": [i % 43 for i in range(326)],
                          "post": [(i * 7) % 43 for i in range(326)]})
    frame.loc[:6, "pre"] = None
    frame.loc[321:, "post"] = None
    assert len(frame.dropna()) == 314
    raw = Dataset("paired.sav", "sav", frame, [Variable("gender", "性别", value_labels={1: "男", 2: "女"}),
                                               Variable("pre", "前测"), Variable("post", "后测")])
    data = to_sav_bytes(raw)

    def snapshot(op, **kwargs):
        if op == "snapshot":
            Path(kwargs["file"]).write_bytes(data)
            return f.data | {"done": True}
        return f(op, **kwargs)

    monkeypatch.setattr(d, "bridge", snapshot)
    d._open(f.data)


@pytest.mark.parametrize("key", CASES)
def test_only_the_verified_local_steps_can_be_prepared(scoped, pilot, key, monkeypatch):
    d, f, preview, sent = scoped
    question, fields = CASES[key]
    if key == "factors":
        # The old partial-correlation compiler silently chose the first category.
        # This tool cannot express a reviewed baseline, even for a binary control.
        pilot[2].send(question, fields)
        assert not d._scope_offer and not d._reference_choice and d.s.analysis_hold
        ask(d, f, "确认范围")
        assert not sent and not d.s.plans and not d.s.done and not f.ran
        return
    offer, text = preview(key)
    handoff = []
    # Stop at the execution boundary. These cases verify preparation, not synthetic results.
    monkeypatch.setattr(d, "_run_reviewed", lambda q, steps, ready: handoff.append((q, steps, ready)))
    ask(d, f, "确认范围")
    (original, steps, ready), = handoff
    assert original == question and offer.consumed and not d._scope_offer
    with pytest.raises(ai.AIError):
        offer.verify(d, d._scope_provider())
    assert sent == [question] and set(d.s.plans) == set(d.s._tool_tickets) == {ready["id"]}
    assert not d.s.done and not f.ran
    groups = [[label] for label in fields["levels"]] if fields["mode"] == "split" else [fields["levels"]]
    assert len(steps) == len(groups)
    for step, levels in zip(steps, groups, strict=True):
        assert step["method"] == fields["method"]
        assert step["selection"] == dict(mode=fields["mode"], field=fields["field"], levels=levels,
                                         limit=fields.get("limit", 0),
                                         controls=fields["controls"] if fields["mode"] == "adjust" else [])
        for name in ("targets", "group", "kind", "outcome"):
            assert step.get(name) == fields.get(name)
        if fields["method"] == "regression":
            assert step["predictors"] == fields["predictors"]
            assert step.get("controls", []) == fields["controls"]
    built = d.s.plans[ready["id"]]
    assert built["steps"] == steps and built["_confirmed_scope"] and not f.ran
    assert built["question"] == question and question not in built["syntax"]
    if key == "paired":
        rows = casework.selected_rows(plan.Context(d.s.ds, d.setup), built["specs"][0])
        assert len(d.s.ds.frame.loc[rows].dropna()) == 170
        assert "PAIRS=pre WITH post" in built["syntax"]
    if key == "reverse_pair":
        assert "PAIRS=post WITH pre" in built["syntax"] and "post − pre" in text
        assert "后测" in text and "前测" in text
    if key == "welch":
        assert "女 − 男" in text and "Welch" in text and steps[0]["order"] == [2, 1]
    if key == "controls":
        assert offer.sample["controls"] == ["gender", "age"] and "性别" in text and "年龄" in text
    if key == "grades":
        assert "/TABLES=grade BY gender" in built["syntax"] and "191" in text
    if key.startswith("column"):
        assert "/TABLES=gender BY grade" in built["syntax"]


@pytest.mark.parametrize("key,change,omit", [
    ("t", {}, ("limit",)), ("t", dict(limit=100.0), ()),
    ("anova", dict(group="gender", field="grade"), ()), ("reg", {}, ("controls",)),
    ("zero", {}, ("limit",)), ("grades", dict(levels=GRADES), ()), ("describe", dict(limit=True), ()),
    ("alpha", dict(levels=GRADES[:-1]), ()), ("alpha", dict(targets=["S1", "焦虑总分"]), ()),
    ("one", dict(limit=0), ()), ("one", dict(controls=[]), ()),
    ("split", dict(mode="include"), ()), ("split", dict(levels=["女", "男"]), ()),
    ("first", dict(targets=["S1", "S2", "age"]), ()),
    ("partial", dict(mode="all", controls=["age"]), ()), ("partial", dict(kind="spearman"), ()),
    ("factors", dict(controls=["gender"]), ()), ("factors", {}, ("controls",)),
])
def test_invalid_structure_cannot_reach_confirmation(scoped, pilot, key, change, omit):
    d, f, _, sent = scoped
    question, fields = CASES[key]
    pilot[2].send(question, fields, change, omit)
    assert not d._scope_offer and not sent and d.s.analysis_hold
    ask(d, f, "确认范围")
    assert not sent and not f.ran and not d.s.plans and not d.s.done and d.s.analysis_hold


def assert_model_veto(pilot, question, offer):
    """A valid typed alternative requires an independent semantic decision."""
    d, f, script, sent, _ = pilot
    script.review = lambda _: "REJECT"
    ask(d, f, "确认范围")
    assert sent == [question] and script.reviews[0]["proposal"] == offer.sample
    assert offer.consumed and not d._scope_offer and d.s.analysis_hold
    assert not f.ran and not d.s.plans and not d.s.done and not d.s._tool_tickets
    with pytest.raises(ai.AIError):
        offer.verify(d, d._scope_provider())
    assert sent == [question]


@pytest.mark.parametrize("key,change", [
    ("t", dict(mode="last")), ("welch", dict(order=["男", "女"])), ("welch", dict(row="auto")),
    ("anova", dict(targets=["S1"])), ("reg", dict(outcome="S2", predictors=["S1", "gender", "age"])),
    ("controls", dict(controls=["age"])), ("controls", dict(predictors=["S2", "gender", "age"], controls=[])),
    ("age", dict(mode="at_most")), ("age", dict(limit=21)), ("grades", dict(targets=["gender", "grade"])),
    ("column_first", dict(targets=["grade", "gender"])), ("paired", dict(targets=["post", "pre"])),
    ("reverse_pair", dict(targets=["pre", "post"])), ("describe", dict(targets=["age", "S1"])),
    ("rank", dict(kind="pearson")), ("partial", dict(mode="all", controls=[])),
])
def test_model_rejects_well_formed_but_changed_scope_and_roles(scoped, pilot, key, change):
    _, _, preview, _ = scoped
    offer, _ = preview(key, change)
    assert_model_veto(pilot, CASES[key][0], offer)


def test_method_review_veto_stops_an_exactly_requested_contrast(scoped, pilot, monkeypatch):
    """The model decides interpretability. Even an exact request needs its approval."""
    from statside import interpretation, tool_review

    d, f, _, sent = scoped
    question = "只看女生，对焦虑和社会支持的总分进行配对样本 t 检验。"
    candidate = WOMEN | dict(method="paired", targets=PAIR)
    script = pilot[2]
    script.send(question, candidate)
    assert not sent and not f.ran
    def veto(client, house, instructions, payload):
        assert instructions == tool_review._REVIEW
        assert "methodological" in instructions.lower()
        data = json.loads(payload)
        assert data["user_message"] == question
        assert data["proposal"]["targets"] == PAIR
        scales = data["dictionary"]["scales"]
        assert [(s["n_items"], s["item_min"], s["item_max"], s["score"])
                for s in scales] == [(10, 1, 5, "sum"), (12, 1, 7, "sum")]
        sent.append(question)
        return "REJECT"

    monkeypatch.setattr(interpretation, "ask", veto)
    monkeypatch.setattr(intent, "pairing_issue", forbidden("local decision about comparability"))
    ask(d, f, "确认范围")
    assert sent == [question]
    assert not f.ran and not d.s.plans and not d.s.done and d.s.analysis_hold
    assert not d._scope_offer and not d.s._tool_tickets


@pytest.mark.parametrize("suffix", ["前测减后测，再做后测减前测。", "不要用前测减后测。"])
def test_conflicting_or_negated_difference_cannot_default_to_mention_order(scoped, pilot, monkeypatch, suffix):
    d, f, _, sent = scoped
    open_paired_data(d, f, monkeypatch)
    question = "只看女生，对前测和后测做配对样本 t 检验，" + suffix
    pilot[2].preview(question, CASES["paired"][1])
    assert not sent and not f.ran
    assert_model_veto(pilot, question, d._scope_offer)


def test_confirmation_runs_the_checked_partial_correlation_once(typed, monkeypatch):
    from test_reviewed_answers import confirm_age_code
    d, f = typed.d, typed.f
    # The live dictionary must still match when the second confirmation arrives.
    confirm_age_code(typed, monkeypatch, typed.send)
    question, fields = CASES["partial"]
    offer = typed.propose(question, fields, "propose_scope")
    f.outputs = ["../oms_scope/partial_age"]
    typed.confirm(offer, allow=True)
    assert len(d.s.done) == 1 and not d.s.analysis_hold, d.log[-1]
    assert d.s.live_missing() == [{"variable": "age", "value": 999}] and d._proposal_current()
    ask(d, f, "确认范围")
    assert [r["user_message"] for r in typed.reviews] == [offer.question] and len(f.ran) == 1
    assert "PARTIAL CORR" in f.ran[0] and " BY age" in f.ran[0]


@pytest.mark.parametrize("question,simplified", [
    ("只看女生，控制年龄后计算焦虑和社会支持的偏相关。", WOMEN | CORR),
    ("只看女生，控制年级后，用社会支持预测焦虑，做多元线性回归。",
     WOMEN | dict(method="regression", outcome="S1", predictors=["S2"], controls=[])),
    ("只看女生，计算焦虑量表和社会支持量表的麦克唐纳 ω 系数。", WOMEN | ALPHA),
    ("只看满20岁的学生，做卡方检验，年级为列，性别也为列。", AGE | CHI),
    ("只看满20岁的学生，做性别和年级的卡方检验，行列互换。", AGE | CHI),
    ("只看满20岁的学生，做卡方检验，不要用年级为列、性别为行。", AGE | CHI),
])
def test_review_rejects_a_simplified_proposal_for_an_unrepresentable_request(scoped, pilot, question, simplified):
    d, _, _, _ = scoped
    pilot[2].preview(question, simplified)
    assert_model_veto(pilot, question, d._scope_offer)


CONSENT = "尚未运行。输入“确认范围”由模型复核后运行，或重新提问。"
SPLIT_PREVIEW = "".join(
    f"独立样本 t 检验 · grade = {level}\n  性别 · 焦虑总分\n"
    f"  grade = {level} · 选入 {n}/326\n  男 − 女 · 按莱文检验选行\n"
    for level, n in zip(GRADES, [90, 101, 77, 58], strict=True)
)


@pytest.mark.parametrize("question,expected", [
    (T3, "核对运行方案\n" + SPLIT_PREVIEW + CONSENT),
    (T7, "核对运行方案\n独立样本 t 检验\n  性别 · 焦虑总分\n  当前数据，未另筛选 · 326 行\n"
         "  女 − 男 · Welch（不假定等方差）\n" + CONSENT),
    (R7, "线性回归 · 社会支持总分 → 焦虑总分\n控制 性别、年龄、年级\n"
         "多分类变量需要参照组。输入“确认范围”仅将原问题和变量说明发给模型核对，不运行回归。"),
    (F1, "核对运行方案\n相关分析 · gender = 女\n  焦虑总分 · 社会支持总分\n"
         "  gender = 女 · 选入 175/326\n  Pearson\n" + CONSENT),
], ids=["strata", "welch", "reference", "subset"])
def test_preview_shows_exact_selection_and_consent(pilot, question, expected):
    _, _, start, _, _ = pilot
    assert start(question) == expected


@pytest.mark.parametrize("method", ["paired", "chisq"])
def test_ordered_targets_are_not_sets(method):
    expected = dict(method=method, targets=["first_field", "second_field"])
    assert not scope_review._same(expected, expected | dict(targets=expected["targets"][::-1]))


def test_scoped_model_text_alone_cannot_confirm(scoped, pilot):
    d, f, preview, sent = scoped
    offer, _ = preview("partial")
    pilot[2].review = lambda _: json.dumps(offer.sample)
    with pytest.raises(ai.AIError):
        offer.verify(d, d._scope_provider())
    assert sent == [offer.question] and not f.ran and not d.s.plans


def test_schema_and_single_use_receiver():
    box = tools.ProposalBox()
    only, = box.tools
    schema = only["inputSchema"]
    assert only["name"] == "propose_analysis" and not schema["additionalProperties"]
    assert set(schema["required"]) == {"method", "mode", "field", "levels", "request_id"}
    assert schema["properties"]["request_id"]["enum"] == [box.request_id]
    assert set(schema["properties"]["method"]["enum"]) == set(plan.METHODS)
    assert schema["properties"]["limit"]["type"] == "integer"
    for question, fields in CASES.values():
        box = tools.ProposalBox()
        args = fields | dict(request_id=box.request_id)
        assert not tool(box, args)["isError"]
        assert box.take() == args
        with pytest.raises(ai.AIError):
            box.take()


@pytest.mark.parametrize("fields", [
    FIRST | T | dict(limit=0), FIRST | T | dict(limit=True), FIRST | T | dict(field="age"),
    AGE | CHI | dict(field=""), AGE | CHI | dict(levels=["20"]), AGE | CORR,
    WOMEN | CORR | dict(controls=["age"]), PARTIAL | dict(controls=[]), PARTIAL | dict(kind="spearman"),
    BY_SEX | ANOVA | dict(group="gender"), WOMEN | ALPHA | dict(targets=[]),
    BY_GRADE | REG | dict(predictors=[]), BY_GRADE | ADJUSTED | dict(controls=["S2"]),
    BY_SEX | T | dict(order=["女"]), BY_SEX | CORR | dict(levels=[]),
    FIRST | dict(method="paired", targets=PAIR + ["age"]), AGE | CHI | dict(targets=["grade"]),
])
def test_schema_blocks_impossible_combinations(fields):
    box = tools.ProposalBox()
    tool(box, fields | dict(request_id=box.request_id))
    with pytest.raises(ai.AIError):
        box.take()
