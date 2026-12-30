"""Mix interrupted Harness turns with real desk actions, persisted chats and recorded SPSS output."""
from copy import deepcopy
from io import BytesIO
import json
from urllib.error import HTTPError
from urllib.request import Request
from zipfile import ZipFile

import pytest
import test_desk

from statside import agent, ai, chats, connect, desk, interpretation, server, word
from test_connection_policy import Q, PLAN, NETWORK
from test_desk import FakeSpss, NoWindow, ask, my_files  # noqa: F401
from test_record_tools import approve, preview
from test_reviewed_answers import isolated_reviewer, verdict
from typed_fixture import typed  # noqa: F401

CORR_Q = "焦虑和社会支持有关系吗"
CORR = [{"method": "correlation", "targets": ["S1", "S2"]}]


def fail(*_):
    raise TimeoutError("private provider diagnostics")


def run(h, question=Q, steps=None, output="sav_ttest"):
    plan = h.propose(question, {"mode": "all", "steps": steps or PLAN["steps"]})
    h.f.outputs = [output]
    h.confirm(plan, allow=True)
    return h.d._recent_result()


def propose_plan(h):
    item = {"question": Q, "why": "比较两组", "steps": PLAN["steps"]}
    result, bad = h.send("请先做一个男女焦虑比较方案", "propose_plan", {"items": [item]})
    assert not bad and result["waiting"] and h.d.agreed
    assert h.d.agreed[0]["steps"] == PLAN["steps"]


def approve_plan(h, monkeypatch, on_summary, *, terminal=False):
    """Run a confirmed SPSS step before injecting the failure at the actual summary boundary."""
    from test_views import say
    d, f = h.d, h.f
    before = len(f.ran)
    original = h.run
    def summary(text):
        response = original(text)
        assert len(f.ran) == before + 1 and d.s.done
        assert d.listening.box.explanation_only and d.listening.channel.active
        on_summary(d.listening.channel)
        return response
    h.allow = True
    try:
        with monkeypatch.context() as mp:
            mp.setattr(h, "run", summary)
            f.outputs = ["sav_ttest"]
            if terminal:
                say(d, "1")
            else:
                ask(d, f, "1")
    finally:
        h.allow = False
    assert len(f.ran) == before + 1
    assert h.reviews[-1]["proposal"]["approved_plan"][0]["steps"] == PLAN["steps"]


def reopen(h, monkeypatch):
    """Only the local data and chat storage survive this simulated process restart."""
    d = h.d
    d.brain.close()
    h.f = FakeSpss(d.file)
    h.f.outputs = []
    brain = desk.Brain(d.home)
    h.d = desk.Desk(h.f, d.home / "settings.json", ai.Config(), NoWindow(), brain=brain)
    monkeypatch.setattr(h.d, "oops", lambda error: pytest.fail(repr(error)))
    h.d.tick()
    h.d.tick()
    assert h.d.key and not h.f.ran
    return h.d, h.f


def report(h, monkeypatch):
    record, = h.d.s.done.values()
    preview(h, [record["record_ref"]])
    assert h.d.offer and not h.d.mine()
    with monkeypatch.context() as mp:
        approve(mp, h)
    assert h.d.mine() and h.d.log[-1][0] == "StatSide"
    return h.d.mine()


def check_held(h):
    assert h.d.s.analysis_hold and not h.d.s.plans
    ask(h.d, h.f, "/check")
    assert "没有可用结果" in "".join(h.d.log[-1][1])
    assert ".155" not in str(h.d.log[-1]) and "t(321)" not in str(h.d.log[-1])


@pytest.mark.parametrize("first", ["做相关", "相关", "r?"])
def test_short_failed_first_message_survives_restart(typed, monkeypatch, first):
    h = typed
    run(h)
    old = h.d.chat["id"]
    ask(h.d, h.f, "/new")
    fresh = h.d.chat["id"]
    h.turn(first, fail)
    assert old != fresh and h.d.s.analysis_hold and not h.d.chat["plans"]
    assert NETWORK in str(h.d.log[-1])
    recent, reopened = reopen(h, monkeypatch)
    assert recent.chat["id"] == fresh and recent.s.analysis_hold
    out, bad = h.send("写报告", "list_results", {})
    assert bad and "error" in out
    assert not recent.mine() and not reopened.ran and not recent.offer


