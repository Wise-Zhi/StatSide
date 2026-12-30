"""Replay recorded SPSS output through the desktop chat and its Word export."""
import json
from copy import deepcopy
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from statside.data import DataError
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed as session  # noqa: F401


TEST = {"method": "ttest", "group": "gender", "targets": ["S1"]}
FIRST = "比较男女焦虑，用 Welch，女生减男生"
ROW = "再比较男女焦虑，只换成等方差行，差值方向保持不变"
ORDER = "只把方向改成男减女，检验行不变"
BOTH = "重新比较男女焦虑，沿用上次的检验行和方向"
WELCH = TEST | {"row": "welch", "order": [2, 1]}


def compare(h, question, step, *, follow=False):
    d, f = h.d, h.f
    count = len(f.ran)
    payload = {"mode": "all", "steps": [step]}
    if follow:
        prior = d._recent_result()
        def propose(channel):
            listed, bad = channel.call("list_results", {})
            assert not bad and listed["records"][-1]["record_ref"] == prior["record_ref"]
            evidence, bad = channel.call("read_result", {"record_ref": prior["record_ref"]})
            assert not bad and evidence["steps"][0]["arguments"] == {
                key: value for key, value in prior["steps"][0].items() if key != "method"}
            result, bad = channel.call("propose_analysis", dict(payload, request_id=channel.request_id))
            assert not bad and result["recorded"] and not result["executed"]
            return "OK"
        h.turn(question, propose)
        offer = d._scope_offer
    else:
        offer = h.propose(question, payload)
    assert offer.question == question and offer.sample["batch"] == [step]
    assert len(f.ran) == count and "确认范围" in str(d.log[-1])
    f.outputs = ["sav_ttest"]
    h.confirm(offer, allow=True)
    latest = d._recent_result()
    assert latest["steps"] == [step] and latest["question"] == question
    assert latest["commands"] == (f.ran[-1],) and "T-TEST GROUPS" in f.ran[-1]
    assert len(f.ran) == count + 1 and d.chat["plans"][-1] == [question, [step]]
    if "row" in step:
        # SPSS 27 sav_ttest.xml reports male minus female, before display rounding.
        raw_t, df, p = {"welch": (-1.4381148070645, 319.66315959619, ".151"),
                        "pooled": (-1.4257364068815, 321, ".155")}[step["row"]]
        contrast, = latest["result"]["steps"][0]["table"]["contrasts"]
        assert contrast["row"] == step["row"] and contrast["p"] == p
        assert contrast["groups"] == [{1: "男", 2: "女"}[code] for code in step["order"]]
        expected = raw_t if step["order"] == [1, 2] else -raw_t
        assert (contrast["t"], contrast["df"]) == pytest.approx((expected, df), abs=1e-11)
    return latest


def clarify(h, question):
    before = list(h.f.ran), deepcopy(h.d.chat["plans"]), list(h.d.s.done)
    clarification = {"question": "请明确本次比较的量表、组序和检验行。", "options": ["重新指定", "取消"]}
    reply, bad = h.send(question, "ask_user", clarification)
    assert not bad and reply["waiting"] and not h.d._scope_offer
    assert h.answer_reviews[-1]["clarification"] == clarification
    assert h.answer_reviews[-1]["question"] == question
    assert before == (h.f.ran, h.d.chat["plans"], list(h.d.s.done))
    assert "请" in "".join(h.d.log[-1][1])


def word(d):
    with ZipFile(BytesIO(d.s.report({"setup": d.setup})[1])) as z:
        return "".join(ET.fromstring(z.read("word/document.xml")).itertext()).replace("\xa0", " ")


def restore(d, plans):
    old = d.chat | {"setup": d.setup, "sure": True, "plans": plans, "lang": "zh"}
    assert d._restore(json.loads(json.dumps(old)))
    assert not d.s.done and d.s.analysis_hold and not d._last_test
    assert d.chat["past_runs"][-1]["plans"] == plans
    assert not d.chat["plans"] and not d.chat["tests"] and not d._scope_offer
    with pytest.raises(DataError):
        word(d)


