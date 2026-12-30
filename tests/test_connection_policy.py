"""The desktop must stop when its configured model does not answer."""
import urllib.error
from copy import deepcopy

import pytest

from statside import ai, connect
from test_desk import ask, my_files  # noqa: F401
from test_reviewed_answers import cite, read_step, reply, verdict
from typed_fixture import typed_session

Q = "男生和女生的焦虑有差别吗"
PLAN = {"reply": "比较两组", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]}
NETWORK = "网络异常，未完成本次分析。请检查网络后重试。"


@pytest.fixture
def opened(tmp_path, my_files, preserve_ui_language, monkeypatch):
    yield from typed_session(tmp_path, monkeypatch, confirm=False)


def confirm_scoring(h):
    assert h.d._score_offer and not h.d.sure
    ask(h.d, h.f, "确认计分")
    assert h.d.sure and not h.turns and not h.f.ran


def run_test(h, question, *, step=None, output="sav_ttest"):
    if not h.d.sure:
        confirm_scoring(h)
    steps = [step] if step else PLAN["steps"]
    offer = h.propose(question, {"mode": "all", "steps": steps}, reply=PLAN["reply"])
    assert offer.sample == {"mode": "all", "batch": steps}
    h.f.outputs = [output]
    h.confirm(offer, allow=True)
    assert not h.f.outputs and h.d.log[-1][0] == "StatSide"
    return h.d._recent_result()


def interrupt(h, question, exception):
    """Fail the SDK once, after the real channel received this exact question."""
    provider = h.d._scope_provider()
    calls = []

    def fail(channel):
        calls.append(channel.request_id)
        raise exception

    h.turn(question, fail)
    assert calls == [h.turns[-1][1]]
    assert h.d.brain and h.d.brain.live.house == provider == h.d._scope_provider()
    assert not h.d._scope_offer and not h.d.s.plans and h.d.s.analysis_hold
    assert h.d.log[-1][0] == "StatSide"
    return "".join(h.d.log[-1][1])


@pytest.mark.parametrize("cfg", [
    ai.Config(), ai.Config("  "), ai.Config("dummy", "http://localhost:11434/v1"),
    ai.Config("dummy", "https://127.0.0.1"), ai.Config("dummy", "https://[::1]/v1"),
    ai.Config("dummy", "https://localhost./v1"), ai.Config("dummy", model=" "),
    ai.Config("dummy", "http://example.org"), ai.Config("dummy", "https://[bad"),
])
def test_provider_is_required(cfg):
    assert not cfg.ready
    with pytest.raises(ai.AIError):
        cfg.check()


@pytest.mark.parametrize("request_text", [Q, "全部分析", "焦虑和社会支持有关系吗", "重新分析", "写报告"])
def test_missing_key_does_not_select_a_plan(opened, request_text, monkeypatch):
    d, f = opened.d, opened.f
    monkeypatch.setattr(connect, "house", lambda *_: None)
    d.s.config = ai.Config()
    t = ask(d, f, request_text)
    assert not opened.turns and not opened.reviews and not d.brain and d.s.analysis_hold
    assert not f.ran and not d.s.plans and not d.chat["plans"]
    assert "/model" in t and "在线模型" in t and "简单模式" not in t


def test_only_model_backed_answers_use_the_ai_label(opened, monkeypatch):
    h, d, f = opened, opened.d, opened.f
    assert "● StatSide  sample.sav" in f.text and "● AI" not in f.text
    ask(d, f, "对")
    assert d.sure and d.log[-1][0] == "StatSide" and "● AI" not in f.text
    h.propose("光看男生的话，焦虑总分和社会支持总分的相关是多少？", {
        "mode": "include", "field": "gender", "levels": ["男"], "method": "correlation",
        "targets": ["S1", "S2"], "kind": "pearson", "controls": [],
    }, tool="propose_scope")
    assert d.log[-1][0] == "StatSide" and "● AI" not in f.text
    ask(d, f, "/check")
    assert d.log[-1][0] == "StatSide" and "● AI" not in f.text and not f.ran
    record = run_test(h, "用全样本比较男生和女生的焦虑")
    assert "t(321)" in f.text and len(f.ran) == 1 and "● AI" not in f.text
    # The host owns numbers. Only a separately reviewed explanation earns the AI label.
    prose = "本次比较的是两组的焦虑总分。"
    text, reviews, _ = reply(h, monkeypatch, "解释刚才的检验", prose,
                             lambda r: verdict(r, "explain", cite(record)), after=read_step(record))
    assert len(reviews) == 1 and text == prose and d.log[-1][0] == "AI"
    assert "t(321)" in f.text and len(f.ran) == 1
    ask(d, f, "/check")
    assert d.log[-1][0] == "StatSide" and "t(321)" in "".join(d.log[-1][1])


