"""Replay recorded SPSS output through the desktop chat and its Word export."""
import json
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from statside import ai, chats, desk, plan


TEST = {"method": "ttest", "group": "gender", "targets": ["S1"]}
FIRST = "比较男女焦虑，用 Welch，女生减男生"
ROW = "再比较男女焦虑，只换成等方差行，差值方向保持不变"
ORDER = "只把方向改成男减女，检验行不变"
BOTH = "重新比较男女焦虑，沿用上次的检验行和方向"


@pytest.fixture
def session(sav, tmp_path, scripted_model):
    s, _, setup = sav
    xml = (Path(__file__).with_name("spss27") / "sav_ttest.xml").read_bytes()
    s.link = {"name": "Demo"}
    s.runner = lambda *_: xml
    d = desk.Desk(None, tmp_path / "memory.json", ai.Config(), window=object())
    d.s, d.setup, d.sure = scripted_model(s, lambda: d.setup), setup, True
    d.key, d.data = ("sample.sav", "Demo"), {"path": "sample.sav", "name": "Demo"}
    d.stamp = "same-data"
    d.chat = chats.new(d.data["path"]) | {"stamp": d.stamp}
    return d


def word(d):
    with ZipFile(BytesIO(d.s.report({"setup": d.setup})[1])) as z:
        return "".join(ET.fromstring(z.read("word/document.xml")).itertext()).replace("\xa0", " ")


def restore(d, plans):
    old = d.chat | {"setup": d.setup, "sure": True, "plans": plans, "lang": "zh"}
    assert d._restore(json.loads(json.dumps(old)))
    assert not d.s.done


@pytest.mark.parametrize("action", ["catch_up", "redo"])
def test_old_question_only_contrast_replays_once(session, action):
    d = session
    d.chat["stamp"] = ""
    d.chat["tests"] = {json.dumps(TEST, sort_keys=True): 1}
    restore(d, [[FIRST, [TEST]]])
    for _ in range(2):
        getattr(d, action)()
    assert word(d).count("t(319.663) = 1.438") == 1
    assert len(d.s.done) == len(d.chat["plans"]) == 1
    assert sum(d.chat["tests"].values()) == 1
    assert d.chat["plans"][0][1] == [TEST | {"row": "welch", "order": [2, 1]}]


def test_migrating_shared_count_keeps_the_ordinary_test(session):
    d = session
    d.chat["tests"] = {json.dumps(TEST, sort_keys=True): 1}
    restore(d, [["比较男女焦虑", [TEST]], [FIRST, [TEST]]])
    d.catch_up()
    assert len(d.s.done) == sum(d.chat["tests"].values()) == 2
    d.redo()
    assert sum(d.chat["tests"].values()) == 2


def test_restore_collapses_migrated_copy_but_keeps_distinct_contrasts(session):
    d = session
    explicit = TEST | {"row": "welch", "order": [2, 1]}
    restore(d, [[FIRST, [TEST]], [FIRST, [explicit]], ["比较男女焦虑", [explicit]],
                ["比较男女焦虑", [TEST | {"row": "pooled", "order": [1, 2]}]]])
    d.catch_up()
    d.redo()
    d.catch_up()
    assert len(d.chat["plans"]) == len(d.s.done) == 3
    body = word(d)
    assert body.count("t(319.663) = 1.438") == 2
    assert body.count("t(321) = −1.426") == 1


def test_changed_data_must_not_reuse_codes_from_shortened_history(session):
    d = session
    d.stamp = "different-data"
    d.s.ds.var("gender").value_labels = {1: "女", 2: "男"}
    restore(d, [["比较焦虑", [TEST | {"row": "welch", "order": [2, 1]}]]])
    d.ask(ROW)
    assert not d.s.done
    assert "请" in "".join(d.redo())
    with pytest.raises(plan.PlanError, match="请"):
        d.catch_up()
    assert not d.s.done and d.chat["stamp"] != d.stamp


