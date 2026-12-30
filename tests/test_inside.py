"""Legacy session checks and the supported SPSS extension protocol."""

import ast
import json
import os
import runpy
import subprocess
import sys
import xml.dom.minidom
from types import SimpleNamespace

import pytest

from conftest import ROOT, make_sample
from statside import ai, lang
from statside.data import DataError
from statside.inside import Inside
from statside.worker import STATSIDE

SAV = make_sample.HERE / "焦虑问卷_模拟.sav"
ASK = {"file": str(SAV), "question": "男生和女生的焦虑有差别吗", "confirm": False, "reversed": None}
OUT = ROOT / "tests/spss27/sav_ttest.xml"


@pytest.fixture
def me(tmp_path, scripted_model):
    inside = Inside(tmp_path / "r.json", ai.Config())
    scripted_model(inside.s)
    return inside


def test_first_time_shows_the_setup_and_runs_nothing(me):
    out = me.ask(ASK)
    text = "\n".join(out["parts"][0]["text"])
    assert "syntax" not in out and out["parts"][0]["title"] == "先核对一下"
    assert "反向题：Q3（焦虑：我觉得心里平静）、Q7" in text
    assert "999" in text and "未应用" in text and "999 当作没有回答" not in text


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


@pytest.mark.parametrize("tag", ["only_q3", "en_ttest"])
def test_dialog_rejects_same_size_tables_with_other_scoring_or_labels(me, tag):
    me.ask(ASK | {"confirm": True})
    with pytest.raises(DataError):
        me.read({"file": str(ROOT / f"tests/oms_scope/{tag}.xml")})
    assert me.plan is None and me.s.analysis_hold
    with pytest.raises(DataError):
        me.read({"file": str(OUT)})


def test_dialog_never_reuses_an_old_or_modified_plan(me):
    me.ask(ASK | {"confirm": True})
    me.plan["syntax"] += "\n* Changed.\n"
    with pytest.raises(DataError):
        me.read({"file": str(OUT)})
    me.ask(ASK)
    out = me.read({"file": str(OUT)})
    assert "有效 323/326" in str(out)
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
def test_extension_never_opens_a_question_or_result_pipe(tmp_path, monkeypatch, configured):
    # A former dialog binding cannot authorize analysis, even with credentials and a saved result.
    env = {"PYTHONHOME": "spss", "PYTHONPATH": "spss", "STATSIDE_SIDEBAR": "1"}
    if configured:
        env["STATSIDE_API_KEY"] = "test-key"
    calls = []
    exe = tmp_path / "statside.exe"
    exe.touch()
    monkeypatch.setattr(STATSIDE, "EXE", str(exe))
    monkeypatch.setattr(STATSIDE, "os", SimpleNamespace(path=os.path, environ=env))
    monkeypatch.setattr(STATSIDE, "subprocess", SimpleNamespace(
        DEVNULL=subprocess.DEVNULL, Popen=lambda args, **kw: calls.append((args, kw))))
    STATSIDE.Run({"STATSIDE": [{"": []}], "ask": ASK | {"confirm": True}, "read": {"file": str(OUT)}})
    (args, options), = calls
    assert args == [str(exe), "--choose"]
    assert all(options[stream] == subprocess.DEVNULL for stream in ("stdin", "stdout", "stderr"))
    assert not {"PYTHONPATH", "PYTHONHOME"}.intersection(options["env"])
    assert not list(tmp_path.glob("*.sps")) and not list(tmp_path.glob("*.xml"))


def test_command_and_menu_agree():
    path = ROOT / "src/statside/worker/STATSIDE.xml"
    command = xml.dom.minidom.parse(str(path)).documentElement
    assert command.getAttribute("Name") == "STATSIDE"
    sub, = command.getElementsByTagName("Subcommand")
    assert sub.getAttribute("Name") == "" and sub.getAttribute("Occurrence") == "Optional"
    tokens = [(p.getAttribute("Name"), p.getAttribute("ParameterType"))
              for p in sub.getElementsByTagName("Parameter")]
    assert sorted(tokens) == [("EDITOR", "LeadingToken"), ("TERMINAL", "LeadingToken")]
    assert {(p.read_text("ascii").strip()) for p in (ROOT / "spss_menu").glob("*.sps")} == {
        "STATSIDE.", *(f"STATSIDE {name}." for name, _ in tokens)}


def test_spss_side_runs_on_old_python():
    ast.parse((ROOT / "src/statside/worker/STATSIDE.py").read_text(encoding="utf-8"), feature_version=(3, 4))


@pytest.mark.parametrize("stage", [False, True])
def test_retired_dialog_builder_cannot_create_an_installer(tmp_path, monkeypatch, stage):
    script = tmp_path / "build.py"
    script.write_bytes((ROOT / "spss_ext/build.py").read_bytes())
    tree = ast.parse(script.read_text("utf-8"))
    assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(tree))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(script)] + ([str(tmp_path / "stage")] if stage else []))
    with pytest.raises(SystemExit, match=r"STATSIDE\."):
        runpy.run_path(str(script), run_name="__main__")
    assert list(tmp_path.iterdir()) == [script]
