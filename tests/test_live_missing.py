"""Replay SPSS persisting MISSING VALUES in its next dictionary snapshot."""
from copy import deepcopy

import pyreadstat
import pytest

import test_desk
from statside import clean_tools, cleaning, scoring
from statside.data import DataError
from test_desk import me, my_files, ask  # noqa: F401
from test_proposal import pilot, F1, PROPOSALS  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")
QUESTION = "用社会支持、性别和年龄预测焦虑，做多元线性回归。"
STEP = {"method": "regression", "outcome": "S1", "predictors": ["S2", "gender", "age"]}


@pytest.fixture
def replay(pilot, tmp_path, monkeypatch):
    d, f, script, sent, _ = pilot
    ds = d.s.ds
    original = deepcopy(ds)
    assert not ds.var("age").missing_ranges and d._proposal_current()
    assert not d.setup["missing"] and not d.s.live_missing()
    assert len(ds.valid("age")) == 326 and ds.valid("age").eq(999).sum() == 4
    d.setup["missing"] = [{"variable": "age", "value": 999}]
    prepared = d.s._prepare_tool(QUESTION, d.setup, [STEP])
    assert "MISSING VALUES age (999)." in prepared["syntax"]
    data = tmp_path / "saved.sav"

    def snapshot(missing=None, edit_cell=False, edit_label=False):
        frame = original.frame.copy()
        labels = {v.name: v.label for v in original.variables}
        if edit_cell:
            frame.loc[0, "age"] += 1
        if edit_label:
            labels["gender"] = "changed"
        pyreadstat.write_sav(frame, str(data), column_labels=labels, missing_ranges=missing,
                            variable_value_labels={v.name: v.value_labels for v in original.variables if v.value_labels})
        monkeypatch.setattr(test_desk, "SAV", data)

    def run():
        f.outputs = ["sav_regression"]
        result = d.s.run(prepared)
        assert len(f.ran) == 1 and d.s.done
        counts = result["steps"][0]["sample_audit"]["counts"]
        assert counts and counts[0]["observed"] == counts[0]["expected"] == 319
        assert ds.variables == original.variables
        assert ds.frame.equals(original.frame)

    snapshot()
    assert d._proposal_current()
    return d, f, snapshot, run, sent, script


def test_prepared_missing_rule_cannot_become_a_live_declaration(replay):
    d, f, _, _, sent, script = replay
    assert d.setup["missing"] and not d.s.live_missing()
    ask(d, f, "/new")
    assert not d.setup["missing"] and not d.s.live_missing() and d._proposal_current()
    assert not d.s.plans and not d.s.done and not f.ran and not sent and not script.turns


def test_clean_review_rechecks_live_missing_and_scoring_cannot_undo_it(replay):
    d, f, snapshot, run, _, _ = replay
    run()
    snapshot({"age": [999]})
    current, _ = cleaning._current(d, d._publication_source(), d._scope_provider())
    assert not d.s.ds.var("age").missing_ranges
    assert current.var("age").missing_ranges == [(999, 999)]
    box = clean_tools.Receiver(d.s, current)
    facts, bad = box.call("inspect_clean", {"fields": ["age"], "checks": [
        {"field": "age", "op": "equal", "value": 999},
        {"field": "age", "op": "outside", "low": 0, "high": 100}]})
    field, = facts["fields"]
    assert not bad and facts["match_counts"] == [4, 0]
    assert (field["valid"], field["declared_missing"], field["system_missing"]) == (322, 4, 0)
    with pytest.raises(DataError, match="SPSS"):
        scoring.candidate(d, [], [])
    assert d.setup["missing"] == d.s.live_missing() == [{"variable": "age", "value": 999}]
    assert d._proposal_current() and len(f.ran) == 1


def test_only_after_execution_and_on_the_same_dataset(replay):
    d, f, snapshot, run, sent, script = replay
    snapshot({"age": [999]})
    assert not d._proposal_current()  # Preparation cannot change the expected dictionary.
    snapshot()
    run()
    snapshot({"age": [999]})
    assert d._proposal_current()
    ask(d, f, "/new")
    assert not d.s.done and d._proposal_current()
    assert d.setup["missing"] == d.s.live_missing() == [{"variable": "age", "value": 999}]
    assert not d.sure and d._score_offer and not d._scope_offer
    ask(d, f, "确认计分")
    assert d.sure and not d._score_offer and not sent and not script.turns
    script.send(F1, PROPOSALS[F1])
    assert len(script.turns) == 1 and not sent and not d.s.plans
    offer = d._scope_offer
    assert offer and offer.sample["field"] == "gender" and offer.sample["levels"] == ["女"]

    def review(request):
        assert request["user_message"] == F1 and request["proposal"] == offer.sample
        return request["review_id"]

    script.review = review
    verified = d._scope_offer.verify(d, d._scope_provider())
    assert verified[0]["selection"]["levels"] == ["女"]
    assert sent == [F1]  # No stale-state rejection before the model handoff.
    assert len(f.ran) == 1 and not d.s.done and not d.s.plans


@pytest.mark.parametrize("mutation", ["removed", "other_value", "other_field", "range", "value", "label", "rules", "reopen"])
def test_unexpected_change_after_missing_command_is_still_blocked(replay, mutation):
    d, _, snapshot, run, _, _ = replay
    run()
    codes = {"age": [999]}
    if mutation == "removed":
        codes = {}
    elif mutation == "other_value":
        codes = {"age": [998]}
    elif mutation == "other_field":
        codes["gender"] = [999]
    elif mutation == "range":
        codes = {"age": [{"lo": 998, "hi": 999}]}
    elif mutation == "rules":
        d.setup["missing"] = []
    elif mutation == "reopen":
        d.s.open(d.s.ds.filename, d.s.content, d.s.link)
    snapshot(codes, edit_cell=mutation == "value", edit_label=mutation == "label")
    assert not d._proposal_current()
