"""Word edits stay in memory until the model turn succeeds."""

import json
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from statside import agent, desk, interpretation, lang, report, word
from statside.data import DataError
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


def document(title):
    return report.build({"title": title, "rows": 326})


def test_equation_in_an_ordinary_document_does_not_define_a_report_region(tmp_path):
    path = tmp_path / "manual.docx"
    paragraph = report.para("Release 2 = revision")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(word.BODY, f'<w:document xmlns:w="urn:w"><w:body>{paragraph}</w:body></w:document>')
    original = path.read_bytes()
    draft, changes = word.prepare(path, [{"n": 1, "text": "Release 2 = update"}], set())
    assert changes == [("Release 2 = revision", "Release 2 = update")]
    assert word.read(path, body=draft) == [{"n": 1, "text": "Release 2 = update"}]
    assert path.read_bytes() == original


@pytest.mark.parametrize("finish", ["disconnect", "cancel", "approve"])
def test_live_draft_cannot_save_itself_or_reuse_the_export_grant(typed, monkeypatch, finish):
    from test_report_edit_guard import publish_report
    d, f = typed.d, typed.f
    path = publish_report(typed, monkeypatch)
    previous = path.read_bytes()
    undo = word.kept(path, d.home / "word")
    traced = []

    def revise(channel):
        initial, bad = channel.call("read_word", {})
        assert not bad
        n = initial["paragraphs"][0]["n"]
        for title in ("暂存标题", "正式标题"):
            receipt, bad = channel.call("edit_word", {"changes": [{"n": n, "text": title}]})
            assert not bad and receipt["staged"]
            view, bad = channel.call("read_word", {})
            assert not bad and view["paragraphs"][0]["text"] == title
            assert path.read_bytes() == previous and not undo.exists()
            traced.append(title)
        error, denied = channel.call("save_report", {"preview_id": "not-a-live-ticket"})
        assert denied and "error" in error and not undo.exists()
        traced.append("denied")
        if finish == "disconnect":
            raise TimeoutError("synthetic interruption")
        return "已经保存。"

    typed.turn("两处标题一起改", revise)
    assert traced == ["暂存标题", "正式标题", "denied"]
    assert not d.brain.live.box.edited and not d.brain.live.box._draft
    assert path.read_bytes() == previous and not undo.exists() and "已经保存。" not in f.text
    if finish == "disconnect":
        assert d.s.analysis_hold and not d.asked and not d.offer
    else:
        assert d.asked and all(title in str(d.log[-1]) for title in traced[:2])
        save = d.asked[0]
        ask(d, f, "1" if finish == "approve" else "2")
        save()
    if finish == "approve":
        assert word.read(path)[0]["text"] == "正式标题" and undo.read_bytes() == previous
        ask(d, f, "/undo word")
    else:
        assert not undo.exists() and not d._word_undo
    assert path.read_bytes() == previous and len(f.ran) == 1
    assert d.chat["report"]["sha"] == word.sha(path)


@pytest.mark.parametrize("change", ["reject", "wrong-id", "missing", "old-id", "source", "hold", "report", "provider"])
def test_only_the_current_editorial_review_can_authorize_a_save(typed, monkeypatch, change):
    from test_report_edit_guard import preview_title, publish_report
    d, f = typed.d, typed.f
    path = publish_report(typed, monkeypatch)
    reviews = []

    def review(owner, house, instructions, payload):
        request = json.loads(payload)
        assert owner is d and not d.listening and house == d._scope_provider()
        assert request["purpose"] == "report_edit"
        assert set(request["edits"]) == {"title"} and "r(321)" not in payload
        token = request["review_id"]
        reviews.append(token)
        if change == "old-id":
            return reviews[0]
        if change == "source":
            path.write_bytes(document("Separate edit"))
        elif change == "hold":
            d.s.hold_analysis()
        elif change == "report":
            d.chat.pop("report")
        elif change == "provider":
            d.brain_changed()
        return {"reject": "REJECT", "missing": "", "wrong-id": token + " extra"}.get(change, token)

    monkeypatch.setattr(interpretation, "ask", review)
    if change == "old-id":
        preview_title(typed, path, "先前版本")
        ask(d, f, "1")
        assert word.read(path)[0]["text"] == "先前版本"
    before, backup = path.read_bytes(), word.kept(path, d.home / "word")
    saved_undo = backup.read_bytes() if backup.exists() else None
    delayed = preview_title(typed, path, "新版本")
    assert len(reviews) == int(change == "old-id")
    ask(d, f, "1")
    delayed()
    assert len(reviews) == len(set(reviews)) == 1 + int(change == "old-id")
    if change == "source":
        assert word.read(path)[0]["text"] == "Separate edit"
    else:
        assert path.read_bytes() == before
    assert (backup.read_bytes() if backup.exists() else None) == saved_undo
    assert not d.asked and not d.offer and len(f.ran) == 1


