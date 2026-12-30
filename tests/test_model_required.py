"""The sidebar must never turn a failed model request into a runnable plan."""

import json
import urllib.error
import zipfile
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event
from types import SimpleNamespace

import pytest

from conftest import ROOT
from statside import ai, connect, lang, plan, server, spss
from statside.data import DataError

QUESTION = "男生和女生的焦虑有差别吗"
STEPS = [{"method": "ttest", "group": "gender", "targets": ["S1"]}]
KEY = "test-secret-never-display"
CORRELATION = "焦虑和社会支持有关系吗"
PAIR = [{"method": "correlation", "targets": ["S1", "S2"]}]


@pytest.fixture(autouse=True)
def no_provider(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("No model network calls or rule-based fallback allowed")

    monkeypatch.setattr(ai, "model_urlopen", unexpected)
    monkeypatch.setattr(ai, "ask_offline", unexpected, raising=False)
    monkeypatch.setattr(spss, "home", lambda: None)
    monkeypatch.setattr(spss, "active", lambda: None)
    monkeypatch.setattr(spss, "manual", lambda: False)
    before = lang.now
    yield
    lang.use(before)


@pytest.fixture
def completed(sav):
    s, _, setup = sav
    s.link = {"name": "demo"}
    s.runner = lambda *_: (ROOT / "tests/spss27/sav_ttest.xml").read_bytes()
    # An explicit plan can come from an Agent with its own connection.
    assert not s.config.ready
    prior = s.prepare(QUESTION, setup, STEPS)
    assert s.run(prior)["report"]["count"] == 1
    return s, {"question": QUESTION, "setup": setup}, prior


def check_held(s, request, prior):
    assert s.analysis_hold and not s.plans
    assert s.review_issue(s.done[prior["id"]])
    assert s.audit(request)["report"]["count"] == 0
    with pytest.raises(DataError):
        s.run(prior)
    with pytest.raises(DataError):
        s.report(request)


def test_unconfigured_session_prompts_for_setup_even_before_opening_data():
    s = server.Session()
    result = s.ask({"question": QUESTION})
    assert result == {"by": "unavailable", "steps": [], "syntax": "", "reply": ai.model_required()}
    assert s.analysis_hold


def test_invalid_setup_cannot_leave_previous_results_available(completed):
    s, request, prior = completed
    s.config = ai.Config(KEY)
    bad_setup = request["setup"] | {"missing": [{"variable": "unknown", "value": 999}]}
    with pytest.raises(plan.PlanError):
        s.ask(request | {"setup": bad_setup})
    check_held(s, request, prior)


@pytest.mark.parametrize("language, hint", [("zh", "在线模型"), ("en", "online model")])
@pytest.mark.parametrize("cfg", [ai.Config(), ai.Config(KEY, "http://localhost:11434/v1")])
def test_unavailable_invalidates_previous_result(completed, monkeypatch, language, hint, cfg):
    s, request, prior = completed
    lang.use(language)
    s.config = cfg
    monkeypatch.setattr(ai, "ask_model", lambda *_: pytest.fail("Unavailable model was called"))
    result = s.ask(request)
    assert result == {"by": "unavailable", "steps": [], "syntax": "", "reply": ai.model_required()}
    assert hint in result["reply"] and "API" in result["reply"] and KEY not in result["reply"]
    check_held(s, request, prior)


def test_clearing_key_invalidates_plans_and_does_not_reveal_it(completed):
    s, request, prior = completed
    status = s.configure({"api_key": KEY})
    assert status["ready"] and KEY not in str(status)
    cleared = s.configure({"clear": True})
    assert not cleared["ready"] and not cleared["has_key"]
    check_held(s, request, prior)
    assert s.ask(request)["by"] == "unavailable"


@pytest.mark.parametrize("invalid", [{"base_url": ""}, {"model": ""}, {"base_url": "https://localhost/v1"}])
def test_explicit_blank_or_local_selection_cannot_activate_defaults(sav, invalid):
    s, _, _ = sav
    with pytest.raises(ai.AIError):
        s.configure({"api_key": KEY} | invalid)
    assert not s.config.ready


def test_clearing_during_request_discards_late_model_reply(completed, monkeypatch):
    s, request, prior = completed
    s.config = ai.Config(KEY)

    def late_reply(*args):
        s.configure({"clear": True})
        return {"reply": "ok", "steps": STEPS}

    monkeypatch.setattr(ai, "ask_model", late_reply)
    assert s.ask(request)["by"] == "unavailable"
    check_held(s, request, prior)


def test_late_reply_after_key_clear_cannot_hold_a_fresh_chat(completed, monkeypatch):
    s, request, _ = completed
    s.config = ai.Config(KEY)

    def late_reply(*args):
        s.configure({"clear": True})
        s.new_chat()
        return {"reply": "ok", "steps": STEPS}

    monkeypatch.setattr(ai, "ask_model", late_reply)
    assert s.ask(request)["by"] == "unavailable"
    assert not s.analysis_hold and not s.plans and not s.done


@pytest.mark.parametrize("language, message", [
    ("zh", "网络异常，未完成本次分析。请检查网络后重试。"),
    ("en", "Network error. This analysis did not finish. Check your connection and try again."),
])
@pytest.mark.parametrize("error", [TimeoutError, urllib.error.URLError])
def test_network_error_is_localized_and_stops_analysis(completed, monkeypatch, language, message, error):
    s, request, prior = completed
    s.config = ai.Config(KEY)
    lang.use(language)

    def fail(*args, **kwargs):
        raise error(KEY)

    monkeypatch.setattr(ai, "model_urlopen", fail)
    with pytest.raises(ai.AIError) as caught:
        s.ask(request)
    assert str(caught.value) == message
    check_held(s, request, prior)


def test_short_key_cannot_change_the_network_message(sav, monkeypatch):
    s, _, setup = sav
    s.config = ai.Config("k")
    lang.use("en")

    def fail(*args):
        raise ai.AIError(ai.network_error())

    monkeypatch.setattr(ai, "ask_model", fail)
    with pytest.raises(ai.AIError) as caught:
        s.ask({"question": QUESTION, "setup": setup})
    assert str(caught.value) == ai.network_error()


@pytest.mark.parametrize("code, hint", [(401, "Key"), (402, "余额"), (403, "无权"), (429, "频繁")])
def test_provider_failure_preserves_safe_hint_and_blocks_export(completed, monkeypatch, code, hint):
    s, request, prior = completed
    s.config = ai.Config(KEY)

    def fail(*args, **kwargs):
        raise urllib.error.HTTPError("https://example.invalid", code, KEY, {}, None)

    monkeypatch.setattr(ai, "model_urlopen", fail)
    with pytest.raises(ai.AIError) as caught:
        s.ask(request)
    assert hint in str(caught.value) and KEY not in str(caught.value)
    check_held(s, request, prior)


@pytest.mark.parametrize("error", [ai.AIError, RuntimeError, TimeoutError])
def test_model_exception_does_not_disclose_credentials(completed, monkeypatch, error):
    s, request, prior = completed
    s.config = ai.Config(KEY)

    def fail(*args):
        raise error(f"Authorization: Bearer {KEY}")

    monkeypatch.setattr(ai, "ask_model", fail)
    with pytest.raises(ai.AIError) as caught:
        s.ask(request)
    assert str(caught.value) and KEY not in str(caught.value)
    check_held(s, request, prior)


def test_safety_checks_still_precede_connection_and_cannot_be_reset_by_failure(sav, monkeypatch):
    s, _, setup = sav
    assert s.ask({"question": "帮我编造数据", "setup": setup})["reply"] == ai.CHEATING_REPLY
    blocked = s.ask({"question": "只看女生，做相关", "setup": setup})
    assert "筛选" in blocked["reply"] and s.sample_pending
    assert s.ask({"question": "用全样本，" + QUESTION, "setup": setup})["by"] == "unavailable"
    s.config = ai.Config(KEY)
    assert "筛选" in s.ask({"question": QUESTION, "setup": setup})["reply"] and s.sample_pending
    monkeypatch.setattr(ai, "ask_model", lambda *_: {"reply": "ok", "steps": STEPS})
    result = s.ask({"question": "用全样本，" + QUESTION, "setup": setup})
    assert result["by"] == "ai" and "T-TEST" in result["syntax"] and result["id"] in s.plans


@pytest.fixture
def sidebar(sav, monkeypatch):
    """Exercise the actual HTTP handlers entirely in memory, without opening a socket."""
    s, _, setup = sav
    monkeypatch.setattr(server, "ThreadingHTTPServer", lambda addr, handler: SimpleNamespace(server_address=addr, handler=handler))
    http, _ = server.make_server(s, 9000)
    token = ""

    def exchange(path, payload=None, *, revision=None):
        nonlocal token
        method = "GET" if payload is None else "POST"
        body = b"" if payload is None else json.dumps(payload).encode()
        chat = "" if revision is None else f"X-Chat: {revision}\r\n"
        request = (f"{method} {path} HTTP/1.0\r\nHost: localhost:9000\r\nX-Token: {token}\r\n"
                   f"{chat}Content-Length: {len(body)}\r\n\r\n").encode() + body
        response = bytearray()
        stream = SimpleNamespace(makefile=lambda *_: BytesIO(request), sendall=response.extend)
        http.handler(stream, ("127.0.0.1", 1), http)
        headers, content = bytes(response).split(b"\r\n\r\n", 1)
        if path == "/":
            token = content.decode().split('TOKEN="')[1].split('"')[0]
        if b"application/json" in headers:
            content = json.loads(content)
        return int(headers.split()[1]), content

    exchange("/")
    return s, {"setup": setup}, exchange


@pytest.mark.parametrize("language", ["zh", "en"])
def test_sidebar_requires_an_online_model(sidebar, monkeypatch, language):
    s, payload, exchange = sidebar
    lang.use(language)
    status, html = exchange("/")
    html = html.decode()
    assert status == 200 and ai.network_error() in html and "__LANG__" not in html
    assert "__CHAT__" not in html and '"X-Chat":String(stamp)' in html
    assert '$("new").onclick=newChat' in html and 'await post("/api/new")' in html
    assert html.count('post("/api/run"') == 1
    assert "服务商可能收费" in html and "provider may charge" in html
    for text in ("Ollama", "localhost:11434", "不连接也能用", "离线"):
        assert text not in html
    assert "在线模型" in html and "online model" in html
    question = payload | {"question": QUESTION}
    status, body = exchange("/api/ask", question)
    assert status == 200 and body == {"by": "unavailable", "reply": ai.model_required(), "steps": [], "syntax": ""}
    status, body = exchange("/api/config", {"api_key": KEY})
    assert status == 200 and body["ready"] and KEY not in str(body)

    def fail(*args):
        raise ConnectionError(KEY)

    monkeypatch.setattr(ai, "ask_model", fail)
    status, body = exchange("/api/ask", question)
    assert status == 400 and body == {"error": ai.network_error()} and KEY not in str(body)
    assert s.analysis_hold and not s.plans


def test_sidebar_new_chat_after_failure_exports_only_the_new_analysis(sidebar, monkeypatch):
    s, payload, api = sidebar
    s.link = {"name": "demo"}
    outputs = iter(["sav_ttest", "sav_correlation"])
    s.runner = lambda *_: (ROOT / "tests/spss27" / (next(outputs) + ".xml")).read_bytes()
    answers = iter([STEPS, None, PAIR])

    def model(cfg, question, info, history, validate):
        assert not history
        if (steps := next(answers)) is None:
            raise TimeoutError(KEY)
        return {"reply": "ok", "steps": steps}

    monkeypatch.setattr(ai, "ask_model", model)
    monkeypatch.setattr(connect, "require_inference", lambda h: None)
    assert api("/api/config", {"api_key": KEY})[1]["ready"]
    prior = api("/api/ask", payload | {"question": QUESTION})[1]
    old = payload | {"id": prior["id"]}
    assert api("/api/run", old)[1]["report"]["count"] == 1
    assert api("/api/ask", payload | {"question": "另一个问题"}) == (400, {"error": ai.network_error()})
    assert api("/api/report", payload)[0] == 400
    data, profile, link, content, cfg, memory = s.ds, s.profile, s.link, s.content, s.config, s.memory
    before = api("/api/status", {})[1]["revision"]
    status, fresh = api("/api/new", {}, revision=before)
    assert status == 200 and fresh["revision"] != before
    assert not s.plans and not s.done and not s.analysis_hold and not s.unreadable and not s.sample_pending
    assert s.ds is data and s.profile is profile and s.link is link and s.content is content
    assert s.config is cfg and s.memory is memory and KEY not in str(fresh)
    assert api("/api/audit", payload)[1]["report"] == {"count": 0, "skipped": 0}
    assert api("/api/run", old)[0] == api("/api/report", payload)[0] == 400
    current = api("/api/ask", payload | {"question": CORRELATION}, revision=fresh["revision"])[1]
    assert api("/api/run", payload | {"id": current["id"]})[1]["report"] == {"count": 1, "skipped": 0}
    status, docx = api("/api/report", payload)
    assert status == 200
    with zipfile.ZipFile(BytesIO(docx)) as archive:
        xml = archive.read("word/document.xml").decode()
    assert CORRELATION in xml and "CORRELATIONS" in xml
    assert QUESTION not in xml and "T-TEST" not in xml and ".155" not in xml
    for path in ("ask", "new", "run", "report", "config"):
        status, error = api("/api/" + path, old | {"question": QUESTION}, revision=before)
        assert status == 409 and error["stale"]
    assert list(s.done) == [current["id"]] and not s.analysis_hold


@pytest.mark.parametrize("change", [{"api_key": "another-test-key"}, {"model": "other"}, {"base_url": "https://other.invalid", "api_key": KEY}])
def test_switching_model_settings_invalidates_old_run_buttons(sidebar, monkeypatch, change):
    s, payload, api = sidebar
    s.link = {"name": "demo"}
    s.runner = lambda *_: pytest.fail("The outdated plan reached SPSS")
    monkeypatch.setattr(ai, "ask_model", lambda *_: {"reply": "ok", "steps": STEPS})
    api("/api/config", {"api_key": KEY})
    ready = api("/api/ask", payload | {"question": QUESTION})[1]
    assert api("/api/config", {})[1]["ready"] and ready["id"] in s.plans
    assert api("/api/config", change)[1]["ready"]
    assert api("/api/run", payload | {"id": ready["id"]})[0] == 400
    assert not s.plans


@pytest.fixture
def manual(sidebar, monkeypatch):
    s, payload, api = sidebar
    s.link = {"name": "demo"}
    ran = []

    def run(syntax, link):
        ran.append(syntax)
        return (ROOT / "tests/spss27/sav_ttest.xml").read_bytes()

    s.runner = run
    monkeypatch.setattr(ai, "ask_model", lambda *_: {"reply": "ok", "steps": STEPS})
    cfg = {"api_key": KEY, "base_url": "https://example.invalid/v1", "model": "sidebar-chat"}
    assert api("/api/config", cfg)[1]["ready"]
    ready = api("/api/ask", payload | {"question": QUESTION})[1]
    assert ready["by"] == "ai" and not ran
    return s, payload | {"id": ready["id"]}, api, ran


@pytest.mark.parametrize("language, code, hint", [
    ("zh", None, "网络异常，未完成本次分析。请检查网络后重试。"),
    ("en", None, "Network error. This analysis did not finish. Check your connection and try again."),
    ("zh", 401, "Key"), ("zh", 402, "余额"), ("en", 429, "quota"),
])
@pytest.mark.parametrize("rerun", [False, True])
def test_manual_run_requires_inference_before_spss(manual, monkeypatch, language, code, hint, rerun):
    s, body, api, ran = manual
    lang.use(language)
    requests = []

    def provider(req, timeout):
        requests.append(req)
        if rerun and len(requests) == 1:
            return BytesIO(b'{"choices":[{"message":{"role":"assistant","content":"OK"}}]}')
        if code:
            raise urllib.error.HTTPError(req.full_url, code, KEY, {}, BytesIO(b"insufficient_quota"))
        raise TimeoutError(KEY)

    monkeypatch.setattr(ai, "model_urlopen", provider)
    if rerun:
        assert api("/api/run", body)[1]["report"]["count"] == 1
    status, error = api("/api/run", body)
    assert (status, len(ran), len(requests)) == (400, int(rerun), 1 + int(rerun))
    assert hint in error["error"] and KEY not in str(error)
    if not code:
        assert error["error"] == hint
    assert s.analysis_hold and not s.plans
    assert api("/api/report", body)[0] == 400
    assert api("/api/run", body)[0] == 400
    assert len(requests) == 1 + int(rerun)
    for req in requests:
        assert req.full_url == "https://example.invalid/v1/chat/completions"
        assert req.get_header("Authorization") == "Bearer " + KEY
        assert json.loads(req.data) == {"model": "sidebar-chat", "stream": False, "max_tokens": 32,
                                        "messages": [{"role": "user", "content": "Reply with OK."}]}


@pytest.mark.parametrize("change", ["model", "key", "chat", "data", "link", "plan", "edit", "hold"])
def test_manual_confirmation_cannot_be_used_after_changes(manual, monkeypatch, change):
    s, body, api, ran = manual
    seen = []

    def confirm(h):
        seen.append(h)
        if change == "model":
            s.configure({"model": "other", "api_key": KEY})
        elif change == "key":
            s.config.api_key = "new-test-key"
        elif change == "chat":
            s.new_chat()
        elif change == "data":
            s.open("other.sav", s.content, s.link)
        elif change == "link":
            s.link["name"] = "other"
        elif change == "plan":
            s.plans[body["id"]] = dict(s.plans[body["id"]])
        elif change == "edit":
            batches = s.plans[body["id"]]["batches"]
            batches[0] = ("Changed syntax", batches[0][1])
        else:
            s.hold_analysis(sample=True)

    monkeypatch.setattr(connect, "require_inference", confirm)
    status, error = api("/api/run", body)
    assert status in {400, 409} and KEY not in str(error)
    assert seen == [connect.House("openai-completions", "https://example.invalid/v1", "sidebar-chat", KEY)]
    assert not ran and not s.done
    if change == "hold":
        assert s.analysis_hold and s.sample_pending
    elif change in {"edit", "key", "link"}:
        assert s.analysis_hold and not s.plans


def test_manual_confirmation_expires_if_the_same_record_was_replaced(manual, monkeypatch):
    s, body, api, ran = manual
    lang.use("zh")
    s.run(body)

    def concurrent_run(h):
        s.run(body)

    monkeypatch.setattr(connect, "require_inference", concurrent_run)
    status, error = api("/api/run", body)
    assert status == 400 and "失效" in error["error"]
    assert len(ran) == 2 and not s.analysis_hold
    assert s.audit(body)["report"] == {"count": 1, "skipped": 0}


def test_expired_or_unusable_plan_never_triggers_a_paid_check(manual, monkeypatch):
    s, body, api, ran = manual
    monkeypatch.setattr(connect, "require_inference", lambda h: pytest.fail("Unusable plan"))
    assert api("/api/run", body | {"id": "unknown"})[0] == 400
    assert api("/api/run", body | {"setup": {"clean": [{"id": "same", "value": None}]}})[0] == 400
    link, s.link = s.link, None
    assert api("/api/run", body)[0] == 400
    s.link, s.config = link, ai.Config()
    assert api("/api/run", body) == (400, {"error": ai.model_required()})
    assert not ran and not s.plans and s.analysis_hold


@pytest.mark.parametrize("error", [RuntimeError, ai.AIError, TimeoutError])
def test_manual_run_sanitizes_unexpected_confirmation_errors(manual, monkeypatch, error):
    s, body, api, ran = manual

    def fail(h):
        raise error(f"Authorization: Bearer {h.key}")

    monkeypatch.setattr(connect, "require_inference", fail)
    status, result = api("/api/run", body)
    assert status == 400 and result["error"] and KEY not in str(result)
    assert not ran and s.analysis_hold and not s.plans


@pytest.mark.parametrize("interrupt", ["failure", "trial", "visible", None])
def test_one_confirmation_precedes_all_trials_and_visible_batches(sidebar, monkeypatch, interrupt):
    s, payload, api = sidebar
    s.link = {"name": "demo", "cases": 326, "variables": 26}
    calls = []
    steps = [{"method": "syntax", "syntax": f"FREQUENCIES VARIABLES={v}."} for v in ("gender", "age")]

    def confirm(h):
        calls.append("check")
        if interrupt == "failure":
            raise TimeoutError(KEY)

    def run(syntax, link):
        phase = "trial" if link.get("hidden") else "visible"
        calls.append(phase)
        if phase == interrupt and calls.count(phase) == 1:
            s.open("other.sav", s.content, {"name": "other", "cases": 10, "variables": 3})
        return (ROOT / "tests/spss27/sav_ttest.xml").read_bytes()

    s.runner = run
    monkeypatch.setattr(connect, "require_inference", confirm)
    monkeypatch.setattr(ai, "ask_model", lambda *_: {"reply": "ok", "steps": steps})
    api("/api/config", {"api_key": KEY})
    # The model cannot grant itself permission for arbitrary commands via
    # the sidebar. Exercise the run gate with a manually assembled batch.
    rejected = api("/api/ask", payload | {"question": "查看频数"})[1]
    assert not rejected.get("syntax") and not s.plans and s.analysis_hold
    s.new_chat()
    ready = s.prepare("手动核对语法", payload["setup"], steps)
    assert not calls
    status, result = api("/api/run", payload | {"id": ready["id"]})
    if interrupt == "failure":
        assert status == 400 and calls == ["check"] and s.analysis_hold
    elif interrupt:
        assert status == 409 and not s.done and not s.analysis_hold
        assert calls == (["check", "trial"] if interrupt == "trial" else ["check", "trial", "trial", "visible"])
        assert s.link == {"name": "other", "cases": 10, "variables": 3}
    else:
        assert status == 200 and len(result["steps"]) == 2
        assert calls == ["check", "trial", "trial", "visible", "visible"]


@pytest.mark.parametrize("late", ["answer", "failure", "probe", "probe_failure", "run", "report"])
def test_sidebar_late_completion_cannot_change_new_chat(sidebar, monkeypatch, late):
    s, payload, api = sidebar
    s.link = {"name": "demo"}
    api("/api/config", {"api_key": KEY})
    started, resume = Event(), Event()

    def pause():
        started.set()
        assert resume.wait(10)

    def model(cfg, question, *args):
        if question == QUESTION and late in {"answer", "failure"}:
            pause()
            if late == "failure":
                raise TimeoutError(KEY)
        return {"reply": "ok", "steps": STEPS if question == QUESTION else PAIR}

    def run(syntax, link):
        if "T-TEST" in syntax and late.startswith("probe"):
            pytest.fail("A superseded confirmation reached SPSS")
        if "T-TEST" in syntax and late == "run":
            pause()
        name = "sav_ttest" if "T-TEST" in syntax else "sav_correlation"
        return (ROOT / "tests/spss27" / (name + ".xml")).read_bytes()

    def confirm(h):
        if late.startswith("probe") and not started.is_set():
            pause()
            if late == "probe_failure":
                raise TimeoutError(KEY)

    s.runner = run
    monkeypatch.setattr(connect, "require_inference", confirm)
    monkeypatch.setattr(ai, "ask_model", model)
    path, body = "/api/ask", payload | {"question": QUESTION}
    if late in {"probe", "probe_failure", "run", "report"}:
        ready = api(path, body)[1]
        path, body = "/api/run", payload | {"id": ready["id"]}
    if late == "report":
        assert api(path, body)[0] == 200
        build = server.report.build
        monkeypatch.setattr(server.report, "build", lambda data: (pause(), build(data))[1])
        path, body = "/api/report", payload

    with ThreadPoolExecutor(max_workers=1) as worker:
        old = worker.submit(api, path, body)
        try:
            assert started.wait(5)
            assert api("/api/new", {})[0] == 200
            current = api("/api/ask", payload | {"question": CORRELATION})[1]
            assert api("/api/run", payload | {"id": current["id"]})[0] == 200
        finally:
            resume.set()
        assert old.result(timeout=10)[0] in {400, 409}
    assert list(s.plans) == list(s.done) == [current["id"]]
    assert not s.analysis_hold and s.audit(payload)["report"] == {"count": 1, "skipped": 0}
