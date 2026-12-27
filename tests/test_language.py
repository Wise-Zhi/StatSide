"""Respond in the language the user types in."""

import io
import re
import subprocess
import sys
import zipfile

import pytest

from statside import ai, clean, desk, lang, plan
from test_desk import FakeSpss, NoWindow, SAV, ask, me, my_files  # noqa: F401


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


def test_one_chat_can_change_language_without_repeating_an_analysis(me):
    d, f = me
    f.outputs = ["sav_ttest"]
    ask(d, f, "对")
    ask(d, f, "男生和女生的焦虑有差别吗")
    plans = list(d.chat["plans"])
    ask(d, f, "用英文回答")
    assert lang.now == "en" and d.chat["plans"] == plans
    ask(d, f, "/check")
    assert "Check the last output" in d.log[-1][1] and "独立样本检验" in " ".join(d.log[-1][1])
    ask(d, f, "/paper")
    assert "did not differ significantly" in " ".join(d.log[-1][1])
    ask(d, f, "请用中文回复")
    ask(d, f, "/paper")
    assert "差异不显著" in " ".join(d.log[-1][1]) and len(f.ran) == 1


def test_no_translation_of_user_labels_or_technical_commands(me):
    d, f = me
    names = [x["name"] for x in d.setup["scales"]]
    ask(d, f, "English please")
    ask(d, f, "/help")
    assert "Esc to interrupt" in f.text and [x["name"] for x in d.setup["scales"]] == names
    assert not f.ran


def test_switches_both_ways(me):  # noqa: F811
    d, f = me
    f.outputs = ["sav_ttest", "sav_ttest"]
    out = ask(d, f, "Do 男 and 女 differ in 焦虑?")
    assert "t(321)" in out and desk.HINT == "  / commands" and "no clear difference" in " ".join(out.split()).lower()
    assert "did not differ significantly" in " ".join(ask(d, f, "/paper").split())
    assert plan.METHODS["ttest"].startswith("Independent") and ai.METHODS is plan.METHODS and clean.TITLES["dup"] == "Submitted twice"
    assert (d.home / "language").read_text() == "en"
    ask(d, f, "ok")
    assert lang.now == "en"  # Keep the current language if detection is inconclusive.
    out = ask(d, f, "男生和女生的焦虑有没有差别")
    assert lang.now == "zh" and "没有明显差别" in out and "  / 命令" in out


def test_report_is_in_one_language(me):  # noqa: F811
    d, f = me
    f.outputs = ["sav_ttest", "sav_ttest"]
    ask(d, f, "男生和女生的焦虑有差别吗")
    ask(d, f, "write the report")
    assert len(f.ran) == 1  # Switching the report language must not rerun SPSS.
    file = next(iter(__import__("pathlib").Path(f.data["path"]).parent.glob("*analysis report.docx")))
    text = re.sub(r"<[^>]+>", "", zipfile.ZipFile(io.BytesIO(file.read_bytes())).read("word/document.xml").decode())
    assert "did not differ significantly" in text and "差异不显著" not in text


def test_temporary_names_follow(me):  # noqa: F811
    d, f = me
    for i, x in enumerate(d.setup["scales"], 1):
        x["name"] = f"量表{i}"
    ask(d, f, "show me the details")
    assert [x["name"] for x in d.setup["scales"]] == ["Scale 1", "Scale 2"]


def test_a_chat_comes_back_in_its_language(me, tmp_path):  # noqa: F811
    d, f = me
    f.outputs = ["sav_ttest"]
    ask(d, f, "Do 男 and 女 differ in 焦虑?")
    lang.use("zh")
    f2 = FakeSpss(f.data["path"])
    d2 = desk.Desk(f2, tmp_path / "r.json", ai.Config(), NoWindow())
    d2.tick(), d2.tick()
    assert "Continuing the last chat" in f2.text and lang.now == "en"
