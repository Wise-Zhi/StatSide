"""One model proposal, zero model execution rights, one local confirmation."""
from copy import deepcopy

import pytest

from statside import ai, casework, plan, scope_review, tools
from proposal_fixture import ScopeScript
from typed_fixture import typed  # noqa: F401
from test_desk import ask, me, my_files  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")
T3 = "分年级做男女焦虑总分的独立样本 t 检验。"
T7 = "独立样本 Welch 检验比较焦虑，女生减男生。"
R7 = "做多元线性回归，控制性别、年龄和年级后，社会支持能否预测焦虑？"
F1 = "只看女生，焦虑和社会支持有关系吗？"
ALL = dict(mode="all", field="", levels=[])
T = dict(method="ttest", group="gender", targets=["S1"], row="auto", order=[])
PROPOSALS = {
    T3: T | dict(mode="split", field="grade", levels=["大一","大二","大三","大四"]),
    T7: T | ALL | dict(row="welch", order=["女","男"]),
    R7: ALL | dict(method="regression", outcome="S1", predictors=["S2"], controls=["gender","age","grade"]),
    F1: dict(method="correlation", mode="include", field="gender", levels=["女"], kind="pearson",
             targets=["S1","S2"], controls=[]),
}


def tool(box, args, name="propose_analysis"):
    response = tools.answer(box, dict(method="tools/call", id=1, params=dict(name=name, arguments=args)))
    return response["result"]


def test_regression_identical_target_echo_is_lossless():
    # A live model sometimes puts the same single outcome in both fields.
    box = tools.ProposalBox()
    expected = PROPOSALS[R7] | {"request_id": box.request_id}
    received = expected | {"targets": ["S1"]}
    assert not tool(box, received)["isError"]
    assert box.take() == expected
    assert received["targets"] == ["S1"]
    with pytest.raises(ai.AIError):
        box.take()


@pytest.mark.parametrize("changes", [
    {"targets":["S2"]}, {"targets":["S1","S2"]}, {"targets":["S1","S1"]},
    {"targets":[]}, {"targets":"S1"}, {"targets": ["S1 "]}, {"targets":None},
    {"targets":["S1"], "reference":None}, {"targets":["S1"], "order":[]},
    {"targets":["S1"], "predictors":["S1"]}, {"targets":[None],"outcome":None},
    {"targets":["S1"], "controls": ["gender", "age", "grade", "S1"]},
])
def test_regression_never_discards_nonidentical_targets_or_unknown_fields(changes):
    box = tools.ProposalBox()
    tool(box, PROPOSALS[R7] | {"request_id": box.request_id} | changes)
    with pytest.raises(ai.AIError):
        box.take()


def test_isolated_recorder_has_no_execution_capability_even_on_repeat():
    box = tools.ProposalBox()
    assert [t["name"] for t in box.tools] == ["propose_analysis"]
    assert not hasattr(box, "desk") and not hasattr(box, "s")
    assert tool(box, {}, "analyse")["isError"]
    assert tool(box, PROPOSALS[T3] | dict(request_id=box.request_id))["isError"]
    with pytest.raises(ai.AIError):
        box.take()
    box = tools.ProposalBox()
    original = PROPOSALS[T3] | dict(request_id=box.request_id)
    assert not tool(box, original)["isError"]
    assert tool(box, original)["isError"]
    with pytest.raises(ai.AIError):
        box.take()


@pytest.fixture
def pilot(me, monkeypatch):
    d, f = me
    script = ScopeScript(d, f, PROPOSALS, monkeypatch)
    try:
        yield d, f, script, script.sent, script.replies
    finally:
        d.brain.close()


@pytest.mark.parametrize("q,change,omit", [
    (T3, {"field":"gender","group":"grade"}, ()), (T3, {"levels":["大一"]}, ()),
    (T3, {"levels":[]}, ()), (T3, {"quote":"不存在的要求"}, ()), (T3, {"quote":""}, ()),
    (T3, {"request_id":"rq-incorrect"}, ()), (T3, {"request_id":None}, ()), (T3, {"quote":T3}, ()),
    (T3, {"targets":["焦虑均分"]}, ()), (T3, {"targets":["Q1"]}, ()),
    (T3, {"steps":[T]}, ()), (T3, {"syntax":"EXECUTE."}, ()), (T3, {}, ("mode",)),
    (T3, {}, ("group",)), (T3, {}, ("row",)), (T3, {}, ("request_id",)), (T3, {}, ("levels",)),
    (T3, {"levels":["大一","大一","大三","大四"]}, ()), (T3, {"targets":None}, ()),
    (R7, {"controls":["gender","age","S2"]}, ()), (R7, {"controls":["gender","age"], "predictors":["S2","grade"]}, ()),
    (R7, {}, ("outcome",)), (F1, ALL | {"field":"gender"}, ()), (F1, {"controls":["age"]}, ()),
])
def test_bad_proposal_fails_closed(pilot, q, change, omit):
    d, f, start, sent, _ = pilot
    start.send(q, PROPOSALS[q], change, omit)
    assert not d._scope_offer and not sent and d.s.analysis_hold
    assert not f.ran and not d.s.plans and not d.s.done
    ask(d, f, "确认范围")
    assert len(start.turns) == 1 and not sent and not f.ran and not d.s._tool_tickets