@pytest.mark.parametrize("action", ["catch_up", "redo"])
def test_old_question_only_contrast_replays_once(session, action):
    d, f = session.d, session.f
    d.chat["stamp"] = ""
    d.chat["tests"] = {json.dumps(TEST, sort_keys=True): 1}
    restore(d, [[FIRST, [TEST]]])
    assert not d.sure and sum(d.chat["past_runs"][-1]["tests"].values()) == 1
    # Historical captions are never executable. Both report and ZIP catch-up
    # must refuse until the user confirms scoring and a new proposal.
    for _ in range(2):
        with pytest.raises(DataError):
            d.catch_up(rerun=action == "redo")
    assert not f.ran
    session.send(FIRST, "propose_analysis", {"mode": "all", "steps": [WELCH]})
    assert d._score_offer and not d._scope_offer and not f.ran
    ask(d, f, "确认计分")
    assert d.sure and not f.ran
    compare(session, FIRST, WELCH)
    for _ in range(2):
        d.catch_up(rerun=action == "redo")
    assert len(f.ran) == 1
    assert word(d).count("t(319.663) = 1.438") == 1
    assert len(d.s.done) == len(d.chat["plans"]) == 1
    assert sum(d.chat["tests"].values()) == 1
    assert d.chat["plans"][0][1] == [TEST | {"row": "welch", "order": [2, 1]}]


def test_migrating_shared_count_keeps_the_ordinary_test(session):
    d = session.d
    d.chat["tests"] = {json.dumps(TEST, sort_keys=True): 1}
    restore(d, [["比较男女焦虑", [TEST]], [FIRST, [TEST]]])
    assert sum(d.chat["past_runs"][-1]["tests"].values()) == 1 and not session.f.ran
    compare(session, "比较男女焦虑", TEST)
    compare(session, FIRST, WELCH)
    d.catch_up()
    assert len(d.s.done) == sum(d.chat["tests"].values()) == 2
    d.catch_up(rerun=True)
    assert len(session.f.ran) == sum(d.chat["tests"].values()) == 2
    body = word(d)
    assert body.count("t(321) = −1.43") == body.count("t(319.663) = 1.438") == 1


def test_restore_collapses_migrated_copy_but_keeps_distinct_contrasts(session):
    d = session.d
    explicit = TEST | {"row": "welch", "order": [2, 1]}
    restore(d, [[FIRST, [TEST]], [FIRST, [explicit]], ["比较男女焦虑", [explicit]],
                ["比较男女焦虑", [TEST | {"row": "pooled", "order": [1, 2]}]]])
    assert len(d.chat["past_runs"][-1]["plans"]) == 4 and not session.f.ran
    compare(session, FIRST, explicit)
    compare(session, "比较男女焦虑", explicit)
    compare(session, "比较男女焦虑", TEST | {"row": "pooled", "order": [1, 2]})
    d.catch_up(rerun=True)
    d.catch_up()
    assert len(d.chat["plans"]) == len(d.s.done) == len(session.f.ran) == 3
    body = word(d)
    assert body.count("t(319.663) = 1.438") == 2
    assert body.count("t(321) = −1.426") == 1