@pytest.fixture
def editing(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    path = folder / "report.docx"
    verified = document("Original")
    path.write_bytes(verified)
    d = SimpleNamespace(home=tmp_path / "home", setup={}, data={"path": str(folder / "sample.sav")},
                        stage=lambda *_: None, folder=lambda: folder,
                        chat={"report": {"path": str(path), "sha": word.sha(path)}, "read": []})
    d.s = SimpleNamespace(hold_message=lambda: None, report=lambda context, *, selection: (path.name, verified))
    d._history_issue = lambda: None
    d._publication_source = lambda: (d.s, path)
    d._scope_provider = lambda: "fixture"
    d.halt = False
    d.brain = SimpleNamespace(review_answer=lambda owner, instructions, payload: json.loads(payload)["review_id"])
    d.mine = lambda: desk.Desk.mine(d)
    box = agent.Box(d)
    box.begin("Edit the report")
    previous = word.kept(path, d.home / "word")
    previous.parent.mkdir(parents=True)
    previous.write_bytes(document("Earlier"))
    before = lang.now
    lang.use("zh")
    yield box, path, previous
    lang.use(before)


def title(box, text):
    return box.edit_word([{"n": 1, "text": text}])


@pytest.mark.parametrize("when", ["stage", "commit"])
def test_report_without_a_session_cannot_use_the_file_as_its_own_evidence(editing, when):
    box, f, old = editing
    original, undo = f.read_bytes(), old.read_bytes()
    if when == "commit":
        assert title(box, "Preview")["staged"]
    box.desk.s = None
    with pytest.raises(DataError):
        if when == "stage":
            title(box, "Preview")
        else:
            box.commit_edits()
    assert not box.edited and not box._draft
    assert f.read_bytes() == original and old.read_bytes() == undo


def test_multiple_edits_share_one_in_memory_document_and_one_undo(editing):
    box, f, old = editing
    original, undo = f.read_bytes(), old.read_bytes()
    assert title(box, "Revised")["staged"]
    assert box.edited == [(f, [("Original", "Revised")])]
    box.edit_word([{"after": 1, "text": "Added"}], name=f.name)
    draft = box.read_word(name=f.name)["paragraphs"]
    assert [p["text"] for p in draft[:2]] == ["Revised", "Added"]
    box.edit_word([{"n": draft[1]["n"], "text": "Final"}])
    assert box.edited == [(f, [("Original", "Revised"), ("", "Added"), ("Added", "Final")])]
    assert f.read_bytes() == original and old.read_bytes() == undo
    assert word.sha(f) == box.desk.chat["report"]["sha"]
    assert list(f.parent.iterdir()) == [f] and list(old.parent.iterdir()) == [old]

    box.commit_edits()
    saved = f.read_bytes()
    assert [p["text"] for p in word.read(f)[:2]] == ["Revised", "Final"]
    assert word.sha(f) == box.desk.chat["report"]["sha"]
    assert old.read_bytes() == original
    box.commit_edits()
    box.discard_edits()
    assert f.read_bytes() == saved and old.read_bytes() == original
    assert word.restore(f, old.parent) and f.read_bytes() == original
    assert word.restore(f, old.parent) and f.read_bytes() == saved


@pytest.mark.parametrize("end", ["disconnect", "scope", "stop", "new_turn"])
def test_unfinished_turn_leaves_no_test_result_or_backup(editing, end):
    box, f, old = editing
    original, undo = f.read_bytes(), old.read_bytes()
    statistic = "t(321) = -1.43, p = .155"
    box.facts.append(statistic)
    # Even known statistics cannot be added to the report as author prose.
    with pytest.raises(DataError):
        box.edit_word([{"after": 1, "text": statistic}])
    assert not box.edited and ".155" not in str(box.read_word())
    note = "Unfinished author note"
    assert box.edit_word([{"after": 1, "text": note}])["staged"]
    assert note in str(box.read_word()) and note not in str(word.read(f))
    if end == "scope":
        box.scope_block = "blocked"
    elif end == "stop":
        box.off = True
    elif end == "new_turn":
        box.begin("Another question")
    else:
        box.discard_edits()
    box.commit_edits()
    box.discard_edits()
    assert not box.edited and ".155" not in str(box.read_word())
    assert note not in str(box.read_word())
    assert f.read_bytes() == original and old.read_bytes() == undo
    assert box.desk.chat["report"]["sha"] == word.sha(f)


@pytest.mark.parametrize("change", ["written", "checksum", "replaced", "removed", "metadata", "report", "before_lock"])
def test_commit_refuses_stale_source_and_keeps_previous_undo(editing, monkeypatch, change):
    box, f, old = editing
    original, undo = f.read_bytes(), old.read_bytes()
    new = document("User edit")
    title(box, "Model edit")
    if change == "written":
        f.write_bytes(new)
    elif change == "checksum":
        before = f.stat()
        new = original[:-1] + bytes([original[-1] ^ 1])
        f.write_bytes(new)
        os.utime(f, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert f.stat().st_mtime_ns == before.st_mtime_ns
    elif change == "replaced":
        other = f.with_name("other.docx")
        other.write_bytes(original)
        other.replace(f)
    elif change == "removed":
        f.unlink()
    elif change == "metadata":
        box.desk.chat["report"]["sha"] = "not-the-staged-version"
    elif change == "report":
        other = f.with_name("other.docx")
        other.write_bytes(original)
        box.desk.chat["report"]["path"] = str(other)
    else:
        exclusive = word._exclusive

        def concurrent_write(path, flags):
            assert old.read_bytes() == undo
            f.write_bytes(new)
            return exclusive(path, flags)

        monkeypatch.setattr(word, "_exclusive", concurrent_write)

    expected = box.desk.chat["report"].copy()
    with pytest.raises(DataError):
        box.commit_edits()
    box.commit_edits()
    assert not box.edited and old.read_bytes() == undo
    assert box.desk.chat["report"] == expected
    if change == "removed":
        assert not f.exists()
    else:
        assert f.read_bytes() == (new if change in ("written", "checksum", "before_lock") else original)
    if change == "report":
        assert other.read_bytes() == original
    assert list(old.parent.iterdir()) == [old]


@pytest.mark.parametrize("change", ["cleared", "inaccessible"])
def test_unavailable_report_at_commit_is_a_user_error(editing, change):
    box, f, old = editing
    original, undo = f.read_bytes(), old.read_bytes()
    title(box, "Draft")
    if change == "cleared":
        box.desk.chat["report"] = None
    else:
        def inaccessible():
            raise PermissionError("private details")
        box.desk.mine = inaccessible
    with pytest.raises(DataError) as caught:
        box.commit_edits()
    assert "private details" not in str(caught.value)
    assert not box.edited and f.read_bytes() == original and old.read_bytes() == undo


@pytest.mark.parametrize("failure,expected", [(OSError, DataError), (KeyboardInterrupt, KeyboardInterrupt)])
def test_failed_final_write_restores_both_original_and_previous_undo(editing, monkeypatch, failure, expected):
    box, f, old = editing
    original, undo = f.read_bytes(), old.read_bytes()
    title(box, "Draft")
    write = word._rewrite

    def partial(file, body):
        if body != original:
            file.write(body[:100])
            file.truncate()
            raise failure("synthetic write failure")
        write(file, body)

    monkeypatch.setattr(word, "_rewrite", partial)
    with pytest.raises(expected):
        box.commit_edits()
    assert not box.edited and f.read_bytes() == original and old.read_bytes() == undo
    assert box.desk.chat["report"]["sha"] == word.sha(f)
    assert list(old.parent.iterdir()) == [old]


def test_failed_undo_update_restores_the_document(editing, monkeypatch):
    box, f, old = editing
    original, undo = f.read_bytes(), old.read_bytes()
    title(box, "Draft")
    replace = Path.replace

    def locked(path, target):
        if target == old:
            raise PermissionError("synthetic locked backup")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(DataError):
        box.commit_edits()
    assert f.read_bytes() == original and old.read_bytes() == undo
    assert not box.edited and list(old.parent.iterdir()) == [old]


@pytest.mark.parametrize("language,hint", [("zh", "原文备份"), ("en", "original is backed up")])
def test_double_io_failure_preserves_recoverable_original(editing, monkeypatch, language, hint):
    box, f, old = editing
    lang.use(language)
    original, undo = f.read_bytes(), old.read_bytes()
    title(box, "Draft")

    def broken(file, body):
        file.truncate(12)
        raise OSError("synthetic disk error")

    monkeypatch.setattr(word, "_rewrite", broken)
    with pytest.raises(DataError, match=hint) as caught:
        box.commit_edits()
    recovery, = old.parent.glob("recovery-*.docx")
    assert str(recovery) in str(caught.value)
    assert recovery.read_bytes() == original and old.read_bytes() == undo
    assert not box.edited and list(f.parent.iterdir()) == [f]


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing modes")
def test_in_use_report_is_not_overwritten_or_retried_after_closing(editing):
    box, f, old = editing
    original, undo = f.read_bytes(), old.read_bytes()
    title(box, "Draft")
    with f.open("rb"), pytest.raises(DataError, match="Word"):
        box.commit_edits()
    box.commit_edits()
    assert not box.edited and f.read_bytes() == original and old.read_bytes() == undo
    assert list(old.parent.iterdir()) == [old]


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing modes")
def test_source_cannot_be_written_or_replaced_during_commit(editing, monkeypatch):
    box, f, old = editing
    original = f.read_bytes()
    title(box, "Final")
    write = word._rewrite
    other = f.with_name("other.docx")
    other.write_bytes(document("Other"))

    def concurrent(file, body):
        with pytest.raises(PermissionError):
            f.write_bytes(b"concurrent write")
        with pytest.raises(PermissionError):
            other.replace(f)
        write(file, body)

    monkeypatch.setattr(word, "_rewrite", concurrent)
    box.commit_edits()
    assert word.read(f)[0]["text"] == "Final" and old.read_bytes() == original


def test_staged_copy_still_checks_new_numbers_and_preserves_first_edit(editing):
    box, f, _ = editing
    title(box, "Valid")
    with pytest.raises(DataError, match="SPSS"):
        box.edit_word([{"n": 1, "text": "Invalid"}, {"after": 1, "text": "p = .98765"}])
    assert box.read_word()["paragraphs"][0]["text"] == "Valid"
    assert word.read(f)[0]["text"] == "Original"
    box.commit_edits()
    assert word.read(f)[0]["text"] == "Valid"


@pytest.mark.parametrize("external", [True, False])
def test_other_or_manually_edited_document_still_requires_consent(editing, external):
    box, f, old = editing
    target = f.with_name("paper.docx") if external else f
    target.write_bytes(document("User text"))
    before, undo = target.read_bytes(), old.read_bytes()
    box.begin(f"Edit @{target.name}")
    result = box.edit_word([{"n": 1, "text": "Proposed"}], name=target.name)
    assert "waiting" in result and not box.edited
    assert box.wants == ("read", target)
    assert target.read_bytes() == before and old.read_bytes() == undo
    box.begin(f"Edit @{target.name}")
    box.desk._read_access = word.snapshot(target)
    result = box.edit_word([{"n": 1, "text": "Proposed"}], name=target.name)
    assert "waiting" in result and not box.edited
    assert box.wants[:3] == ("edit", target, word.sha(target))
    assert word.read(target, body=box.wants[3])[0]["text"] == "Proposed"
    box.commit_edits()
    assert target.read_bytes() == before and old.read_bytes() == undo
    box.discard_edits()
    assert box.wants is None
