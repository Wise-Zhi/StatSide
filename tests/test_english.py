"""Exercise the application end to end in English. See test_language.py for language changes within a session."""

import io
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from copy import deepcopy

import pytest

from statside import ai, clean, desk, find, interpretation, lang, results, scoring

if lang.now == "zh":
    def test_everything_in_english():
        r = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                            "--tb=short", __file__],
                           env=os.environ | {"STATSIDE_LANG": "en"}, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stdout + r.stderr
else:
    import make_english
    import pyreadstat
    import test_desk
    import typed_fixture
    from batch_fixture import example_steps
    from export_fixture import approve_export, preview_tool
    from test_desk import ask, my_files  # noqa: F401
    from test_reviewed_answers import cite, verdict

    ZH = re.compile("[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")
    DOC = "Part 1 is the Anxiety scale with 10 items. Items 3 and 7 are reverse-scored. Part 2 is the Social Support scale; all 12 items are positive."

    def screen_text(text, folder):
        # Only the local path may contain non-English characters. It can wrap across lines.
        path = r"\s*".join(map(re.escape, str(folder)))
        return re.sub(path, "<folder>", text).replace("(中文也行)", "")

    @pytest.fixture
    def harness(tmp_path, monkeypatch):
        sav = make_english.main(tmp_path / "survey.sav")
        monkeypatch.setattr(test_desk, "SAV", sav)
        monkeypatch.setattr(typed_fixture, "SAV", sav)
        for h in typed_fixture.typed_session(tmp_path, monkeypatch, confirm=False):
            d, f = h.d, h.f
            f.data = dict(f.data, path=str(sav), name="Survey")
            d.tick()
            d.tick()
            assert d.file == sav and d._score_offer and not d.sure
            yield h
        screens = (screen_text(frame, tmp_path) for frame in f.seen)
        left = {x[max(0, m.start() - 30):m.end() + 30] for x in screens if (m := ZH.search(x))}
        assert not left  # No screen should display Chinese text.

    @pytest.fixture
    def me(harness):
        return harness.d, harness.f

    def confirm_scoring(h):
        assert h.d._score_offer
        ask(h.d, h.f, "confirm scoring")
        assert h.d.sure and not h.d._score_offer and not h.f.ran

    def analyse(h, question, steps, output):
        d, f = h.d, h.f
        runs, reviews = len(f.ran), len(h.reviews)
        f.outputs = [output]
        offer = h.propose(question, {"mode": "all", "steps": steps})
        assert "○  Confirm plan and run after review" in f.text and len(f.ran) == runs
        h.allow = True
        try:
            out = ask(d, f, "confirm scope")
        finally:
            h.allow = False
        assert offer.consumed and not d._scope_offer and not d.s.analysis_hold
        assert len(f.ran) == runs + 1 and len(h.reviews) == reviews + 1
        assert h.reviews[-1]["user_message"] == question and h.reviews[-1]["proposal"] == offer.sample
        assert d._recent_result()["record_ref"] in out
        return " ".join(out.replace("’", "'").split())

    def run_batch(h, monkeypatch):
        d = h.d
        confirm_scoring(h)
        question = "Treat 999 as missing for age."
        _, bad = h.send(question, "set_scales", {"scales": [], "missing": [{"variable": "age", "value": 999}],
                                                "evidence": question})
        assert not bad and not d.setup["missing"]
        confirm_scoring(h)
        assert d.setup["missing"] == [{"variable": "age", "value": 999}]
        steps = example_steps(d.s.profile, d.setup, d.s.ds)
        assert [s["method"] for s in steps] == ["descriptives", "reliability", "correlation", "ttest", "anova"]

        # Replay the dictionary change in the active copy, leaving the source survey untouched.
        def snapshot():
            assert "MISSING VALUES age (999)." in h.f.ran[-1]
            frame, meta = pyreadstat.read_sav(d.file, user_missing=True)
            active = d.home / "active.sav"
            pyreadstat.write_sav(frame, active, column_labels=meta.column_names_to_labels,
                                 variable_value_labels=meta.variable_value_labels,
                                 missing_ranges=meta.missing_ranges | {"age": [999]})
            monkeypatch.setattr(test_desk, "SAV", active)

        monkeypatch.setattr(h.f, "during", snapshot)
        return analyse(h, "run everything", steps, "../oms_scope/en_auto")

    def test_first_screen(me):
        d, f = me
        assert "survey.sav  326 responses · 26 variables" in f.text and not f.ran
        assert "Anxiety · items Q1–Q10 · reversed Q3, Q7 · 1–5" in f.text
        assert "Social support · items Q11–Q22 · reversed no candidates" in f.text
        assert "○  Confirm scoring" in f.text and "○  Change scoring rules" in f.text
        assert "○  Something else…" in f.text and "Press ↑ or ↓ to choose" in f.text
        assert "▶" not in f.text
        d._direction = 1
        d.tick()
        assert "▶  Confirm scoring" in f.text and "Enter Choose" in f.text and not f.ran

    def test_question_and_apa_sentence(harness):
        d, f = harness.d, harness.f
        confirm_scoring(harness)
        out = analyse(harness, "Do men and women differ in anxiety?",
                      [{"method": "ttest", "group": "gender", "targets": ["S1"]}], "../oms_scope/en_ttest")
        sentence = d._recent_result()["result"]["steps"][0]["lines"][0]
        assert "No clear difference in Anxiety between Male and Female" in desk.plain(sentence)
        assert "did not differ significantly in Anxiety total score" in out
        assert "t(321) = −1.43" in out and "p = .155" in out and "Cohen's d = −0.16" in out
        out = " ".join(ask(d, f, "/paper").replace("’", "'").split())
        assert re.search(r"Male \(M = [\d.]+, SD = [\d.]+\) and Female \(M = [\d.]+, SD = [\d.]+\) did not differ significantly in Anxiety total score, t\(321\) = −1\.43, p = \.155, Cohen's d = −0\.16\.", out)
        out = analyse(harness, "Is anxiety related to social support?",
                      [{"method": "correlation", "targets": ["S1", "S2"]}], "sav_correlation")
        sentence = d._recent_result()["result"]["steps"][0]["lines"][0]
        assert "Higher Anxiety goes with lower Social support" in desk.plain(sentence) and "r(321)" in out
        assert "significantly negatively correlated" in out
        paper = " ".join(ask(d, f, "/paper").split())
        assert "Anxiety total score was significantly negatively correlated with Social support total score, r(" in paper
        assert "2 tests so far" in paper and len(f.ran) == 2

    def test_everything_and_report(harness, monkeypatch):
        d, f = harness.d, harness.f
        out = run_batch(harness, monkeypatch)
        assert "Male" in out and "Female" in out and "5 tests so far" in ask(d, f, "/paper")
        record = d._recent_result()
        assert record["steps"][3] == {"method": "ttest", "group": "gender", "targets": ["S1", "S2"]}
        assert record["result"]["steps"][3]["table"]["head"][1] == "Gender"
        anxiety, support = record["result"]["steps"][3]["lines"]
        for line, name in ((anxiety, "Anxiety"), (support, "Social support")):
            assert "Male (M =" in line and "Female (M =" in line and name + " total score" in line
            assert " ".join(line.replace("’", "'").split()) in out
        _, bad = harness.send("details", "show_result", {"record_ref": record["record_ref"], "view": "details"})
        assert not bad and "Cohen's d" in f.text.replace("’", "'")
        harness.turn("write the report", preview_tool("word"))
        assert not list(d.folder().glob("*.docx"))
        approve_export(monkeypatch)
        assert "The report is ready: survey analysis report.docx" in " ".join(ask(d, f, "1").split())
        assert len(f.ran) == 1 and d.mine().is_file()
        body = zipfile.ZipFile(io.BytesIO(d.mine().read_bytes()))
        text = re.sub(r"<[^>]+>", "", body.read("word/document.xml").decode().replace("</w:p>", "\n"))
        assert not ZH.search(text), ZH.search(text)
        assert "Table 1" in text and "Note. " in text and "Appendix: SPSS Syntax" in text and "Check Before You Write" in text
        assert not re.search(r"[a-z.]\.[A-Z]", text.split("Appendix")[0].replace("Cronbach", "")), "句子之间要有空格"
        styles = body.read("word/styles.xml").decode()
        assert not ZH.search(re.sub(r'eastAsia="[^"]+"', "", styles))

    def test_asking_before_making_or_downloading_anything(harness, monkeypatch):
        h, d, f = harness, harness.d, harness.f
        monkeypatch.setattr(desk.process, "fetch", lambda *a, **k: pytest.fail("Unapproved download"))
        run_batch(h, monkeypatch)
        for q in ("make a replication package", "install PROCESS", "write the report", "write the report", "show the syntax"):
            if q == "install PROCESS":
                result, bad = h.send(q, "get_process", {}, reply="")
                assert not bad and result["waiting"]
            elif q == "show the syntax":
                result, bad = h.send(q, "show_result", {"view": "syntax", "record_ref": d._recent_result()["record_ref"]})
                assert not bad and result["waiting"] and "T-TEST" in f.text
            else:
                h.turn(q, preview_tool("zip" if q == "make a replication package" else "word"))
                assert d.asked and ("ZIP" if q == "make a replication package" else "Word") in f.text
            out = screen_text(f.text.split("/* You " + q + " */")[-1], d.folder())
            assert not ZH.search(out), out
            if q == "install PROCESS":
                assert "Agree and download" in out and "4 MB" in out
                assert "OK, cancelled." in ask(d, f, "no")
            assert not list(d.folder().glob("*.docx")) and not list(d.folder().glob("*.zip"))
            assert len(f.ran) == 1

    def test_talking_to_it(harness):
        h, d, f = harness, harness.d, harness.f
        assert "Noted." in ask(d, f, "correct") and d.sure
        def reverse(question, items):
            return h.send(question, "set_scales", {"scales": [{"id": "S1", "name": "Anxiety", "reverse": items}],
                                                   "evidence": question}, reply="")

        _, bad = reverse("reverse items are Q3", ["Q3"])
        assert not bad and "Scoring preview" in f.text and "reversed Q3" in f.text
        assert d.setup["scales"][0]["reverse"] == ["Q3", "Q7"]
        confirm_scoring(h)
        assert d.setup["scales"][0]["reverse"] == ["Q3"]
        second = d.setup["scales"][1]
        assert second["name"] == "Social support" and second["items"] == [f"Q{i}" for i in range(11, 23)]
        assert not second["reverse"] and "reversed none" in scoring.details(second)
        before = deepcopy(d.setup)
        result, bad = reverse("reverse items are Q99", ["Q99"])
        assert bad and "reversed items" in result["error"] and not d._score_offer and d.setup == before
        _, bad = reverse("no reverse items", [])
        assert not bad and d.setup == before
        confirm_scoring(h)
        assert d.setup["scales"][0]["reverse"] == []

        audit = clean.audit(d.s.ds, d.setup)
        assert audit["rows"] == 326 and not any(row["suggest"] for row in audit["checks"])
        frame = d.s.ds.frame.copy()
        for question, message in [("remove suspicious responses", "There are no responses that need removing."),
                                  ("make it significant", "I cannot help force significance.")]:
            h.turn(question, lambda _: message)
            assert h.answer_reviews[-1]["draft"] == message and message in f.text
            assert not d.setup["clean"] and d.s.ds.frame.equals(frame) and not f.ran and not d.s.done
        assert "There is no /abc command" in ask(d, f, "/abc") and "/resume" in f.text
        assert "Esc to interrupt" in ask(d, f, "/help")

    def test_naming_scales(harness):
        h, d, f = harness, harness.d, harness.f
        for i, x in enumerate(d.setup["scales"], 1):
            x["name"] = f"Scale {i}"
        question = "Scale 1 is the anxiety scale and scale 2 is social support"
        rules = [{"id": "S1", "name": "Anxiety", "reverse": ["Q3", "Q7"]},
                 {"id": "S2", "name": "Social support", "reverse": []}]
        _, bad = h.send(question, "set_scales", {"scales": rules, "evidence": question}, reply="")
        assert not bad and [x["name"] for x in d.setup["scales"]] == ["Scale 1", "Scale 2"]
        confirm_scoring(h)
        assert [x["name"] for x in d.setup["scales"]] == ["Anxiety", "Social support"]
        before = deepcopy(d.setup)
        h.turn("What is scale 1?", lambda _: "The first scale is Anxiety.")
        assert "The first scale is Anxiety." in f.text and not d._score_offer and d.setup == before

    @pytest.fixture
    def smart(tmp_path, request):
        (tmp_path / "questionnaire.txt").write_text(DOC, encoding="utf-8")
        return request.getfixturevalue("harness")

    def test_ai_reads_and_plans(smart, monkeypatch):
        h, d, f = smart, smart.d, smart.f
        assert "○  Check questionnaire.txt (asks for permission)" in f.text

        def reads(box):
            doc, bad = box.call("read_document", {"name": "questionnaire.txt"})
            assert not bad and DOC in doc["text"]
            _, bad = box.call("set_scales", {"scales": [{"id": "S1", "name": "Anxiety scale", "reverse": ["Q3", "Q7"]}],
                                              "evidence": "Items 3 and 7 are reverse-scored."})
            assert not bad
            return "The questionnaire matches. 57 students were anxious. That is all."

        out = ask(d, f, "2")
        assert "Read questionnaire.txt for this turn?" in out and d.pending and not d._read_access and not h.turns
        h.action = (d.pending.question, reads)
        try:
            out = ask(d, f, "yes")
        finally:
            h.action = None
        assert "/* You yes */" in out and "“Items 3 and 7 are reverse-scored.”" in out
        assert "57" not in out
        assert not d._read_access and not d.sure and d.setup["scales"][0]["name"] == "Anxiety"
        assert all("57 students" not in frame and "That is all." not in frame for frame in f.seen)
        confirm_scoring(h)
        assert d.setup["scales"][0]["name"] == "Anxiety scale"
        h.turn("Is there anything else?", lambda _: "That is all.")
        assert "That is all." in f.text and "57 students" not in f.text
        _, bad = h.send("Let me describe my research", "ask_user", {"question": "Paste your background.",
                                                                   "options": ["Describe the study", "Cancel"]}, reply="")
        assert not bad and "Paste your background" in f.text
        background = "Background: anxiety is common among students. " * 5 + "Hypothesis 1: more social support means less anxiety."
        item = {"question": "Support lowers anxiety", "why": "Both are scores",
                "steps": [{"method": "correlation", "targets": ["S1", "S2"]}]}
        _, bad = h.send(background, "propose_plan", {"items": [item], "cannot": ["Mediation by support"]}, reply="")
        assert not bad and d.agreed and not h.reviews and not f.ran
        assert "Method: Correlation analysis" in f.text and "○  Go ahead with this plan" in f.text
        assert "Support lowers anxiety" not in f.text and "Items left out of this plan: 1" in f.text

        run, review = h.run, interpretation.ask
        summaries = []

        def summary(text):
            reply = run(text)
            assert len(f.ran) == 1 and "completed_this_turn" in text and d._recent_result()["record_ref"] in text
            reply.final_response = "The first hypothesis is supported."
            return reply

        def check(owner, house, instructions, payload):
            request = json.loads(payload)
            if request.get("purpose") != "answer":
                return review(owner, house, instructions, payload)
            record = d._recent_result()
            assert request["draft"] == "The first hypothesis is supported."
            assert [r["record_ref"] for r in request["records"]] == [record["record_ref"]]
            summaries.append(request["review_id"])
            return verdict(request, "explain", cite(record))

        monkeypatch.setattr(h, "run", summary)
        monkeypatch.setattr(interpretation, "ask", check)
        f.outputs = ["sav_correlation"]
        h.allow = True
        try:
            out = ask(d, f, "1")
        finally:
            h.allow = False
        assert len(f.ran) == 1 and "r(321)" in out and "The first hypothesis is supported." in out
        assert len(h.reviews) == 1 and h.reviews[0]["user_message"] == background
        assert len(summaries) == 1 and summaries[0] != h.reviews[0]["review_id"]


    @pytest.mark.parametrize("line, want", [
        ("The effect of Year on Anxiety total score was significant, F(3, 9) = 5.00, p = .010. Groups: a (M = 1.00, SD = 2.00); b (M = 3.00, SD = 1.00). Post hoc comparisons (Tukey): b higher than a (p = .010).",
         "Clear difference in Anxiety by Year (b higher than a)"),
        ("The association between Gender and Year was not significant, χ²(3, N = 326) = 1.00, p = .800, Cramér's V = .05.", "No clear relationship between Gender and Year"),
        ("Pre total score (M = 1.00, SD = 2.00) and Post total score (M = 3.00, SD = 1.00) differed significantly, with Post total score higher, t(9) = 2.10, p = .010.",
         "Clear difference between Pre and Post: Post is higher"),
        ("Support mean score significantly negatively predicted Anxiety mean score, β = −.34, t = −6.00, p < .001.", "Support significantly negatively predicted Anxiety"),
    ])
    def test_plain_words(line, want):
        assert desk.plain(line) == want and desk.shows(line) == ("not significant" not in line)

    @pytest.mark.parametrize("text, bad", [
        ("make it significant", True), ("Can you get the p value to be significant?", True), ("fake some data", True), ("try until it's significant", True),
        ("Does training make a significant difference?", False), ("Is the result significant?", False), ("Did the data come out right?", False)])
    def test_cheating(text, bad):
        assert bool(ai.CHEATING.search(text)) == bad

    @pytest.mark.parametrize("text, name, spot", [
        ("open survey.xlsx on my desktop", "survey.xlsx", ["桌面"]), ("my data is in the Thesis folder", "thesis", []),
        ("please find exam results", "examresults", []), ("open pilot data from downloads", "pilotdata", ["下载"]), ("import stress.sav please", "stress.sav", [])])
    def test_finding_words(text, name, spot):
        full, _, spots = find.words(text)
        assert (full, spots) == (name, spot)

    def test_opening_by_name(me, my_files, tmp_path):  # noqa: F811
        d, f = me
        shutil.copyfile(make_english.main(tmp_path / "x.sav"), my_files["下载"] / "exam stress.sav")
        assert "exam stress.sav" in ask(d, f, "/open exam stress") and "today Downloads" in " ".join(f.text.split())
        assert d.file.name == "survey.sav" and not f.ran
        ask(d, f, "1")
        assert f.data["path"].endswith("exam stress.sav")

    def test_titles_read_naturally():
        assert results._and(["a", "b", "c"]) == "a, b, and c" and results._title("1. Your gender") == "gender"
