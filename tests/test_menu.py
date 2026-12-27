import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "spss_menu" / "open_statside.py"
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="只用于 Windows")


@pytest.fixture
def menu(tmp_path):
    spec = importlib.util.spec_from_file_location("open_statside", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.find_window = lambda: None
    return m


def wait_for(path, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        if path.exists() and path.read_text("utf-8", "replace").count("]") >= 2:
            return path.read_text("utf-8", "replace")
        time.sleep(0.05)
    raise AssertionError("start.bat 没有运行")


@pytest.mark.parametrize("folder", ["论文 (终稿) & 数据", "a b"])
def test_starts_once_without_spss_python_settings(menu, tmp_path, monkeypatch, folder):
    home = tmp_path / folder
    (home / "spss_menu").mkdir(parents=True)
    (home / "start.bat").write_text('@echo off\r\necho [%PYTHONHOME%] [ok]>>"%~dp0ran.txt"\r\n', "utf-8")
    monkeypatch.setenv("PYTHONHOME", r"C:\SPSS\Python3")
    marker = tmp_path / "marker"
    assert menu.main(str(home / "spss_menu"), str(marker)) == "started"
    assert menu.main(str(home / "spss_menu"), str(marker)) == "starting"
    assert wait_for(home / "ran.txt").split() == ["[]", "[ok]"]
    os.utime(marker, (time.time() - 60,) * 2)
    assert menu.main(str(home / "spss_menu"), str(marker)) == "started"


def test_brings_running_one_front(menu, tmp_path):
    calls = []
    menu.find_window, menu.bring_front = (lambda: 42), calls.append
    menu.start = lambda bat: pytest.fail("不该再开一个")
    assert menu.main(str(tmp_path / "spss_menu"), str(tmp_path / "marker")) == "front"
    assert calls == [42]


def test_window_title_matches_app():
    """A title mismatch causes the menu to open a new window every time."""
    app = (SCRIPT.parents[1] / "src" / "statside" / "app.py").read_text("utf-8")
    assert 'create_window("统计侧边栏"' in app and 'TITLE = "统计侧边栏"' in SCRIPT.read_text("utf-8")


def test_start_bat_is_next_to_folder():
    assert (SCRIPT.parents[1] / "start.bat").is_file()
