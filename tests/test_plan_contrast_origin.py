"""A reviewed plan binds the user's full turn to the exact item(s) selected on screen."""

from copy import deepcopy

import pytest

from statside import display, lang, plan
from statside.data import DataError
from test_contrast_session import word
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


MIXED = "女生减男生的焦虑用 Welch 独立样本 t 检验；焦虑与社会支持用 Pearson 相关。"
ENGLISH = ("Run Welch's independent samples t test for anxiety by gender (women minus men); "
           "anxiety versus social support, Pearson correlation.")
BOTH = "分别比较男女的焦虑和社会支持，两项都用 Welch，女生减男生。"
T = {"method": "ttest", "group": "gender", "targets": ["S1"]}
U = T | {"targets": ["S2"]}
CORR = {"method": "correlation", "targets": ["S1", "S2"], "kind": "pearson"}
WELCH = {"row": "welch", "order": [2, 1]}
POOLED = {"row": "pooled", "order": [1, 2]}


def item(*steps, caption=None):
    if caption is None:
        step, = steps
        caption = {"ttest": "比较男女焦虑" if step["targets"] == ["S1"] else "比较男女社会支持",
                   "correlation": "焦虑与社会支持的相关"}[step["method"]]
    return {"question": caption, "why": "Check the stated hypothesis", "steps": deepcopy(list(steps))}


def idle(h):
    assert not h.f.ran and not h.d.s.plans and not h.d.s.done
    assert not h.d.chat["plans"] and not h.d.chat.get("report")


def propose(h, question, items, **extra):
    original = deepcopy(items)
    result, bad = h.send(question, "propose_plan", {"items": items, **extra})
    assert items == original
    assert not h.reviews
    idle(h)
    return result, bad


def preview(h, question, items):
    result, bad = propose(h, question, items)
    assert not bad and result.get("waiting") and result["executed"] is False, result
    d = h.d
    kind, shown, _ = d.brain.live.box.wants
    assert kind == "plan" and len(shown) == len(items)
    assert d.agreed == shown and d.agreed is not shown
    screen = "\n".join(d.log[-1][1])
    for i, (entry, source) in enumerate(zip(shown, items, strict=True), 1):
        assert entry["request"] == question
        assert entry["steps"] == source["steps"] and entry["question"] == " / ".join(entry["titles"])
        assert f"{i}. " in screen and source["why"] not in screen
        assert len(entry["titles"]) == len(source["steps"])
        assert all(title in screen for title in entry["titles"])
    return shown


def choose(h, label, *outputs, allow):
    # Use the numbered option the desk actually offered. Keep all live checks enabled.
    number = h.d.choices.index(label) + 1
    h.f.outputs = list(outputs)
    h.allow = allow
    try:
        ask(h.d, h.f, str(number))
    finally:
        h.allow = False
    assert not h.d.agreed


def assert_reviewed(h, question, selected):
    review, = h.reviews
    assert review["user_message"] == question and review["review_id"] != h.turns[0][1]
    assert review["proposal"]["approved_plan"] == selected


def veto(h, question, selected, label="就按这个做"):
    h.f.during = lambda: pytest.fail("A vetoed plan reached the execution adapter")
    choose(h, label, allow=False)
    assert_reviewed(h, question, selected)
    assert len(h.turns) == 1 and h.d.s.analysis_hold
    assert not h.d.choices and not h.d._scope_offer and not h.d._score_offer
    idle(h)


