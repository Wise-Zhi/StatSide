"""Test first-run setup and /model with in-memory provider responses."""

import json
import urllib.error
from io import BytesIO

import pytest

from statside import ai, connect, desk, lang, word
from test_desk import FakeSpss, NoWindow, ask, my_files  # noqa: F401

GOOD = "sk-0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def service(monkeypatch):
    """Mock AI provider that lists models only for a valid key."""
    seen = []
    before = lang.now
    lang.use("zh")

    def respond(req, timeout):
        assert req.type == "https" and req.get_method() == "GET"
        key = (req.get_header("Authorization") or req.get_header("X-api-key") or req.get_header("X-goog-api-key") or "").removeprefix("Bearer ")
        seen.append((req.full_url, key))
        if key != GOOD:
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, BytesIO(b"{}"))
        body = {"data": [{"id": "old-1", "created": 1}, {"id": "new-2", "created": 9},
                         {"id": "text-embedding-3", "created": 10}, {"id": "deepseek-flash", "created": 5}]}
        return BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(ai, "model_urlopen", respond)
    monkeypatch.setattr(desk.naming, "suggest", lambda *args: {})
    for name in ("STATSIDE_API_KEY", *(k for firm in connect.FIRMS.values() for k in firm[4])):
        monkeypatch.delenv(name, raising=False)
    yield seen
    lang.use(before)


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


def last_reply(text, choice):
    """Exclude prompts from earlier turns, including earlier uses of the same choice."""
    _, marker, reply = text.rpartition(f"/* 你  {choice} */\n")
    assert marker and reply.strip() and "/* 你  " not in reply
    return reply


def test_first_time_all_the_way(new, my_files, service, monkeypatch):  # noqa: F811
    d, f = new
    assert "1  English" not in f.text and "2  中文" not in f.text
    out = f.text
    assert "选择 AI 服务" in out and "1  DeepSeek  推荐" in out and "在线" in out
    assert "跳过" not in out and "这台电脑上的模型" not in out and "取消" in out
    out = ask(d, f, "1")
    assert "粘贴 DeepSeek API Key" in out and "打开网页获取 Key" in out
    out = ask(d, f, GOOD)
    assert "已选择 DeepSeek · deepseek-flash" in out and "练习数据" in out
    assert service == [("https://api.deepseek.com/models", GOOD)]
    assert "sk-…cdef" in out and GOOD not in everywhere(d, f)
    assert connect.house(d.home, {}).key == GOOD and bool(d.brain)
    monkeypatch.setattr(word, "snapshot", lambda *_: pytest.fail("The questionnaire has no read grant"))
    monkeypatch.setattr(d, "think", lambda *_: pytest.fail("No document was authorized for the model"))
    f.outputs = ["auto"]
    ask(d, f, "1")
    d.tick(), d.tick()
    assert "SPSS 练习" in f.data["path"] and "326 份" in f.text
    document = my_files["文档"] / "SPSS 练习" / "练习问卷.docx"
    choice = d.choices.index("@" + document.name) + 1
    assert f"○  核对 {document.name}（先确认读取权限）" in f.text
    assert d._picker and d._picker.values[choice - 1] == str(choice)
    assert not d.pending and not d._read_access and not d.chat["read"]
    out = ask(d, f, str(choice))
    assert d.pending and d.pending.kind == "read" and d.pending.path == document
    assert f"允许本轮读 {document.name} 吗？" in out and "○  不读" in out
    assert not d._read_access and not d.chat["read"]
    assert "好，不读。" in ask(d, f, "2")
    assert not d.pending and not d._read_access and not d.chat["read"] and not f.ran


def test_key_is_taken_without_pressing_enter(new):
    d, f = new
    ask(d, f, "1")
    f.text = f.text.replace("\n> ", "\n> " + GOOD)
    d.tick(), d.tick()
    assert "已选择 DeepSeek · deepseek-flash" in f.text and GOOD not in everywhere(d, f)