@pytest.mark.parametrize("exception, hint", [
    (urllib.error.URLError("dns failure"), NETWORK),
    (TimeoutError("timed out"), NETWORK),
    (ConnectionResetError(), NETWORK),
    (urllib.error.HTTPError("https://testing.invalid", 401, "sensitive", None, None), "API Key"),
    (urllib.error.HTTPError("https://testing.invalid", 402, "sensitive", None, None), "余额"),
    (urllib.error.HTTPError("https://testing.invalid", 429, "sensitive", None, None), "频繁"),
])
def test_provider_error_never_retries_with_rules(opened, exception, hint):
    d, f = opened.d, opened.f
    assert hint in interrupt(opened, Q, exception)
    assert not f.ran and not d.s.plans and not d.chat["plans"] and d.s.analysis_hold
    assert not opened.reviews and not opened.answer_reviews and len(opened.turns) == 1
    assert all(token not in f.text for token in ("简单模式", "dummy", "sensitive"))


def test_failure_between_successes_does_not_borrow_numbers(opened, tmp_path):
    h, d, f = opened, opened.d, opened.f
    run_test(h, Q)
    assert "t(321)" in f.text and len(f.ran) == 1
    assert NETWORK in interrupt(h, "比较男生和女生的焦虑", TimeoutError())
    assert not d.s.plans and not d._last_test and not d.agreed and not d.pending and not d.history
    for command in ("/check", "/paper", "看语法", "写报告", "复现包", "重新分析"):
        if command.startswith("/"):
            ask(d, f, command)
        else:
            assert NETWORK in interrupt(h, command, TimeoutError())
        response = "".join(d.log[-1][1])
        assert "t(321)" not in response and "T-TEST" not in response and not d.asked
        assert len(f.ran) == 1 and not list(tmp_path.rglob("*.docx")) and not list(tmp_path.rglob("*.zip"))
    run_test(h, Q)
    assert not d.s.analysis_hold and "t(321)" in "".join(d.log[-1][1]) and len(f.ran) == 2


def test_late_failure_cannot_enter_a_later_report(opened, monkeypatch):
    h, d, f = opened, opened.d, opened.f
    confirm_scoring(h)
    receipt, bad = h.send(Q, "propose_plan", {"items": [{"question": PLAN["reply"], "steps": PLAN["steps"]}]})
    assert not bad and receipt["waiting"] and receipt["executed"] is False
    assert d.agreed and not f.ran and not h.reviews
    selected = deepcopy(d.agreed)
    f.outputs = ["sav_ttest"]
    sdk_run = h.run
    late = []

    def interrupted(text):
        sdk_run(text)  # Validate the real explanation-only channel and completed record.
        late.append((len(f.ran), len(d.s.done)))
        raise TimeoutError("interrupted after SPSS")

    with monkeypatch.context() as mp:
        mp.setattr(h, "run", interrupted)
        mp.setattr(h, "allow", True)
        text = ask(d, f, "1")
    assert late == [(1, 1)] and len(h.reviews) == 1
    assert h.reviews[0]["user_message"] == Q and h.reviews[0]["proposal"] == {"approved_plan": selected}
    assert "StatSide" in text and "● AI  网络异常" not in text and NETWORK in str(d.log[-1])
    assert d.s.analysis_hold and not d.s.plans and len(f.ran) == 1
    assert all("t(321)" not in screen and ".155" not in screen for screen in f.seen)
    assert not d.chat["plans"] and not d.full and not d.s.done
    assert d.chat["tests"] and "请勿" in "".join(d.log[-1][1])
    ask(d, f, "/check")
    assert "没有可用结果" in "".join(d.log[-1][1])
    run_test(h, "焦虑和社会支持有关吗", step={"method": "correlation", "targets": ["S1", "S2"]},
             output="sav_correlation")
    assert not d.s.analysis_hold and len(f.ran) == 2
    assert len(d.chat["plans"]) == 1 and d.s.audit({"setup": d.setup})["report"]["count"] == 1
    assert d.chat["plans"][0][1][0]["method"] == "correlation"


