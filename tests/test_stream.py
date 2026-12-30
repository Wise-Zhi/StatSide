"""Test streaming. The relay forwards data unchanged, each sentence appears only after verification, and the user can stop at any time."""

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import typed_fixture
from statside import agent, ai, connect, desk, lang, stream
from test_desk import ask, my_files  # noqa: F401
from test_reviewed_answers import confirmed, desktop, reply, verdict  # noqa: F401


@pytest.fixture
def chat(tmp_path, my_files, preserve_ui_language, monkeypatch):
    yield from typed_fixture.typed_session(tmp_path, monkeypatch, confirm=False)


def test_first_address_times_out_but_the_next_works(monkeypatch):
    """Simulate two addresses for one service. Only the address that connected successfully may receive subsequent requests."""
    import socket
    from unittest.mock import Mock
    first, second = Mock(), Mock()
    first.connect.side_effect = TimeoutError
    destinations = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, 443))
                    for host in ("192.0.2.1", "192.0.2.2")]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: destinations)
    monkeypatch.setattr(socket, "socket", Mock(side_effect=[first, second]))
    sock = ai._model_socket(("api.deepseek.com", 443), 120, None)
    assert sock is second and first.settimeout.call_args.args[0] <= 1
    first.close.assert_called_once()
    second.connect.assert_called_once_with(destinations[1][-1])
    second.settimeout.assert_called_with(120)


@pytest.mark.parametrize("host, timeout, budgets", [
    ("api.deepseek.com", 15, [1, 15]), ("api.deepseek.com", .2, [.2]), ("proxy.example", 15, [15])])
def test_slow_network_keeps_a_full_connection_attempt(monkeypatch, host, timeout, budgets):
    import socket
    calls = []

    def slow(addr, seconds, source, **kwargs):
        assert addr == (host, 443) and source is None
        calls.append(seconds)
        raise TimeoutError
    monkeypatch.setattr(socket, "create_connection", slow)
    with pytest.raises(TimeoutError):
        ai._model_socket((host, 443), timeout, None)
    assert calls == budgets


def test_mixed_connection_failures_keep_the_slow_route(monkeypatch):
    import socket
    from unittest.mock import Mock
    slow, down, success = Mock(), Mock(), Mock()
    slow.connect.side_effect = TimeoutError
    down.connect.side_effect = ConnectionRefusedError
    destinations = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, 443))
                    for host in ("192.0.2.1", "192.0.2.2")]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: destinations)
    monkeypatch.setattr(socket, "socket", Mock(side_effect=[slow, down, success]))
    assert ai._model_socket(("api.deepseek.com", 443), 15, None) is success
    success.settimeout.assert_called_with(15)


def test_no_retry_after_an_http_request(monkeypatch):
    from unittest.mock import Mock
    import ssl
    opened = Mock(side_effect=urllib.error.HTTPError("https://api.deepseek.com", 429, "", {}, None))

    def build(handler):
        assert handler._context.check_hostname and handler._context.verify_mode == ssl.CERT_REQUIRED
        return type("Opener", (), {"open": opened})()
    monkeypatch.setattr(urllib.request, "build_opener", build)
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", b"{}")
    with pytest.raises(urllib.error.HTTPError) as e:
        ai.model_urlopen(req, timeout=30)
    assert e.value.code == 429
    opened.assert_called_once_with(req, timeout=30)


def sse(*bits):
    return [f'data: {json.dumps({"type": "content_block_delta", "delta": {"type": "text_delta", "text": b}}, ensure_ascii=False)}\n\n'.encode() for b in bits]


@pytest.fixture
def far(monkeypatch):
    """Simulate an AI provider that sends chunks slowly."""
    got = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_): ...

        def do_POST(self):
            got.append((self.path, dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
            if "bad" in self.path:
                self.send_response(401)
                self.end_headers()
                return self.wfile.write(b'{"error":"invalid key"}')
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for x in sse("你好，", "世界。", "再见"):
                self.wfile.write(x[:20]), self.wfile.flush(), time.sleep(.05)  # Deliver one line in two parts.
                self.wfile.write(x[20:]), self.wfile.flush(), time.sleep(.05)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    # Exercise real HTTP framing on loopback without configuring a local model.
    origin = "https://provider.invalid"
    local = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    open_model = ai.model_urlopen

    def send(req, timeout):
        assert req.full_url.startswith(origin + "/v1/")
        url = local + req.full_url.removeprefix(origin)
        return open_model(urllib.request.Request(url, req.data, req.headers, method=req.method), timeout=timeout)

    monkeypatch.setattr(ai, "model_urlopen", send)
    try:
        yield origin + "/v1", got
    finally:
        srv.shutdown()
        srv.server_close()


def post(url, body=b"{}"):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url, body, {"x-api-key": "K"}), timeout=5) as r:
        return r.read()


