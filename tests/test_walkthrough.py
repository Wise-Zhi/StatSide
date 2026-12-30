"""Replay the published examples with recorded output, without SPSS or an API key."""

import shutil
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

import test_desk
import typed_fixture
from conftest import ROOT
from statside import lang
from test_desk import FakeSpss, ask, my_files  # noqa: F401
from test_record_tools import approve


@pytest.fixture
def language(request):
    previous = lang.now
    lang.use(request.param)
    try:
        yield request.param
    finally:
        lang.use(previous)


@pytest.fixture
def walkthrough(language, tmp_path, my_files, monkeypatch):
    source = ROOT / ("src/statside/sample/en/practice_data.sav" if language == "en" else "sample/焦虑问卷_模拟.sav")
    survey = tmp_path / source.name
    shutil.copyfile(source, survey)
    # The report title uses the active filename. Keep the bridge and live snapshots on the same sample.
    monkeypatch.setattr(test_desk, "SAV", survey)
    monkeypatch.setattr(typed_fixture, "SAV", survey)
    monkeypatch.setattr(typed_fixture, "FakeSpss", lambda _: FakeSpss(survey))
    yield from typed_fixture.typed_session(tmp_path, monkeypatch, confirm=False)


@pytest.mark.parametrize("language", ["en", "zh"], indirect=True)
def test_question_to_word(language, walkthrough, monkeypatch):
    en = language == "en"
    h = walkthrough
    chat, bridge = h.d, h.f
    question = ("Compare anxiety by gender using Welch's t test, Female minus Male."
                if en else "比较焦虑总分，用 Welch 检验，女生减男生")
    readme = ROOT / ("README.md" if en else "README.zh-CN.md")
    assert question in readme.read_text(encoding="utf-8")

    # Fix only the generated, per-run reference in the reproducible example.
    ref = "SS-51DE0001"
    monkeypatch.setattr("statside.server._reference", lambda: ref)
    bridge.outputs = ["../oms_scope/en_ttest" if en else "sav_ttest"]
    assert chat.brain and chat._scope_provider() and "Q3, Q7" in bridge.text
    ask(chat, bridge, "1")
    assert chat.sure and not bridge.ran and not h.turns

    step = {"method": "ttest", "group": "gender", "targets": ["S1"], "row": "welch", "order": [2, 1]}
    offer = h.propose(question, {"mode": "all", "steps": [step]})
    assert offer.sample == {"mode": "all", "batch": [step]}
    confirm = "confirm scope" if en else "确认范围"
    direction = "Female − Male" if en else "女 − 男"
    assert direction in bridge.text and "Welch" in bridge.text and not bridge.ran
    assert confirm in "\n".join(chat.log[-1][1])
    assert ("Confirm plan and run after review" if en else "确认方案，复核后运行") in bridge.text
    h.allow = True
    try:
        ask(chat, bridge, confirm)
    finally:
        h.allow = False
    review, = h.reviews
    assert offer.consumed and not chat._scope_offer and not chat.s.analysis_hold
    assert (review["user_message"], review["proposal"]) == (question, offer.sample)
    assert len(h.turns) == len(bridge.ran) == 1 and not bridge.outputs

    answer = "\n".join(chat.log[-1][1])
    assert "1.438" in answer and ".151" in answer and ref in answer
    ask(chat, bridge, "/check")
    check = "\n".join(chat.log[-1][1])
    assert question in check and ref in check and len(h.turns) == 1
    assert ("second row" if en else "第二行") in check
    assert all(value in check for value in ("175", "148", "319.663", "1.191"))
    shown, bad = h.send("show the syntax" if en else "看语法", "show_result", {"view": "syntax", "record_ref": ref})
    assert not bad and shown["waiting"]
    syntax = "\n".join(chat.log[-1][1])
    assert "T-TEST" in syntax and ref in syntax
    assert ("SPSS uses group codes 1 minus 2" if en else "SPSS 命令按组码 1 减 2") in syntax

    def preview(channel):
        catalog, bad = channel.call("list_results", {})
        assert not bad and [r["record_ref"] for r in catalog["records"]] == [ref]
        result, bad = channel.call("read_result", {"record_ref": ref})
        assert not bad and result["record_ref"] == ref and result["steps"][0]["table"]
        receipt, bad = channel.call("preview_report", {"ids": [ref], "format": "word"})
        assert not bad and receipt["waiting"] and receipt["saved"] is False
        return "OK"

    request = "write the report" if en else "写报告"
    h.turn(request, preview)
    export_review, = h.export_reviews
    assert export_review["user_message"] == request and export_review["review_id"] != review["review_id"]
    manifest = export_review["proposal"]["export"]
    assert manifest["format"] == "word" and manifest["ids"] == [ref]
    selected, = manifest["selected_steps"]
    assert selected["id"] == f"{ref}/1" and selected["method"] == "ttest"
    assert selected["arguments"] == {k: v for k, v in step.items() if k != "method"}
    assert chat.asked and ref in str(chat.log[-1]) and not chat.mine() and not list(chat.folder().glob("*.docx"))
    with monkeypatch.context() as patch:
        approve(patch, h)
    assert not chat.asked and chat.chat["report"]["ids"] == [ref] and chat.mine()
    assert len(bridge.ran) == len(h.reviews) == len(h.export_reviews) == 1 and len(h.turns) == 3
    assert "GROUPS=gender(1 2)" in bridge.ran[0]

    with ZipFile(chat.mine()) as doc:
        root = ElementTree.fromstring(doc.read("word/document.xml"))
    body = " ".join("".join(root.itertext()).split())
    expected = (direction, "Welch", "t(319.663) = 1.438",
                "p = .151", "1.191", "[−0.438, 2.820]", "GROUPS=gender(1 2)")
    for value in expected:
        assert value in body
    assert "Q3_R = 6 - Q3" in body and "Q7_R = 6 - Q7" in body
    assert "SUM.10(" in body
    with ZipFile(ROOT / f"sample/welch-{language}.docx") as example:
        published = ElementTree.fromstring(example.read("word/document.xml"))
    assert " ".join("".join(published.itertext()).split()) == body