@pytest.mark.parametrize("q,change", [
    (T3, ALL), (T7, {"row": "auto"}), (T7, {"order": ["男", "女"]}),
    (T7, {"order": []}), (F1, {"levels": ["男"]}), (F1, ALL), (R7, {"controls":["gender","age"]}),
])
def test_independent_reviewer_vetoes_well_formed_mismatches(pilot, q, change):
    d, f, start, sent, _ = pilot
    start(q, change)
    offer = d._scope_offer
    start.review = lambda _: "REJECT"
    ask(d, f, "确认范围")
    assert offer.consumed and not d._scope_offer and start.reviews[0]["proposal"] == offer.sample
    assert sent == [q] and not f.ran and not d.s.plans and not d.s.done and d.s.analysis_hold
    assert "未运行" in "".join(d.log[-1][1])
    ask(d, f, "确认范围")
    assert sent == [q] and not f.ran


def test_plain_text_instead_of_a_proposal_cannot_arm_confirmation(typed):
    d, f = typed.d, typed.f
    draft = "This text must never authorize execution."
    typed.turn(F1, lambda channel: draft)
    review, = typed.answer_reviews
    assert review["draft"] == draft and review["question"] == F1 and not review["records"]
    assert draft in str(d.log[-1]) and not d._scope_offer and not d.asked
    ask(d, f, "确认范围")
    assert len(typed.turns) == 1 and not typed.reviews and not f.ran and not d.s.done and not d.s.plans


@pytest.mark.parametrize("q", [T3,T7,F1,R7])
def test_confirmed_mapping(pilot, q):
    d, f, start, sent, _ = pilot
    preview = start(q, {"targets":["焦虑总分"]} if q == T3 else {})
    offer = d._scope_offer
    if q == R7:
        assert all(x in preview for x in ("年级", "年龄", "性别", "参照组", "社会支持", "焦虑"))
        ask(d, f, "确认范围")
        assert "参照组" in "".join(d.log[-1][1]) and not f.ran and not d.s.done and not d.s.plans
        assert d.s.analysis_hold and d.s.adjustment_pending
    else:
        steps = offer.verify(d, d._scope_provider())
        ctx = plan.Context(d.s.ds, d.setup)
        specs = plan.build(d.s.ds, d.setup, steps, structured=True)["specs"]
        assert not f.ran and not d.s.plans
        if q == T3:
            assert all(x in preview for x in ("大一", "大二", "大三", "大四", "男", "女", "莱文"))
            assert [casework.ttest_counts(ctx, "gender", "S1", s) for s in specs] == [
                (90, 90), (99, 101), (77, 77), (57, 58)]
            assert len(steps)==4 and all(t["group"]=="gender" and t["targets"]==["S1"] for t in steps)
            assert [t["selection"]["levels"] for t in steps] == [["大一"],["大二"],["大三"],["大四"]]
        if q == T7:
            assert all(x in preview for x in ("Welch", "女 − 男", "326 行"))
            assert casework.ttest_counts(ctx, "gender", "S1") == (323, 326)
            assert steps == [dict(method="ttest", group="gender", targets=["S1"], row="welch", order=[2,1])]
            assert specs[0]["contrast"] == {"row":"welch","order":[2,1]}
        if q == F1:
            assert "175/326" in preview and "女" in preview
            assert casework.expected(ctx, specs[0])[:2] == (175, 175)
            assert steps == [dict(method="correlation", targets=["S1","S2"], kind="pearson",
                                  selection=dict(mode="include", field="gender", levels=["女"], limit=0, controls=[]))]
        with pytest.raises(ai.AIError):
            offer.verify(d, d._scope_provider())
    assert sent == [q]