@pytest.mark.parametrize("follow_up", ["刚才的相关分析结果呢", "刚才的相关分析 p = .155 吗？"])
def test_stale_number_cannot_be_validated_by_chat_text(typed, monkeypatch, follow_up):
    h = typed
    prior = run(h)
    assert ".155" in str(h.d.log[-1])
    h.turn(CORR_Q, fail)
    reviews = []
    def reject(data):
        reviews.append(data)
        return verdict(data, "reject")
    isolated_reviewer(h.d, monkeypatch, reject)
    def stale(channel):
        result, bad = channel.call("read_result", {"record_ref": prior["record_ref"]})
        assert bad and "error" in result and not channel.box.seen_results
        return "刚才的相关分析 p = .155。"
    h.turn(follow_up, stale)
    assert len(reviews) == 1 and not reviews[0]["records"] and reviews[0]["question"] == follow_up
    assert not h.d.brain.live.box.results and len(h.f.ran) == 1
    assert ".155" not in "".join(h.d.log[-1][1])
    check_held(h)


@pytest.mark.parametrize("interrupted", [True, False])
def test_terminal_waits_for_the_final_answer_before_showing_statistics(typed, monkeypatch, interrupted):
    from test_views import FakeTerminal
    h = typed
    propose_plan(h)
    d, f = h.d, h.f
    pending = []

    class Capture(FakeTerminal):
        def show(self, *args, **kwargs):
            super().show(*args, **kwargs)
            if d._turn_active and d._submitted:
                pending.append((self.text, self.status, self.busy[-1]))

    d.term = Capture()

    def model(channel):
        d.hearing("先告诉你结果。还在继续")
        d.draw(busy="正在回答")
        if interrupted:
            fail()
    approve_plan(h, monkeypatch, model, terminal=True)
    text = d.term.text
    assert len(f.ran) == 1 and pending
    # Progress and file/model identity now have separate terminal fields.
    assert {"正在想", "正在回答"} <= {busy for _, _, busy in pending}
    for before, status, busy in pending:
        assert busy and d.file.name in status and d._scope_provider().model in status
        assert all(token not in before + status + busy for token in (
            ".155", "t(321)", "先告诉你结果", "/paper", "private provider diagnostics"))
    assert not d.term.busy[-1] and "先告诉你结果" not in text and "private provider diagnostics" not in text
    if interrupted:
        assert NETWORK in text and ".155" not in text and d.s.analysis_hold
        assert "t(321)" not in text and not d.s.done and not d.chat["plans"]
    else:
        assert ".155" in text and "t(321)" in text and not d.s.analysis_hold
        assert len(d.s.done) == len(d.chat["plans"]) == 1


def test_changed_dataset_recovers_the_same_result_in_review_and_word(typed, monkeypatch, tmp_path):
    h = typed
    d, f = h.d, h.f
    old_stamp = d.stamp
    offer = h.propose(Q, {"mode": "all", "steps": PLAN["steps"]})
    data = deepcopy(d.s.ds)
    data.frame.loc[data.frame.index[0], "age"] += 1
    new_file = tmp_path / "changed.sav"
    new_file.write_bytes(server.to_sav_bytes(data))
    monkeypatch.setattr(test_desk, "SAV", new_file)
    ask(d, f, "确认范围")
    assert not f.ran and not d.s.done and d.s.analysis_hold
    assert not d._scope_offer and not h.reviews
    # The current desk requires explicit reloading and a new proposal.
    if not d._failed_key:
        ask(d, f, CORR_Q)
    assert d._failed_key and not f.ran
    ask(d, f, "/retry")
    d.tick()
    assert d.stamp != old_stamp and not d.s.done and offer is not d._scope_offer
    if not d.sure:
        proposal, bad = h.send(CORR_Q, "propose_analysis", {"mode": "all", "steps": CORR})
        assert not bad and not proposal["executed"] and d._score_offer and not f.ran
        ask(d, f, "确认计分")
    assert d.sure and d.key, d.log[-2:]
    run(h, CORR_Q, CORR, "sav_correlation")
    assert not d.s.analysis_hold
    for command in ("/check", "/paper"):
        ask(d, f, command)
        assert "r(321)" in str(d.log[-1]) and ".155" not in str(d.log[-1])
    assert d.chat["stamp"] == d.stamp
    with ZipFile(report(h, monkeypatch)) as doc:
        xml = doc.read("word/document.xml")
        assert b"CORRELATIONS" in xml and b"T-TEST" not in xml


