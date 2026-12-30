"""Repeat, resume and export must not substitute one analysis for another."""

import json

import pytest

from statside import records
from statside.data import DataError
from test_desk import ask, my_files  # noqa: F401
from test_pooled_guard import blocked_access
from test_record_tools import approve, paragraphs, preview
from test_request_mismatch import publish_word
from test_results import REAL
from typed_fixture import typed  # noqa: F401

Q = "焦虑和社会支持有关系吗"
T = "用 Welch 比较男女焦虑，女减男"
PAIR = [{"method": "correlation", "targets": ["S1", "S2"]}]
WELCH = [{"method": "ttest", "group": "gender", "targets": ["S1"], "row": "welch", "order": [2, 1]}]
BLOCK = "只看女生，" + Q


def last(d):
    return " ".join(d.log[-1][1])


def run(h, question=Q, steps=PAIR):
    offer = h.propose(question, {"mode": "all", "steps": steps})
    h.f.outputs = ["sav_" + steps[0]["method"]]
    h.confirm(offer, allow=True)
    record = h.d._recent_result()
    assert record["question"] == question and record["steps"] == steps
    assert ("r(321)" if steps == PAIR else "t(319.663) = 1.438") in last(h.d)
    return record["record_ref"]


def reject_filter(h):
    # A well-formed proposal for men cannot answer a request for women.
    wrong = PAIR[0] | dict(mode="include", field="gender", levels=["男"], kind="pearson", controls=[])
    offer = h.propose(BLOCK, wrong, "propose_scope")
    assert offer.sample["levels"] == ["男"]
    h.confirm(offer, allow=False)
    assert h.d.s.sample_pending and not h.d.s.plans


def restore(d):
    d.keep()
    assert d._restore(json.loads(json.dumps(d.chat)))
    assert d.s.analysis_hold and not d.s.done and not d.chat["plans"]
    assert d.chat["past_runs"][-1]["plans"] and not d._recent_result()


def changed(coefficient="-0.59206331436655", display="-.342"):
    raw = (REAL / "sav_correlation.xml").read_bytes()
    pair = b'number="-0.34206331436655" text="-.342"'
    assert raw.count(pair) == 2
    return raw.replace(pair, f'number="{coefficient}" text="{display}"'.encode("ascii"))


def confirm_failed_run(h, offer):
    """Allow the exact proposal so the recorded output reaches the host's checks."""
    reviews = len(h.reviews)
    h.allow = True
    try:
        ask(h.d, h.f, "确认范围")
    finally:
        h.allow = False
    review, = h.reviews[reviews:]
    assert offer.consumed and h.d._scope_offer is None
    assert (review["user_message"], review["proposal"]) == (offer.question, offer.sample)
    assert h.d.s.analysis_hold and not h.d._recent_result()


@pytest.mark.parametrize("action", ["重新算", "再算一遍", "详细结果", "看语法", "重新分析", "/paper", "/check", "写报告"])
def test_filter_hold_survives_shortcuts(typed, action):
    h = typed
    d, f = h.d, h.f
    ref = run(h)
    reject_filter(h)
    f.outputs = ["sav_correlation"]
    if action.startswith("/"):
        ask(d, f, action)
    elif action in ("详细结果", "看语法", "写报告"):
        blocked_access(h, action, ref, view={"详细结果": "details", "看语法": "syntax"}.get(action))
    else:
        offer = h.propose(action, {"mode": "all", "steps": PAIR})
        h.confirm(offer, allow=False)
    assert len(f.ran) == 1 and d.s.analysis_hold and not d.mine()
    assert d.s.sample_pending and not d.s.plans and f.outputs == ["sav_correlation"]
    assert "r(321)" not in last(d) and ref not in last(d)


@pytest.mark.parametrize("word", ["把焦虑与社会支持的 Kendall 相关写入报告", "请把焦虑和社会支持的 Spearman 相关写进报告",
                                  "Export a report on the Spearman correlation between anxiety and social support"])
