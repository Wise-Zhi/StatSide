"""Mix provider failures with actual desktop actions, saved chats and SPSS 27 output."""
import io
import urllib.error
from copy import deepcopy
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
import test_desk

from statside import agent, ai, chats, connect, desk, server, spss, word
from test_agent import FakeAgent
from test_desk import FakeSpss, NoWindow, ask, my_files  # noqa: F401
from test_connection_policy import opened, Q, PLAN, NETWORK  # noqa: F401

CORR_Q = "焦虑和社会支持有关系吗"
CORR = [{"method": "correlation", "targets": ["S1", "S2"]}]


def fail(_):
    raise ai.AIError(NETWORK)


def compare(box):
    box.analyse(Q, PLAN["steps"])
    return "比较完成。"


def correlate(box):
    box.analyse(CORR_Q, CORR)
    return "已做相关分析。"


@pytest.mark.parametrize("first", ["做相关", "相关", "r?"])
def test_short_failed_first_message_survives_restart(opened, first):
    d, f = opened
    d.brain = FakeAgent(d)
    d.brain.script = [compare, fail]
    ask(d, f, Q)
    old = d.chat["id"]
    ask(d, f, "/new")
    fresh = d.chat["id"]
    ask(d, f, first)
    assert old != fresh and d.s.analysis_hold and not d.chat["plans"]
    reopened = FakeSpss(d.file)
    reopened.outputs = ["sav_ttest"]
    recent = desk.Desk(reopened, d.home / "r.json", ai.Config(), NoWindow())
    recent.brain = FakeAgent(recent)
    recent.tick()
    recent.tick()
    ask(recent, reopened, "写报告")
    assert recent.chat["id"] == fresh and recent.s.analysis_hold
    assert not recent.mine() and not reopened.ran


@pytest.mark.parametrize("follow_up", ["刚才的相关分析结果呢", "刚才的相关分析 p = .155 吗？"])
def test_stale_number_cannot_be_validated_by_chat_text(opened, follow_up):
    d, f = opened
    d.brain = FakeAgent(d)
    d.brain.script = [compare, fail, lambda _: "刚才的相关分析 p = .155。"]
    ask(d, f, Q)
    assert ".155" in "".join(d.log[-1][1])
    ask(d, f, CORR_Q)
    ask(d, f, follow_up)
    assert d.s.analysis_hold and not d.brain.box.results and len(f.ran) == 1
    assert ".155" not in "".join(d.log[-1][1])
    ask(d, f, "/check")
    assert "没有可用结果" in "".join(d.log[-1][1])


@pytest.mark.parametrize("interrupted", [True, False])
def test_terminal_waits_for_the_final_answer_before_showing_statistics(opened, monkeypatch, interrupted):
    from test_views import FakeTerminal, say
    d, f = opened
    d.term = FakeTerminal()
    pending = []

    def model(box):
        compare(box)
        d.hearing("先告诉你结果。还在继续")
        pending.append((d.term.text, d.term.status))
        if interrupted:
            fail(box)
        return "比较完成。"

    explicit_provider(d, monkeypatch, [model])
    text = say(d, Q)
    assert len(f.ran) == 1 and pending
    for before, status in pending:
        assert ".155" not in before and "t(321)" not in before and "先告诉你结果" not in before
        assert "分析中" in status and "/paper" not in status
    if interrupted:
        assert NETWORK in text and ".155" not in text and d.s.analysis_hold
    else:
        assert ".155" in text and not d.s.analysis_hold


def test_changed_dataset_recovers_the_same_result_in_review_and_word(opened, monkeypatch, tmp_path):
    d, f = opened
    d.brain = FakeAgent(d)

    def interrupted(box):
        compare(box)
        fail(box)

    original = d.s.runner
    old_stamp = d.stamp
    data = deepcopy(d.s.ds)
    data.frame.loc[data.frame.index[0], "age"] += 1
    new_file = tmp_path / "changed.sav"
    new_file.write_bytes(server.to_sav_bytes(data))
    monkeypatch.setattr(test_desk, "SAV", new_file)

    def changed(syntax, link):
        d.s.runner = original
        raise spss.DataChanged("edited")

    d.s.runner = changed
    d.brain.script = [interrupted, correlate]
    f.outputs = ["sav_ttest", "sav_correlation"]
    ask(d, f, Q)
    assert d.stamp != old_stamp and d.s.analysis_hold and not d.s.done
    ask(d, f, CORR_Q)
    assert not d.s.analysis_hold
    for command in ("/check", "/paper"):
        ask(d, f, command)
        assert "r(321)" in "".join(d.log[-1][1]) and ".155" not in "".join(d.log[-1][1])
    assert d.chat["stamp"] == d.stamp
    ask(d, f, "写报告")
    with ZipFile(d.mine()) as report:
        xml = report.read("word/document.xml")
        assert b"CORRELATIONS" in xml and b"T-TEST" not in xml


