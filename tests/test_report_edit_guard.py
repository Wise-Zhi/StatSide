"""Generated Word reports keep their verified results across staged edits."""

import pytest

from conftest import ROOT
from statside import agent, scope_review, word
from statside.data import DataError
from test_desk import me, my_files  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")


@pytest.fixture
def generated(me):
    d, _ = me
    question = "请把男生和女生分开，分别计算焦虑和社会支持的相关。"
    steps = scope_review.steps_for(scope_review.match(question, d.s.profile, d.setup))
    d.s.runner = lambda *_: (ROOT / "tests/oms_scope/selected_both.xml").read_bytes()
    d.s.run(d.s.prepare_confirmed(question, d.setup, steps))
    d.s.runner = lambda *_: pytest.fail("Word edits must not run an analysis")
    d.chat["plans"] = [[question, steps]]
    name, body = d.s.report({"setup": d.setup})
    path = d.folder() / name
    path.write_bytes(body)
    d.chat["report"] = {"path": str(path), "sha": word.sha(path)}
    box = agent.Box(d)
    box.begin("Edit this report")
    return box, path


@pytest.mark.parametrize("when", ["stage", "commit"])
@pytest.mark.parametrize("problem", ["held", "source", "history", "missing", "dataset"])
def test_recheck_the_analysis_before_staging_and_saving(generated, when, problem):
    box, path = generated
    d = box.desk
    before = path.read_bytes()
    title = [{"n": 1, "text": "New title"}]
    if when == "commit":
        assert box.edit_word(title)["staged"]
    if problem == "held":
        d.s.hold_analysis(sample=True)
    elif problem == "source":
        record, = d.s.done.values()
        record["_oms"] = ()
    elif problem == "history":
        d.chat["plans"][0][0] = "只看女生，焦虑和社会支持有关系吗？"
    elif problem == "dataset":
        d.chat["stamp"] = "another dataset"
    else:
        d.s.done.clear()
    with pytest.raises(DataError):
        if when == "stage":
            box.edit_word(title, name=path.name)
        else:
            box.commit_edits()
    box.commit_edits()
    assert not box.edited and box.wants is None
    assert path.read_bytes() == before and d.chat["report"]["sha"] == word.sha(path)
    assert not word.kept(path, d.home / "word").exists()


@pytest.mark.parametrize("target,old,new", [
    ("r(146)", "男", "女"),
    ("r(146)", "−", ""),
    ("r(146)", "负相关", "正相关"),
    ("r(146)", "p <", "p >"),
    ("r(146)", ".34", ".001"),
    ("148/151", "148", "175"),
    ("n = 148", "148", "151"),
    ("研究问题", "男生和女生", "女生和男生"),
    ("相关分析 · gender = 男", "男", "女"),
    ("共有 326", "326", "323"),
    ("148/151", None, None),
])
def test_locked_facts_cannot_be_relabelled_replaced_or_deleted(generated, target, old, new):
    box, path = generated
    before = path.read_bytes()
    box.edit_word([{"after": 1, "text": "Draft by the authors"}])
    draft = box.read_word()["paragraphs"]
    p = next(p for p in draft if target in p["text"])
    change = {"text": p["text"].replace(old, new)} if old else {"delete": True}
    box.q = "Please use 323 instead"
    with pytest.raises(DataError):
        box.edit_word([{"n": 1, "text": "Partial change"}, {"n": p["n"], **change}])
    assert path.read_bytes() == before and box.read_word()["paragraphs"] == draft


@pytest.mark.parametrize("target,text", [
    ("n", "r(146) = .34, p > .001"),
    ("after", "r(146) = .34, p > .001"),
    ("after", "有效样本量为 326 人。"),
    ("after", "The valid sample size was 326."),
])
def test_statistic_cannot_be_smuggled_into_title_or_prose(generated, target, text):
    box, path = generated
    box.q = "Use " + text
    with pytest.raises(DataError):
        box.edit_word([{target: 1, "text": text}])
    assert not box.edited and word.sha(path) == box.desk.chat["report"]["sha"]


def test_preserve_author_edits_and_statistical_spacing(generated):
    box, path = generated
    p = next(p for p in word.read(path) if "r(146)" in p["text"])
    box.edit_word([{"n": 1, "text": "University survey (Project β)"}, {"after": p["n"], "text": "Acknowledgments"},
                   {"n": p["n"], "text": p["text"].replace(" = ", "=")}])
    box.edit_word([{"n": p["n"] + 1, "text": "We thank the research team."}])
    box.commit_edits()
    text = [p["text"] for p in word.read(path)]
    assert text[0] == "University survey (Project β)" and "We thank the research team." in text
    assert p["text"].replace(" = ", "=") in text


def test_result_from_another_group_is_not_a_valid_replacement(generated):
    box, path = generated
    first, second = [p for p in word.read(path) if "r(" in p["text"]]
    with pytest.raises(DataError):
        box.edit_word([{"n": first["n"], "text": second["text"]}])
    assert not box.edited


def test_hidden_syntax_paragraphs_are_not_an_insertion_bypass(generated):
    box, path = generated
    parts = word._split(word._open(path)[0])
    n = next(i for i, p in enumerate(parts, 1) if p["style"] == "Syntax")
    with pytest.raises(DataError):
        box.edit_word([{"after": n, "text": "p > .001"}])
    assert not box.edited


def test_checked_results_must_also_match_the_existing_report(generated):
    box, path = generated
    d = box.desk
    d.s.done.clear()
    question = "焦虑和社会支持的相关"
    steps = [{"method": "correlation", "targets": ["S1", "S2"]}]
    d.s.runner = lambda *_: (ROOT / "tests/spss27/sav_correlation.xml").read_bytes()
    d.s.run(d.s.prepare(question, d.setup, steps))
    d.chat["plans"] = [[question, steps]]
    d.s.ensure_reportable(d.setup)
    with pytest.raises(DataError):
        box.edit_word([{"n": 1, "text": "Different analysis"}])
    assert not box.edited and word.sha(path) == d.chat["report"]["sha"]


@pytest.mark.parametrize("external", [False, True])
def test_held_analysis_does_not_bypass_or_block_consent(generated, external):
    box, path = generated
    box.desk.s.hold_analysis()
    target = path.with_name("other.docx") if external else path
    body, _ = word.prepare(path, [{"n": 1, "text": "My paper"}], set())
    target.write_bytes(body)
    box.begin(f"Edit @{target.name}")
    assert "waiting" in box.edit_word([{"n": 1, "text": "My new title"}], name=target.name)
    assert box.wants[:3] == ("edit", target, word.sha(target))
    assert target.read_bytes() == body and not box.edited
