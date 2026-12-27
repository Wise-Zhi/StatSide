"""Test the entry point inside SPSS. Use SPSS dialogs and the Viewer for questions and answers without a sidebar."""

import ast
import importlib.util
import json
import subprocess
import sys
import xml.dom.minidom

import pytest

from conftest import ROOT, make_sample
from statside.data import DataError
from statside.inside import Inside

SAV = make_sample.HERE / "焦虑问卷_模拟.sav"
ASK = {"file": str(SAV), "question": "男生和女生的焦虑有差别吗", "confirm": False, "reversed": None}
OUT = ROOT / "tests/spss27/sav_ttest.xml"


@pytest.fixture
def me(tmp_path):
    return Inside(tmp_path / "r.json")


def test_first_time_shows_the_setup_and_runs_nothing(me):
    out = me.ask(ASK)
    text = "\n".join(out["parts"][0]["text"])
    assert "syntax" not in out and out["parts"][0]["title"] == "先核对一下"
    assert "反向题：Q3（焦虑：我觉得心里平静）、Q7" in text and "999 当作没有回答" in text


def test_confirm_once_then_remembered(me):
    first = me.ask(ASK | {"confirm": True})
    assert "T-TEST GROUPS=gender(1 2)" in first["syntax"] and "COMPUTE Q3_R = 6 - Q3." in first["syntax"]
    again = me.ask(ASK)
    assert again["syntax"] == first["syntax"]
    assert "焦虑的反向题 Q3、Q7" in again["parts"][0]["text"][1]


def test_conclusion_comes_from_the_table(me):
    me.ask(ASK | {"confirm": True})
    out = me.read({"file": str(OUT)})
    assert out["parts"][0]["title"] == "答：没有发现显著差异"
    assert any("t(" in x for x in out["parts"][0]["text"])


def test_user_can_correct_reversed_items(me):
    wrong = me.ask(ASK | {"reversed": ["Q3"]})
    assert "syntax" not in wrong and "Q7" not in "".join(x for x in wrong["parts"][0]["text"] if "反向题：" in x)
    fixed = me.ask(ASK | {"reversed": ["Q3"], "confirm": True})
    assert "Q3_R" in fixed["syntax"] and "Q7_R" not in fixed["syntax"]
    assert me.ask(ASK)["syntax"] == fixed["syntax"]  # Remember edits too.
    with pytest.raises(DataError, match="gender 不在"):
        me.ask(ASK | {"reversed": ["gender"]})


def test_question_it_cannot_answer_is_said_plainly(me):
    out = me.ask(ASK | {"confirm": True, "question": "做个中介分析"})
    assert "syntax" not in out and "需要连接 AI" in out["parts"][0]["text"][0]


def test_talks_line_by_line_like_spss_does(tmp_path):
    env = {"STATSIDE_HOME": str(tmp_path), "SYSTEMROOT": "C:\\Windows", "PATH": ""}
    p = subprocess.Popen([sys.executable, "-X", "utf8", "-m", "statside.inside"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    say = lambda d: (p.stdin.write((json.dumps(d) + "\n").encode("ascii")), p.stdin.flush(), json.loads(p.stdout.readline().decode("utf-8")))[-1]
    assert "syntax" in say(ASK | {"op": "ask", "confirm": True})
    assert say({"op": "read", "file": str(OUT)})["parts"][0]["title"].startswith("答：")
    assert say({"op": "read", "file": str(tmp_path / "没有.xml")})["parts"][0]["title"] == "没有完成"  # Return a response even on error.
    p.stdin.close()
    assert p.wait(20) == 0


def _build():
    spec = importlib.util.spec_from_file_location("build", ROOT / "spss_ext/build.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_command_and_dialog_agree():
    b = _build()
    dom = xml.dom.minidom.parseString(b.dialog().encode())
    names = {p.getAttribute("Name") for p in xml.dom.minidom.parse(str(ROOT / "spss_ext/STATSIDE_ASK.xml")).getElementsByTagName("Parameter")}
    made = {p.getAttribute("syntax").split("=")[0] for p in dom.getElementsByTagName("Property") if "=" in p.getAttribute("syntax")}
    assert made == names
    assert b.properties().isascii()


def test_spss_side_runs_on_old_python():
    ast.parse((ROOT / "spss_ext/STATSIDE_ASK.py").read_text(encoding="utf-8"), feature_version=(3, 4))


def test_package_has_what_spss_needs(tmp_path):
    import io
    import zipfile
    z = zipfile.ZipFile(_build().package(tmp_path / "a.spe"))
    raw = z.read("META-INF/MANIFEST.MF")
    assert all(len(x) <= 72 for x in raw.split(b"\r\n"))
    info = dict(x.split(": ", 1) for x in raw.decode("utf-8").replace("\r\n ", "").strip().split("\r\n"))
    assert {info["Dialog-Specs"], info["Command-Specs"], info["Code-Files"]} <= set(z.namelist())
    assert "STATSIDE_ASK.xml" in zipfile.ZipFile(io.BytesIO(z.read(info["Dialog-Specs"]))).namelist()