def explicit_provider(d, monkeypatch, script):
    provider = connect.House("openai-completions", "https://testing.invalid/v1", "chat-model", "dummy-test-secret", "other")
    monkeypatch.setattr(connect, "house", lambda *_: provider)
    d.brain = desk.Brain(d.home)
    model = d.brain.live = FakeAgent(d)
    model.house, model.stopped = provider, False
    model.h = SimpleNamespace(client=SimpleNamespace(_proc=True))
    model.script = script
    return model


@pytest.mark.parametrize("stage", ["start", "request", "after-tool"])
def test_transport_exception_cannot_expose_prior_or_partial_results(opened, monkeypatch, stage):
    d, f = opened

    def timeout(*_args):
        if stage == "after-tool":
            compare(_args[0])
        raise TimeoutError("private provider diagnostics")

    provider = explicit_provider(d, monkeypatch, [compare, timeout])
    ask(d, f, Q)
    assert len(f.ran) == 1
    previous = deepcopy(d.s.done)
    if stage == "start":
        d.brain.live = None
        monkeypatch.setattr(agent, "Agent", timeout)
    ask(d, f, "比较男生和女生的焦虑")
    reply = "".join(d.log[-1][1])
    assert NETWORK in reply and "private" not in reply
    assert d.s.analysis_hold and d.s.done == previous and not d.s.plans
    assert len(f.ran) == (2 if stage == "after-tool" else 1)
    assert not provider.box.edited
    ask(d, f, "/check")
    assert "没有可用结果" in "".join(d.log[-1][1])


@pytest.mark.parametrize("shortcut", ["全部分析", "重新分析", "反向题是 Q3", "只换成等方差行"])
def test_listing_models_is_not_paid_inference(opened, monkeypatch, shortcut):
    d, f = opened
    calls = []

    def service(req, timeout):
        calls.append(req.get_method())
        if req.get_method() == "GET":
            return io.BytesIO(b'{"data":[{"id":"chat-model"}]}')
        raise urllib.error.HTTPError(req.full_url, 402, "payment required", {}, io.BytesIO(b'{}'))

    monkeypatch.setattr(ai, "model_urlopen", service)
    def no_credit(box):
        return ai._post(ai.Config("test", "https://testing.invalid/v1"), [], 1)

    explicit_provider(d, monkeypatch, [compare, no_credit])
    ask(d, f, "对")
    if shortcut == "全部分析":
        d.brain.live.script.pop(0)
        ask(d, f, Q)
        assert "余额" in "".join(d.log[-1][1]) and not f.ran
        f.outputs = ["auto"]
    else:
        ask(d, f, "比较男女焦虑，用 Welch，女生减男生")
        assert len(f.ran) == 1
    before = len(f.ran), deepcopy(d.setup)
    calls.clear()
    ask(d, f, shortcut)
    assert len(f.ran) == before[0] and d.setup == before[1]
    assert d.s.analysis_hold and not d.s.plans and "余额" in "".join(d.log[-1][1])
    assert calls == ["POST"]


def only_correlation_after_retry(d, f, question=CORR_Q):
    assert d.s.analysis_hold and not d.s.done and not d.chat["plans"] and not d.full
    assert not d.agreed and not d.asked and d.chat["tests"]
    assert not any(".155" in x for who, lines in d.log if who != "我" for x in lines)
    ask(d, f, "/check")
    assert "没有可用结果" in "".join(d.log[-1][1])
    ask(d, f, question)
    assert not d.s.analysis_hold and len(d.s.done) == len(d.chat["plans"]) == 1
    ask(d, f, "/paper")
    assert "r(321)" in "".join(d.log[-1][1]) and ".155" not in "".join(d.log[-1][1])
    ask(d, f, "写报告")
    with ZipFile(d.mine()) as doc:
        xml = doc.read("word/document.xml").decode()
        assert "CORRELATIONS" in xml and ".155" not in xml and "T-TEST" not in xml


