"""The desktop must stop when its configured model does not answer."""
import json
import shutil
import urllib.error

import pytest

from statside import ai, desk, lang
from test_desk import FakeSpss, NoWindow, SAV, ask, my_files  # noqa: F401

Q = "男生和女生的焦虑有差别吗"
PLAN = {"reply": "比较两组", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]}
NETWORK = "网络异常，未完成本次分析。请检查网络后重试。"


@pytest.fixture
def opened(tmp_path, monkeypatch):
    lang.use("zh")
    monkeypatch.setattr(ai, "model_urlopen", lambda *_a, **_k: pytest.fail("No live traffic in tests"))
    shutil.copyfile(SAV, tmp_path / "sample.sav")
    f = FakeSpss(tmp_path / "sample.sav")
    f.outputs = ["sav_ttest", "sav_ttest"]
    d = desk.Desk(f, tmp_path / "r.json", ai.Config("dummy", "https://testing.invalid"), NoWindow())
    d.tick()
    d.tick()
    return d, f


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
def test_missing_key_does_not_select_a_plan(opened, request_text):
    d, f = opened
    d.s.config = ai.Config()
    t = ask(d, f, request_text)
    assert not f.ran and not d.s.plans and not d.chat["plans"]
    assert "/model" in t and "在线模型" in t and "简单模式" not in t


def test_only_model_backed_answers_use_the_ai_label(opened, monkeypatch):
    d, f = opened
    assert "● StatSide  sample.sav" in f.text and "● AI" not in f.text
    for request in ("对", "光看男生的话，焦虑总分和社会支持总分的相关是多少？", "/check"):
        ask(d, f, request)
        assert d.log[-1][0] == "StatSide" and "● AI" not in f.text
    assert not f.ran
    monkeypatch.setattr(ai, "_post", lambda *_a, **_kw: json.dumps(PLAN))
    ask(d, f, "用全样本比较男生和女生的焦虑")
    assert d.log[-1][0] == "AI" and "t(321)" in f.text and len(f.ran) == 1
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
def test_provider_error_never_retries_with_rules(opened, monkeypatch, exception, hint):
    d, f = opened
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise exception

    monkeypatch.setattr(ai, "model_urlopen", fail)
    t = ask(d, f, Q)
    assert calls == [1] and hint in "".join(d.log[-1][1])
    assert not f.ran and not d.s.plans and not d.chat["plans"] and d.s.analysis_hold
    assert "简单模式" not in t and "dummy" not in t and "sensitive" not in t
    assert d.s.config.ready


def test_failure_between_successes_does_not_borrow_numbers(opened, monkeypatch, tmp_path):
    d, f = opened
    results = iter([json.dumps(PLAN), None, json.dumps(PLAN)])

    def model(*args, **kwargs):
        result = next(results)
        if result is None:
            raise ai.AIError(NETWORK)
        return result

    monkeypatch.setattr(ai, "_post", model)
    assert "t(321)" in ask(d, f, Q)
    assert len(f.ran) == 1
    ask(d, f, "比较男生和女生的焦虑")
    assert NETWORK in "".join(d.log[-1][1]) and d.s.analysis_hold
    assert not d.s.plans and not d._last_test and not d.agreed and not d.pending and not d.history
    for command in ("/check", "/paper", "看语法", "写报告", "复现包", "重新分析"):
        ask(d, f, command)
        reply = "".join(d.log[-1][1])
        assert "t(321)" not in reply and "T-TEST" not in reply and not d.asked
        assert len(f.ran) == 1 and not list(tmp_path.rglob("*.docx")) and not list(tmp_path.rglob("*.zip"))
    ask(d, f, Q)
    assert not d.s.analysis_hold and "t(321)" in "".join(d.log[-1][1]) and len(f.ran) == 2


