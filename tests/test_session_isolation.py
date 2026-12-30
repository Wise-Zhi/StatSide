"""Exercise dataset changes using only the bundled synthetic survey and recorded tables."""

from types import SimpleNamespace

import pytest

from conftest import ROOT, make_sample
from statside import report
from statside.data import DataError
from statside.server import Session
from test_server import words
from test_desk import ask, my_files  # noqa: F401
from test_desktop_harness_integrity import confirmed, desktop  # noqa: F401
from test_sdk_recovery import EXPLAIN, sdk  # noqa: F401


def replay(syntax, link):
    table = "sav_reliability" if "RELIABILITY" in syntax else "sav_descriptives"
    return (ROOT / "tests/spss27" / f"{table}.xml").read_bytes()


def open_survey(session, path="", name="Survey"):
    content = (make_sample.HERE / "焦虑问卷_模拟.sav").read_bytes()
    link = {"path": path, "name": name, "cases": 326, "variables": 26}
    profile = session.open("survey.sav", content, link)
    return {"scales": profile["scales"], "missing": [{"variable": "age", "value": 999}]}


def reliability(session, setup):
    # Item-level reliability uses the same table for total and mean scoring.
    return session.prepare("焦虑和社会支持的信度", setup, [{"method": "reliability", "targets": ["S1", "S2"]}])


def scoring_warning(session, setup, score):
    setup["scales"][0]["score"] = score
    session.run(reliability(session, setup))
    _, doc = session.report({"setup": setup})
    return report.LATE in words(doc)


def test_same_filename_in_two_folders_keeps_two_original_scoring_rules():
    s = Session(runner=replay)
    assert not scoring_warning(s, open_survey(s, "C:/A/survey.sav"), "sum")
    assert not scoring_warning(s, open_survey(s, "C:/B/survey.sav"), "mean")
    assert scoring_warning(s, open_survey(s, "C:/A/sub/../survey.sav", "Reopened"), "mean")
    assert scoring_warning(s, open_survey(s, "C:/B/survey.sav"), "sum")


@pytest.mark.parametrize("known_owner", [True, False])
def test_unsaved_names_are_local_to_the_spss_instance(known_owner):
    class Desktop:
        def run(self, syntax, link):
            return replay(syntax, link)

    desk = Desktop()
    first = SimpleNamespace(owner=17) if known_owner else object()
    desk.bridge = first
    s = Session(runner=desk.run)
    assert not scoring_warning(s, open_survey(s), "sum")
    assert not scoring_warning(s, open_survey(s, name="Other"), "mean")
    desk.bridge = SimpleNamespace(owner=29) if known_owner else object()
    assert not scoring_warning(s, open_survey(s), "mean")
    desk.bridge = SimpleNamespace(owner=17) if known_owner else first
    assert scoring_warning(s, open_survey(s), "mean")


def test_standalone_session_retains_rules_across_chats_without_a_bridge():
    s = Session(runner=replay)
    setup = open_survey(s)
    assert not scoring_warning(s, setup, "sum")
    s.new_chat()
    assert scoring_warning(s, setup, "mean")
    other = Session(runner=replay)
    assert not scoring_warning(other, open_survey(other), "mean")


@pytest.mark.parametrize("link", [None, {"path": "", "name": ""}])
def test_anonymous_snapshots_with_the_same_title_are_distinguished_by_data(sav, link):
    s, _, setup = sav
    original = s.content
    # Change a field unrelated to the scale items, keeping both reliability tables valid.
    s.ds.frame.loc[0, "age"] += 1
    _, changed = s.export()
    s.runner = replay
    for content, score, expected in [(original, "sum", False), (changed, "mean", False), (original, "mean", True)]:
        s.open("survey.sav", content, link)
        if link is None:
            s.link = {"name": "Replay"}  # Only the replay runner needs an execution target.
        assert scoring_warning(s, setup, score) is expected


def test_detach_retires_work_and_preserves_settings_until_a_successful_open():
    s = Session(runner=replay)
    setup = open_survey(s, "C:/A/survey.sav")
    setup["scales"][0]["score"] = "sum"
    ready = s.prepare("描述统计", setup, [{"method": "descriptives", "targets": ["gender", "age", "S1"]}])
    s.run(ready)
    assert s.done and s._applied_missing and s.first
    pending = reliability(s, setup)
    s._reference_ready = (pending["id"], s.plans[pending["id"]], object(), s.link.copy())
    revision, config, memory, first = s._revision, s.config, s.memory, s.first.copy()

    s.detach()
    assert s.ds is s.profile is s.link is None
    assert s.content == b"" and not s._applied_missing
    assert s._revision > revision and not s.plans and not s.done and s._reference_ready is None
    assert s.config is config and s.memory is memory and s.first == first
    assert s.analysis_hold and s.hold_message()
    with pytest.raises(DataError):
        s.report({"setup": setup})
    with pytest.raises(DataError):
        s.open("bad.sav", b"")
    assert s.ds is None and s.analysis_hold

    other = open_survey(s, "C:/B/survey.sav")
    assert not s.analysis_hold and not s.hold_message()
    with pytest.raises(DataError):
        s.run(pending)
    assert not scoring_warning(s, other, "mean")
    assert scoring_warning(s, open_survey(s, "C:/A/survey.sav"), "mean")


def test_detach_during_execution_rejects_the_late_result():
    def interrupted(syntax, link):
        s.detach()
        return replay(syntax, link)

    s = Session(runner=interrupted)
    setup = open_survey(s)
    with pytest.raises(DataError):
        s.run(reliability(s, setup))
    assert s.analysis_hold and not s.done and not s.first and not s._running


@pytest.mark.parametrize("when", ["before_snapshot", "during_snapshot"])
def test_inspection_cannot_cross_chats_on_the_same_dataset(sdk, monkeypatch, when):
    d, f = sdk.desktop, sdk.window
    old_chat, stamp = d.chat["id"], d.stamp
    observations = []

    def respond(channel, text):
        bridge = d.bridge
        if when == "before_snapshot":
            d.fresh()
        else:
            def switch(op, **kwargs):
                result = bridge(op, **kwargs)
                if op == "snapshot":
                    monkeypatch.setattr(d, "bridge", bridge)
                    d.fresh()
                return result
            monkeypatch.setattr(d, "bridge", switch)
        observations.append(channel.call("inspect_variables", {"fields": ["gender", "S1"]}))
        return "LATE_INSPECTION"

    sdk.respond = respond
    ask(d, f, "请检查变量定义。")
    (reply, bad), = observations
    assert d.chat["id"] != old_chat and d.stamp == stamp
    assert bad and "error" in reply and "fields" not in reply
    assert not d.brain.live.box.inspections and not sdk.harness.answer_reviews
    assert "LATE_INSPECTION" not in f.text and not d.chat["session"] and not d.s.analysis_hold
    sdk.respond = lambda *_: "新问题。"
    ask(d, f, EXPLAIN)
    assert len(sdk.queries) == 2 and sdk.queries[0][0] != sdk.queries[1][0]
    assert "请检查变量定义" not in sdk.queries[1][1] and not f.ran
