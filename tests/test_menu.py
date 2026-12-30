"""Only SPSS command syntax may start the assistant from a menu."""

import ast
import runpy

import pytest

from conftest import ROOT
from statside.install_layout import MENU

FOLDER = ROOT / "spss_menu"


def test_menu_matches_registered_syntax():
    assert {p.name: p.read_bytes().strip() for p in FOLDER.glob("*.sps")} == MENU
    assert MENU == {"StatSide.sps": b"STATSIDE.", "Editor.sps": b"STATSIDE EDITOR.",
                    "Terminal.sps": b"STATSIDE TERMINAL."}


@pytest.mark.parametrize("folder", ["论文 (终稿) & 数据", "a b"])
def test_old_menu_binding_only_explains_how_to_rebind(tmp_path, monkeypatch, capsys, folder):
    home = tmp_path / folder
    home.mkdir()
    script = home / "open_statside.py"
    script.write_bytes((FOLDER / script.name).read_bytes())
    tree = ast.parse(script.read_text("utf-8"), feature_version=(3, 8))
    assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(tree))
    assert {ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)} == {"print"}
    monkeypatch.chdir(home)
    monkeypatch.setenv("STATSIDE_SIDEBAR", "1")
    monkeypatch.setenv("PYTHONHOME", r"C:\SPSS\Python3")
    for _ in range(2):
        runpy.run_path(str(script), run_name="__main__")
        message = capsys.readouterr().out
        assert "StatSide.sps" in message and "STATSIDE." in message
        assert "语法编辑器" in message and "terminal" in message.lower()
    assert list(home.iterdir()) == [script]


def test_menu_instructions_only_offer_the_current_commands():
    text = (FOLDER / "README.md").read_text("utf-8")
    assert all(name in text for name in MENU)
    assert all(word not in text.lower() for word in ("open_statside.py", ".spe)", "statside_ask", "statside_api_key", "sidebar"))