def test_wrong_key_says_so_and_asks_again(new):
    d, f = new
    ask(d, f, "1")
    out = ask(d, f, GOOD.replace("0", "9"))
    assert "这个 Key 不对" in out and out.count("粘贴 DeepSeek API Key") == 2 and not connect.house(d.home, {})
    assert "这不是 API Key" in ask(d, f, "abc")
    assert "练习数据" not in out and not f.ran and d.guide
    assert "已选择 DeepSeek · deepseek-flash" in ask(d, f, GOOD)


def test_cancel_setup_in_english_and_resume(new, service):
    d, f = new
    ask(d, f, "English please")
    assert "Select an AI provider" in f.text and "online" in f.text and "cancel" in f.text
    assert "Skip" not in f.text and "on this computer" not in f.text
    for q in ("9", "skip", "offline", "跳过", "先不用"):
        out = ask(d, f, q)
        assert d.guide and "Open which file?" not in out and not service
    out = ask(d, f, "cancel")
    assert not d.guide and "/model" in out and "Open which file?" not in out
    assert not d.brain and not connect.known(d.home, {}) and not (d.home / connect.FILE).exists()
    assert lang.now == "en"
    ask(d, f, "/model")
    ask(d, f, "1")
    out = ask(d, f, GOOD)
    assert "Selected DeepSeek · deepseek-flash" in out and "Open which file?" in out
    assert "Data files stay here" in out and "Connected to" not in out


def test_a_key_already_on_the_computer(new, monkeypatch):
    d, f = new
    monkeypatch.setenv("OPENAI_API_KEY", GOOD)
    ask(d, f, "/model")
    assert "OpenAI (ChatGPT)  检测到 Key" in f.text
    ask(d, f, "5")
    out = ask(d, f, "1")
    assert "选择模型" in out and out.index("1  new-2") < out.index("3  old-1") and "embedding" not in out
    assert "已选择 OpenAI (ChatGPT) · new-2" in ask(d, f, "1")


def test_going_back(new):
    d, f = new
    ask(d, f, "3")
    out = ask(d, f, "返回")
    assert out.count("选择 AI 服务") == 2 and "粘贴 DeepSeek API Key" in ask(d, f, "deepseek")


@pytest.mark.parametrize("steps", [(), ("1",), ("8",), ("5", GOOD)])
def test_cancel_never_starts_data_selection(new, monkeypatch, steps):
    d, f = new
    monkeypatch.setattr(d, "to_data", lambda: pytest.fail("Unexpected data selection"))
    for q in steps:
        ask(d, f, q)
    out = ask(d, f, "取消")
    assert not d.guide and not d.brain and "/model" in out
    assert not f.ran and not (d.home / connect.FILE).exists()


def test_escape_while_waiting_discards_the_returned_default(new, monkeypatch):
    d, f = new
    ask(d, f, "1")

    def interrupted(req, timeout):
        d._interrupt()
        return BytesIO(b'{"data":[{"id":"deepseek-flash"}]}')

    monkeypatch.setattr(ai, "model_urlopen", interrupted)
    out = ask(d, f, GOOD)
    assert not d.guide and not d.brain and not (d.home / connect.FILE).exists()
    assert "/model" in out and "练习数据" not in out and GOOD not in everywhere(d, f)


def test_legacy_none_reopens_setup_and_retains_settings(tmp_path, monkeypatch, my_files, service):  # noqa: F811
    home = tmp_path / "home"
    picked = connect.House("deepseek", connect.url("deepseek"), "old-1", GOOD, "deepseek")
    connect.save(home, picked)
    connect.off(home)
    before = (home / connect.FILE).read_bytes()
    monkeypatch.setenv("STATSIDE_API_KEY", GOOD)
    f = FakeSpss(tmp_path / "x.sav")
    d = desk.Desk(f, home / "r.json", ai.Config(), NoWindow(), desk.Brain(home))
    d.tick()
    assert d.guide and "选择 AI 服务" in f.text and "已保存 Key" in f.text
    ask(d, f, "取消")
    d.tick(), d.tick()
    assert not d.guide and not d.brain and not service and not f.ran
    assert not d.key and not d.data and not d.s.profile
    assert (home / connect.FILE).read_bytes() == before and connect.saved(home, "deepseek") == picked
    ask(d, f, "/model")
    ask(d, f, "1")
    assert connect.house(home) == picked and len(service) == 1