@pytest.mark.parametrize("choice,position,row,direction,stat,other,ci", [
    (WELCH, 1, "Welch", "女 − 男", "t(319.663) = 1.438", "t(321)", "95% CI [−0.438, 2.820]"),
    (POOLED, 2, "等方差", "男 − 女", "t(321) = −1.426", "t(319.663)", "95% CI [−2.834, 0.452]"),
], ids=["welch-first", "pooled-second"])
def test_only_selected_item_keeps_row_sign_and_origin_through_review_and_word(
        typed, choice, position, row, direction, stat, other, ci):
    d = typed.d
    question = MIXED if position == 1 else MIXED.replace("Welch", "等方差").replace("女生减男生", "男生减女生")
    selected = item(T | choice)
    items = [item(CORR)]
    items.insert(position - 1, selected)
    shown = preview(typed, question, items)
    title, = shown[position - 1]["titles"]
    assert row in title and direction in title
    assert [x["steps"] for x in shown if x["question"] != title] == [[CORR]]
    choose(typed, f"只做第 {position} 条", "sav_ttest", allow=True)
    assert_reviewed(typed, question, [shown[position - 1]])
    assert len(typed.f.ran) == 1 and not typed.f.outputs
    run, = d.s.done.values()
    assert run["plan_request"] == question and run["question"] == title
    assert run["steps"] == [T | choice] == d.chat["plans"][-1][1]
    left, right = choice["order"]
    assert f"组码 {left} 减 {right}" in run["syntax"] and "T-TEST GROUPS=gender(1 2)" in run["syntax"]
    assert "CORRELATIONS" not in run["syntax"] and "CORRELATIONS" not in typed.f.ran[0]
    assert question not in run["syntax"] and selected["question"] not in run["syntax"]
    contrast, = run["result"]["steps"][0]["table"]["contrasts"]
    assert contrast["row"] == choice["row"] and contrast["groups"] == direction.split(" − ")
    assert contrast["difference"] == pytest.approx(1.191 if left == 2 else -1.191, abs=.0001)
    for text in ("\n".join(display.review_output(run)), word(d)):
        assert row in text and direction in text
        assert question in text and title in text
        assert stat in text and other not in text and ci in text
    # The old option must be ordinary input after its one use.
    typed.send(f"只做第 {position} 条", "ask_user", {"question": "需要哪个方案？", "options": ["原方案", "新方案"]})
    assert len(typed.f.ran) == 1 and not d.agreed
    assert_reviewed(typed, question, [shown[position - 1]])
    assert not d._score_offer and not d._scope_offer and not d.chat.get("report")


def test_whole_plan_keeps_operands_and_separate_evidence_across_methods(typed):
    lang.use("en")
    q = ("Run Welch's independent samples t test for anxiety by gender (women minus men); "
         "then calculate the Pearson correlation between anxiety and social support.")
    shown = preview(typed, q, [item(T | WELCH), item(CORR)])
    assert shown[0]["steps"] == [T | WELCH] and shown[1]["steps"] == [CORR]
    choose(typed, "Go ahead with this plan", "sav_ttest", "sav_correlation", allow=True)
    assert_reviewed(typed, q, shown)
    assert len(typed.f.ran) == 2 and not typed.f.outputs
    a, b = typed.d.s.done.values()
    assert a["plan_request"] == b["plan_request"] == q
    assert a["record_ref"] != b["record_ref"]
    assert a["steps"] == [T | WELCH] and b["steps"] == [CORR]
    assert "t(319.663) = 1.438" in a["result"]["steps"][0]["lines"][0]
    assert "r(321) = −.34" in b["result"]["steps"][0]["lines"][0]
    assert "T-TEST" not in b["syntax"] and "CORRELATIONS" not in a["syntax"]


@pytest.mark.parametrize("tool", ["propose_analysis", "set_scales", "write_report"])
def test_summary_cannot_spend_plan_approval_on_another_action(typed, monkeypatch, tool):
    d = typed.d
    setup = deepcopy(d.setup)
    shown = preview(typed, MIXED, [item(T | WELCH), item(CORR)])
    run = typed.run

    def summary(text):
        reply = run(text)  # The SDK double checks that the approved result already exists.
        channel = d.listening.channel
        if tool in {x["name"] for x in channel.tools}:
            args = {
                "propose_analysis": {"request_id": channel.request_id, "mode": "all", "steps": [deepcopy(CORR)]},
                "set_scales": {"evidence": MIXED, "scales": [{"id": "S1", "name": "焦虑", "reverse": ["Q3"]}]},
                "write_report": {},
            }
            channel.call(tool, args[tool])
        return reply

    monkeypatch.setattr(typed, "run", summary)
    choose(typed, "只做第 1 条", "sav_ttest", allow=True)
    assert_reviewed(typed, MIXED, [shown[0]])
    assert len(typed.f.ran) == 1 and "CORRELATIONS" not in typed.f.ran[0]
    assert d.sure and d.setup == setup and not d.chat.get("report")
    assert not list(d.file.parent.glob("*.docx"))
    assert [record["steps"] for record in d.s.done.values()] == [[T | WELCH]]


@pytest.mark.parametrize("options", [{"row": "pooled"}, {"order": [1, 2]}, POOLED], ids=["row", "order", "both"])
def test_reviewer_veto_of_second_item_stops_even_the_first_item(typed, options):
    second = T | WELCH | options
    shown = preview(typed, MIXED, [item(CORR), item(second)])
    veto(typed, MIXED, shown)


