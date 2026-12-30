"""Generated Word reports keep their verified results across staged edits."""

import io
import json
import zipfile
from types import SimpleNamespace

import pytest

from conftest import ROOT
from export_fixture import approve_export, only_result, preview_tool
from statside import agent, interpretation, report, scope_review, word
from statside.data import DataError
from test_desk import ask, me, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")


def publish_report(h, monkeypatch):
    """Complete a real proposal, independent review, preview and one authorized save."""
    d, f = h.d, h.f
    f.outputs = ["sav_correlation"]
    proposal = {"mode": "all", "steps": [{"method": "correlation", "targets": ["S1", "S2"]}]}
    h.confirm(h.propose("焦虑和社会支持的相关", proposal), allow=True)
    assert len(f.ran) == 1 and not d.mine()
    h.turn("请生成 Word 报告", preview_tool("word"))
    assert d.asked and not d.mine() and not list(d.folder().glob("*.docx"))
    with monkeypatch.context() as approve:
        approve_export(approve)
        ask(d, f, "1")
    path = d.mine()
    assert path and word.sha(path) == d.chat["report"]["sha"]
    assert tuple(d.chat["report"]["ids"]) == only_result(d).ids
    assert len(f.ran) == 1 and not d.asked and "r(321)" in str(word.read(path))
    original_review = interpretation.ask

    def approve_edit(owner, house, instructions, payload):
        request = json.loads(payload)
        if request.get("purpose") != "report_edit":
            return original_review(owner, house, instructions, payload)
        assert owner is d and d.listening is None and house == d._scope_provider()
        assert request["review_id"] not in {token for _, token in h.turns}
        return request["review_id"]

    monkeypatch.setattr(interpretation, "ask", approve_edit)
    return path


def preview_title(h, path, title, question="请修改报告标题"):
    d, f = h.d, h.f
    original = path.read_bytes()
    source = word.read(path)[0]

    def edit(channel):
        assert "save_report" not in {tool["name"] for tool in channel.tools}
        content, bad = channel.call("read_word", {})
        assert not bad and content["paragraphs"][0] == source
        changed, bad = channel.call("edit_word", {"changes": [{"n": source["n"], "text": title}]})
        assert not bad and changed["staged"] and path.read_bytes() == original
        draft, bad = channel.call("read_word", {})
        assert not bad and draft["paragraphs"][0]["text"] == title
        return "已经修改。"

    h.turn(question, edit)
    assert d.asked and title in str(d.log[-1]) and source["text"] in str(d.log[-1])
    assert path.read_bytes() == original and "已经修改。" not in f.text
    assert not d._read_access and not d.brain.live.box.edited
    return d.asked[0]


@pytest.mark.parametrize("interruption", ["cancel", "undo", "provider", "new-chat", "replace", "approve"])
def test_second_edit_needs_its_own_visible_confirmation(typed, monkeypatch, interruption):
    d, f = typed.d, typed.f
    path = publish_report(typed, monkeypatch)
    original = path.read_bytes()
    first = preview_title(typed, path, "第一次修订")
    ask(d, f, "1")
    first_version = path.read_bytes()
    assert word.read(path)[0]["text"] == "第一次修订" and first_version != original
    backup = word.kept(path, d.home / "word")
    assert backup.read_bytes() == original and d.chat["report"]["sha"] == word.sha(path)
    second = preview_title(typed, path, "第二次修订")
    first()
    assert d.asked[0] is second and path.read_bytes() == first_version
    if interruption == "approve":
        ask(d, f, "可以")
        assert word.read(path)[0]["text"] == "第二次修订" and backup.read_bytes() == first_version
        assert "r(321)" in str(word.read(path)) and d.chat["report"]["sha"] == word.sha(path)
        ask(d, f, "/undo word")
        assert path.read_bytes() == first_version and d.chat["report"]["sha"] == word.sha(path)
        ask(d, f, "/undo word")
        assert not d._word_undo
    elif interruption == "replace":
        newer = path.with_name("newer.docx")
        newer.write_bytes(first_version)
        newer.replace(path)
        ask(d, f, "1")
    elif interruption == "provider":
        d.brain_changed()
    else:
        ask(d, f, {"cancel": "2", "undo": "/undo", "new-chat": "/new"}[interruption])
    second()
    assert not d.asked and not d.pending and path.read_bytes() == first_version
    assert len(f.ran) == 1 and list(d.folder().glob("*.docx")) == [path]
    if interruption != "approve":
        assert backup.read_bytes() == original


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
    d.brain = SimpleNamespace(review_answer=lambda owner, instructions, payload: json.loads(payload)["review_id"])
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


