"""Test the entry point inside SPSS. Use SPSS dialogs and the Viewer for questions and answers without a sidebar."""

import ast
import importlib.util
import json
import subprocess
import sys
import xml.dom.minidom

import pytest

from conftest import ROOT, make_sample
from statside import ai, lang
from statside.data import DataError
from statside.inside import Inside

SAV = make_sample.HERE / "焦虑问卷_模拟.sav"
ASK = {"file": str(SAV), "question": "男生和女生的焦虑有差别吗", "confirm": False, "reversed": None}
OUT = ROOT / "tests/spss27/sav_ttest.xml"
ANSWER = json.dumps({"reply": "比较两组。", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]})


@pytest.fixture
def me(tmp_path, scripted_model):
    inside = Inside(tmp_path / "r.json", ai.Config())
    scripted_model(inside.s)
    return inside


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


def test_question_it_cannot_answer_is_said_plainly(me, monkeypatch):
    monkeypatch.setattr(ai, "_post", lambda *_: json.dumps({"reply": "暂不支持中介分析。", "steps": []}))
    out = me.ask(ASK | {"confirm": True, "question": "做个中介分析"})
    assert "syntax" not in out and "暂不支持中介分析" in out["parts"][0]["text"][0]


@pytest.mark.parametrize("language, hint", [("zh", "在线模型"), ("en", "online model")])
def test_no_model_cannot_return_syntax_or_read_an_old_table(me, language, hint):
    assert me.ask(ASK | {"confirm": True})["syntax"]
    me.s.config = ai.Config()
    before = lang.now
    try:
        lang.use(language)
        out = me.ask(ASK)
        text = " ".join(out["parts"][0]["text"])
        assert "syntax" not in out and hint in text and "STATSIDE_API_KEY" in text
        assert me.plan is None and me.s.analysis_hold
        with pytest.raises(DataError):
            me.read({"file": str(OUT)})
    finally:
        lang.use(before)


def test_failed_request_drops_inside_plan(me, monkeypatch):
    assert me.ask(ASK | {"confirm": True})["syntax"]

    def fail(*args):
        raise TimeoutError("test-key")

    monkeypatch.setattr(ai, "_post", fail)
    with pytest.raises(ai.AIError, match="^网络异常，未完成本次分析。请检查网络后重试。$"):
        me.ask(ASK)
    assert me.plan is None and me.s.analysis_hold
    with pytest.raises(DataError):
        me.read({"file": str(OUT)})


@pytest.mark.parametrize("field, value", [
    ("STATSIDE_API_URL", ""), ("STATSIDE_MODEL", ""), ("STATSIDE_API_URL", "https://localhost/v1"),
])
def test_invalid_environment_selection_does_not_contact_a_provider(tmp_path, monkeypatch, field, value):
    monkeypatch.setenv("STATSIDE_API_KEY", "test-key")
    monkeypatch.setenv("STATSIDE_API_URL", "https://test.invalid/v1")
    monkeypatch.setenv("STATSIDE_MODEL", "test-model")
    monkeypatch.setenv(field, value)
    monkeypatch.setattr(ai, "ask_model", lambda *_: pytest.fail("No usable model"))
    inside = Inside(tmp_path / "r.json")
    out = inside.ask(ASK | {"confirm": True})
    assert "syntax" not in out and "STATSIDE_API_KEY" in str(out)
    assert inside.s.analysis_hold and not inside.s.plans and inside.plan is None


def test_reopening_the_same_input_cannot_drop_a_pending_filter(me):
    blocked = me.ask(ASK | {"question": "只看女生，做相关", "confirm": True})
    assert "筛选" in str(blocked) and "syntax" not in blocked
    again = me.ask(ASK)
    assert "筛选" in str(again) and "syntax" not in again and me.plan is None
    assert "T-TEST" in me.ask(ASK | {"question": "用全样本，" + ASK["question"]})["syntax"]
    assert "t(" in str(me.read({"file": str(OUT)}))


@pytest.mark.parametrize("configured", [False, True])
def test_talks_line_by_line_like_spss_does(tmp_path, configured):
    env = {"STATSIDE_HOME": str(tmp_path), "STATSIDE_LANG": "zh", "SYSTEMROOT": "C:\\Windows", "PATH": "",
           "PYTHONPATH": str(ROOT / "src"), "TEMP": str(tmp_path), "TMP": str(tmp_path), "USERPROFILE": str(tmp_path)}
    args = ["-m", "statside.inside"]
    if configured:
        env["STATSIDE_API_KEY"] = "test-key"
        args = ["-c", f"from statside import ai, inside; ai._post = lambda *_: {ANSWER!r}; inside.main()"]
    with subprocess.Popen([sys.executable, "-s", "-B", "-X", "utf8", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8", env=env) as p:
        def say(d):
            p.stdin.write(json.dumps(d) + "\n")
            p.stdin.flush()
            return json.loads(p.stdout.readline())

        reply = say(ASK | {"op": "ask", "confirm": True})
        result = say({"op": "read", "file": str(OUT)})
        if configured:
            assert "T-TEST" in reply["syntax"] and result["parts"][0]["title"].startswith("答：")
        else:
            assert "syntax" not in reply and "STATSIDE_API_KEY" in str(reply)
            assert result["parts"][0]["title"] == "没有完成"
        assert say({"op": "read", "file": str(tmp_path / "没有.xml")})["parts"][0]["title"] == "没有完成"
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