@pytest.mark.parametrize("stage", ["start", "request", "after-tool"])
def test_transport_exception_cannot_expose_prior_or_partial_results(typed, monkeypatch, stage):
    h = typed
    d, f = h.d, h.f
    run(h)
    previous = deepcopy(d.s.done)
    provider = d.brain.live
    if stage == "start":
        d.brain.close()
        monkeypatch.setattr(agent, "Agent", fail)
        ask(d, f, "比较男生和女生的焦虑")
    elif stage == "after-tool":
        propose_plan(h)
        approve_plan(h, monkeypatch, fail)
    else:
        h.turn("比较男生和女生的焦虑", fail)
    text = "".join(d.log[-1][1])
    assert NETWORK in text and "private" not in text
    assert d.s.analysis_hold and d.s.done == previous and not d.s.plans
    assert len(f.ran) == (2 if stage == "after-tool" else 1)
    assert not provider.box.edited and not any("private provider" in frame for frame in f.seen)
    check_held(h)


@pytest.mark.parametrize("shortcut", ["全部分析", "重新分析", "反向题是 Q3", "只换成等方差行"])
def test_listing_models_is_not_paid_inference(typed, monkeypatch, shortcut):
    h = typed
    d, f = h.d, h.f
    calls = []
    def service(req, timeout):
        calls.append(req.get_method())
        if req.get_method() == "GET":
            return BytesIO(b'{"data":[{"id":"chat-model"}]}')
        raise HTTPError(req.full_url, 402, "payment required", {}, BytesIO(b"{}"))
    monkeypatch.setattr(ai, "model_urlopen", service)
    assert connect.ask_models(connect.house(d.home)) == ["chat-model"] and calls == ["GET"]
    def no_credit(channel):
        # Reproduce the relay receiving a denial during an actual SDK query.
        assert channel.active and not current.http_error
        with pytest.raises(HTTPError) as failure:
            ai.model_urlopen(Request("https://testing.invalid/v1/chat/completions", b"{}"), 1)
        current.http_error = failure.value.code
        return "已完成。"
    from statside.stream import Turn
    current = Turn()
    if shortcut != "全部分析":
        run(h, "比较男女焦虑，用 Welch，女生减男生", [PLAN["steps"][0] | {"row": "welch", "order": [2, 1]}])
        assert len(f.ran) == 1
    else:
        h.turn("先解释这个方法", lambda _: "请先核对设置。")
    monkeypatch.setattr(d.brain.live.tap, "begin", lambda: current)
    if shortcut == "全部分析":
        h.turn(Q, no_credit)
        assert "余额" in str(d.log[-1]) and not f.ran
        current = Turn()
    before = len(f.ran), deepcopy(d.setup)
    calls.clear()
    h.turn(shortcut, no_credit)
    assert len(f.ran) == before[0] and d.setup == before[1]
    assert d.s.analysis_hold and not d.s.plans and "余额" in str(d.log[-1])
    assert calls == ["POST"] and "已完成" not in str(d.log[-1])


