"""Enter STATSIDE. in the SPSS syntax window to launch the assistant. Close the window to end the session."""

import xml.dom.minidom
from pathlib import Path

import pytest

from statside import calling, desk
from statside.worker import spss_worker as w
from test_desk import me, my_files  # noqa: F401


def test_command_files_go_into_every_users_own_folder(tmp_path):
    tmp_path = tmp_path / "SPSS"
    for v in ("27", "one"):
        (tmp_path / v).mkdir(parents=True)
    exe = Path(r"C:\\Users\\王 芳\\Programs\\statside\\statside.exe")
    got = calling.put(exe, tmp_path)
    assert len(got) == 2
    assert xml.dom.minidom.parse(str(got[0])).documentElement.getAttribute("Name") == "STATSIDE"
    space = {}
    exec(compile(got[0].with_suffix(".py").read_text(encoding="utf-8"), "STATSIDE.py", "exec"), space)
    assert space["EXE"] == str(exe)
    space["Run"]({})  # Handle an already exited program without error.
    calling.remove(tmp_path)
    assert not list(tmp_path.rglob("STATSIDE*"))


def test_source_registration_is_explicit_and_reversible(tmp_path, monkeypatch):
    import sys
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(calling.spss, "home", lambda: pytest.fail("registration cannot touch a live session"))
    monkeypatch.setattr(desk, "find_spss", lambda: pytest.fail("must not start SPSS"))
    d = tmp_path / "IBM/SPSS/Statistics/27/extensions"
    d.mkdir(parents=True)
    note = d / "my.sps"
    note.write_text("STATSIDE.", encoding="ascii")
    for arg in ("--register", "--register", "--unregister"):
        monkeypatch.setattr(sys, "argv", ["statside", arg])
        desk.main()
        if arg == "--register":
            text = (d / "STATSIDE.py").read_text(encoding="utf-8")
            assert str(Path(sys.executable).with_name("statside.exe")) in text
            assert (d / "STATSIDE.xml").is_file()
    assert list(d.iterdir()) == [note]


@pytest.mark.parametrize("remove", [True, False])
def test_source_registration_leaves_other_installations_alone(tmp_path, remove):
    d = tmp_path / "27/extensions"
    d.mkdir(parents=True)
    (d / "STATSIDE.py").write_bytes(b"another installation")
    with pytest.raises(FileExistsError):
        calling.source_command(remove=remove, root=tmp_path)
    assert list(d.iterdir()) == [d / "STATSIDE.py"]
    assert (d / "STATSIDE.py").read_bytes() == b"another installation"


def test_no_partial_source_registration(tmp_path):
    (tmp_path / "27").mkdir()
    d = tmp_path / "28/extensions"
    d.mkdir(parents=True)
    (d / "STATSIDE.xml").write_bytes(b"customized")
    with pytest.raises(FileExistsError):
        calling.source_command(remove=False, root=tmp_path)
    assert not list((tmp_path / "27").rglob("STATSIDE*"))


def test_source_registration_reports_missing_profile(tmp_path):
    with pytest.raises(FileNotFoundError):
        calling.source_command(remove=False, root=tmp_path)


class Doc:
    def __init__(self, text, path=""):
        self.text, self.path = text, path

    def GetSyntax(self):
        return self.text

    def GetDocumentPath(self):
        return self.path


@pytest.mark.parametrize("text,path,yes", [("STATSIDE.", "", True), ("\n statside .\n", "", True), ("FREQUENCIES a.\nSTATSIDE.", "", False), ("STATSIDE.", "C:/a.sps", False), ("", "", False)])
def test_comes_out_in_the_window_it_was_typed_in(text, path, yes):
    docs = [Doc("DESCRIPTIVES a."), Doc(text, path)]
    client = type("C", (), {"GetSyntaxDocuments": lambda s: type("D", (), {"Size": lambda s: 2, "GetItemAt": lambda s, i: docs[i]})()})()
    assert (w.Chat(client, "AI Assistant.sps").called() is docs[1]) is yes


def test_closing_the_window_ends_it(me):  # noqa: F811
    d, f = me
    f.text = None
    d.tick()
    with pytest.raises(desk.Closed):
        d.tick()
    assert f.text is None


def test_menu_files_only_run_the_named_view():
    menu = Path(__file__).parents[1] / "spss_menu"
    assert (menu / "StatSide.sps").read_text(encoding="ascii").strip() == "STATSIDE."
    assert (menu / "Terminal.sps").read_text(encoding="ascii").strip() == "STATSIDE TERMINAL."
    assert (menu / "Editor.sps").read_text(encoding="ascii").strip() == "STATSIDE EDITOR."
