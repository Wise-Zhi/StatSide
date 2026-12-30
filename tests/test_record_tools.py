"""The SDK chooses from sealed SPSS output. A save tool has no arbitrary write path."""
import io
import json
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from statside import ai, interpretation, package
from statside.data import DataError
from statside import records, results
from test_desktop_harness_integrity import BATCH, FULL, PAIR
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


def seed(h):
    for q, steps, xml in (
        (FULL, BATCH, "../oms_scope/pairs_all"),
        ("全样本焦虑和社会支持的 Spearman 相关", dict(mode="all", steps=[PAIR | {"kind": "spearman"}]), "sav_correlationspearman"),
    ):
        offer = h.propose(q, steps)
        h.f.outputs = [xml]
        h.confirm(offer, allow=True)
    assert len(h.d.s.done) == 2
    return [r["record_ref"] for r in h.d.s.done.values()]


def paragraphs(body):
    with ZipFile(io.BytesIO(body)) as archive:
        tree = ET.fromstring(archive.read("word/document.xml"))
    return "\n".join("".join(p.itertext()) for p in tree.iter() if p.tag.endswith("}p"))


def preview(h, ids, kind="word", *, denied=False):
    def run(c):
        records, bad = c.call("list_results", {})
        assert not bad and [r["record_ref"] for r in records["records"]] == [
            r["record_ref"] for r in h.d.s.done.values()]
        for ref in ids:
            result, bad = c.call("read_result", {"record_ref": ref})
            assert not bad and result["steps"][0]["table"]["head"]
            assert "_oms" not in str(result) and "data.sav" not in str(result)
        out, bad = c.call("preview_report", {"ids": ids, "format": kind})
        assert bad == denied
        if not bad:
            assert out["waiting"] and not out["saved"]
        return ""
    h.turn("只导出指定的记录，保持顺序", run)


def approve(monkeypatch, h, *, fail=False):
    def run(desk, house, instructions, payload, *, proposal):
        data = json.loads(payload)
        assert desk is h.d
        assert [t["name"] for t in proposal.tools] == ["save_report"]
        assert "path" not in payload and "_oms" not in payload
        result, bad = proposal.call("save_report", {"preview_id": data["preview_id"]})
        assert not bad and result["recorded"] and not result["saved"]
        assert not list(h.d.folder().glob("*.docx"))
        if fail:
            raise ai.AIError("network")
        return "OK"
    monkeypatch.setattr(interpretation, "ask", run)
    ask(h.d, h.f, "1")


def test_one_step_in_a_multi_procedure_record(sav):
    from test_analysis_titles import completed
    from test_reword import oms
    s, _, setup = sav
    run = completed(sav, "english_2", "anova", "paired", "chisq", "regression")
    ref = run["record_ref"]
    selection = records.Selection((ref + "/2",), (run["_record_id"],))
    part, = selection.resolve(s, setup, replay=True)
    assert [x["method"] for x in part["steps"]] == ["paired"]
    assert part["digest"] and part["digest"] != run["digest"]
    assert all(x in run["digest"] for x in part["digest"])
    assert all("T-Test" in x for x in part["digest"])
    doc = paragraphs(s.report({"setup": setup}, selection=selection)[1])
    assert ref + "/2" in doc and "T-TEST" in doc and "REGRESSION" not in doc and "ONEWAY" not in doc
    assert len(run["steps"]) == 4 and not s.review_issue(run)


def test_single_use_save_channel():
    from statside.publication import Save
    for wrong in ("invalid", None):
        ticket = Save()
        if wrong:
            assert ticket.call("save_report", {"preview_id": wrong})[1]
        ok = {"preview_id": ticket.preview_id}
        assert ticket.call("save_report", ok)[1] == bool(wrong)
        assert ticket.call("save_report", ok)[1]
        assert ticket.failed


