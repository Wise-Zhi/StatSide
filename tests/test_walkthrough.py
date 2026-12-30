"""Replay the published examples with recorded output, without SPSS or an API key."""

import json
import shutil
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

import test_desk
from conftest import ROOT
from statside import ai, desk, lang
from test_desk import FakeSpss, NoWindow, ask, my_files  # noqa: F401


@pytest.fixture
def language(request):
    previous = lang.now
    lang.use(request.param)
    try:
        yield request.param
    finally:
        lang.use(previous)


@pytest.mark.parametrize("language", ["en", "zh"], indirect=True)
def test_question_to_word(language, tmp_path, monkeypatch):
    en = language == "en"
    source = ROOT / ("src/statside/sample/en/practice_data.sav" if en else "sample/焦虑问卷_模拟.sav")
    survey = tmp_path / source.name
    shutil.copyfile(source, survey)
    monkeypatch.setattr(test_desk, "SAV", survey)
    question = ("Compare anxiety by gender using Welch's t test, Female minus Male."
                if en else "比较焦虑总分，用 Welch 检验，女生减男生")
    readme = ROOT / ("README.md" if en else "README.zh-CN.md")
    assert question in readme.read_text(encoding="utf-8")

    bridge = FakeSpss(survey)
    # Fix only the generated, per-run reference in the reproducible example.
    monkeypatch.setattr("statside.server._reference", lambda: "SS-51DE0001")
    bridge.outputs = ["../oms_scope/en_ttest" if en else "sav_ttest"]
    # Exercise actual validation, test-row selection, group order and Word export with a fixed provider response.
    def model(cfg, messages, timeout):
        assert messages[-1]["content"] == question
        return json.dumps({"reply": "OK", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]})

    monkeypatch.setattr(ai, "_post", model)
    chat = desk.Desk(bridge, tmp_path / "session.json", ai.Config("fixture", "https://testing.invalid"), NoWindow())
    chat.tick()
    chat.tick()
    assert chat.s.config.ready and "Q3 Q7" in bridge.text
    ask(chat, bridge, "1")
    assert chat.sure and not bridge.ran

    answer = ask(chat, bridge, question)
    assert "1.438" in answer and ".151" in answer
    check = ask(chat, bridge, "/check")
    assert ("second row" if en else "第二行") in check
    assert all(value in check for value in ("175", "148", "319.663", "1.191"))
    syntax = ask(chat, bridge, "show the syntax" if en else "看语法")
    assert "T-TEST" in syntax
    assert ("SPSS uses group codes 1 minus 2" if en else "SPSS 命令按组码 1 减 2") in syntax
    ask(chat, bridge, "write the report" if en else "写报告")
    assert len(bridge.ran) == 1
    assert "GROUPS=gender(1 2)" in bridge.ran[0]

    with ZipFile(chat.mine()) as doc:
        root = ElementTree.fromstring(doc.read("word/document.xml"))
    body = " ".join("".join(root.itertext()).split())
    expected = ("Female − Male" if en else "女 − 男", "Welch", "t(319.663) = 1.438",
                "p = .151", "1.191", "[−0.438, 2.820]", "GROUPS=gender(1 2)")
    for value in expected:
        assert value in body
    assert "Q3_R = 6 - Q3" in body and "Q7_R = 6 - Q7" in body
    assert "SUM.10(" in body
    with ZipFile(ROOT / f"sample/welch-{language}.docx") as example:
        published = ElementTree.fromstring(example.read("word/document.xml"))
    assert " ".join("".join(published.itertext()).split()) == body