@pytest.mark.parametrize("question,row,order,stat", [
    (ROW, "pooled", [2, 1], "t(321) = 1.426"),
    (ORDER, "welch", [1, 2], "t(319.663) = −1.438"),
    ("再比较男女焦虑，" + ORDER, "welch", [1, 2], "t(319.663) = −1.438"),
    (BOTH, "welch", [2, 1], "t(319.663) = 1.438"),
    ("只换成等方差行", "pooled", [2, 1], "t(321) = 1.426"),
    ("再比较男女焦虑，只把方向改成男减女", "welch", [1, 2], "t(319.663) = −1.438"),
    ("Compare anxiety by gender again, use pooled, keep the same direction.", "pooled", [2, 1], "t(321) = 1.426"),
    ("Only change the direction to men minus women, keep the test row unchanged.", "welch", [1, 2], "t(319.663) = −1.438"),
])
def test_only_change_requested_choice(session, question, row, order, stat):
    d = session
    d.ask(FIRST)
    before = deepcopy(d.chat["plans"][0])
    d.ask(question)
    assert len(d.s.done) == 2 and d.chat["plans"][0] == before
    assert d.chat["plans"][-1] == [question, [TEST | {"row": row, "order": order}]]
    latest = next(reversed(d.s.done.values()))
    assert stat in latest["result"]["steps"][0]["lines"][0]
    d.redo()
    d.catch_up()
    assert len(d.s.done) == 2 and stat in word(d)


def test_follow_up_restored_then_uses_most_recent_choice(session):
    d = session
    restore(d, [[FIRST, [TEST]]])
    d.answer(ROW)
    d.catch_up()  # Preparing a report replays FIRST, but the user last asked for ROW.
    d.answer(ORDER)
    d.answer(BOTH)
    assert [steps[0].get("order") for _, steps in d.chat["plans"]] == [[2, 1], [2, 1], [1, 2], [1, 2]]
    assert [steps[0].get("row") for _, steps in d.chat["plans"]] == ["welch", "pooled", "pooled", "pooled"]


@pytest.mark.parametrize("case", ["none", "new_chat", "other_file", "changed", "scoring", "other_target", "other_group"])
def test_uncertain_follow_up_asks_before_submitting(session, case):
    d = session
    if case != "none":
        d.ask(FIRST)
    q = ROW
    if case == "new_chat":
        d.fresh()
    elif case == "other_file":
        d.data["path"] = "other.sav"
    elif case == "changed":
        d.stamp = "different-data"
    elif case == "scoring":
        d.setup["scales"][0]["reverse"] = []
    elif case == "other_target":
        q = q.replace("焦虑", "社会支持")
    elif case == "other_group":
        q = q.replace("男女", "不同年级的")
    old = deepcopy(d.chat["plans"])
    done = list(d.s.done)
    d.ask(q)
    assert list(d.s.done) == done and d.chat["plans"] == old
    assert "请" in "".join(d.log[-1][1])


def test_ordinary_question_does_not_inherit_contrast(session):
    d = session
    d.ask(FIRST)
    d.ask("比较男女焦虑")
    assert d.chat["plans"][-1][1] == [TEST]


@pytest.mark.parametrize("question", [
    "再比较男女焦虑，检验行不变，方向改成女减男，改用等方差行",
    "再比较男女焦虑，方向不变，男减女，换成等方差行",
    "再比较男女焦虑，只把方向改成其他组减男，检验行不变",
    "再比较男女焦虑和社会支持，只换成等方差行，方向不变",
    "再比较男女焦虑，只做配对检验，方向和检验行不变",
    "再比较男女焦虑，别沿用上次的检验行和方向",
    "只对收入换成等方差行，方向不变",
    "再比较男女焦虑，换成等方差行，方向不变，不要重算，只解释",
    "只把方向改成男减女，检验行不变，另外看收入",
])
def test_unclear_or_conflicting_request_never_runs(session, question):
    d = session
    d.ask(FIRST)
    d.ask(question)
    assert len(d.s.done) == len(d.chat["plans"]) == 1
    assert "请" in "".join(d.log[-1][1])


@pytest.mark.parametrize("case", ["scoring", "ambiguous", "inconsistent", "no_stamp", "other_analysis"])
def test_restored_history_must_still_be_applicable(session, case):
    d = session
    old = [[FIRST, [TEST]]]
    if case == "ambiguous":
        old.append(["比较男女焦虑", [TEST | {"row": r, "order": [2, 1]} for r in ("pooled", "welch")]])
    elif case == "inconsistent":
        old = [[FIRST, [TEST | {"row": "welch", "order": [1, 2]}]]]
    elif case == "other_analysis":
        old.append(["相关", [{"method": "correlation", "targets": ["S1", "S2"]}]])
    elif case == "no_stamp":
        d.chat["stamp"] = ""
    restore(d, old)
    if case == "scoring":
        d.setup["scales"][0]["reverse"] = []
    d.ask(ROW)
    assert not d.s.done and "请" in "".join(d.log[-1][1])
