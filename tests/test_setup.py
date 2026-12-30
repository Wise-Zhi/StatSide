"""Check that installation exits without launching the app, prompting the user, or adding desktop items."""

import importlib.util
import zipfile
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from statside.install_layout import MENU


def make_payload(path, program="new", *, menu=MENU, extra=None):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("statside.exe", program)
        z.writestr("_internal/test", "library")
        for file, command in menu.items():
            z.writestr("menu/" + file, command + b"\r\n")
        for file, body in (extra or {}).items():
            z.writestr(file, body)


@pytest.mark.parametrize("code", [0, 3])
@pytest.mark.parametrize("from_spss", [False, True])
def test_installing_never_opens_the_program(tmp_path, monkeypatch, code, from_spss):
    spec = importlib.util.spec_from_file_location("statside_setup", Path(__file__).parents[1] / "packaging/setup.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    make_payload(tmp_path / "app.zip", "x")
    ran, links, said = [], [], []

    def run(args, **_):
        ran.append(args[1:])
        return SimpleNamespace(returncode=code)

    def popen(*_, **__):
        raise AssertionError("装完把程序打开了")
    monkeypatch.setattr(m.sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(m, "subprocess", SimpleNamespace(run=run, Popen=popen))
    monkeypatch.setattr(m, "winreg", SimpleNamespace(CreateKey=lambda *_: nullcontext(), SetValueEx=lambda *_: None, HKEY_CURRENT_USER=0, REG_SZ=1, REG_DWORD=4))
    monkeypatch.setattr(m, "on_path", lambda home: None)
    monkeypatch.setattr(m, "folder", lambda name: tmp_path / name)
    monkeypatch.setattr(m, "shortcut", lambda at, exe: links.append(at.parent.name))
    monkeypatch.setattr(m, "ctypes", SimpleNamespace(windll=SimpleNamespace(user32=SimpleNamespace(MessageBoxW=lambda _, text, *__: said.append((text, __[-1])) or 6))))
    if from_spss:
        with pytest.raises(SystemExit) as done:
            m.install(tmp_path / "statside", False, spss=True)
        assert done.value.code == code and not said
    else:
        m.install(tmp_path / "statside", False)
    assert ran == [["--ready"]] and links == ["Programs"]
    if not from_spss:
        (text, kind), = said
        assert "STATSIDE." in text and "1" in text and "2" in text and not kind & 0xF
        assert ("重开" in text or "restart" in text) == bool(code)


@pytest.fixture
def upgrade(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("statside_setup", Path(__file__).parents[1] / "packaging/setup.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    make_payload(tmp_path / "app.zip")
    monkeypatch.setattr(m.sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(m, "running", lambda _: None)
    home = tmp_path / "statside"
    (home / "_internal").mkdir(parents=True)
    (home / m.EXE).write_text("previous")
    return m, home


def test_extract_to_existing_folder_preserves_its_contents(upgrade):
    m, home = upgrade
    (home / "paper.docx").write_text("work")
    with pytest.raises(OSError):
        m.install(home, True)
    assert (home / "paper.docx").read_text() == "work"


def test_unrelated_sibling_folders_survive_extraction(upgrade):
    m, home = upgrade
    target = home.with_name("extract")
    other = target.with_suffix(".old")
    other.mkdir()
    (other / "paper.docx").write_text("work")
    m.install(target, True)
    assert (other / "paper.docx").read_text() == "work"
    assert (target / m.EXE).read_text() == "new"


def test_update_restores_previous_version_if_rename_fails(upgrade, monkeypatch):
    m, home = upgrade
    move = Path.rename

    def fail(self, dest):
        if dest == home and (self / m.EXE).read_text() == "new":
            raise PermissionError("locked")
        return move(self, dest)

    monkeypatch.setattr(Path, "rename", fail)
    with pytest.raises(PermissionError):
        m.install(home, False)
    assert (home / m.EXE).read_text() == "previous"


def test_bad_payload_stops_before_replacement(upgrade):
    m, home = upgrade
    with zipfile.ZipFile(home.parent / "app.zip", "w") as z:
        z.writestr("not-an-application", "broken")
    with pytest.raises(OSError):
        m.install(home.parent / "extract", True)
    assert not (home.parent / "extract").exists()


@pytest.mark.parametrize("file", [
    "menu/open_statside.py", "menu/old.sps", "menu/statside.sps", "spss_ext/问AI.spe",
    "_internal/statside/worker/STATSIDE_ASK.py", "_internal/STATSIDE_ASK.xml",
    "_internal/statside/static/index.html", "_internal/statside/app.py", "_internal/old.SPE",
    r"_internal\..\menu\StatSide.sps",
])
def test_obsolete_payload_is_rejected_before_replacement(upgrade, file):
    m, home = upgrade
    payload = home.parent / "app.zip"
    make_payload(payload, extra={file: b"STATSIDE ASK."})
    with pytest.raises(OSError):
        m.unpack(payload, home, False)
    assert (home / m.EXE).read_text() == "previous"
    assert not (home / "menu").exists()


@pytest.mark.parametrize("menu", [{}, MENU | {"StatSide.sps": b"STATSIDE ASK."},
                                 MENU | {"Editor.sps": b"STATSIDE EDITOR.\nEXECUTE."}])
def test_extract_only_checks_menu_before_writing(upgrade, menu):
    m, home = upgrade
    payload = home.parent / "app.zip"
    make_payload(payload, menu=menu)
    target = home.with_name("extract")
    with pytest.raises(OSError):
        m.unpack(payload, target, True)
    assert not target.exists()


def test_next_upgrade_accepts_only_the_supplied_menu_entries(upgrade):
    m, home = upgrade
    menu = home / "menu"
    menu.mkdir()
    for file in ("StatSide.sps", "Terminal.sps", "Editor.sps"):
        (menu / file).write_bytes((Path(__file__).parents[1] / "spss_menu" / file).read_bytes())
    (menu / "work.sps").write_text("USER", encoding="ascii")
    with pytest.raises(OSError):
        m.unpack(home.parent / "app.zip", home, False)
    assert (menu / "work.sps").read_text() == "USER"
    (menu / "work.sps").unlink()
    (menu / "Editor.sps").write_text("STATSIDE EDITOR.\nEXECUTE.", encoding="ascii")
    with pytest.raises(OSError):
        m.unpack(home.parent / "app.zip", home, False)
    (menu / "Editor.sps").write_text("STATSIDE EDITOR.\n", encoding="ascii")
    # Test only preflight checks and extraction. Never run the normal installation path that creates user menu entries.
    m.unpack(home.parent / "app.zip", home, False)
    assert (home / m.EXE).read_text() == "new"


@pytest.mark.parametrize("args", [["--to"], ["--to", ""], ["--to", "   "], ["--other"], ["--to", "X", "--from-spss"]])
def test_invalid_setup_arguments_cannot_fall_through_to_real_install(upgrade, monkeypatch, args):
    m, _ = upgrade
    monkeypatch.setattr(m.sys, "argv", ["setup.exe", *args])
    monkeypatch.setattr(m, "install", lambda *a: pytest.fail("Unexpected installation"))
    with pytest.raises(SystemExit) as ex:
        m.main()
    assert ex.value.code != 0