def test_confirmation_does_not_parse_the_question_again_inside_a_model_turn(pilot, monkeypatch):
    d, f, start, sent, _ = pilot
    start(T3)
    offer = d._scope_offer
    monkeypatch.setattr(scope_review, "match", lambda *_: pytest.fail("reparsed pending request"))
    assert len(offer.verify(d, d._scope_provider())) == 4
    assert sent == [T3]


def test_changed_literal_or_field_expires_a_pending_offer(pilot):
    d, f, start, sent, _ = pilot
    start(T3)
    d._scope_offer.sample["levels"].pop()
    with pytest.raises(ai.AIError):
        d._scope_offer.verify(d, d._scope_provider())
    assert not sent


@pytest.mark.parametrize("change", ["chat","data","scoring","no_tool","cancel","input","during"])
def test_stale_consent_and_prose_cannot_authorize(pilot, change):
    d, f, start, sent, _ = pilot
    start(T3)
    original, offer = d.chat, d._scope_offer
    assert d.s.analysis_hold and offer
    if change == "chat":
        d.chat["id"] += "next"
    elif change == "data":
        d.s.ds.frame.iloc[0, 0] = 999
    elif change == "scoring":
        d.setup["scales"][0]["score"] = "mean"
    elif change == "input":
        ask(d, f, "/check")
    elif change == "no_tool":
        start.review = lambda _: "This text must not be displayed or used as execution authority."
    else:
        def interrupt(request):
            if change == "cancel":
                d.halt = True
            else:
                d.s.ds.frame.iloc[0, 0] = 998
            return request["review_id"]
        start.review = interrupt
    ask(d, f, "确认范围")
    assert len(sent) == int(change in {"during","cancel","no_tool"})
    if change == "chat":
        # A conflicting writer retires the held chat before the confirmation is dispatched.
        assert original["analysis_hold"] and d.chat is not original and d.chat["id"] != original["id"]
        assert "/resume" in f.text and "重新选择聊天" in f.text and not d.sure and not d._scope_offer
        with pytest.raises(ai.AIError):
            offer.verify(d, d._scope_provider())
        ask(d, f, "确认范围")
        assert not sent and not d._scope_offer
    else:
        assert d.s.analysis_hold
    assert not f.ran and not d.s.done and not d.s.plans
    assert "This text" not in f.text


@pytest.mark.parametrize("terminal", [False, True])
def test_same_confirmed_result_in_both_views(pilot, terminal):
    from test_views import FakeTerminal, say
    d, f, start, sent, _ = pilot
    if terminal:
        d.term = FakeTerminal()
        send = lambda text: say(d, text)
    else:
        send = lambda text: ask(d, f, text)
    preview = start(T7)
    assert "女 − 男" in preview and not sent and not f.ran
    f.outputs = ["sav_ttest"]
    send("确认范围")
    first = "\n".join(d.log[-1][1])
    assert "1.438" in first and "女 − 男" in first and "1.191" in first and "This text" not in first, first
    assert len(d.s.done) == 1 and not d.s.analysis_hold
    send("/check")
    assert "319.663" in "\n".join(d.log[-1][1])
    send("确认范围")
    assert len(f.ran) == 1 and sent == [T7]


@pytest.mark.parametrize("terminal", [False, True])
def test_input_queued_during_review_withdraws_approval(pilot, terminal):
    from test_views import FakeTerminal, say
    d, f, start, sent, _ = pilot
    def queue(request):
        if terminal:
            d.term.sent.append("取消")
        else:
            d.half = "换成别的组"
        return request["review_id"]
    if terminal:
        d.term = FakeTerminal()
    start(T7)
    start.review = queue
    if terminal:
        say(d, "确认范围")
    else:
        ask(d, f, "确认范围")
    assert sent == [T7] and not f.ran and not d.s.done and d.s.analysis_hold


def test_changed_live_snapshot_with_same_size_does_not_authorize(pilot, monkeypatch):
    from statside.data import to_sav_bytes
    from pathlib import Path
    d, f, start, sent, _ = pilot
    start(F1)
    real = d.bridge
    edited = deepcopy(d.s.ds)
    edited.frame.loc[0, "age"] += 1
    def changed(op, **kw):
        msg = real(op, **kw)
        if op == "snapshot":
            Path(kw["file"]).write_bytes(to_sav_bytes(edited))
        return msg
    monkeypatch.setattr(d, "bridge", changed)
    ask(d, f, "确认范围")
    assert not sent and not f.ran and d.s.analysis_hold