@pytest.mark.parametrize("style", ["Heading1", "Syntax"])
def test_report_structure_protects_unrecognised_wording_even_without_numbers(generated, style):
    box, path = generated
    parts = word._split(word._open(path)[0])
    n = next(i for i, p in enumerate(parts, 1) if p["style"] == style)
    before = path.read_bytes()
    with pytest.raises(DataError):
        box.edit_word([{"n": n, "text": "A different method and conclusion"}])
    assert not box.edited and path.read_bytes() == before


def test_hidden_syntax_cannot_grow_a_new_command_without_digits(generated):
    box, path = generated
    parts = word._split(word._open(path)[0])
    n = next(i for i, p in enumerate(parts, 1) if p["style"] == "Syntax")
    with pytest.raises(DataError):
        box.edit_word([{"after": n, "text": "FREQUENCIES gender."}])
    assert not box.edited


def test_read_word_describes_editable_slots_and_insertions_do_not_inherit_titles(generated):
    box, path = generated
    rows = box.read_word()["paragraphs"]
    assert rows[0]["style"] == "Title" and not rows[0].get("fixed")
    assert all(p["fixed"] for p in rows if p.get("style") in {"Heading1", "Heading2", "Question"})
    assert next(p for p in rows if "r(146)" in p["text"])["spacing_only"]
    box.edit_word([{"after": 1, "text": "Author note"}])
    box.commit_edits()
    box.begin("Revise the author note")
    note = box.read_word()["paragraphs"][1]
    assert note["style"] == "Normal" and not note.get("fixed") and not note.get("spacing_only")
    box.edit_word([{"n": note["n"], "text": "Final author note"}])
    box.commit_edits()
    assert word.read(path)[1]["text"] == "Final author note"
    assert [p["text"] for p in word.read(path)[2:]] == [p["text"] for p in rows[1:]]


@pytest.mark.parametrize("style", ["Heading1", "Question", "Syntax"])
def test_detached_report_keeps_structural_protection_without_inspecting_sentences(generated, style):
    box, path = generated
    other = path.with_name("Copy.docx")
    before = path.read_bytes()
    other.write_bytes(before)
    parts = word._split(word._open(other)[0])
    n = next(i for i, p in enumerate(parts, 1) if p["style"] == style)
    box.desk._read_access = word.snapshot(other)
    with pytest.raises(DataError):
        box.edit_word([{"n": n, "text": "Changed"}], name=other.name)
    assert not box.wants and not box.edited and other.read_bytes() == before
    assert box.edit_word([{"n": 1, "text": "Editorial title"}], name=other.name)["waiting"]
    assert box.wants[:2] == ("edit", other) and other.read_bytes() == before


@pytest.mark.parametrize("how", ["duplicate", "remove", "swap", "table", "heading", "hidden", "styles"])
def test_canonical_regions_are_ordered_and_bound_even_with_an_innocent_preview(generated, how):
    box, path = generated
    before = path.read_bytes()
    xml, files, _ = word._open(path)
    parts = word._split(xml)
    first, second = [p["xml"] for p in parts if "r(" in p["text"] and not p["table"]]
    if how == "duplicate":
        xml = xml.replace(first, first + first)
    elif how == "remove":
        xml = xml.replace(first, "")
    elif how == "swap":
        xml = xml.replace(first, "PLACEHOLDER").replace(second, first).replace("PLACEHOLDER", second)
    elif how == "table":
        cell = next(p for p in parts if p["table"] and p["text"])
        xml = xml.replace(cell["xml"], report.para("Changed table cell", cell["style"]), 1)
    elif how == "heading":
        heading = next(p for p in parts if p["style"] == "Heading2")
        xml = xml.replace(heading["xml"], report.para("Another method", "Heading2"), 1)
    elif how == "hidden":
        xml = xml.replace(first, first.replace("<w:r>", "<w:r><w:rPr><w:vanish/></w:rPr>", 1))
    else:
        files["word/styles.xml"] = files["word/styles.xml"].replace(b"<w:docDefaults>", b"<w:docDefaults><w:vanish/>")
    assert xml.encode() != files[word.BODY] or how == "styles"
    files[word.BODY] = xml.encode()
    damaged = io.BytesIO()
    with zipfile.ZipFile(damaged, "w") as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    # Even a matching file digest cannot substitute for the selected record's structure.
    path.write_bytes(damaged.getvalue())
    box.desk.chat["report"]["sha"] = word.sha(path)
    with pytest.raises(DataError):
        box.edit_word([{"n": 1, "text": "New title"}])
    assert path.read_bytes() == damaged.getvalue() != before and not box.edited
    assert not word.kept(path, box.desk.home / "word").exists()