def test_changed_data_must_not_reuse_codes_from_shortened_history(session):
    d = session.d
    d.stamp = "different-data"
    d.s.ds.var("gender").value_labels = {1: "女", 2: "男"}
    restore(d, [["比较焦虑", [TEST | {"row": "welch", "order": [2, 1]}]]])
    assert not d.sure
    ask(d, session.f, ROW)
    assert not session.turns and not d._scope_offer and "请" in str(d.log[-1]), d.log[-1]
    assert not d.s.done and not session.f.ran
    with pytest.raises(DataError, match="请"):
        d.catch_up(rerun=True)
    with pytest.raises(DataError, match="请"):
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
    d = session.d
    original = compare(session, FIRST, WELCH)
    before = deepcopy(d.chat["plans"][0])
    latest = compare(session, question, TEST | {"row": row, "order": order}, follow=True)
    assert len(d.s.done) == 2 and d.chat["plans"][0] == before
    assert d.chat["plans"][-1] == [question, [TEST | {"row": row, "order": order}]]
    assert latest["record_ref"] != original["record_ref"]
    assert stat in latest["result"]["steps"][0]["lines"][0]
    ask(d, session.f, "/check")
    assert stat in str(d.log[-1]) and latest["record_ref"] in str(d.log[-1])
    d.catch_up(rerun=True)
    d.catch_up()
    assert len(d.s.done) == len(session.f.ran) == 2 and stat in word(d)


def test_follow_up_restored_then_uses_most_recent_choice(session):
    d = session.d
    restore(d, [[FIRST, [TEST]]])
    compare(session, FIRST, WELCH)
    compare(session, ROW, WELCH | {"row": "pooled"}, follow=True)
    d.catch_up()
    assert len(session.f.ran) == 2
    changed = TEST | {"row": "pooled", "order": [1, 2]}
    compare(session, ORDER, changed, follow=True)
    compare(session, BOTH, changed, follow=True)
    assert word(d).count("t(321) = −1.426") == 2
    assert [steps[0].get("order") for _, steps in d.chat["plans"]] == [[2, 1], [2, 1], [1, 2], [1, 2]]
    assert [steps[0].get("row") for _, steps in d.chat["plans"]] == ["welch", "pooled", "pooled", "pooled"]


@pytest.mark.parametrize("case", ["none", "new_chat", "other_file", "changed", "scoring", "other_target", "other_group"])
def test_uncertain_follow_up_asks_before_submitting(session, case):
    d = session.d
    if case != "none":
        compare(session, FIRST, WELCH)
    q = ROW
    if case == "new_chat":
        d.fresh()
    elif case == "other_file":
        d.data = dict(d.data, path=str(d.file.parent / "other.sav"))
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
    if case == "other_file":
        # A live path mismatch stops even the SDK before it can propose a follow-up.
        before = list(session.turns)
        ask(d, session.f, q)
        assert session.turns == before and not d._scope_offer and len(session.f.ran) == 1
    else:
        clarify(session, q)
    assert list(d.s.done) == done and d.chat["plans"] == old
    assert "请" in "".join(d.log[-1][1]), d.log[-1]


def test_ordinary_question_does_not_inherit_contrast(session):
    d = session.d
    compare(session, FIRST, WELCH)
    current = compare(session, "比较男女焦虑", TEST)
    assert d.chat["plans"][-1][1] == [TEST]
    item, = current["result"]["steps"]
    assert "t(321) = −1.43" in item["lines"][0] and "p = .155" in item["lines"][0]
    assert "contrasts" not in item["table"] and "莱文检验" in item["notes"][0]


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
    d = session.d
    compare(session, FIRST, WELCH)
    offer = session.propose(question, {"mode": "all", "steps": [WELCH | {"row": "pooled"}]})
    session.confirm(offer, allow=False)
    assert len(d.s.done) == len(d.chat["plans"]) == 1
    assert len(session.f.ran) == 1 and not d._recent_result() and not d._scope_offer
    assert "请" in "".join(d.log[-1][1])
    ask(d, session.f, "/check")
    assert "t(319.663)" not in str(d.log[-1])
    with pytest.raises(DataError):
        word(d)


@pytest.mark.parametrize("case", ["scoring", "ambiguous", "inconsistent", "no_stamp", "other_analysis"])
def test_restored_history_must_still_be_applicable(session, case):
    d = session.d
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
    clarify(session, ROW)
    assert not d.s.done and not session.f.ran and not d._last_test and "请" in "".join(d.log[-1][1])
