"""Faults at the last step of a reviewed export must not publish an unintended file."""
import shutil
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from statside import word
from export_fixture import approve_export, preview_tool
from test_desk import ask, my_files  # noqa: F401
from test_incomplete_turn import run
from test_report_edit_guard import publish_report
from typed_fixture import typed  # noqa: F401


def test_overwrite_keeps_an_external_save_after_the_last_preview_check(typed, monkeypatch):
    d, f = typed.d, typed.f
    path = publish_report(typed, monkeypatch)
    typed.turn("覆盖之前的报告", preview_tool("word"))
    assert len(d.asked) == 3 and path.name in str(d.log[-1])
    title = word.read(path)[0]
    external, _ = word.prepare(path, [{"n": title["n"], "text": "另一个编辑器保存的标题"}], set())
    save = word.save
    writes = []

    def concurrent_save(target, body, backup, **kwargs):
        # A different editor saves the same report after Desk checks the preview hash.
        assert target == path and body != external
        path.write_bytes(external)
        writes.append(target)
        return save(target, body, backup, **kwargs)

    monkeypatch.setattr(word, "save", concurrent_save)
    approve_export(monkeypatch)
    ask(d, f, "2")
    assert writes == [path] and len(f.ran) == 1 and not d.asked
    assert word.sha(path) == word.digest(external)
    assert "报告更新好了" not in str(d.log[-1])


def test_interrupted_zip_copy_leaves_no_raw_dataset_in_export_folder(typed, monkeypatch):
    d, f = typed.d, typed.f
    run(typed)
    typed.turn("导出含报告的复现包", preview_tool("zip_with_word"))
    assert d.asked and "data.sav" in str(d.log[-1]) and not list(d.folder().glob("*.zip"))
    f.outputs = ["sav_ttest"]
    original = shutil.copyfileobj
    copies = []

    def disk_full(src, dst, *args, **kwargs):
        if not str(getattr(src, "name", "")).endswith(".zip"):
            return original(src, dst, *args, **kwargs)
        # Fail after the complete synthetic SAV entry, before the remaining files.
        data = src.read()
        with ZipFile(BytesIO(data)) as archive:
            assert archive.read("data.sav") == d.s.content
            end = archive.getinfo("analysis.sps").header_offset
        copies.append(Path(dst.name))
        dst.write(data[:end])
        raise OSError("simulated disk full")

    monkeypatch.setattr(shutil, "copyfileobj", disk_full)
    approve_export(monkeypatch)
    ask(d, f, "1")
    assert len(copies) == 1 and len(f.ran) == 2 and not d.asked
    assert "复现包做好了" not in str(d.log[-1])
    assert not copies[0].exists() and not list(d.folder().glob("*.zip"))


def test_lost_preview_turn_cannot_recover_an_old_record_by_id(typed):
    d, f = typed.d, typed.f
    ref = run(typed)["record_ref"]
    cmd = "/check " + ref
    ask(d, f, cmd)
    assert ref in str(d.log[-1]) and "t(321)" in str(d.log[-1])

    def interrupted(channel):
        preview_tool("zip_with_word")(channel)
        raise TimeoutError("private transport diagnostics")

    typed.turn("导出含报告的复现包", interrupted)
    assert d.s.analysis_hold and not d.asked and not d.offer
    assert "private transport diagnostics" not in str(d.log)
    for query in ("/check", cmd, "/paper"):
        ask(d, f, query)
        assert ref not in str(d.log[-1]) and "t(321)" not in str(d.log[-1])
    for tool, args in (("read_result", {"record_ref": ref}),
                       ("show_result", {"view": "syntax", "record_ref": ref}),
                       ("preview_report", {"ids": [ref], "format": "word"})):
        result, bad = typed.send("核对刚才的记录", tool, args)
        assert bad and "error" in result and "t(321)" not in str(result)
        assert not d.offer and not d.asked and d.s.analysis_hold
    assert len(f.ran) == 1 and not list(d.folder().glob("*.zip")) and not list(d.folder().glob("*.docx"))