def test_passes_everything_on_and_listens(far):
    heard = []
    t = stream.Tap(far[0], heard.append)
    assert post(t.url + "/messages?a=1", "问".encode()) == b"".join(sse("你好，", "世界。", "再见"))
    assert heard == ["你好，", "你好，世界。", "你好，世界。再见"]
    path, heads, body = far[1][0]
    assert path == "/v1/messages?a=1" and heads["X-Api-Key"] == "K" and body == "问".encode()
    with pytest.raises(urllib.error.HTTPError) as e:
        post(t.url + "/bad")
    assert e.value.code == 401 and b"invalid key" in e.value.read()
    with pytest.raises(urllib.error.HTTPError) as e:  # Missing token in the URL
        post(t.url.rsplit("/", 1)[0] + "/messages")
    assert e.value.code == 404 and len(far[1]) == 2
    t.close()


def test_a_broken_listener_does_not_break_the_answer(far):
    t = stream.Tap(far[0], lambda s: 1 / 0)
    assert "再见" in post(t.url + "/messages").decode()
    t.close()


@pytest.mark.parametrize("line, want", [
    ('data: {"choices":[{"delta":{"content":"甲"}}]}', "甲"), ('data: {"choices":[{"delta":{"reasoning_content":"想"}}]}', ""),
    ('data: {"candidates":[{"content":{"parts":[{"text":"想","thought":true},{"text":"乙"}]}}]}', "乙"),
    ('data: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"想"}}', ""),
    ('data: {"error":{"message":"secret"},"choices":[{"delta":{"content":"private request"}}]}', ""),
    ("data: [DONE]", ""), ("event: ping", ""), ('data: {"choices":[]}', "")])
def test_all_three_formats(line, want):
    assert stream.words(line.encode()) == want


def test_sentences_show_up_one_by_one_and_checked(confirmed, monkeypatch):
    d, f = confirmed.d, confirmed.f
    chunks = ("先看一下。", "先看一下。平均相差 9.87 分。", "先看一下。平均相差 9.87 分。两组差不多。还没写")
    def approve(data):
        assert "这是核实后的说明。" not in f.text and "9.87" not in f.text
        return verdict(data, "answer")
    _, reviews, seen = reply(confirmed, monkeypatch, "讲讲这份数据", "这是核实后的说明。", approve, chunks=chunks)
    out = f.text
    assert len(seen) == 3
    assert all(x not in "".join([*seen, out]) for x in ("先看一下。", "9.87", "两组差不多。", "还没写"))
    assert out.count("这是核实后的说明。") == 1
    assert len(reviews) == 1 and reviews[0]["draft"] == "这是核实后的说明。"
    n = len(f.seen)
    d.hearing("迟到的。又一句。")  # Ignore updates arriving after the reply is complete.
    assert len(f.seen) == n


@pytest.mark.parametrize("terminal", [False, True])
@pytest.mark.parametrize("question,expected", [
    ("焦虑和社会支持有关系吗", "网络异常，未完成本次分析。请检查网络后重试。"),
    ("Is anxiety related to social support?", "Network error. This analysis did not finish. Check your connection and try again."),
])
def test_interrupted_reply_is_replaced_in_both_views(chat, terminal, question, expected, monkeypatch):
    from test_views import FakeTerminal, say

    d, f = chat.d, chat.f

    def broken(box):
        d.hearing("Partial answer. More")
        raise ai.AIError(agent.why("getaddrinfo ENOTFOUND synthetic-private-request"))

    lang.use("en" if question.startswith("Is ") else "zh")
    if terminal:
        d.term = FakeTerminal()
        monkeypatch.setattr(typed_fixture, "ask", lambda desk, editor, text: say(desk, text))
    chat.turn(question, broken)
    out = d.term.text if terminal else f.text
    assert d.log[-1][1] == [expected]
    assert " ".join(expected.split()) in " ".join(out.split())
    assert "Partial answer" not in out and "synthetic-private-request" not in out
    assert not f.ran and not d.chat["plans"] and not d.s.plans and d.s.analysis_hold


def test_stop(chat):
    d, f = chat.d, chat.f
    hit = threading.Event()

    def slow(channel):
        # The real stop path closes the simulated SDK client from another thread.
        assert channel.active
        d.listening.h.client.close.side_effect = hit.set
        f.text += "停\n"
        assert hit.wait(5)
        return "This interrupted reply must not be published."

    chat.turn("讲讲这份数据", slow)
    assert "● StatSide  停下了。" in f.text and not d.next and f.text.endswith("\n> \n")
    assert hit.is_set() and "interrupted reply" not in f.text and not f.ran