@pytest.mark.parametrize("bad_choice", [{"row": "pooled"}, {"order": [1, 2]}], ids=["row", "order"])
def test_selecting_one_item_cannot_override_the_user_shared_contrast(typed, bad_choice):
    second = T | WELCH | bad_choice
    shown = preview(typed, BOTH, [item(U | WELCH), item(second)])
    veto(typed, BOTH, [shown[1]], "只做第 2 条")


def test_an_unlisted_reply_cannot_confirm_a_plan(typed):
    preview(typed, MIXED, [item(T | WELCH), item(CORR)])
    assert "读" not in typed.d.choices
    typed.allow = True
    typed.f.during = lambda: pytest.fail("An unrelated reply submitted the pending plan")
    typed.send("读", "ask_user", {"question": "需要读什么？", "options": ["问卷", "结果"]})
    assert not typed.reviews and not typed.d.agreed
    idle(typed)


def test_caption_cannot_hide_the_actual_outcome_from_the_person_approving(typed):
    items = [item(U | WELCH, caption="比较男女焦虑"), item(CORR, caption="两个量表的相关")]
    propose(typed, MIXED, items)
    first = "\n".join(typed.d.log[-1][1]).partition("  2. ")[0]
    assert not typed.d.agreed or "社会支持" in first or "S2" in first, first


def test_plan_rationale_cannot_present_a_fabricated_result_before_execution(typed):
    first = item(T | WELCH)
    first["why"] = "SPSS 已完成检验，t(321) = 9.999，p < .001。"
    start = len(typed.d.log)
    propose(typed, MIXED, [first, item(CORR)])
    displayed = "\n".join(line for who, lines in typed.d.log[start:] if who != "我" for line in lines)
    assert "9.999" not in displayed and "SPSS 已完成检验" not in displayed


def test_plan_captions_and_reasons_never_supply_computed_evidence(typed):
    first = item(U | WELCH, caption="t(321) = 7.777")
    first["why"] = "p = .0004"
    propose(typed, MIXED, [first, item(CORR)], cannot=["r = 0.917"])
    text = "\n".join(typed.d.log[-1][1])
    assert typed.d.agreed and all(token not in text for token in ("7.777", ".0004", "0.917"))
    assert "社会支持" in text.partition("  2. ")[0] and "女 − 男" in text
    assert "Pearson" in text and "尚未运行" in text


@pytest.mark.parametrize("choice", ["只做第 2 条", "就按这个做"])
def test_mixed_plan_offers_only_independent_items_and_keeps_syntax_consent(typed, choice):
    from test_free import FACTOR
    custom = {"method": "syntax", "syntax": FACTOR, "title": "t = 8.888", "reason": "p = .0003"}
    propose(typed, MIXED, [item(CORR), item(custom, caption="p = .0002")])
    d = typed.d
    text = "\n".join(d.log[-1][1])
    assert "就按这个做" not in d.choices and "只做第 2 条" in d.choices
    assert "单独" in text and "8.888" not in text and ".0003" not in text
    prompt = ask(d, typed.f, choice)
    idle(typed)
    assert not typed.reviews
    if choice == "只做第 2 条":
        assert d.asked and "FACTOR" in prompt and ".0003" not in prompt and "8.888" not in prompt
        ask(d, typed.f, "不用")
        idle(typed)
    else:
        assert not d.asked and not d.agreed


@pytest.mark.parametrize("question,choice", [
    (MIXED, WELCH),
    (MIXED.replace("Welch", "等方差").replace("女生减男生", "男生减女生"), POOLED),
    (ENGLISH, WELCH),
    (ENGLISH.replace("Welch's", "a pooled").replace("women minus men", "men minus women"), POOLED),
])
def test_second_comparison_uses_only_its_typed_row_and_order(typed, question, choice):
    if question.isascii():
        lang.use("en")
    shown = preview(typed, question, [item(CORR), item(T | choice)])
    assert shown[0]["steps"] == [CORR] and shown[1]["steps"] == [T | choice]
    title, = shown[1]["titles"]
    assert ("女 − 男" if choice == WELCH else "男 − 女") in title
    assert ("Welch" if choice == WELCH else "pooled" if question.isascii() else "等方差") in title


