"""Test streaming. The relay forwards data unchanged, each sentence appears only after verification, and the user can stop at any time."""

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from statside import agent, ai, connect, desk, lang, stream
from test_agent import me  # noqa: F401
from test_desk import ask, my_files  # noqa: F401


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


def test_sentences_show_up_one_by_one_and_checked(me):  # noqa: F811
    d, f, _ = me
    seen = []

    def slow(box):
        for said in ("先看一下。", "先看一下。平均相差 9.87 分。", "先看一下。平均相差 9.87 分。两组差不多。还没写"):
            d.hearing(said)
            seen.append(f.text)
        return "先看一下。平均相差 9.87 分。两组差不多。还没写完的。"

    d.brain.script = [slow]
    out = ask(d, f, "讲讲这份数据")
    assert "先看一下。" in seen[0]
    assert "先看一下。" in seen[1] and "9.87" not in "".join(seen)
    assert "两组差不多。" in seen[2] and "还没写" not in seen[2]
    assert out.count("先看一下。") == 1 and "还没写完的。" in out and "9.87" not in out
    n = len(f.seen)
    d.hearing("迟到的。又一句。")  # Ignore updates arriving after the reply is complete.
    assert len(f.seen) == n


@pytest.mark.parametrize("terminal", [False, True])
@pytest.mark.parametrize("question,expected", [
    ("焦虑和社会支持有关系吗", "网络异常，未完成本次分析。请检查网络后重试。"),
    ("Is anxiety related to social support?", "Network error. This analysis did not finish. Check your connection and try again."),
])
def test_interrupted_reply_is_replaced_in_both_views(me, terminal, question, expected):  # noqa: F811
    from test_views import FakeTerminal, say

    d, f, _ = me

    def broken(box):
        d.hearing("Partial answer. More")
        raise ai.AIError(agent.why("getaddrinfo ENOTFOUND synthetic-private-request"))

    before = lang.now
    try:
        d.brain.script = [broken]
        if terminal:
            d.term = FakeTerminal()
            out = say(d, question)
        else:
            out = ask(d, f, question)
        assert d.log[-1][1] == [expected]
        assert " ".join(expected.split()) in " ".join(out.split())
        assert "Partial answer" not in out and "synthetic-private-request" not in out
        assert not f.ran and not d.chat["plans"] and not d.s.plans
    finally:
        lang.use(before)


def test_stop(me):  # noqa: F811
    d, f, _ = me

    class Slow:
        def __init__(self, box):
            self.box, self.live, self.hit = box, {}, threading.Event()

        def __call__(self, d):
            return self

        def stop(self):
            self.hit.set()

        def ask(self, *_):
            f.text += "停\n"
            assert self.hit.wait(5)
            raise agent.Stopped("停下了。")

    d.brain = Slow(d.brain.box)
    out = ask(d, f, "讲讲这份数据")
    assert "● StatSide  停下了。" in out and not d.next and out.split("─\n")[-2].startswith("> \n")


@pytest.mark.parametrize("text", ["停一下我想问别的", "stop using listwise deletion", "男女有差别吗"])
def test_only_a_bare_stop_stops(me, text):  # noqa: F811
    d, f, _ = me
    d.shown = f.text
    f.text += text + "\n"
    assert not d._stop_asked()


def test_status_line(me, monkeypatch):  # noqa: F811
    d, f, _ = me
    d.brain = desk.Brain(d.home)
    assert d.status() == ["  未连接 AI · /model  |  326 份  |  焦虑问卷.sav"]
    monkeypatch.setattr(connect, "house", lambda home: connect.House("deepseek", "https://provider.invalid", "deepseek-flash", "k", "deepseek"))
    d.chat["tests"] = {"a": 2}
    assert d.status()[0].startswith("  DeepSeek · deepseek-flash  |  326 份  |  检验 2 项  |  焦虑")
    d.cols = 30
    assert d.status()[0].endswith("…") and sum(map(desk._width, d.status()[0])) <= 30
    # The terminal uses its own pixel width. It should receive the full status even after switching from a very narrow editor.
    d.term = object()
    assert d.status()[0].endswith("焦虑问卷.sav")


def test_past_chats_across_folders(me):  # noqa: F811
    d, f, folder = me
    from statside import chats
    for i in range(11):
        chats.save(d.home, chats.new("") | {"id": f"c{i}", "title": f"旧问题{i}", "data": str(folder.parent / f"别处{i}" / "a.sav"), "log": [["我", [f"旧问题{i}"]], ["AI", ["压力大" if i == 3 else "好"]]]})
    out = ask(d, f, "/resume")
    assert "8  旧问题" in out and "9  更早的" in out and "文件不见了" in out
    assert "旧问题" in ask(d, f, "9").rsplit("▌ 你  9", 1)[1]
    out = ask(d, f, "/resume 压力").rsplit("▌ 你  /resume", 1)[1]
    assert "1  旧问题3" in out and "\n    2  " not in out
    assert "没有提到“火星”的聊天" in ask(d, f, "/resume 火星")


def test_typing_in_the_instant_after_a_redraw_is_not_swallowed(me):  # noqa: F811
    d, f, _ = me
    d.brain.script = [lambda box: "甲。", lambda box: "乙。"]
    f.just = "第二个问题是什么\n"  # The text and Enter keystroke have already arrived by the final redraw.
    ask(d, f, "第一个问题是什么")
    d.tick(), d.tick()
    assert [x[1] for x in d.brain.heard][-1].endswith("第二个问题是什么") and "● AI  乙。" in f.text
    d.draw("/help")
    f.text = f.text.replace("> /help\n", "> /help\n\n")
    d.tick()
    assert "▌ 你  /help" in f.text


def test_stop_typed_a_moment_too_late_disappears(me):  # noqa: F811
    d, f, _ = me

    def quick(box):
        f.text += "停"
        return "说完了。"
    d.brain.script = [quick]
    assert "\n> \n" in ask(d, f, "讲讲这份数据") and not d.next


def test_a_kept_draft_is_sent_whole(me):  # noqa: F811
    d, f, _ = me
    d.brain.script = [lambda box: "好。"]
    d.draw("焦虑和社会支持")
    f.text = f.text.replace("焦虑和社会支持\n─", "焦虑和社会支持有没有关系\n\n─")
    d.tick()
    assert "▌ 你  焦虑和社会支持有没有关系" in f.text