@pytest.mark.parametrize("text", ["停一下我想问别的", "stop using listwise deletion", "男女有差别吗"])
def test_only_a_bare_stop_stops(chat, text):
    d, f = chat.d, chat.f
    d.shown = f.text
    f.text += text + "\n"
    assert not d._stop_asked()


def test_status_line(chat, monkeypatch):
    d = chat.d
    monkeypatch.setattr(connect, "house", lambda home: None)
    d.cols = 140
    assert d.status() == ["  sample.sav  ·  326 行  ·  连接 AI /model"]
    monkeypatch.setattr(connect, "house", lambda home: connect.House("deepseek", "https://provider.invalid", "deepseek-flash", "k", "deepseek"))
    d.chat["tests"] = {"a": 2}
    assert not d.sure and "Q3, Q7" in " ".join(d.overview(offer=False))
    wide = ["  sample.sav  ·  326 行  ·  deepseek-flash"]
    assert d.status() == wide
    d.cols = 30
    narrow, = d.status()
    assert "…" in narrow and sum(map(desk._width, narrow)) <= 30
    assert "sample.sav" in narrow and "deepseek" in narrow and "326 行" not in narrow
    # The terminal measures its own pixels and must recover both identities and the count.
    d.term = object()
    assert d.status() == wide and d.chat["tests"] == {"a": 2}


def test_past_chats_across_folders(chat, tmp_path):
    d, f = chat.d, chat.f
    from statside import chats
    for i in range(11):
        chats.save(d.home, chats.new("") | {"id": f"c{i}", "title": f"旧问题{i}", "data": str(tmp_path / f"别处{i}" / "a.sav"), "log": [["我", [f"旧问题{i}"]], ["AI", ["压力大" if i == 3 else "好"]]]})
    out = ask(d, f, "/resume")
    assert "8  旧问题" in out and "9  更早的" in out and "文件不见了" in out
    # Only the neutral heading belongs in the SPSS navigator. Verify the
    # actual pages and search results in the editor, without shortcut titles.
    header, _, older = ask(d, f, "9").partition("\n")
    assert header == "历史聊天" and older.count("旧问题") == 3
    assert "9  更早的" not in older and "0  返回原聊天" in older
    assert all((f"旧问题{i}\n" in older) != (f"旧问题{i}\n" in out) for i in range(11))
    header, _, matches = ask(d, f, "/resume 压力").partition("\n")
    assert header == "历史聊天" and "/* 压力 */" in matches and "1  旧问题3" in matches
    assert matches.count("旧问题") == 1 and "2  旧问题" not in matches and "压力大" in matches
    assert "没有提到“火星”的聊天" in ask(d, f, "/resume 火星")
    assert not chat.turns and not f.ran


def pending_turn(chat, monkeypatch, text, answer, *, ticks=1):
    """The simulated editor received the keystrokes already. Poll without injecting text again."""
    def poll(d, f, question):
        assert question == text
        for _ in range(ticks):
            d.tick()

    with monkeypatch.context() as mp:
        mp.setattr(typed_fixture, "ask", poll)
        chat.turn(text, lambda channel: answer)
    assert f"<user_message>\n{text}\n</user_message>" in chat.inputs[-1]
    assert chat.answer_reviews[-1]["draft"] == answer


def test_typing_in_the_instant_after_a_redraw_is_not_swallowed(chat, monkeypatch):
    d, f = chat.d, chat.f
    f.just = "第二个问题是什么\n"  # Text and Enter arrived between the final write and readback.
    chat.turn("第一个问题是什么", lambda channel: "甲。")
    pending_turn(chat, monkeypatch, "第二个问题是什么", "乙。", ticks=2)
    assert [q for q, _ in chat.turns] == ["第一个问题是什么", "第二个问题是什么"]
    assert f.text.splitlines().count("● AI  乙。") == 1
    d.draw("/help")
    f.text = f.text.replace("> /help\n", "> /help\n\n")
    d.tick()
    assert "/* 你  /help */" in f.text.splitlines() and len(chat.turns) == 2


def test_stop_typed_a_moment_too_late_disappears(chat):
    d, f = chat.d, chat.f

    def quick(channel):
        f.text += "停"
        return "说完了。"
    chat.turn("讲讲这份数据", quick)
    assert "\n> \n" in f.text and not d.next


def test_a_kept_draft_is_sent_whole(chat, monkeypatch):
    d, f = chat.d, chat.f
    d.draw("焦虑和社会支持")
    f.text = f.text.replace("> 焦虑和社会支持\n", "> 焦虑和社会支持有没有关系\n\n")
    pending_turn(chat, monkeypatch, "焦虑和社会支持有没有关系", "好。")
    assert f.text.splitlines().count("/* 你  焦虑和社会支持有没有关系 */") == 1
    assert len(chat.turns) == 1 and not f.ran