def test_service_notice_has_its_own_label_in_both_views(opened):
    from statside import term
    d, f = opened.d, opened.f
    assert NETWORK in interrupt(opened, Q, TimeoutError())
    assert "StatSide  网络异常" in f.text and "AI  网络异常" not in f.text
    assert d.log[-1][0] == "StatSide"
    assert any("StatSide" in p.lead and NETWORK in p.text for p in term.paras(d.log))
    ask(d, f, "/check")
    assert "请明确样本" not in "".join(d.log[-1][1])
    assert "没有可用结果" in "".join(d.log[-1][1])


@pytest.mark.parametrize("command", ["全部分析", "重新分析", "只换成等方差行", "改成女生减男生，检验行保持不变"])
def test_saved_credential_cannot_run_shortcuts_after_disconnect(opened, command):
    d, f = opened.d, opened.f
    step = PLAN["steps"][0] | {"row": "welch", "order": [2, 1]}
    run_test(opened, "比较男女焦虑，用 Welch，女生减男生", step=step)
    assert len(f.ran) == 1
    assert NETWORK in interrupt(opened, command, ConnectionResetError())
    assert len(f.ran) == 1 and len(opened.reviews) == 1
    assert not d._last_test and not d.s.plans


def test_saved_key_with_retired_model_is_not_a_connection(opened):
    retired = urllib.error.HTTPError("https://testing.invalid", 404, "retired", None, None)
    message = interrupt(opened, "全部分析", retired)
    assert not opened.f.ran and opened.d.s.analysis_hold and "/model" in message


def test_no_current_result_replaces_the_old_paper_hint(opened):
    d, f = opened.d, opened.f
    run_test(opened, Q)
    previous = deepcopy(d.chat["tests"])
    assert previous and d.full
    ask(d, f, "/paper")
    assert "论文写法参考" in str(d.log[-1]) and "t(321)" in str(d.log[-1])
    assert NETWORK in interrupt(opened, "比较男生和女生的焦虑", TimeoutError())
    # Status now shows the file and model. Check the actual paper command as well.
    assert "/paper" not in d.status()[0] and "检验 1 项" not in d.status()[0]
    ask(d, f, "/paper")
    assert "没有可用结果" in str(d.log[-1]) and "t(321)" not in str(d.log[-1])
    assert d.chat["tests"] == previous and len(f.ran) == 1


def test_after_interruption_original_request_can_be_retried(opened):
    h, d, f = opened, opened.d, opened.f
    record = run_test(h, Q)
    session = d.chat["session"]
    assert session and NETWORK in interrupt(h, "重新比较男女焦虑", TimeoutError())
    assert len(f.ran) == 1 and d.s.analysis_hold and d.chat["session"] == ""
    assert len(d.s.done) == 1 and d.s.audit({"setup": d.setup})["report"]["count"] == 0
    run_test(h, Q)
    assert len(f.ran) == 2 and not d.s.analysis_hold and "t(321)" in "".join(d.log[-1][1])
    assert d.chat["session"] and d.chat["session"] != session
    # A clean session may recap earlier questions, never failed turns or a prior result.
    assert all(value not in h.inputs[-1] for value in (
        "t(321)", session, record["record_ref"], NETWORK, "重新比较男女焦虑"))