def only_correlation_after_retry(h, monkeypatch, question=CORR_Q):
    d, f = h.d, h.f
    assert d.s.analysis_hold and not d.s.done and not d.chat["plans"] and not d.full
    assert not d.agreed and not d.asked and d.chat["tests"]
    assert not any(".155" in x for who, lines in d.log if who != "我" for x in lines)
    check_held(h)
    run(h, question, CORR, "sav_correlation")
    assert not d.s.analysis_hold and len(d.s.done) == len(d.chat["plans"]) == 1
    ask(d, f, "/paper")
    assert "r(321)" in str(d.log[-1]) and ".155" not in str(d.log[-1])
    with ZipFile(report(h, monkeypatch)) as doc:
        xml = doc.read("word/document.xml").decode()
        assert "CORRELATIONS" in xml and ".155" not in xml and "T-TEST" not in xml


def test_disconnect_after_running_a_restored_plan(typed, monkeypatch):
    h = typed
    propose_plan(h)
    original = h.d.chat["id"]
    restored, f = reopen(h, monkeypatch)
    assert restored.chat["id"] == original and not restored.agreed
    # Restart must retire the old callbacks. Re-propose and confirm before running.
    assert not restored.asked and not restored.offer and not f.ran
    propose_plan(h)
    approve_plan(h, monkeypatch, fail)
    assert len(f.ran) == 1
    assert NETWORK in str(restored.log[-1]) and "请勿" in str(restored.log[-1])
    assert all("t(321)" not in screen and ".155" not in screen for screen in f.seen)
    only_correlation_after_retry(h, monkeypatch)


def test_reload_during_analysis_does_not_escape_rollback(typed, monkeypatch):
    h = typed
    propose_plan(h)
    original = h.d.s.ds
    def reload_snapshot(channel):
        # Simulate a fresh snapshot of the same SAV arriving while the SDK is replying.
        h.d.s.ds = deepcopy(original)
        fail()
    approve_plan(h, monkeypatch, reload_snapshot)
    assert h.d.s.ds is not original and len(h.f.ran) == 1
    only_correlation_after_retry(h, monkeypatch)


def test_failed_model_turn_does_not_change_scoring_or_saved_chat(typed, monkeypatch):
    h = typed
    d, f = h.d, h.f
    before = deepcopy(d.setup)
    q = "请把第三题设为反向题，其余题目不反向。"
    called = []
    def change(channel):
        out, bad = channel.call("set_scales", {"scales": [{"id":"S1", "name":"焦虑", "reverse":["Q3"]}],
                                               "evidence": q})
        called.append((out, bad))
        fail()
    h.turn(q, change)
    assert called and not called[0][1] and called[0][0]["waiting"]
    assert NETWORK in str(d.log[-1])
    assert d.setup == before and d.sure and not d.why and not d._score_offer
    saved = chats.latest(d.home, str(d.file))
    assert saved["sure"] and saved["setup"] == before and saved["analysis_hold"]
    run(h)
    assert len(f.ran) == 1 and "Q3_R" in f.ran[0] and "Q7_R" in f.ran[0]


@pytest.mark.parametrize("outage", [False, True])
def test_late_filter_blocks_the_entire_tool_chain(typed, monkeypatch, outage):
    h = typed
    propose_plan(h)
    calls = []
    def mixed(channel):
        result, bad = channel.call("propose_scope", {"method": "correlation", "targets": ["S1", "S2"],
                                  "kind": "pearson", "mode": "include", "field": "gender", "levels": ["女"],
                                  "controls": [], "request_id": channel.request_id})
        calls.append((result, bad))
        if outage:
            fail()
    approve_plan(h, monkeypatch, mixed)
    assert calls and calls[0][1] and len(h.f.ran) == 1
    assert "CORRELATIONS" not in h.f.ran[0] and not h.d._scope_offer
    assert h.d.s.analysis_hold and "请勿" in str(h.d.log[-1])
    # A model callback cannot set the sample. A separate user request for
    # that filter must still put the sample on hold until explicitly resolved.
    from test_desktop_harness_integrity import FEMALE, FILTER
    scoped = h.propose(FILTER, FEMALE, tool="propose_scope")
    h.confirm(scoped, allow=False)
    assert h.d.s.sample_pending and "筛选" in h.d.s.hold_message() and len(h.f.ran) == 1
    only_correlation_after_retry(h, monkeypatch, "用全样本，" + CORR_Q)