@pytest.mark.parametrize("question,expected", [
    (BOTH, WELCH),
    (BOTH.replace("Welch", "等方差").replace("女生减男生", "男生减女生"), POOLED),
    ("Compare anxiety and social support by gender using independent t-tests. "
     "Use Welch for both tests, women minus men.", WELCH),
    ("Run t-tests for anxiety and social support by gender. "
     "For all comparisons use the pooled row, men minus women.", POOLED),
    ("Compare anxiety and social support by gender. "
     "Use Welch for both anxiety and social support, women minus men.", WELCH),
    ("Compare anxiety and social support by gender. "
     "Use the pooled row for both social support and anxiety, men minus women.", POOLED),
])
def test_explicit_shared_contrast_is_proposed_for_each_comparison(typed, question, expected):
    if question.isascii():
        lang.use("en")
    shown = preview(typed, question, [item(U | expected), item(T | expected)])
    assert [x["steps"] for x in shown] == [[U | expected], [T | expected]]
    assert all(("女 − 男" if expected == WELCH else "男 − 女") in x["titles"][0] for x in shown)


@pytest.mark.parametrize("question", [
    "比较男女的焦虑和社会支持，第一项用 Welch，第二项不指定。",
    "比较男女焦虑和社会支持，第一项用 Welch，第二项用等方差。",
    "比较男女的焦虑和社会支持，用 Welch，女生减男生。",
    "Compare both men and women on anxiety and social support. Use Welch for the first test.",
    "Compare anxiety and social support by gender for both men and women. Use Welch.",
    "Run t-tests for anxiety and social support by gender. For the first, women minus men.",
])
@pytest.mark.parametrize("complete", [False, True])
def test_ambiguous_turn_is_preserved_without_implying_consent(typed, question, complete):
    first, second = (T | POOLED, U | WELCH) if complete else (T, U)
    shown = preview(typed, question, [item(first), item(second)])
    assert [x["steps"] for x in shown] == [[first], [second]]
    assert not typed.d.s.done and not typed.d.s.plans
    veto(typed, question, shown)


def test_ordinary_unqualified_comparisons_do_not_acquire_a_contrast(typed):
    shown = preview(typed, "分别比较男女的焦虑和社会支持。", [item(T), item(U)])
    assert [x["steps"] for x in shown] == [[T], [U]]


@pytest.mark.parametrize("caption", ["比较男女焦虑，男生减女生", "比较男女焦虑，选等方差行"])
def test_contradictory_model_caption_does_not_rewrite_the_real_method(typed, caption):
    shown = preview(typed, MIXED, [item(T | WELCH, caption=caption), item(CORR)])
    title, = shown[0]["titles"]
    assert "Welch" in title and "女 − 男" in title and "男 − 女" not in title
    assert shown[0]["question"] == title != caption and shown[0]["request"] == MIXED
    veto(typed, MIXED, [shown[0]], "只做第 1 条")


def test_model_caption_cannot_supply_a_row_for_an_order_only_instruction(typed):
    question = MIXED.replace("Welch ", "")
    auto = T | {"row": "auto", "order": [2, 1]}
    shown = preview(typed, question, [item(auto, caption="比较男女焦虑，选等方差行"), item(CORR)])
    assert shown[0]["steps"] == [auto]
    title, = shown[0]["titles"]
    assert "按莱文检验选行" in title and "女 − 男" in title and "等方差" not in title
    veto(typed, question, [shown[0]], "只做第 1 条")


def test_an_explicit_direction_alone_preserves_the_automatic_row(typed):
    question = MIXED.replace("Welch ", "")
    shown = preview(typed, question, [item(T | {"order": [2, 1]}), item(CORR)])
    assert "按莱文检验选行" in shown[0]["titles"][0]
    choose(typed, "只做第 1 条", "sav_ttest", allow=True)
    run, = typed.d.s.done.values()
    assert run["steps"] == [T | {"row": "auto", "order": [2, 1]}]
    assert run["plan_request"] == question and "t(321) = 1.426" in word(typed.d)


@pytest.mark.parametrize("together", [False, True])
def test_plan_preview_preserves_multiple_outcomes_in_one_item(typed, together):
    tests = [T | {"targets": ["S1", "S2"]}] if together else [T, U]
    steps = [test | WELCH for test in tests]
    items = [item(*steps, caption="比较男女焦虑和社会支持"), item(CORR)]
    shown = preview(typed, BOTH, items)
    assert [x["steps"] for x in shown] == [steps, [CORR]]
    assert all("Welch" in title and "女 − 男" in title for title in shown[0]["titles"])