@pytest.mark.parametrize("target", ["n", "after"])
@pytest.mark.parametrize("text", ["The study enrolled 326.", "已收回３２６份", "N 148", "零假设 2"])
def test_numbers_cannot_move_from_a_result_to_editable_text(generated, target, text):
    box, path = generated
    box.q = text
    with pytest.raises(DataError):
        box.edit_word([{target: 1, "text": text}])
    assert not box.edited and word.sha(path) == box.desk.chat["report"]["sha"]


@pytest.mark.parametrize("target", ["n", "after"])
@pytest.mark.parametrize("text", ["两组完全一样", "The intervention caused improvement", "由负相关改作正相关"])
def test_wording_is_reviewed_by_harness_before_writing_not_classified_by_local_keywords(generated, target, text):
    box, path = generated
    d = box.desk
    before, calls = path.read_bytes(), []

    def reject(owner, instructions, payload):
        calls.append(json.loads(payload))
        return "REJECT"

    d.brain.review_answer = reject
    assert box.edit_word([{target: 1, "text": text}])["staged"]
    assert not calls and path.read_bytes() == before
    with pytest.raises(DataError):
        box.commit_edits()
    request, = calls
    assert request["purpose"] == "report_edit" and request["user_message"] == box.q
    assert text in json.dumps(request, ensure_ascii=False)
    assert str(path) not in str(request) and "r(146)" not in str(request)
    assert path.read_bytes() == before and not word.kept(path, d.home / "word").exists()


def test_nonstatistical_title_is_not_rejected_because_it_contains_former_trigger_words(generated):
    box, path = generated
    text = "正相关与负相关的教学材料"
    box.q = "请把标题改成" + text
    box.edit_word([{"n": 1, "text": text}])
    box.commit_edits()
    assert word.read(path)[0]["text"] == text


def test_spacing_only_does_not_need_a_semantic_decision(generated):
    box, path = generated
    box.desk.brain.review_answer = lambda *_: pytest.fail("Formatting is a structural check")
    p = next(p for p in word.read(path) if "r(146)" in p["text"])
    compact = p["text"].replace(" = ", "=")
    box.edit_word([{"n": p["n"], "text": compact}])
    box.commit_edits()
    assert compact in [row["text"] for row in word.read(path)]


@pytest.mark.parametrize("tamper", ["preview", "body", "question", "missing-ids", "empty-ids"])
def test_a_preview_cannot_save_different_editable_text_or_retarget_records(generated, tamper):
    box, path = generated
    d = box.desk
    d.chat["report"]["ids"] = list(only_result(d).ids)
    before = path.read_bytes()
    box.edit_word([{"n": 1, "text": "Previewed"}])
    if tamper == "preview":
        box.edited[0][1][0] = ("Anything", "Else")
    elif tamper == "body":
        source, draft = box._draft
        altered, _ = word.prepare(path, [{"n": 1, "text": "Different"}], set(), body=draft)
        box._draft = source, altered
    elif tamper == "question":
        box.q = "Another request"
    elif tamper == "missing-ids":
        del d.chat["report"]["ids"]
    else:
        d.chat["report"]["ids"] = []
    d.brain.review_answer = lambda *_: pytest.fail("A mismatched preview should not reach review")
    with pytest.raises(DataError):
        box.commit_edits()
    assert not box.edited and not box._draft and before == path.read_bytes()
    assert not word.kept(path, d.home / "word").exists()


@pytest.mark.parametrize("change", [
    {"n": True, "text": "Wrong type"}, {"after": True, "text": "Wrong type"},
    {"n": 1, "after": 2, "text": "Ambiguous"}, {"n": 1, "delete": "false"},
    {"n": 1, "text": "Then delete", "delete": True}, {"n": 1, "text": ["Not text"]},
])
def test_invalid_edit_shape_cannot_change_the_draft(generated, change):
    box, path = generated
    box.edit_word([{"n": 1, "text": "Known title"}])
    before = box._draft
    with pytest.raises(DataError):
        box.edit_word([change])
    assert box._draft == before and word.sha(path) == box.desk.chat["report"]["sha"]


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
    assert box.wants == ("read", target) and target.read_bytes() == body
    box.begin(f"Edit @{target.name}")
    box.desk._read_access = word.snapshot(target)
    assert "waiting" in box.edit_word([{"n": 1, "text": "My new title"}], name=target.name)
    assert box.wants[:3] == ("edit", target, word.sha(target))
    assert target.read_bytes() == body and not box.edited
