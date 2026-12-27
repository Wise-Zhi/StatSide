"""Test SPSS discovery and version detection across releases and internal launch for versions 29 through 31.0.1."""

import ast
import json
import socket
import threading
from pathlib import Path

import pytest

from statside import desk, spss

WORKERS = sorted((Path(spss.__file__).parent / "worker").glob("*.py"))


@pytest.mark.parametrize("f", WORKERS, ids=lambda f: f.name)
def test_runs_on_the_oldest_python(f):
    ast.parse(f.read_text(encoding="utf-8"), feature_version=(3, 4))  # SPSS 24 ships with Python 3.4.


@pytest.mark.parametrize("v, out", [((24, 0), False), ((26, 0), False), ((27, 0), False), ((28, 0, 1), False), ((29, 0), True), ((30, 0, 0), True),
                                    ((31, 0, 0, 0), True), ((31, 0, 1, 0), True), ((31, 0, 2, 0), False), ((32, 0), False), ((), False)])
def test_which_versions_need_the_inside_way(monkeypatch, v, out):
    monkeypatch.setattr(spss, "version", lambda home: v)
    assert spss.shut_out(Path("x")) is out


def test_no_python_is_explained(tmp_path, monkeypatch):
    with pytest.raises(spss.Manual, match="Essentials for Python"):
        desk.connect_to(tmp_path, tmp_path / "s.sps")
    monkeypatch.setattr(spss, "version", lambda home: (22, 0))
    with pytest.raises(spss.Manual, match="太旧"):
        desk.connect_to(tmp_path, tmp_path / "s.sps")


def test_falls_back_when_a_hidden_spss_shows_up(tmp_path, monkeypatch):
    def outside(home, sheet):
        spss._manual.add(home)
        raise spss.Manual("看不见的")
    monkeypatch.setattr(desk, "Bridge", outside)
    monkeypatch.setattr(desk, "Inside", lambda home, sheet: "inside")
    monkeypatch.setattr(spss, "_manual", set())
    assert desk.connect_to(tmp_path, tmp_path / "s.sps") == "inside"


def test_inside_talks_only_to_the_one_with_the_password(tmp_path, monkeypatch):
    (tmp_path / "statisticspython3.bat").write_text("")
    monkeypatch.setattr(spss, "home", lambda: tmp_path)
    opened = []

    def user_runs_it(sheet):
        opened.append(Path(sheet).read_text(encoding="utf-8-sig"))
        call = json.loads((tmp_path / "inside" / "call.json").read_text())

        def go():
            bad = socket.create_connection(("127.0.0.1", call["port"]))
            bad.sendall(b"guess\n")
            s = socket.create_connection(("127.0.0.1", call["port"]))
            s.sendall((call["token"] + "\n").encode())
            f = s.makefile("rwb")
            for line in f:
                f.write(b"noise\n@@" + json.dumps({"got": json.loads(line)["op"]}).encode() + b"\n")
                f.flush()
        threading.Thread(target=go, daemon=True).start()

    monkeypatch.setattr(desk.os, "startfile", user_runs_it)
    b = desk.Inside(tmp_path, tmp_path / "AI Assistant.sps")
    assert b(op="write") == {"got": "write"}
    assert "Ctrl+A" in opened[0] and "SCRIPT '" in opened[0] and opened[0].isascii() is False
    b.close()
    with pytest.raises(ConnectionError):
        b(op="state")


def test_finds_every_installed_copy(tmp_path, monkeypatch):
    for v in ("27", "29"):
        d = tmp_path / "Program Files" / "IBM" / "SPSS Statistics" / v
        d.mkdir(parents=True)
        (d / "stats.exe").write_bytes(b"")
    monkeypatch.setattr(spss.find, "drives", lambda: [str(tmp_path)])
    monkeypatch.setattr(spss, "version", lambda h: (int(h.name),) if h.name.isdigit() else ())
    names = [x.name for x in spss.installed()]
    assert "29" in names and names.index("29") < names.index("27")
