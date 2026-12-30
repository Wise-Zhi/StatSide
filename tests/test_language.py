"""Respond in the language the user types in."""

import io
import re
import subprocess
import sys
import zipfile

import pytest

from statside import ai, clean, desk, lang, plan
from test_desk import FakeSpss, NoWindow, ask, my_files  # noqa: F401
from export_fixture import approve_export, preview_tool
from typed_fixture import typed  # noqa: F401


@pytest.fixture(autouse=True)
def back_to_chinese():
    yield
    lang.use("zh")


@pytest.mark.parametrize("text, want", [
    ("男生和女生的焦虑有没有差别", "zh"), ("Do men and women differ in anxiety?", "en"), ("write the report", "en"), ("correct", "en"),
    ("anxiety 和 social support 有关系吗", "zh"), ("Is 焦虑 related to 社会支持?", "en"), ("写 Word 报告", "zh"),
    ("¿Hay diferencia entre hombres y mujeres?", "en"), ("男女で不安に差はありますか", "en"), ("성별에 따라 불안이 다른가요", "en"),
    ("yes", ""), ("ok", ""), ("2", ""), ("Q3 Q7", ""), ("/undo", ""), ("@调查问卷.docx", ""), ("C:\\论文\\data.xlsx", ""), ("@survey data.docx", "")])
def test_guess(text, want):
    assert lang.guess(text) == want


def test_system_ui_language_unless_told_otherwise(tmp_path):
    code = "from statside import lang; print(lang.now)"
    run = lambda: subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**__import__("os").environ, "STATSIDE_LANG": "", "STATSIDE_HOME": str(tmp_path)}).stdout.strip()
    assert run() == lang.system_language()
    lang.remember(tmp_path)
    assert run() == "zh"  # The previous exchange was in Chinese.


@pytest.mark.parametrize("code,expected", [(0x0804, "zh"), (0x0404, "zh"), (0x0c04, "zh"), (0x0409, "en"), (0x040c, "en")])
def test_first_start_uses_windows_display_language(tmp_path, monkeypatch, code, expected):
    monkeypatch.setattr(lang, "_windows_ui", lambda: code)
    assert lang._last(tmp_path) == expected
    pref = tmp_path / "language"
    pref.write_text("unknown", encoding="ascii")
    assert lang._last(tmp_path) == expected
    pref.write_text("en", encoding="ascii")
    assert lang._last(tmp_path) == "en"


@pytest.mark.parametrize("q", [
    "1", "2", "Q3_R Q7_R", "gender income", "a b", "age, gender, income", "anxiety_score social_support",
    "STATSIDE TERMINAL.", "FREQUENCIES VARIABLES=age income.", "T-TEST GROUPS=sex(1 2) /VARIABLES=anxiety.",
    "COMPUTE total = SUM(Q1 TO Q10).\nEXECUTE.", "/check", "show all.", "/resume 焦虑", "@问卷.docx",
    "https://localhost/path/to/docs", r"C:\实验数据\survey_data.xlsx", "n = 19, p < .05", "IBM SPSS Statistics",
])
def test_no_language_switch_for_technical_input(q):
    assert not lang.guess(q)


@pytest.mark.parametrize("q,expected", [
    ("用英文回答", "en"), ("请用中文回复。", "zh"), ("English please", "en"), ("reply in Chinese", "zh"),
    ("Is 焦虑 related to 社会支持?", "en"), ("用英文写报告", "en"), ("Show the score for 性别", "en"),
    ("我想看 anxiety 和 social support 的相关", "zh"), ("比较 anxiety in men and women 这两个组", "zh"),
    ("Which group scored higher?", "en"), ("show syntax", "en"), ("再帮我分析 Q1 到 Q7", "zh"),
])
def test_user_language_and_mixed_variable_names(q, expected):
    assert lang.guess(q) == expected


@pytest.fixture
def language_session(typed, monkeypatch):
    # The settings dialog switches the UI. A normal question goes to the Harness.
    monkeypatch.setattr(desk.connect, "ask_models", lambda house: [house.model])
    return typed


def switch(h, request):
    before = len(h.turns), len(h.f.ran), h.d.chat["id"]
    ask(h.d, h.f, "/model")
    assert h.d.guide
    ask(h.d, h.f, request)
    ask(h.d, h.f, "cancel")
    assert not h.d.guide and (len(h.turns), len(h.f.ran), h.d.chat["id"]) == before


def compare(h, question):
    before = len(h.f.ran)
    h.f.outputs = ["sav_ttest"]
    offer = h.propose(question, {"mode": "all", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]})
    h.confirm(offer, allow=True)
    assert len(h.f.ran) == before + 1 and "T-TEST" in h.f.ran[-1]
    return h.f.text