@pytest.mark.parametrize("finish", ["interrupted", "cancelled", "approved", "vetoed"])
def test_interrupted_tool_chain_leaves_the_existing_docx_unchanged(typed, monkeypatch, finish):
    h = typed
    d, f = h.d, h.f
    record = run(h, CORR_Q, CORR, "sav_correlation")
    file = report(h, monkeypatch)
    before = word.sha(file)
    changed = "此处请对照原始资料。"
    fabricated = "文档已修改，p = .155。"
    question = "给报告增加一条核对原始资料的提示"
    staged, reviews = [], []

    def review_note(owner, house, instructions, payload):
        # Only an independent review of the approved note can authorize the write.
        request = json.loads(payload)
        assert owner is d and d.listening is None and house == d._scope_provider()
        assert request["purpose"] == "report_edit" and request["user_message"] == question
        assert request["review_id"] and request["review_id"] not in {token for _, token in h.turns}
        assert request["review_id"] not in {prior["review_id"] for prior in h.reviews}
        assert request["edits"] == {"author_notes": {"before": [], "after": [[1, changed]]}}
        assert ".155" not in payload and fabricated not in payload and word.sha(file) == before
        reviews.append(request)
        return request["review_id"] if finish == "approved" else "REJECT"

    monkeypatch.setattr(interpretation, "ask", review_note)

    def edit(channel):
        evidence, bad = channel.call("read_result", {"record_ref": record["record_ref"]})
        assert not bad and "r(321)" in str(evidence)
        doc, bad = channel.call("read_word", {})
        assert not bad and doc["paragraphs"]
        i = next(p["n"] for p in doc["paragraphs"] if not p.get("fixed"))
        wrong, bad = channel.call("edit_word", {"changes": [{"after": i, "text": "t(321) = 1.43，p = .155。"}]})
        assert bad and "error" in wrong
        out, bad = channel.call("edit_word", {"changes": [{"after": i, "text": changed}]})
        staged.append((out, bad))
        d.hearing(fabricated)
        if finish == "interrupted":
            fail()
        return fabricated
    h.turn(question, edit)
    assert not reviews
    assert staged and not staged[0][1] and staged[0][0]["staged"], staged
    assert word.sha(file) == before and ".155" not in str(word.read(file))
    assert len(d.s.done) == len(d.chat["plans"]) == 1 and len(f.ran) == 1
    assert not any(fabricated in screen for screen in f.seen) and d.log[-1][0] == "StatSide"
    if finish == "interrupted":
        assert NETWORK in str(d.log[-1]) and d.s.analysis_hold and not d.offer
        assert not d.brain.live.box.edited and d.brain.live.box._draft is None
        return
    assert d.offer and d.asked and changed in str(d.log[-1]) and "改好了" not in str(d.log[-1])
    ask(d, f, "2" if finish == "cancelled" else "1")
    assert len(reviews) == int(finish != "cancelled") and not d.asked and not d.offer
    final_doc = str(word.read(file))
    assert len(f.ran) == 1 and "r(321)" in final_doc and ".155" not in final_doc
    assert not any(fabricated in screen for screen in f.seen)
    if finish == "approved":
        assert word.sha(file) != before and changed in final_doc
        assert word.sha(file) == d.chat["report"]["sha"]
        assert d.log[-1][0] == "StatSide" and "改好了" in str(d.log[-1])
    else:
        assert word.sha(file) == before and changed not in final_doc
        assert "改好了" not in str(d.log[-1])
        if finish == "vetoed":
            assert "报告未修改" in str(d.log[-1])