def test_one_record_controls_check_and_syntax(typed):
    h = typed
    first, last = seed(h)
    ask(h.d, h.f, "/check " + first)
    assert first in h.f.text and "Pearson" in h.f.text
    ask(h.d, h.f, "/check")
    assert "Spearman" in h.f.text
    for view in ("check", "syntax", "details", "paper"):
        result, bad = h.send("看第一次的结果", "show_result", {"view": view, "record_ref": first})
        assert not bad and result["waiting"]
        assert first in h.f.text
    assert len(h.f.ran) == 2


def test_report_selected_not_every_record(typed, monkeypatch):
    h = typed
    first, last = seed(h)
    preview(h, [last])
    assert h.d.offer and not list(h.d.folder().glob("*.docx"))
    assert last in str(h.d.log[-1]) and first not in str(h.d.log[-1])
    assert "spearman" in str(h.d.log[-1]).casefold() and "焦虑" in str(h.d.log[-1])
    approve(monkeypatch, h)
    file, = h.d.folder().glob("*.docx")
    text = paragraphs(file.read_bytes())
    assert last in text and first not in text
    assert "Spearman" in text and "Pearson" not in text and "NONPAR CORR" in text
    assert len(h.f.ran) == 2


def test_reversed_explicit_order(typed, monkeypatch):
    h = typed
    a, b = seed(h)
    preview(h, [b, a])
    approve(monkeypatch, h)
    file, = h.d.folder().glob("*.docx")
    text = paragraphs(file.read_bytes())
    assert text.index(b) < text.index(a)
    assert text.index("NONPAR CORR") < text.index("CORRELATIONS")


def test_package_selection_is_identical_in_all_files(typed, monkeypatch):
    h = typed
    a, b = seed(h)
    preview(h, [b], "zip_with_word")
    shown = str(h.d.log[-1])
    assert "data.sav" in shown and "report.docx" in shown and b in shown and a not in shown
    assert not list(h.d.folder().glob("*.zip"))
    def check(session, text, want):
        assert "NONPAR CORR" in text and "CORRELATIONS" not in text
        assert want == list(h.d.s.done.values())[-1]["digest"]
        return True, "ok"
    monkeypatch.setattr(package, "_check", check)
    approve(monkeypatch, h)
    file, = h.d.folder().glob("*.zip")
    with ZipFile(file) as z:
        assert z.read("data.sav") == h.d.s.content
        for text in (z.read("results.txt").decode("utf-8-sig"), paragraphs(z.read("report.docx"))):
            assert b in text and a not in text and "Pearson" not in text
        assert "NONPAR CORR" in z.read("analysis.sps").decode("utf-8-sig")


@pytest.mark.parametrize("action", ["cancel", "stale", "changed", "network"])
def test_no_write_after_withdrawal_or_failure(typed, monkeypatch, action):
    h = typed
    a, b = seed(h)
    preview(h, [a])
    if action == "cancel":
        ask(h.d, h.f, str(len(h.d.offer)))
    else:
        if action == "stale":
            h.d.s._revision += 1
        elif action == "changed":
            next(iter(h.d.s.done.values()))["result"]["steps"][0]["lines"] = ["forged"]
        approve(monkeypatch, h, fail=action == "network")
    assert not list(h.d.folder().glob("*.docx"))
    assert not list(h.d.folder().glob("*.zip"))


@pytest.mark.parametrize("tool,args", [
    ("preview_report", {"ids": [], "format": "word"}),
    ("preview_report", {"ids": ["SS-00000000"], "format": "word"}),
    ("preview_report", {"ids": ["$a", "$a"], "format": "word"}),
    ("preview_report", {"ids": ["$a"], "format": "word"}),
    ("show_result", {"view": "check"}),
    ("show_result", {"view": "check", "record_ref": "not-a-record"}),
    ("read_result", {"record_ref": "$a", "step": 99}),
    ("read_result", {"record_ref": "$a", "step": True}),
])
def test_no_fallback_or_unread_selection(typed, tool, args):
    a, _ = seed(typed)
    args = json.loads(json.dumps(args).replace("$a", a))
    result, bad = typed.send("查看指定的结果", tool, args)
    assert bad and "error" in result
    assert not typed.d.offer and not list(typed.d.folder().glob("*.docx"))
