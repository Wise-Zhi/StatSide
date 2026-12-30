"""In-memory checks for the typed proposal boundary. No model, files or SPSS."""

from copy import deepcopy
from types import SimpleNamespace

import pandas as pd
import pytest

from statside import ai, casework, cohorts, contrast, intent, plan, proposal, reference_choice, scope_review, selection, tools, tool_review
from statside.data import Dataset, Variable
from statside.scope_adapter import typed_sample


ALL = dict(mode="all", field="", levels=[])
FIRST = dict(mode="first", field="", levels=[], limit=30)
SPLIT = dict(mode="split", field="Campus", levels=["North", "东区", "West"])
ONLY = dict(mode="include", field="Campus", levels=["东区"])
T = dict(method="ttest", group="Arm", targets=["Score"], row="welch", order=["B", "A"])
R = dict(method="regression", outcome="post", predictors=["pre"], controls=["age", "Arm"])
C = dict(method="correlation", targets=["post", "Score"], kind="pearson", controls=[])


@pytest.fixture
def data():
    i = pd.RangeIndex(72)
    frame = pd.DataFrame(dict(pre=i % 17, post=(i * 5 + i // 3) % 23, age=i - 10,
                              Arm=[10, 40] * 36, Campus=[8, 20, 35] * 24,
                              q1=1 + i % 5, q2=1 + (i // 3) % 5))
    labels = {"Arm": {10: "A", 40: "B"}, "Campus": {8: "North", 20: "东区", 35: "West"}}
    variables = [Variable(k, "Before" if k == "pre" else k, value_labels=labels.get(k, {})) for k in frame]
    scale = dict(id="Score", name="Scale", items=["q1", "q2"], min=1, max=5, reverse=["q2"])
    return Dataset("synthetic.sav", "sav", frame, variables), {"scales": [scale], "missing": []}


def profile_for(ds):
    return dict(rows=len(ds.frame), variables=[
        dict(name=v.name, label=v.label, kind=v.kind, role="other", unique=ds.frame[v.name].nunique())
        for v in ds.variables])


def mapped(ds, setup, fields):
    box = tools.ProposalBox()
    _, failed = box.call("propose_analysis", dict(fields, request_id=box.request_id))
    assert not failed
    raw = box.take()
    raw.pop("request_id")
    profile = profile_for(ds)
    return scope_review._identifiers(raw, ai.describe(profile, setup), profile=profile, setup=setup)


def preview(ds, setup, sample):
    session = SimpleNamespace(ds=ds, _revision=1, link={}, profile={"variables": []})
    desk = SimpleNamespace(s=session, setup=setup, sure=True, stamp="s", key="k",
                           chat={"id": "c", "session": "s"}, _proposal_capable=lambda: True)
    house = SimpleNamespace(api="test", url="", model="test")
    offer, text = tool_review.preview(desk, house, "Review these fields", sample)
    assert offer and offer.sample == sample and text
    return text


def test_real_mapping_preserves_ids_order_and_split_without_parsing(data, monkeypatch):
    ds, setup = data
    raw = mapped(ds, setup, SPLIT | T | dict(targets=["Scale"]))
    before = deepcopy((raw, setup, ds.variables))
    frame = ds.frame.copy()

    def forbidden(*args, **kwargs):
        pytest.fail("A typed proposal must not be inferred from prose or compiled here")

    with monkeypatch.context() as m:
        for module, names in [(intent, ["read", "reference_request"]), (proposal, ["unrestricted", "expected"]),
                              (scope_review, ["match", "_identifiers"]), (contrast, ["resolve", "requested_order"]),
                              (plan, ["build"]), (tools, ["new_request_id"])]:
            for name in names:
                m.setattr(module, name, forbidden)
        sample = typed_sample(ds, setup, raw)
    assert sample["targets"] == ["Score"]
    assert sample["contrast"] == {"order": [40, 10], "row": "welch"}
    assert "B − A" in preview(ds, setup, sample)
    steps = proposal.steps(sample)
    assert [s["selection"]["levels"] for s in steps] == [["North"], ["东区"], ["West"]]
    assert all(s["order"] == [40, 10] and s["row"] == "welch" for s in steps)
    sample["targets"].clear()
    sample["levels"].reverse()
    assert (raw, setup, ds.variables) == before
    pd.testing.assert_frame_equal(ds.frame, frame)


@pytest.mark.parametrize("fields", [
    ALL | T, ALL | T | dict(targets=["Score", "pre"]), ALL | R, ALL | C,
    ALL | dict(method="paired", targets=["pre", "post"]),
    FIRST | T | dict(row="auto", order=[]), ONLY | T | dict(row="pooled", order=[]),
    ONLY | C, SPLIT | C, FIRST | C | dict(mode="last", kind="spearman"),
    C | dict(mode="adjust", field="", levels=[], controls=["age"]),
    FIRST | dict(method="paired", targets=["post", "Before"]),
    FIRST | dict(method="anova", group="Campus", targets=["Score", "post"]),
    SPLIT | dict(method="reliability", targets=["Score"]),
    ONLY | dict(method="descriptives", targets=["age", "Arm", "Score"]),
    dict(method="chisq", targets=["Campus", "Arm"], mode="at_least", field="age", levels=[], limit=0),
    dict(method="chisq", targets=["Arm", "Campus"], mode="at_most", field="age", levels=[], limit=20),
    SPLIT | R,
])
def test_existing_consumers_accept_typed_sample(data, fields):
    ds, setup = data
    raw = mapped(ds, setup, fields)
    sample = typed_sample(ds, setup, raw)
    preview(ds, setup, sample)
    steps = proposal.steps(sample)
    assert len(steps) == (len(raw["levels"]) if raw["mode"] == "split" else 1)
    built = plan.build(ds, setup, steps, limit=12, structured=True)
    assert len(built["specs"]) == len(steps)
    for i, step in enumerate(steps):
        assert step["method"] == raw["method"]
        for key in ("targets", "kind", "outcome", "group"):
            assert step.get(key) == raw.get(key)
        if raw["method"] == "regression":
            assert step["controls"] == ["age", "Arm"]
            assert step["predictors"] == ["pre"]
            assert "/METHOD=ENTER pre age Arm" in built["syntax"]
        if raw["method"] == "ttest":
            if raw["row"] == "auto":
                assert sample["contrast"] == {}
            else:
                assert step["row"] == raw["row"]
                assert step["order"] == ([40, 10] if raw["order"] else [10, 40])
        if raw["mode"] == "all":
            assert "selection" not in step
        else:
            levels = [raw["levels"][i]] if raw["mode"] == "split" else raw["levels"]
            assert step["selection"] == dict(mode=raw["mode"], field=raw["field"], levels=levels,
                                              limit=raw.get("limit", 0),
                                              controls=raw["controls"] if raw["mode"] == "adjust" else [])


def test_all_regression_waits_for_explicit_reference(data):
    ds, setup = data
    raw = mapped(ds, setup, ALL | R | dict(controls=["Arm", "Campus", "age"]))
    sample = typed_sample(ds, setup, raw)
    assert sample == raw and "reference" not in sample
    assert not proposal.steps(sample)
    preview(ds, setup, sample)
    desk = SimpleNamespace(s=SimpleNamespace(ds=ds), setup=setup)
    choice = reference_choice.Choice.reviewed(desk, SimpleNamespace(sample=sample))
    assert choice.field == "Campus" and choice.levels == ("North", "东区", "West")


@pytest.mark.parametrize("order", [
    ["West", "东区"], ["东区", "West"], ["North", "West"], ["West", "North"],
    ["North", "东区"], ["东区", "North"],
])
def test_current_preview_uses_compiled_groups_in_both_directions(data, order):
    ds, setup = data
    fields = ONLY | T | dict(group="Campus", levels=list(reversed(order)), order=order)
    sample = proposal.checked_scope(SimpleNamespace(s=SimpleNamespace(ds=ds, profile=profile_for(ds)), setup=setup),
                                    "id", dict(fields, request_id="id"))
    text = preview(ds, setup, sample)
    spec, = plan.build(ds, setup, tool_review.steps_for(sample), structured=True)["specs"]
    group = spec["refs"][0]
    assert [group.level_names[i] for i in contrast.indices(group, spec["contrast"])] == order
    assert " − ".join(order) in text and "Welch" in text
    assert not any(name in text for name in set(SPLIT["levels"]) - set(order))


def test_filter_preserves_selected_labels_and_maps_only_effective_comparison_groups(data):
    ds, setup = data
    fields = ONLY | T | dict(group="Campus", levels=["West", "东区"], order=["West", "东区"])
    sample = typed_sample(ds, setup, mapped(ds, setup, fields))
    assert "West − 东区" in preview(ds, setup, sample)
    step, = proposal.steps(sample)
    assert step["selection"]["levels"] == ["West", "东区"]
    assert step["order"] == [35, 20]
    assert plan.build(ds, setup, [step])["specs"][0]["codes"] == [35, 20]


@pytest.mark.parametrize("fields", [
    None, "welch", {}, FIRST | dict(method="syntax", syntax="..."),
    ALL | C | dict(controls=["age"]), ALL | R | dict(controls=["pre"]),
    ALL | dict(method="paired", targets=["pre", "post", "age"]),
    ALL | T | dict(targets=["Score", "Arm"]), ALL | T | dict(row="unknown"),
    FIRST | T | dict(order=["40", "10"]), FIRST | T | dict(order=["B", "B"]),
    FIRST | T | dict(group="Campus"), FIRST | T | dict(targets=["Arm"]),
    FIRST | T | dict(order=["b", "a"]), FIRST | T | dict(order=["B"]),
    SPLIT | T | dict(field="Arm", levels=["A", "B"]),
    SPLIT | T | dict(levels=["North", "东区"]), SPLIT | T | dict(levels=["West", "North", "东区"]),
    ONLY | C | dict(levels=["20"]), ONLY | C | dict(levels=["East"]), ONLY | C | dict(levels=SPLIT["levels"]),
    ONLY | C | dict(levels=["West", "West"]), ONLY | C | dict(controls=["age"]),
    FIRST | C | dict(limit=True), FIRST | C | dict(limit=2), FIRST | C | dict(limit=72),
    FIRST | C | dict(mode="at_least", field="age"), FIRST | T | dict(mode="at_most", field="age", limit=-1),
    FIRST | R | dict(mode="at_least", field="Campus"), FIRST | R | dict(controls=["pre"]),
    FIRST | R | dict(controls=["Campus"]), ALL | R | dict(controls=["Campus"], reference="North"),
    FIRST | R | dict(outcome="pre"), FIRST | R | dict(targets=["post"]),
    ONLY | T | dict(request_id="extra"), ONLY | T | dict(limit=0), ONLY | T | dict(question="..."),
    ONLY | C | dict(targets=["pre", "pre"]), ONLY | C | dict(targets=[None, "pre"]),
    ONLY | C | dict(targets=["Score_score", "pre"]), ONLY | C | dict(targets=["Before", "post"]),
    ONLY | C | dict(targets=["q1", "pre"]), ONLY | C | dict(kind="kendall"),
    FIRST | dict(method="paired", targets=["pre", "Arm"]), ONLY | dict(method="reliability", targets=["pre"]),
    C | dict(mode="adjust", field="", levels=[], controls=["age"], kind="spearman"),
    C | dict(mode="adjust", field="", levels=[], controls=["post"]),
    {k: v for k, v in (FIRST | T).items() if k != "order"},
])
def test_reject_instead_of_guessing_or_dropping_fields(data, fields):
    with pytest.raises(plan.PlanError):
        typed_sample(*data, fields)


@pytest.mark.parametrize("names", [["pre", "Before"], ["pre", "missing"]])
def test_mapping_can_make_valid_tokens_duplicate_or_unknown(data, names):
    ds, setup = data
    with pytest.raises(plan.PlanError):
        typed_sample(ds, setup, mapped(ds, setup, ONLY | C | dict(targets=names)))


def test_rejects_loss_of_a_group_in_just_one_stratum(data):
    ds, setup = data
    ds.frame.loc[ds.frame.Campus == 20, "Arm"] = 40
    with pytest.raises(plan.PlanError):
        typed_sample(ds, setup, SPLIT | T)


def test_ambiguous_labels_and_unresolved_reference_are_not_repaired(data):
    ds, setup = data
    ds.var("Campus").value_labels[8] = "WEST"
    for raw in (ONLY | C, ALL | R | dict(controls=["Campus"])):
        with pytest.raises(plan.PlanError):
            typed_sample(ds, setup, raw)


def test_checked_scope_accepts_only_bound_ids_without_reading_a_question(data, monkeypatch):
    ds, setup = data
    desk = SimpleNamespace(s=SimpleNamespace(ds=ds, profile=profile_for(ds)), setup=setup)
    fields = FIRST | dict(method="paired", targets=["post", "Before"], request_id="test")

    def forbidden(*args, **kwargs):
        pytest.fail("No local parsing or question-dependent planning is allowed")

    for module, name in [(scope_review, "match"), (intent, "read"), (proposal, "unrestricted"),
                         (selection, "parse"), (cohorts, "parse")]:
        monkeypatch.setattr(module, name, forbidden)
    sample = proposal.checked_scope(desk, "test", fields)
    assert sample["targets"] == ["post", "pre"]
    assert "request_id" not in sample
    with pytest.raises(ai.AIError):
        proposal.checked_scope(desk, "stale", fields)


@pytest.mark.parametrize("change", ["shadow", "scale", "missing", "misaligned", "index", "clean"])
def test_invalid_dictionary_or_setup_fails_before_preview(data, change):
    ds, setup = data
    if change == "shadow":
        setup["scales"][0]["id"] = "PRE"
    elif change == "scale":
        setup["scales"][0]["score"] = "unknown"
    elif change == "missing":
        setup["missing"] = [{"variable": "age", "value": float("nan")}]
    elif change == "misaligned":
        ds.frame = ds.frame.rename(columns={"age": "replacement"})
    elif change == "index":
        ds.frame.index = [0] * len(ds.frame)
    elif change == "clean":
        setup["clean"] = [{"id": "same"}]
    with pytest.raises(plan.PlanError):
        typed_sample(ds, setup, ONLY | C)


def test_missing_code_cannot_act_as_a_stratum(data):
    ds, setup = data
    setup["missing"] = [{"variable": "Campus", "value": 20}]
    for raw in (ONLY | C, SPLIT | R):
        with pytest.raises(plan.PlanError):
            typed_sample(ds, setup, raw)


def test_unobserved_reference_cannot_be_silently_dropped(data):
    ds, setup = data
    ds.var("Campus").value_labels[50] = "South"
    with pytest.raises(plan.PlanError):
        typed_sample(ds, setup, ALL | R | dict(controls=["Campus"]))


def test_partial_correlation_cannot_silently_choose_a_factor_reference(data):
    raw = C | dict(mode="adjust", field="", levels=[], controls=["age", "Campus"])
    with pytest.raises(plan.PlanError):
        typed_sample(*data, raw)


def test_labels_are_opaque_and_string_codes_remain_strings(data):
    ds, setup = data
    ds.frame["Arm"] = ds.frame["Arm"].map({10: "A1", 40: "Z9"})
    ds.var("Arm").kind = "string"
    ds.var("Arm").value_labels = {"A1": "Welch", "Z9": "均值减半"}
    fields = ALL | T | dict(row="pooled", order=["均值减半", "Welch"])
    sample = typed_sample(ds, setup, fields)
    assert sample["contrast"] == {"row": "pooled", "order": ["Z9", "A1"]}
    assert "均值减半 − Welch" in preview(ds, setup, sample)


def test_split_at_dictionary_limit_is_not_truncated_to_a_normal_batch(data):
    ds, setup = data
    ds.frame["Campus"] = ds.frame.index % 12
    names = [f"site {i}" for i in range(12)]
    ds.var("Campus").value_labels = dict(enumerate(names))
    raw = SPLIT | dict(method="descriptives", targets=["age"], levels=names)
    sample = typed_sample(ds, setup, raw)
    assert [step["selection"]["levels"] for step in proposal.steps(sample)] == [[s] for s in names]
    preview(ds, setup, sample)


def test_no_reference_menu_for_more_levels_than_the_dictionary_exposes(data):
    ds, setup = data
    ds.frame["Campus"] = ds.frame.index % 13
    ds.var("Campus").value_labels = {i: f"site {i}" for i in range(13)}
    with pytest.raises(plan.PlanError):
        typed_sample(ds, setup, ALL | R | dict(controls=["Campus"]))


def test_ambiguous_string_code_cannot_reverse_a_valid_label_order(data):
    ds, setup = data
    ds.frame["Arm"] = ds.frame["Arm"].map({10: "A", 40: "B"})
    ds.var("Arm").kind = "string"
    ds.var("Arm").value_labels = {"A": "B", "B": "A"}
    with pytest.raises(plan.PlanError):
        typed_sample(ds, setup, ALL | T)


def test_adjustment_must_be_representable_by_the_existing_control_compiler(data):
    ds, setup = data
    ds.frame = ds.frame.rename(columns={"age": "age.years"})
    ds.var("age").name = "age.years"
    raw = C | dict(mode="adjust", field="", levels=[], controls=["age.years"])
    with pytest.raises(plan.PlanError):
        typed_sample(ds, setup, raw)


def test_zero_threshold_preserves_missing_settings_and_exact_direction(data):
    ds, setup = data
    setup["missing"] = [{"variable": "age", "value": 2}]
    raw = dict(method="descriptives", mode="at_least", limit=0, field="age", levels=[], targets=["Score"])
    sample = typed_sample(ds, setup, raw)
    spec, = plan.build(ds, setup, proposal.steps(sample), structured=True)["specs"]
    assert spec["selection"]["limit"] == 0
    assert list(casework.selected_rows(plan.Context(ds, setup), spec)) == [i for i in range(10, 72) if i != 12]


def test_reference_must_be_a_single_control_not_a_focal_predictor(data):
    ds, setup = data
    ds.frame["Arm"] = ds.frame.index % 4
    ds.var("Arm").value_labels = {k: f"cohort {k}" for k in range(4)}
    for roles in [dict(predictors=["pre", "Campus"], controls=["age"]),
                  dict(predictors=["pre"], controls=["Campus", "Arm"])]:
        with pytest.raises(plan.PlanError):
            typed_sample(ds, setup, ALL | R | roles)