def test_late_failure_cannot_enter_a_later_report(opened):
    from test_agent import FakeAgent
    d, f = opened
    d.brain = FakeAgent(d)
    f.outputs = ["sav_ttest", "sav_correlation"]

    def interrupted(box):
        box.analyse(Q, PLAN["steps"])
        raise ai.AIError(NETWORK)

    def succeeds(box):
        box.analyse("焦虑和社会支持有关吗", [{"method": "correlation", "targets": ["S1", "S2"]}])
        return "有负相关。"

    d.brain.script = [interrupted, succeeds]
    text = ask(d, f, Q)
    assert "StatSide" in text and "● AI  网络异常" not in text
    assert d.s.analysis_hold and not d.s.plans and len(f.ran) == 1
    assert all("t(321)" not in screen and ".155" not in screen for screen in f.seen)
    assert not d.chat["plans"] and not d.full and not d.s.done
    assert d.chat["tests"] and "请勿" in "".join(d.log[-1][1])
    ask(d, f, "/check")
    assert "没有可用结果" in "".join(d.log[-1][1])
    ask(d, f, "焦虑和社会支持有关吗")
    assert not d.s.analysis_hold and len(f.ran) == 2
    assert len(d.chat["plans"]) == 1 and d.s.audit({"setup":d.setup})["report"]["count"] == 1
    assert d.chat["plans"][0][1][0]["method"] == "correlation"


def test_service_notice_has_its_own_label_in_both_views(opened, monkeypatch):
    from statside import term
    d, f = opened
    monkeypatch.setattr(ai, "_post", lambda *_: (_ for _ in ()).throw(ai.AIError(NETWORK)))
    answer = ask(d, f, Q)
    assert "StatSide  网络异常" in answer and "AI  网络异常" not in answer
    assert d.log[-1][0] == "StatSide"
    assert any("StatSide" in p.lead and NETWORK in p.text for p in term.paras(d.log))
    ask(d, f, "/check")
    assert "请明确样本" not in "".join(d.log[-1][1])
    assert "没有可用结果" in "".join(d.log[-1][1])


@pytest.mark.parametrize("command", ["全部分析", "重新分析", "只换成等方差行", "改成女生减男生，检验行保持不变"])
def test_saved_credential_cannot_run_shortcuts_after_disconnect(opened, monkeypatch, command):
    from statside import connect
    d, f = opened
    monkeypatch.setattr(ai, "_post", lambda *_: json.dumps(PLAN))
    ask(d, f, "比较男女焦虑，用 Welch，女生减男生")
    assert len(f.ran) == 1

    def disconnected(h, **_):
        raise ai.AIError(NETWORK)

    monkeypatch.setattr(connect, "require_inference", disconnected)
    ask(d, f, command)
    assert len(f.ran) == 1
    assert NETWORK in "".join(d.log[-1][1]) and d.s.analysis_hold
    assert not d._last_test and not d.s.plans


def test_saved_key_with_retired_model_is_not_a_connection(opened, monkeypatch):
    from statside import connect
    d, f = opened
    def retired(*args, **kwargs):
        raise ai.AIError("所选模型当前不可用。请用 /model 重新选择。")

    monkeypatch.setattr(connect, "require_inference", retired)
    ask(d, f, "全部分析")
    assert not f.ran and d.s.analysis_hold and "/model" in "".join(d.log[-1][1])


def test_no_current_result_replaces_the_old_paper_hint(opened, monkeypatch):
    from statside import connect
    d, _ = opened
    d.brain = desk.Brain(d.home)
    monkeypatch.setattr(connect, "house", lambda *_: connect.House("deepseek", "https://testing.invalid", "test", "key", "deepseek"))
    d.full = ["old result"]
    d.chat["tests"] = {"earlier": 1}
    assert "/paper" in d.status()[0]
    d._model_failure(NETWORK)
    assert "本次无结果" in d.status()[0] and "检验 1 项" not in d.status()[0] and "/paper" not in d.status()[0]
    assert d.chat["tests"] == {"earlier": 1}


def test_after_interruption_original_request_can_be_retried(opened):
    from test_agent import FakeAgent
    d, f = opened
    d.brain = FakeAgent(d)
    def broken(box):
        raise ai.AIError(NETWORK)
    def good(box):
        box.analyse(Q, PLAN["steps"])
        return "完成"
    d.brain.script = [good, broken, good]
    ask(d, f, Q)
    ask(d, f, "重新比较男女焦虑")
    assert len(f.ran) == 1 and d.s.analysis_hold and d.chat["session"] == ""
    assert len(d.s.done) == 1 and d.s.audit({"setup": d.setup})["report"]["count"] == 0
    ask(d, f, Q)
    assert len(f.ran) == 2 and not d.s.analysis_hold and "t(321)" in "".join(d.log[-1][1])
    assert not d.brain.heard[-1][2]