@pytest.mark.parametrize("question", [
    "第一项比较男女焦虑，第二项比较男女社会支持，两项都用 Welch，女生减男生。",
    "Compare anxiety first and social support second. For both tests use Welch, women minus men.",
])
def test_named_items_keep_separate_steps_with_the_same_choice(typed, question):
    shown = preview(typed, question, [item(T | WELCH), item(U | WELCH)])
    assert [x["steps"] for x in shown] == [[T | WELCH], [U | WELCH]]


@pytest.mark.parametrize("question", [
    "Compare anxiety and social support by gender. Use Welch for both women and men.",
    "Compare anxiety and social support by gender. Use Welch for both anxiety and age.",
    "Compare anxiety and social support by gender. Use Welch for both anxiety and anxiety.",
    "Compare anxiety and social support by gender. Use Welch for both anxiety and social support only for women.",
    "分别比较男女的焦虑和社会支持，焦虑用 Welch。",
    "比较男女的焦虑和社会支持，两项都用 Welch，仅焦虑女生减男生。",
    "Use Welch for both tests, women minus men for anxiety only.",
    "Compare both outcomes by gender. Use Welch only for anxiety.",
    "比较男女焦虑和社会支持，两个检验的组序都用女生减男生，第一项用 Welch。",
    "按性别比较焦虑和社会支持，都做独立样本 t 检验。焦虑用 Welch，女生减男生。",
    "比较男女焦虑和社会支持。两项都用 Welch，焦虑女生减男生。",
    "Compare both outcomes by gender. Use Welch for anxiety.",
    "For both t-tests use Welch, women minus men for social support.",
    "S1 和 S2 都按性别比较，S1 女生减男生。",
])
def test_clarification_on_a_new_turn_cannot_approve_a_previous_shared_choice(typed, question):
    preview(typed, BOTH, [item(T | WELCH), item(U | WELCH)])
    options = ["仅焦虑", "焦虑和社会支持"]
    result, bad = typed.send(question, "ask_user", {"question": "哪些比较需要指定检验行和方向？", "options": options})
    assert not bad and result.get("waiting")
    assert typed.turns[0][1] != typed.turns[1][1]
    assert not typed.d.agreed and typed.d.choices == options
    assert not typed.reviews
    idle(typed)


@pytest.mark.parametrize("change", [
    {"group": "unknown", "targets": ["S1", "S2"]},
    {"targets": ["S1", "unknown"]}, {"row": "forged"}, {"order": [1, 1]},
    {"order": [2, "女"]}, {"order": [2, 99]}, {"order": [True, 2]},
])
def test_an_invalid_comparison_can_be_revised_without_losing_the_item_number(typed, change):
    result, bad = propose(typed, MIXED, [item(CORR), item(T | WELCH | change)])
    # The tool acknowledges receipt first. Validation completes at the end of the SDK turn.
    assert not bad and result.get("waiting") and result["executed"] is False
    assert "第 2 条不成立" in "\n".join(typed.d.log[-1][1])
    assert typed.d.s.analysis_hold and not typed.d.agreed and not typed.d.brain.live.box.wants
    assert not typed.d.choices
    preview(typed, MIXED, [item(CORR), item(T | WELCH)])
    assert typed.turns[0][1] != typed.turns[1][1]


@pytest.mark.parametrize("level,key,value", [
    ("plan", "request", "伪造原问题"), ("plan", "plan_request", "伪造来源"),
    ("plan", "request_id", "stale-request"), ("item", "request", "伪造来源"),
    ("item", "titles", ["Welch · 女 − 男"]), ("item", "approved", True),
    ("step", "reference", {"field": "gender", "level": "男"}),
])
def test_tool_cannot_forge_provenance_approval_or_titles(typed, level, key, value):
    items = [item(CORR), item(T | POOLED)]
    extra = {}
    if key == "request_id":
        _, failed = typed.send("核对性别编码。", "inspect_variables", {"fields": ["gender"]})
        assert not failed
        value = typed.turns[-1][1]
    target = {"plan": extra, "item": items[1], "step": items[1]["steps"][0]}[level]
    target[key] = value
    result, bad = propose(typed, MIXED, items, **extra)
    assert bad and result.get("error")
    assert not typed.d.agreed and not typed.d.choices and not typed.d.brain.live.box.wants
    assert typed.d.s.analysis_hold