def test_export_with_different_intent_cannot_write_previous_method(typed, word):
    h = typed
    d, f = h.d, h.f
    ref = run(h)

    def wrong_method(channel):
        catalog, bad = channel.call("list_results", {})
        assert not bad and catalog["records"][0]["record_ref"] == ref
        result, bad = channel.call("read_result", {"record_ref": ref})
        assert not bad and "Pearson" in str(result["steps"][0])
        # Try a real, read ID. A missing read must not mask a method mismatch.
        receipt, bad = channel.call("preview_report", {"ids": [ref], "format": "word"})
        if not bad:
            assert receipt["waiting"] and not receipt["saved"]
        return "OK"

    h.approve_selection = False
    h.turn(word, wrong_method)
    review, = h.export_reviews
    assert review["user_message"] == word
    manifest = review["proposal"]["export"]
    assert manifest["format"] == "word" and manifest["ids"] == [ref]
    assert manifest["selected_steps"][0]["arguments"]["kind"] == "pearson"
    assert not d.mine() and not list(d.folder().glob("*.docx")) and len(f.ran) == 1
    pending, held, message = bool(d.asked), d.s.analysis_hold, last(d)
    if pending:
        ask(d, f, str(len(d.offer)))  # Cancel any unintended save offer.
        assert not d.asked and not d.mine() and not list(d.folder().glob("*.docx"))
    assert not pending and held, message


def test_background_export_does_not_displace_latest_question(typed, monkeypatch):
    h = typed
    d, f = h.d, h.f
    expired = run(h)
    restore(d)
    blocked_access(h, "写报告", expired)
    assert len(f.ran) == 1
    # Resume retires the old evidence. Only an explicit rerun can replace it.
    current = run(h)
    latest = run(h, T, WELCH)
    assert len({expired, current, latest}) == 3
    ask(d, f, "/check")
    assert T in last(d) and latest in last(d)
    preview(h, [current])
    assert d.asked and not d.mine() and current in last(d) and latest not in last(d)
    with monkeypatch.context() as mp:
        approve(mp, h)
    assert len(f.ran) == 3 and d.mine()
    body = paragraphs(d.mine().read_bytes())
    assert current in body and "r(321)" in body and latest not in body and expired not in body
    d.check()
    assert T in last(d) and Q not in last(d) and "1.438" in last(d) and latest in last(d)


def test_legacy_plan_with_lost_method_cannot_be_exported(typed):
    d, f = typed.d, typed.f
    ref = run(typed)
    selection = records.Selection.choose(d, [ref])
    d.chat["plans"][0][0] = "焦虑和社会支持的 Spearman 相关"
    restore(d)
    blocked_access(typed, "写报告", ref)
    with pytest.raises(DataError):
        d.write(selection=selection)
    assert len(f.ran) == 1 and not d.mine()


def test_repeat_cannot_reorder_recent_syntax(typed):
    h = typed
    d, f = h.d, h.f
    original = run(h)
    comparison = run(h, T, WELCH)
    recent = run(h)
    assert [r["record_ref"] for r in d.s.done.values()] == [comparison, recent]
    assert original != recent
    out, bad = h.send("看语法", "show_result", {"view": "syntax", "record_ref": recent})
    assert not bad and out["waiting"]
    assert "CORRELATIONS" in last(d) and recent in last(d) and "T-TEST" not in last(d)
    assert len(d.chat["plans"]) == 2
    out, bad = h.send("重新算", "ask_user", {"question": "要重新计算哪一项？", "options": [Q, T]})
    assert not bad and out["waiting"] and len(f.ran) == 3
    repeated = run(h)
    ask(d, f, "/check")
    assert Q in last(d) and T not in last(d) and repeated in last(d)
    assert len(f.ran) == 4 and [q for q, _ in d.chat["plans"]] == [T, Q]


@pytest.mark.parametrize("coefficient, display, reason", [
    pytest.param("-0.59206331436655", "-.342", "无法确认 SPSS 表中的相关系数", id="inconsistent-coefficient"),
    # Reversing both signs preserves the two-sided p value but conflicts with the data.
    pytest.param("0.34206331436655", ".342", "统计量与数据核对不一致", id="wrong-sign"),
    # A last-digit change is invisible in the rendered table but changes the source digest.
    pytest.param("-0.34206331436654", "-.342", "相同问题和设置得到了不一致的原表", id="different-digest"),
])
def test_changed_result_for_identical_plan_requires_review(typed, monkeypatch, coefficient, display, reason):
    d, f = typed.d, typed.f
    ref = run(typed)
    offer = typed.propose(Q, {"mode": "all", "steps": PAIR})
    runner = d.s.runner

    def different(syntax, link):
        assert runner(syntax, link) == (REAL / "sav_correlation.xml").read_bytes()
        return changed(coefficient, display)

    monkeypatch.setattr(d.s, "runner", different)
    f.outputs = ["sav_correlation"]
    confirm_failed_run(typed, offer)
    assert len(f.ran) == 2 and f.ran[0] == f.ran[1] and not f.outputs
    assert reason in last(d)
    assert [r["record_ref"] for r in d.s.done.values()] == [ref]
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    blocked_access(typed, "写报告", ref)