@pytest.mark.parametrize("response", [402, 403, 404, 429, 500, b"not json", b"{}", b'{"data":[]}',
                                      b'{"data":[{"id":"text-embedding-3"}]}', b'{"data":[{"id":42}]}'])
def test_no_unverified_default_or_manual_model(new, monkeypatch, response):
    d, f = new

    def reply(req, timeout):
        if isinstance(response, int):
            raise urllib.error.HTTPError(req.full_url, response, GOOD, {}, BytesIO(GOOD.encode()))
        return BytesIO(response)

    monkeypatch.setattr(ai, "model_urlopen", reply)
    ask(d, f, "1")
    ask(d, f, GOOD)
    assert not d.brain and d.guide and "练习数据" not in f.text
    out = ask(d, f, "deepseek-flash")
    assert "已连接" not in out and "已选择" not in out and GOOD not in everywhere(d, f)
    assert not d.brain and d.guide and not f.ran and not (d.home / connect.FILE).exists()


def test_failed_refresh_cannot_reselect_an_unverified_model(new, monkeypatch):
    d, f = new
    ask(d, f, "1"), ask(d, f, GOOD)
    d.chat["session"] = "old-session"
    before = (d.home / connect.FILE).read_bytes()

    def down(*args, **kwargs):
        raise TimeoutError(GOOD)

    monkeypatch.setattr(ai, "model_urlopen", down)
    ask(d, f, "/model")
    assert "网络异常，未完成本次分析。请检查网络后重试。" in "".join(d.log[-2][1])
    assert "deepseek-flash ✔" not in f.text
    ask(d, f, "deepseek-flash")
    assert d.guide and "已连接" not in "".join(d.log[-1][1]) and GOOD not in everywhere(d, f)
    ask(d, f, "取消")
    assert not d.guide and d.chat["session"] == "old-session" and (d.home / connect.FILE).read_bytes() == before


def test_delisted_model_requires_a_new_choice(new, monkeypatch):
    d, f = new
    ask(d, f, "1"), ask(d, f, GOOD)
    d.chat["session"] = "old-session"
    before = (d.home / connect.FILE).read_bytes()
    monkeypatch.setattr(ai, "model_urlopen", lambda *a, **kw: BytesIO(b'{"data":[{"id":"chat-2"}]}'))
    ask(d, f, "/model")
    options = "".join(d.log[-1][1])
    assert "1  chat-2" in options and "deepseek-flash ✔" not in options and "未列出" in options
    ask(d, f, "deepseek-flash")
    assert d.guide and (d.home / connect.FILE).read_bytes() == before and d.chat["session"] == "old-session"
    ask(d, f, "1")
    assert connect.house(d.home, {}).model == "chat-2" and not d.guide and not d.chat["session"]


def test_replacing_a_gateway_never_forwards_its_saved_key(new, service):
    d, f = new
    for q in ("8", "https://first.invalid/v1", GOOD, "1"):
        ask(d, f, q)
    original = (d.home / connect.FILE).read_bytes()
    d.chat["session"] = "original"
    ask(d, f, "/model")
    assert "6  换服务地址" in "".join(d.log[-1][1])
    ask(d, f, "6")
    second = "https://second.invalid/v1"
    ask(d, f, second)
    assert all(url == "https://first.invalid/v1/models" for url, _ in service)
    bad = GOOD.replace("0", "9")
    assert "这个 Key 不对" in ask(d, f, bad)
    assert service[-1] == (second + "/models", bad) and bad not in everywhere(d, f)
    ask(d, f, "取消")
    assert not d.guide and d.chat["session"] == "original" and (d.home / connect.FILE).read_bytes() == original