def test_one_chat_can_change_language_without_repeating_an_analysis(language_session):
    h = language_session
    d, f = h.d, h.f
    compare(h, "男生和女生的焦虑有差别吗")
    plans = list(d.chat["plans"])
    ref = d._recent_result()["record_ref"]
    switch(h, "用英文回答")
    assert lang.now == "en" and d.chat["plans"] == plans
    ask(d, f, "/check")
    assert "Check the last output" in d.log[-1][1] and "独立样本检验" in " ".join(d.log[-1][1])
    assert ref in str(d.log[-1]) and ".155" in str(d.log[-1])
    ask(d, f, "/paper")
    assert "did not differ significantly" in " ".join(d.log[-1][1])
    switch(h, "请用中文回复")
    ask(d, f, "/paper")
    assert "差异不显著" in " ".join(d.log[-1][1]) and len(f.ran) == 1
    assert d._recent_result()["record_ref"] == ref


def test_no_translation_of_user_labels_or_technical_commands(language_session):
    h = language_session
    d, f = h.d, h.f
    names = [x["name"] for x in d.setup["scales"]]
    switch(h, "English please")
    ask(d, f, "/help")
    assert "Esc to interrupt" in f.text and [x["name"] for x in d.setup["scales"]] == names
    assert not f.ran


def test_switches_both_ways(language_session):
    h = language_session
    d, f = h.d, h.f
    switch(h, "English please")
    out = compare(h, "Do 男 and 女 differ in 焦虑?")
    assert "t(321)" in out and desk.HINT == "  / commands" and "did not differ significantly" in " ".join(out.split())
    sentence = d._recent_result()["result"]["steps"][0]["lines"][0]
    assert "no clear difference" in desk.plain(sentence).lower()
    assert "did not differ significantly" in " ".join(ask(d, f, "/paper").split())
    assert plan.METHODS["ttest"].startswith("Independent") and ai.METHODS is plan.METHODS and clean.TITLES["dup"] == "Submitted twice"
    assert (d.home / "language").read_text() == "en"
    h.turn("ok", lambda _: "OK")
    assert lang.now == "en"
    switch(h, "请用中文回复")
    out = compare(h, "男生和女生的焦虑有没有差别")
    assert lang.now == "zh" and "差异不显著" in out and desk.HINT == "  / 命令"
    assert "没有明显差别" in desk.plain(d._recent_result()["result"]["steps"][0]["lines"][0])
    assert "/resume" in ask(d, f, "/help")
    assert len(f.ran) == 2


def test_report_is_in_one_language(language_session, monkeypatch):
    h = language_session
    d, f = h.d, h.f
    compare(h, "男生和女生的焦虑有差别吗")
    switch(h, "English please")
    h.turn("write the report", preview_tool("word"))
    assert d.asked and not d.mine() and len(f.ran) == 1
    approve_export(monkeypatch)
    ask(d, f, "1")
    assert len(f.ran) == 1  # Switching the report language must not rerun SPSS.
    file, = d.folder().glob("*analysis report.docx")
    text = re.sub(r"<[^>]+>", "", zipfile.ZipFile(io.BytesIO(file.read_bytes())).read("word/document.xml").decode())
    assert "did not differ significantly" in text and "差异不显著" not in text


def test_temporary_names_follow(language_session):
    h = language_session
    d, f = h.d, h.f
    for i, x in enumerate(d.setup["scales"], 1):
        x["name"] = f"量表{i}"
    switch(h, "English please")
    h.turn("show me the details", lambda _: "Which scale would you like to inspect?")
    assert [x["name"] for x in d.setup["scales"]] == ["量表1", "量表2"] and not d._score_offer
    question = "Use Scale 1 and Scale 2 as the labels and show me the details."
    labels = [{"id": x["id"], "name": f"Scale {i}", "reverse": x["reverse"]}
              for i, x in enumerate(d.setup["scales"], 1)]
    _, bad = h.send(question, "set_scales", {"scales": labels, "evidence": question})
    assert not bad and d._score_offer and [x["name"] for x in d.setup["scales"]] == ["量表1", "量表2"]
    ask(d, f, "Confirm scoring")
    assert [x["name"] for x in d.setup["scales"]] == ["Scale 1", "Scale 2"] and not f.ran


def test_a_chat_comes_back_in_its_language(language_session):
    h = language_session
    d, f = h.d, h.f
    switch(h, "English please")
    compare(h, "Do 男 and 女 differ in 焦虑?")
    lang.use("zh")
    f2 = FakeSpss(f.data["path"])
    d2 = desk.Desk(f2, d.home / "settings.json", ai.Config(), NoWindow())
    d2.tick(), d2.tick()
    assert "Continuing the last chat" in f2.text and lang.now == "en"
    assert d2.chat["id"] == d.chat["id"] and not f2.ran and not d2.s.done
