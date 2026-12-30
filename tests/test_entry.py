"""Installation only registers the command. The user always initiates the first interaction inside SPSS."""
import sys
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

from statside import ai, calling, desk, lang
from statside.worker import spss_worker
from test_calling import Doc
from test_desk import NoWindow, SAV, ask, my_files  # noqa: F401
from test_views import FakeTerminal, Spss


@pytest.mark.parametrize("choice,terminal", [("1", False), ("２", True), ("语法编辑器", False), ("terminal", True)])
def test_choice_is_in_syntax_and_never_sent_to_model(tmp_path, my_files, choice, terminal):
    f = Spss(SAV)
    d = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow(), brain=desk.Brain(tmp_path))
    d.terminal = FakeTerminal
    d.start("choose")
    d.tick()
    assert d.term is None and not d.guide and not d.data and not f.ran
    assert "1" in f.text and "2" in f.text and "Syntax Editor" not in f.text and "Terminal" not in f.text
    assert "语法编辑器" in f.text and "独立终端" in f.text
    initial = f.text
    for stray in ("xyz", "/", "9", "sk-" + "a" * 42):
        ask(d, f, stray)
        assert f.text == initial and d.choosing and not d.guide and not d.data and not f.ran
        assert d.brain.live is None
    ask(d, f, choice)
    d.tick()
    assert not d.choosing and bool(d.term) == terminal
    assert d.guide is not None and d.brain.live is None and not f.ran
    assert "Syntax Editor" not in (d.term.text if d.term else f.text)
    assert f.text is None if terminal else bool(f.text)


def test_handoff_waits_for_view_and_existing_command_can_pick_it(tmp_path, monkeypatch):
    f = Spss(SAV)
    d = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow())
    d.terminal = FakeTerminal
    d.start("choose")
    desk.hand_over(d.home, SAV)
    loaded = []
    def load(path, *, handoff):
        assert handoff is True
        loaded.append(path)
    monkeypatch.setattr(d, "load", load)
    d.tick()
    d.tick()
    assert not loaded and d.choosing and not d.data and not f.ran
    desk.ask_for(d.home, False)
    d.tick()
    d.tick()
    assert loaded == [SAV] and d.term is None and not d.choosing


@pytest.mark.parametrize("language", ["zh", "en"])
def test_same_installer_no_language_screen_and_no_model_call(tmp_path, my_files, language):
    f = Spss(SAV)
    d = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow(), brain=desk.Brain(tmp_path))
    d.terminal = FakeTerminal
    old = lang.now
    try:
        lang.use(language)
        d.start("choose")
        d.tick()
        if language == "en":
            assert "1  Syntax Editor" in f.text and "2  Terminal" in f.text
            assert "语法编辑器" not in f.text and "中文" not in f.text
        else:
            assert "1  语法编辑器" in f.text and "2  独立终端" in f.text and "Syntax Editor" not in f.text
        initial = f.text
        ask(d, f, "用中文回答" if language == "en" else "Answer in English")
        assert f.text == initial and d.choosing and lang.now == language
        assert not d.data and d.brain.live is None and not f.ran
        ask(d, f, "1")
        d.tick()
        assert d.guide and ("选择 AI 服务" if language == "zh" else "AI") in f.text
        ask(d, f, "跳过" if language == "zh" else "skip")
        d.tick()
        d.tick()
        assert "反向题" not in f.text and not d.term and d.brain.live is None and not f.ran
        assert not d.data and not d.key and d.guide
        ask(d, f, "取消" if language == "zh" else "cancel")
        ask(d, f, "焦虑和社会支持相关吗" if language == "zh" else "Are anxiety and support correlated?")
        assert "/model" in f.text and ("在线模型" if language == "zh" else "online model") in f.text
        assert d.brain.live is None and not f.ran and not d.data
    finally:
        lang.use(old)


@pytest.mark.parametrize("choice", ["1", "2"])
def test_returning_user_reads_data_only_after_choosing(tmp_path, choice):
    f = Spss(SAV)
    d = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow())
    d.terminal = FakeTerminal
    d.start("choose")
    d.tick()
    d.tick()
    assert not d.data and not f.ran
    ask(d, f, choice)
    d.tick()
    d.tick()
    assert d.data and not f.ran and "反向题" in (d.term.text if d.term else f.text)


def test_two_same_syntax_titles_never_receive_posted_input(monkeypatch):
    monkeypatch.setattr(desk.dock, "find_windows", lambda _: [23, 24])
    monkeypatch.setattr(desk.dock, "user32", SimpleNamespace(GetForegroundWindow=lambda: 23))
    assert not desk.Window()._find() and not desk.Window().front()