def test_model_command(new, service):
    d, f = new
    ask(d, f, "1"), ask(d, f, GOOD)
    d.chat["session"] = "old"
    out = ask(d, f, "/model")
    assert "选择模型 · DeepSeek" in out and "deepseek-flash ✔" in out and "换服务商" in out
    out = ask(d, f, "old")
    assert "已选择 DeepSeek · old-1" in out and connect.house(d.home, {}).model == "old-1" and d.chat["session"] == ""
    ask(d, f, "/model")
    assert "没有模型“zzz”" in ask(d, f, "zzz")
    ask(d, f, "取消")
    assert d.guide is None and connect.house(d.home, {}).model == "old-1"
    ask(d, f, "/model"), ask(d, f, "5")  # Change the key.
    assert "粘贴 DeepSeek API Key" in last_reply(f.text, "5")
    ask(d, f, "/help")
    assert d.guide is None and "/* 你  /help */" in f.text.splitlines()


def test_switching_company_keeps_both_keys(new):
    d, f = new
    ask(d, f, "1"), ask(d, f, GOOD)
    ask(d, f, "/model"), ask(d, f, "4")
    assert "DeepSeek  推荐  已保存 Key" in f.text
    ask(d, f, "4"), ask(d, f, GOOD), ask(d, f, "1")
    assert connect.house(d.home, {}).who == "kimi"
    ask(d, f, "/model"), ask(d, f, "4"), ask(d, f, "1")
    reply = last_reply(f.text, "1")
    assert "已选择 DeepSeek · deepseek-flash" in reply and "API Key" not in reply
    assert connect.house(d.home, {}).who == "deepseek"
    assert all(connect.saved(d.home, who).key == GOOD for who in ("deepseek", "kimi"))
    assert GOOD not in everywhere(d, f)


def test_compatible_provider_requires_https_and_a_key(new, service):
    d, f = new
    out = ask(d, f, "8")
    assert "https://" in out and "localhost" not in out and "Ollama" not in out
    for address in ("http://example.invalid/v1", "http://localhost:1/v1/", "https://127.0.0.1/v1", "https://[::1]/v1"):
        ask(d, f, address)
        reply = "".join(d.log[-1][1])
        assert "在线模型" in reply and ("https://" in reply or address.startswith("https://"))
        assert not service and not d.brain
    at = "https://example.invalid/v1"
    assert "API Key" in ask(d, f, at + "/chat/completions/")
    assert not service and not d.brain
    assert "选择模型" in ask(d, f, GOOD)
    assert service == [(at + "/models", GOOD)] and not d.brain
    ask(d, f, "new-2")
    assert connect.house(d.home, {}) == connect.House("openai-completions", at, "new-2", GOOD, "other")


def test_key_pasted_as_a_question_goes_nowhere(new, service):
    d, f = new
    ask(d, f, "取消")
    out = ask(d, f, GOOD)
    assert "没有发出去" in out and "选择 AI 服务" in out and GOOD not in everywhere(d, f)
    ask(d, f, "取消")
    assert not service and not d.brain and connect.whose("sk-ant-api03-x") == "claude"


def test_setup_after_a_misplaced_key_still_requires_explicit_entry(new, service):
    d, f = new
    ask(d, f, "取消")
    ask(d, f, GOOD)
    ask(d, f, "1")
    assert not service and not d.brain and GOOD not in everywhere(d, f)
    out = ask(d, f, GOOD)
    assert len(service) == 1 and d.brain and "练习数据" in out


def test_wrong_step_and_invalid_key_are_never_logged(new, service):
    d, f = new
    ask(d, f, GOOD)
    assert GOOD not in everywhere(d, f) and not service
    ask(d, f, "1")
    bad = "sk-demo-truncated"
    assert "这不是 API Key" in ask(d, f, bad)
    assert bad not in everywhere(d, f) and not service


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


def test_says_what_leaves_the_computer(new):
    d, f = new
    ask(d, f, "1"), ask(d, f, GOOD)
    note = "".join(d.log[-1][1] + d.log[-2][1])
    assert all(item in note for item in ("数据文件留在本机", "聊天", "统计", "文档", "DeepSeek"))