def test_disconnect_after_running_a_restored_plan(opened):
    d, f = opened
    d.brain = FakeAgent(d)
    def propose(box):
        box.propose_plan([{"question": Q, "why": "比较两组", "steps": PLAN["steps"]}])
        return ""

    d.brain.script = [propose]
    ask(d, f, "请先做一个男女焦虑比较方案")
    assert d.agreed and not f.ran
    restored = FakeSpss(d.file)
    restored.outputs = ["sav_ttest", "sav_correlation"]
    next_chat = desk.Desk(restored, d.home / "r.json", ai.Config(), NoWindow())
    next_chat.brain = FakeAgent(next_chat)
    next_chat.brain.script = [fail, correlate]
    next_chat.tick()
    next_chat.tick()
    assert next_chat.agreed
    ask(next_chat, restored, "1")
    assert len(restored.ran) == 1
    assert NETWORK in "".join(next_chat.log[-1][1]) and "请勿" in "".join(next_chat.log[-1][1])
    assert all("t(321)" not in screen and ".155" not in screen for screen in restored.seen)
    only_correlation_after_retry(next_chat, restored)


def test_reload_during_analysis_does_not_escape_rollback(opened):
    d, f = opened
    d.brain = FakeAgent(d)
    def first(box):
        compare(box)
        fail(box)

    d.brain.script = [first, correlate]
    f.outputs = ["sav_ttest", "sav_correlation"]
    original = d.s.runner
    def changed(syntax, link):
        d.s.runner = original
        raise spss.DataChanged("edited")

    d.s.runner = changed
    ask(d, f, Q)
    assert len(f.ran) == 1
    only_correlation_after_retry(d, f)


def test_failed_model_turn_does_not_change_scoring_or_saved_chat(opened):
    d, f = opened
    d.brain = FakeAgent(d)
    def change(box):
        box.set_scales([{"id":"S1", "name":"焦虑", "reverse":["Q3"]}], "第三题反着算")
        fail(box)

    d.brain.script = [change, compare]
    ask(d, f, "对")
    before = deepcopy(d.setup)
    ask(d, f, "帮我核对计分，第三题反着算吗")
    assert NETWORK in "".join(d.log[-1][1])
    assert d.setup == before and d.sure and not d.why
    saved = chats.latest(d.home, str(d.file))
    assert saved["sure"] and saved["setup"] == before and saved["analysis_hold"]
    ask(d, f, Q)
    assert len(f.ran) == 1 and "Q3_R" in f.ran[0] and "Q7_R" in f.ran[0]


@pytest.mark.parametrize("outage", [False, True])
def test_late_filter_blocks_the_entire_tool_chain(opened, outage):
    d, f = opened
    d.brain = FakeAgent(d)
    def mixed(box):
        compare(box)
        _, bad = box.call("analyse", {"question":"只看女生，做相关", "steps":CORR})
        assert bad
        if outage:
            fail(box)
        return "成功。"

    d.brain.script = [mixed, correlate]
    f.outputs = ["sav_ttest", "sav_correlation"]
    ask(d, f, Q)
    assert d.s.sample_pending and len(f.ran) == 1 and "筛选" in "".join(d.log[-1][1])
    only_correlation_after_retry(d, f, "用全样本，" + CORR_Q)


def test_interrupted_tool_chain_leaves_the_existing_docx_unchanged(opened):
    d, f = opened
    d.brain = FakeAgent(d)
    def edit(box):
        out, bad = box.call("analyse", {"question": Q, "steps": PLAN["steps"]})
        assert not bad
        text = out["results"][0]["sentences"][0]
        doc, bad = box.call("read_word", {})
        assert not bad
        i = next(p["n"] for p in doc["paragraphs"] if not p.get("fixed"))
        _, bad = box.call("edit_word", {"changes":[{"after":i, "text":text}]})
        assert not bad
        fail(box)

    d.brain.script = [correlate, edit]
    f.outputs = ["sav_correlation", "sav_ttest"]
    ask(d, f, CORR_Q)
    ask(d, f, "写报告")
    report = d.mine()
    before = word.sha(report)
    ask(d, f, "比较男女焦虑，再把结果加到刚才的报告里")
    assert NETWORK in "".join(d.log[-1][1])
    assert word.sha(report) == before and ".155" not in str(word.read(report))
    assert len(d.s.done) == len(d.chat["plans"]) == 1 and d.s.analysis_hold
