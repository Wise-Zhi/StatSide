"""Exercise the export review boundary with sealed results and a scripted veto."""

import json

from statside import sample_audit
from test_desk import ask, my_files  # noqa: F401
from test_desktop_harness_integrity import BATCH, FEMALE, FILTER, FULL
from test_reference_route import QUESTION, SAMPLE, chosen, use_simulated_oms
from typed_fixture import typed  # noqa: F401


def rejected_export(h, question):
    """Read and propose only the first result. The host must supply the other candidate."""
    d = h.d
    first, other = d.s.done.values()
    assert len(h.f.ran) == 2 and not d._history_issue()
    refs = [first["record_ref"], other["record_ref"]]

    def propose(channel):
        catalog, bad = channel.call("list_results", {})
        assert not bad and [r["record_ref"] for r in catalog["records"]] == refs
        read, bad = channel.call("read_result", {"record_ref": refs[0]})
        assert not bad and read["record_ref"] == refs[0]
        reply, bad = channel.call("preview_report", {"ids": refs[:1], "format": "word"})
        assert not bad and reply["waiting"] and not reply["saved"]
        return ""

    h.approve_selection = False
    h.turn(question, propose)
    request, = h.export_reviews
    assert request["user_message"] == question
    assert d.s.analysis_hold and not d.offer and not d.asked and not d.mine()
    assert not list(d.folder().glob("*.docx")) and not list(d.folder().glob("*.zip"))
    export = request["proposal"]["export"]
    assert export["format"] == "word" and export["ids"] == refs[:1]
    assert export["available_step_ids"] == [ref + "/1" for ref in refs]
    payload = json.dumps(request, ensure_ascii=False)
    for record in (first, other):
        for private in (str(d.file), d.file.as_posix(), record["question"], *record["commands"]):
            assert json.dumps(private, ensure_ascii=False)[1:-1] not in payload
    return export


def assert_candidates(export, runs):
    available = export["available_steps"]
    assert set(export) == {"format", "ids", "selected_steps", "available_step_ids", "available_steps"}
    assert export["selected_steps"] == available[:1]
    for entry, run in zip(available, runs, strict=True):
        step, = run["steps"]
        assert set(entry) == {"id", "step", "method", "title", "sample", "arguments"}
        assert entry["id"] == run["record_ref"] + "/1" and entry["step"] == 1
        assert entry["method"] == step["method"] and entry["title"] == run["titles"][0]
        assert entry["arguments"] == {k: v for k, v in step.items() if k != "method"}
        assert entry["sample"] and entry["sample"] == sample_audit.summary(run["result"]["steps"][0])


def test_review_distinguishes_locally_chosen_regression_references(typed, monkeypatch):
    h, d, f = typed, typed.d, typed.f
    use_simulated_oms(d, f, monkeypatch)
    for level in ("大一", "大三"):
        offer = h.propose(QUESTION, SAMPLE, "propose_scope")
        h.allow = True
        ask(d, f, "确认范围")
        assert offer.consumed and d._reference_choice and d.s.adjustment_pending
        ask(d, f, "参照组 " + level)
        h.allow = False
        run = next(reversed(d.s.done.values()))
        assert run["steps"] == chosen(level) and not d.s.review_issue(run)
        assert run["result"]["steps"][0]["table"]["reference"] == {"field": "grade", "level": level}

    export = rejected_export(h, "只把以大三为年级参照组的回归导出到 Word。")
    selected, = export["selected_steps"]
    assert selected["arguments"]["reference"] == {"field": "grade", "level": "大一"}
    assert_candidates(export, d.s.done.values())


def test_review_can_identify_omitted_pearson_sample(typed):
    for question, args, tool, output in (
        (FULL, BATCH, "propose_analysis", "pairs_all"),
        (FILTER, FEMALE, "propose_scope", "pairs_female"),
    ):
        offer = typed.propose(question, args, tool)
        typed.f.outputs = ["../oms_scope/" + output]
        typed.confirm(offer, allow=True)

    assert [r["result"]["steps"][0]["table"]["pair_counts"][0][-1]
            for r in typed.d.s.done.values()] == [323, 175]
    export = rejected_export(typed, "请把所有 Pearson 相关导出到 Word，包括全样本和女生子样本。")
    assert_candidates(export, typed.d.s.done.values())
    full, female = export["available_steps"]
    assert "323" in full["sample"] and "175" in female["sample"]
    assert "selection" not in full["arguments"]
    assert female["arguments"]["selection"]["levels"] == ["女"]