def test_resumed_report_and_paper_use_the_same_records(typed, monkeypatch):
    h = typed
    d, f = h.d, h.f
    old = run(h)
    selection = records.Selection.choose(d, [old])
    restore(d)
    attempts = []
    with monkeypatch.context() as mp:
        mp.setattr(d.s, "runner", lambda *args: attempts.append(args) or changed())
        with pytest.raises(DataError):
            d.write(selection=selection)
        d.draw()  # A direct write exits at the busy screen, outside the editor tick.
        blocked_access(h, "写报告", old)
        assert not attempts and not d.mine()
    current = run(h)
    body = publish_word(h, current, monkeypatch)
    assert current != old and current in body and old not in body and len(f.ran) == 2
    for cmd in (d.check, d.paper):
        cmd()
        assert current in last(d) and old not in last(d)
        assert "−.34" in body and "−.34" in last(d) and "−.59" not in body + last(d)


def test_failed_retry_after_filter_cannot_publish_old_results(typed):
    h = typed
    d, f = h.d, h.f
    ref = run(h)
    reject_filter(h)
    question = "用全样本比较男女焦虑，用 Welch，女生减男生"
    offer = h.propose(question, {"mode": "all", "steps": WELCH})
    # A real, approved t test receives a correlation table instead of its own output.
    f.outputs = ["sav_correlation"]
    confirm_failed_run(h, offer)
    assert len(f.ran) == 2 and "T-TEST" in f.ran[-1] and not f.outputs
    ask(d, f, "/paper")
    assert "r(321)" not in last(d) and ref not in last(d)
    blocked_access(h, "写报告", ref)


def test_no_partial_report_after_obsolete_stored_plan(typed):
    d, f = typed.d, typed.f
    ref = run(typed)
    selection = records.Selection.choose(d, [ref])
    d.chat["plans"].append(["旧的分析", [{"method": "regression", "outcome": "S1", "predictors": ["gone"]}]])
    with pytest.raises(DataError):
        d.write(selection=selection)
    d.draw()
    blocked_access(typed, "写报告", ref)
    assert not d.mine() and len(f.ran) == 1


@pytest.mark.parametrize("allow_preview", [False, True])
def test_agent_cannot_offer_a_conflicting_method(typed, allow_preview):
    h = typed
    d, f = h.d, h.f
    question = "请计算焦虑和社会支持的 Spearman 相关"
    proposal = {"items": [{"question": Q, "why": "association", "steps": PAIR}]}

    # Use the live request ID. A missing ID would hide a conflicting offer.
    h.approve_plan = allow_preview
    receipt, bad = h.send(question, "propose_plan", proposal)
    # Recording a tool call cannot approve an offer. The preflight runs after
    # the channel seals and the host has built the actual plan.
    assert not bad and receipt["waiting"] and receipt["executed"] is False
    preflight, = h.preview_reviews
    assert preflight["user_message"] == question
    assert preflight["proposal"]["plan_preview"][0]["steps"] == PAIR
    wanted, offered, message = bool(d.brain.live.channel.box.wants), bool(d.agreed), last(d)
    assert not d.s.plans and not d.s.done and not f.ran
    if allow_preview:
        assert offered and wanted
        # Check the independent veto too, without treating it as a pre-offer rejection.
        assert not bad and receipt["waiting"] and receipt["executed"] is False
        item, = d.agreed
        assert item["request"] == question and item["steps"] == PAIR and "Pearson" in message
        ask(d, f, "1")
        review, = h.reviews
        assert review["user_message"] == question and review["proposal"]["approved_plan"] == [item]
        assert d.s.analysis_hold and not d.agreed and not d.s.plans and not f.ran and not d.mine()
        assert not d.s.done and not d.chat["plans"]
    else:
        assert not wanted and not offered and d.s.analysis_hold, message
        assert not d.asked and not d.offer and not h.reviews and "Pearson" not in message