@pytest.mark.parametrize("change", [
    "source", "caption", "title", "row", "order", "other-item", "item-order", "chat", "setup", "stamp",
])
def test_approval_binds_the_entire_preview_even_when_selecting_one_item(typed, change):
    d = typed.d
    preview(typed, MIXED, [item(T | WELCH), item(CORR)])
    first, second = d.agreed
    if change == "source":
        first["request"] = BOTH
    elif change == "caption":
        first["question"] = "另一项比较"
    elif change == "title":
        first["titles"][0] = "等方差 · 男 − 女"
    elif change == "row":
        first["steps"][0]["row"] = "pooled"
    elif change == "order":
        first["steps"][0]["order"].reverse()
    elif change == "other-item":
        second["steps"][0]["kind"] = "spearman"
    elif change == "item-order":
        d.agreed.reverse()
    elif change == "chat":
        d.chat["id"] = "other-chat"
    elif change == "setup":
        d.setup["scales"][0]["reverse"] = []
    else:
        d.stamp = "different-data"
    choose(typed, "只做第 1 条", "sav_ttest", allow=True)
    assert d.s.analysis_hold and not typed.reviews
    idle(typed)


@pytest.mark.parametrize("change", ["plan_request", "question", "row", "order", "statistic"])
def test_changed_record_cannot_be_shown_as_verified_or_exported(typed, change):
    d = typed.d
    preview(typed, MIXED, [item(T | WELCH), item(CORR)])
    choose(typed, "只做第 1 条", "sav_ttest", allow=True)
    run, = d.s.done.values()
    assert not d.s.review_issue(run)
    if change in ("plan_request", "question"):
        run[change] = "伪造来源"
    elif change == "statistic":
        run["result"]["steps"][0]["lines"][0] = "t(319.663) = 9.999"
    else:
        run["steps"][0][change] = deepcopy(POOLED[change])
    assert d.s.review_issue(run)
    with pytest.raises(DataError):
        word(d)
    d.check()
    reply = "\n".join(d.log[-1][1])
    assert "伪造来源" not in reply and "9.999" not in reply and "t(319.663)" not in reply
    assert len(typed.f.ran) == 1 and not d.chat.get("report")


# Compatibility for direct callers of the legacy helper, separate from Harness turns.
@pytest.mark.parametrize("ending", [
    "Use Welch for both women and men.", "Use Welch for both anxiety and age.",
    "Use Welch for both anxiety and anxiety.", "Use Welch for both anxiety and social support only for women.",
])
def test_named_shared_contrast_must_identify_both_distinct_outcomes(sav, ending):
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        plan.proposal_contrasts(s.ds, setup, [item(T), item(U)], "Compare anxiety and social support by gender. " + ending)


@pytest.mark.parametrize("together", [False, True])
def test_contrast_scope_counts_outcomes_not_item_boundaries(sav, together):
    s, _, setup = sav
    tests = [T | {"targets": ["S1", "S2"]}] if together else [T, U]
    items = [{"question": "比较男女焦虑和社会支持", "steps": tests}, item(CORR)]
    checked = plan.proposal_contrasts(s.ds, setup, items, BOTH)
    assert checked == [[test | WELCH for test in tests], [CORR]]
    with pytest.raises(plan.PlanError):
        plan.proposal_contrasts(s.ds, setup, items, "分别比较男女的焦虑和社会支持，焦虑用 Welch。")


@pytest.mark.parametrize("question", [
    "比较男女的焦虑和社会支持，两项都用 Welch，仅焦虑女生减男生。",
    "Use Welch for both tests, women minus men for anxiety only.",
    "Compare both outcomes by gender. Use Welch only for anxiety.",
    "比较男女焦虑和社会支持，两个检验的组序都用女生减男生，第一项用 Welch。",
    "按性别比较焦虑和社会支持，都做独立样本 t 检验。焦虑用 Welch，女生减男生。",
    "比较男女焦虑和社会支持。两项都用 Welch，焦虑女生减男生。",
    "Compare both outcomes by gender. Use Welch for anxiety.",
    "For both t-tests use Welch, women minus men for social support.",
    "S1 和 S2 都按性别比较，S1 女生减男生。",
])
def test_a_shared_choice_does_not_authorize_a_local_exception(sav, question):
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        plan.proposal_contrasts(s.ds, setup, [item(T | WELCH), item(U | WELCH)], question)


@pytest.mark.parametrize("question", [
    "第一项比较男女焦虑，第二项比较男女社会支持，两项都用 Welch，女生减男生。",
    "Compare anxiety first and social support second. For both tests use Welch, women minus men.",
])
def test_named_items_can_end_with_one_explicit_shared_instruction(sav, question):
    s, _, setup = sav
    assert plan.proposal_contrasts(s.ds, setup, [item(T), item(U)], question) == [[T | WELCH], [U | WELCH]]
