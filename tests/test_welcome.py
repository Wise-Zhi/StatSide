"""Test first-run setup and /model against a local mock service, including provider selection, key entry by paste and model switching."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from statside import ai, connect, desk, lang, welcome
from test_desk import FakeSpss, NoWindow, ask, my_files  # noqa: F401

GOOD = "sk-0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def service(monkeypatch):
    """Mock AI provider that lists models only for a valid key."""
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_): ...

        def do_GET(self):
            key = (self.headers.get("Authorization") or self.headers.get("x-api-key") or "").removeprefix("Bearer ")
            seen.append((self.path, key))
            code, body = (200, {"data": [{"id": "old-1", "created": 1}, {"id": "new-2", "created": 9}, {"id": "text-embedding-3", "created": 10}, {"id": "deepseek-flash", "created": 5}]}) if key == GOOD else (401, {})
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    at = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setattr(connect, "url", lambda who: at if who != "other" else "")
    for x in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "STATSIDE_API_KEY"):
        monkeypatch.delenv(x, raising=False)
    yield seen, at
    srv.shutdown()
    lang.use("zh")


@pytest.fixture
def new(tmp_path, my_files):  # noqa: F811
    """First launch with no data yet."""
    f = FakeSpss(tmp_path / "x.sav")
    f.data = None
    d = desk.Desk(f, tmp_path / "home" / "r.json", ai.Config(), NoWindow(), desk.Brain(tmp_path / "home"))
    d.tick()
    return d, f


def everywhere(d, f):
    files = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in d.home.rglob("*") if p.is_file())
    return files + json.dumps(d.log, ensure_ascii=False) + f.text


def test_first_time_all_the_way(new, my_files, service):  # noqa: F811
    d, f = new
    assert "1  English" not in f.text and "2  中文" not in f.text
    out = f.text
    assert "选择 AI 服务" in out and "1  DeepSeek  推荐" in out and "9  跳过" in out
    out = ask(d, f, "1")
    assert "粘贴 DeepSeek API Key" in out and "打开网页获取 Key" in out
    out = ask(d, f, GOOD)
    assert "已连接 DeepSeek · deepseek-flash" in out and "练习数据" in out
    assert "sk-…cdef" in out and GOOD not in everywhere(d, f)
    assert connect.house(d.home, {}).key == GOOD and bool(d.brain)
    f.outputs = ["auto"]
    ask(d, f, "1")
    d.tick(), d.tick()
    assert "SPSS 练习" in f.data["path"] and "326 份" in f.text and "读 练习问卷.docx" in f.text


def test_key_is_taken_without_pressing_enter(new):
    d, f = new
    ask(d, f, "1")
    f.text = f.text.replace("\n> ", "\n> " + GOOD)
    d.tick(), d.tick()
    assert "已连接" in f.text and GOOD not in everywhere(d, f)


def test_wrong_key_says_so_and_asks_again(new):
    d, f = new
    ask(d, f, "1")
    out = ask(d, f, GOOD.replace("0", "9"))
    assert "这个 Key 不对" in out and out.count("粘贴 DeepSeek API Key") == 2 and not connect.house(d.home, {})
    assert "这不是 API Key" in ask(d, f, "abc")
    assert "已连接" in ask(d, f, GOOD)


def test_without_ai(new):
    d, f = new
    ask(d, f, "English please")
    assert "Select an AI provider" in f.text and "9  Skip" in f.text
    out = ask(d, f, "9")
    assert "No AI connected" in out and "Open which file?" in out and not d.brain and connect.known(d.home, {})
    assert lang.now == "en"


def test_a_key_already_on_the_computer(new, monkeypatch):
    d, f = new
    monkeypatch.setenv("OPENAI_API_KEY", GOOD)
    ask(d, f, "/model")
    assert "OpenAI (ChatGPT)  检测到 Key" in f.text
    ask(d, f, "5")
    out = ask(d, f, "1")
    assert "选择模型" in out and out.index("1  new-2") < out.index("3  old-1") and "embedding" not in out
    assert "已连接 OpenAI (ChatGPT) · new-2" in ask(d, f, "1")


def test_going_back(new):
    d, f = new
    ask(d, f, "3")
    out = ask(d, f, "返回")
    assert out.count("选择 AI 服务") == 2 and "粘贴 DeepSeek API Key" in ask(d, f, "deepseek")


def test_model_command(new, service):
    d, f = new
    ask(d, f, "1"), ask(d, f, GOOD)
    d.chat["session"] = "old"
    out = ask(d, f, "/model")
    assert "选择模型 · DeepSeek" in out and "deepseek-flash ✔" in out and "换服务商" in out
    out = ask(d, f, "old")
    assert "已连接 DeepSeek · old-1" in out and connect.house(d.home, {}).model == "old-1" and d.chat["session"] == ""
    ask(d, f, "/model")
    assert "没有模型“zzz”" in ask(d, f, "zzz")
    ask(d, f, "取消")
    assert d.guide is None and connect.house(d.home, {}).model == "old-1"
    ask(d, f, "/model"), ask(d, f, "5")  # Change the key.
    assert "粘贴 DeepSeek API Key" in f.text.rsplit("▌ ", 1)[1]
    ask(d, f, "/help")
    assert d.guide is None and "▌ 你  /help" in f.text


def test_switching_company_keeps_both_keys(new):
    d, f = new
    ask(d, f, "1"), ask(d, f, GOOD)
    ask(d, f, "/model"), ask(d, f, "4")
    assert "DeepSeek  推荐  已保存 Key" in f.text
    ask(d, f, "4"), ask(d, f, GOOD), ask(d, f, "1")
    assert connect.house(d.home, {}).who == "kimi"
    ask(d, f, "/model"), ask(d, f, "4"), ask(d, f, "1")
    assert "API Key" not in f.text.rsplit("▌ ", 1)[1] and connect.house(d.home, {}).who == "deepseek"


def test_a_model_on_this_computer(new, service):
    d, f = new
    ask(d, f, "8")
    assert "https" in ask(d, f, "http://evil.com/v1").rsplit("▌ ", 1)[1]
    out = ask(d, f, "http://localhost:1/v1/")
    assert "连不上" in out


def test_key_pasted_as_a_question_goes_nowhere(new):
    d, f = new
    ask(d, f, "9")
    out = ask(d, f, GOOD)
    assert "没有发出去" in out and "选择 AI 服务" in out and GOOD not in everywhere(d, f)
    ask(d, f, "取消")
    assert "已连接 Claude" not in f.text and connect.whose("sk-ant-api03-x") == "claude"


def test_wrong_step_and_invalid_key_are_never_logged(new, service):
    d, f = new
    ask(d, f, GOOD)
    assert GOOD not in everywhere(d, f) and not service[0]
    ask(d, f, "1")
    bad = "sk-demo-truncated"
    assert "这不是 API Key" in ask(d, f, bad)
    assert bad not in everywhere(d, f) and not service[0]


@pytest.mark.parametrize("text, want", [(GOOD, True), ("男生和女生的焦虑有没有差别", False), ("C:\\论文\\data.sav", False), ("Do_men_and_women_differ_in_anxiety", False), ("my-thesis-survey-data-2026-final.xlsx", False)])
def test_looks_like_key(text, want):
    assert connect.looks_like_key(text) is want


def test_key_is_unreadable_on_disk_and_survives_a_broken_file(tmp_path):
    connect.save(tmp_path, connect.House("deepseek", "https://a.b", "m", GOOD, "deepseek"))
    assert GOOD not in (tmp_path / "ai.json").read_text(encoding="utf-8")
    assert connect.house(tmp_path, {}).key == GOOD
    connect.off(tmp_path)
    assert connect.house(tmp_path, {"STATSIDE_API_KEY": "x"}) is None and connect.saved(tmp_path, "deepseek").key == GOOD
    (tmp_path / "ai.json").write_text("{", encoding="utf-8")
    assert connect.house(tmp_path, {}) is None


def test_says_what_leaves_the_computer(new, monkeypatch):
    d, f = new
    ask(d, f, "1"), ask(d, f, GOOD)
    assert "数据文件留在本机" not in f.text
    h = connect.house(d.home, {})
    monkeypatch.setattr(connect, "ask_models", lambda *a, **k: ["m"], raising=False)
    d.guide = welcome.Guide(d)
    d.guide.house = connect.House(h.api, "https://api.deepseek.com", "", GOOD, "deepseek")
    d.guide.use("deepseek-flash")
    note = "".join(d.log[-1][1] + d.log[-2][1])
    assert all(item in note for item in ("数据文件留在本机", "聊天", "统计", "文档", "DeepSeek"))