def test_same_basename_different_folder_is_never_ours(tmp_path):
    sheet = tmp_path / "assistant" / "AI Assistant.sps"
    someone = Doc("DATA LIST.", str(tmp_path / "other" / sheet.name))
    ours = Doc("Only the assistant", sheet.as_posix())
    docs = [someone]
    client = SimpleNamespace(GetSyntaxDocuments=lambda: SimpleNamespace(Size=lambda: len(docs), GetItemAt=docs.__getitem__))
    chat = spss_worker.Chat(client, str(sheet))
    assert chat.read() is None and not chat.clear()
    docs.append(ours)
    assert chat.read() == "Only the assistant"


def test_install_registers_before_first_spss_launch(tmp_path, monkeypatch):
    local = tmp_path / "local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(calling.spss, "installed", lambda: [tmp_path / "ibm"])
    monkeypatch.setattr(calling.spss, "version", lambda _: (27, 0, 1))
    monkeypatch.setattr(calling.spss, "home", lambda: None)
    monkeypatch.setattr(calling.spss, "_call", lambda *_: pytest.fail("no session on install"))
    monkeypatch.setattr(sys, "argv", ["statside.exe", "--ready"])
    with pytest.raises(SystemExit) as status:
        desk.main()
    assert status.value.code == 0
    assert sorted(x.name for x in (local / "IBM/SPSS/Statistics/27/extensions").iterdir()) == sorted(calling.NAMES)


@pytest.mark.parametrize("option", ["", "--editor", "--terminal", "--choose"])
def test_never_launches_spss_when_it_is_closed(tmp_path, monkeypatch, option):
    notes = []
    monkeypatch.setattr(desk.spss, "home", lambda: None)
    monkeypatch.setattr(desk.spss, "installed", lambda: [tmp_path])
    monkeypatch.setattr(sys, "argv", ["statside.exe"] + ([option] if option else []))
    monkeypatch.setattr(desk, "tell", notes.append)
    monkeypatch.setattr(desk, "subprocess", SimpleNamespace(Popen=lambda *_: pytest.fail("auto-started SPSS")))
    monkeypatch.setattr(desk.single, "Only", lambda *_: pytest.fail("only take lock if SPSS open"))
    desk.main()
    assert len(notes) == 1 and "STATSIDE." in notes[0]


def test_extension_opens_chooser_and_supports_both_shortcuts(tmp_path, monkeypatch):
    root = tmp_path / "spss"
    (root / "27").mkdir(parents=True)
    exe = tmp_path / "my app" / "statside.exe"
    exe.parent.mkdir()
    exe.touch()
    conf, = calling.put(exe, root)
    assert {p.get("Name") for p in ET.parse(conf).iter("Parameter")} == {"EDITOR", "TERMINAL"}
    env, calls = {}, []
    exec(compile(conf.with_suffix(".py").read_bytes(), "STATSIDE.py", "exec"), env)
    monkeypatch.setattr(env["subprocess"], "Popen", lambda args, **kw: calls.append(args))
    for word in ("", "EDITOR", "TERMINAL"):
        env["Run"]({"STATSIDE": [{"": [word] if word else []}]})
    assert calls == [[str(exe), "--" + suffix] for suffix in ("choose", "editor", "terminal")]


def test_running_does_not_reopen_choice_or_change_view_if_unqualified(tmp_path, monkeypatch):
    monkeypatch.setattr(desk, "DEFAULT", tmp_path / "r.json")
    monkeypatch.setattr(desk.spss, "home", lambda: tmp_path)
    monkeypatch.setattr(desk.dock, "find_windows", lambda _: [])
    monkeypatch.setattr(desk.single, "Only", lambda *_: SimpleNamespace(take=lambda **_: False, turn=lambda *_: False, well=lambda: True))
    monkeypatch.setattr(desk, "tell", lambda msg: pytest.fail(msg))
    for flag, expected in [("--choose", None), ("--editor", False), ("--terminal", True)]:
        monkeypatch.setattr(sys, "argv", ["statside.exe", flag])
        desk.main()
        assert desk.wanted(tmp_path) is expected
        assert desk.handed(tmp_path) is None


def test_second_start_reports_an_unresponsive_owner_without_replacing_it(tmp_path, monkeypatch):
    messages = []
    monkeypatch.setattr(desk, "DEFAULT", tmp_path / "r.json")
    monkeypatch.setattr(desk.spss, "home", lambda: tmp_path)
    monkeypatch.setattr(desk.dock, "find_windows", lambda _: [])
    monkeypatch.setattr(desk.single, "Only", lambda *_: SimpleNamespace(take=lambda **_: False, turn=lambda *_: False, well=lambda: False))
    monkeypatch.setattr(desk, "tell", messages.append)
    monkeypatch.setattr(desk, "connect_to", lambda *args: pytest.fail("cannot connect a second assistant"))
    monkeypatch.setattr(sys, "argv", ["statside.exe", "--choose"])
    desk.main()
    assert len(messages) == 1 and "暂未响应" in messages[0]
