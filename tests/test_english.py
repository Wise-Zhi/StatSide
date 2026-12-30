"""Exercise the application end to end in English. See test_language.py for language changes within a session."""

import io
import os
import re
import shutil
import subprocess
import sys
import zipfile

import pytest

from statside import agent, ai, desk, find, lang, results

if lang.now == "zh":
    def test_everything_in_english():
        r = subprocess.run([sys.executable, "-X", "utf8", "-m", "pytest", "-q", "-p", "no:cacheprovider", __file__],
                           env=os.environ | {"STATSIDE_LANG": "en"}, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stdout[-6000:]
else:
    import make_english
    import test_desk
    from test_agent import FakeAgent
    from test_desk import FakeSpss, NoWindow, ask, my_files  # noqa: F401

    ZH = re.compile("[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")
    DOC = "Part 1 is the Anxiety scale with 10 items. Items 3 and 7 are reverse-scored. Part 2 is the Social Support scale; all 12 items are positive."

    @pytest.fixture
    def me(tmp_path, monkeypatch, scripted_model):
        sav = make_english.main(tmp_path / "survey.sav")
        monkeypatch.setattr(test_desk, "SAV", sav)
        f = FakeSpss(sav)
        d = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow())
        scripted_model(d.s, lambda: d.setup)
        d.tick(), d.tick()
        yield d, f
        left = {x[max(0, m.start() - 30):m.end() + 30] for x in f.seen for m in [ZH.search(re.sub(r"next to your data:[^─]*|\(中文也行\)", "", x))] if m}
        assert not left  # No screen should display Chinese text.

    @pytest.fixture
    def smart(me, tmp_path):
        d, f = me
        (tmp_path / "questionnaire.txt").write_text(DOC, encoding="utf-8")
        d.brain = FakeAgent(d)
        d.fresh()
        d.say(*d.overview())
        d.draw()
        return d, f

    def test_first_screen(me):
        d, f = me
        assert "survey.sav  326 responses · 26 variables" in f.text and not f.ran
        assert "Anxiety · items Q1–Q10 · reversed Q3, Q7 · 1–5" in f.text
        assert "Social support · items Q11–Q22 · reversed no candidates" in f.text
        assert "○  Confirm scoring" in f.text and "○  Change scoring rules" in f.text
        assert "○  Something else…" in f.text and "Enter Choose" in f.text

    def test_question_and_apa_sentence(me):
        d, f = me
        f.outputs = ["../oms_scope/en_ttest", "sav_correlation"]
        out = " ".join(ask(d, f, "Do men and women differ in anxiety?").replace("’", "'").split())
        assert "No clear difference in Anxiety between Male and Female" in out
        assert "t(321) = −1.43" in out and "p = .155" in out and "Cohen's d = −0.16" in out
        out = " ".join(ask(d, f, "/paper").replace("’", "'").split())
        assert re.search(r"Male \(M = [\d.]+, SD = [\d.]+\) and Female \(M = [\d.]+, SD = [\d.]+\) did not differ significantly in Anxiety total score, t\(321\) = −1\.43, p = \.155, Cohen's d = −0\.16\.", out)
        out = " ".join(ask(d, f, "2").split()) if d.choices else " ".join(ask(d, f, "Is anxiety related to social support?").split())
        assert "Higher Anxiety goes with lower Social support" in out and "r(321)" in out
        assert "Anxiety total score was significantly negatively correlated with Social support total score, r(" in " ".join(ask(d, f, "/paper").split())
        assert "2 tests so far" in out

    def test_everything_and_report(me):
        d, f = me
        f.outputs = ["../oms_scope/en_auto"]
        out = ask(d, f, "run everything")
        assert "· Gender: Anxiety, Social support" in out and "5 tests so far" in out
        assert "Cohen's d" in ask(d, f, "details").replace("’", "'")
        assert "The report is ready: survey analysis report.docx" in " ".join(ask(d, f, "write the report").split())
        body = zipfile.ZipFile(io.BytesIO(d.mine().read_bytes()))
        text = re.sub(r"<[^>]+>", "", body.read("word/document.xml").decode().replace("</w:p>", "\n"))
        assert not ZH.search(text), ZH.search(text)
        assert "Table 1" in text and "Note. " in text and "Appendix: SPSS Syntax" in text and "Check Before You Write" in text
        assert not re.search(r"[a-z.]\.[A-Z]", text.split("Appendix")[0].replace("Cronbach", "")), "句子之间要有空格"
        styles = body.read("word/styles.xml").decode()
        assert not ZH.search(re.sub(r'eastAsia="[^"]+"', "", styles))

    def test_asking_before_making_or_downloading_anything(me):
        d, f = me
        ask(d, f, "run everything")
        for q in ("make a replication package", "install PROCESS", "write the report", "write the report", "show the syntax"):
            out = ask(d, f, q).split("▌ You " + q)[-1]
            out = re.sub(r"(It is next to your data:)(?:(?!\n\n)[\s\S])*", r"\1", out)  # Local directory names may contain Chinese characters.
            assert not ZH.search(out), out
            if q == "install PROCESS":
                assert "Agree and download" in out and "4 MB" in out
                assert "OK, cancelled." in ask(d, f, "no")

    def test_talking_to_it(me):
        d, f = me
        assert "Noted." in ask(d, f, "correct")
        assert re.search(r"Social support +Q11–Q22 +none reversed", ask(d, f, "reverse items are Q3"))
        assert d.setup["scales"][0]["reverse"] == ["Q3"]
        assert "is not in any scale" in ask(d, f, "reverse items are Q99")
        ask(d, f, "no reverse items")
        assert d.setup["scales"][0]["reverse"] == []
        assert "no responses that need removing" in ask(d, f, "remove suspicious responses")
        assert "cannot help force significance" in ask(d, f, "make it significant")
        assert "There is no /abc command" in ask(d, f, "/abc") and "/resume" in f.text
        assert "Esc to interrupt" in ask(d, f, "/help")

    def test_naming_scales(me):
        d, f = me
        for i, x in enumerate(d.setup["scales"], 1):
            x["name"] = f"Scale {i}"
        ask(d, f, "Scale 1 is the anxiety scale and scale 2 is social support")
        assert [x["name"] for x in d.setup["scales"]] == ["Anxiety", "Social support"]
        assert not d.rename("What is scale 1?")

    def test_ai_reads_and_plans(smart, tmp_path):
        d, f = smart
        assert "2  Check against questionnaire.txt" in f.text

        def reads(box):
            box.call("read_document", {"name": "questionnaire.txt"})
            box.call("set_scales", {"scales": [{"id": "S1", "name": "Anxiety scale", "reverse": ["Q3", "Q7"]}], "evidence": "Items 3 and 7 are reverse-scored."})
            return "The questionnaire matches. 57 students were anxious. That is all."
        d.brain.script = [reads]
        out = ask(d, f, "2")
        assert "▌ You yes" in out and "“Items 3 and 7 are reverse-scored.”" in out
        assert "57" not in out and "That is all." in out  # Remove only the sentence containing fabricated numbers.
        assert "Paste your background" in ask(d, f, "Let me describe my research")

        def plans(box):
            ids = [x["id"] for x in box.desk.setup["scales"]]
            box.call("propose_plan", {"items": [{"question": "Support lowers anxiety", "why": "Both are scores", "steps": [{"method": "correlation", "targets": ids}]}],
                                      "cannot": ["Mediation by support"]})
            return ""
        d.brain.script, f.outputs = [plans, lambda box: "The first hypothesis is supported."], ["sav_correlation"]
        out = ask(d, f, "Background: anxiety is common among students. " * 5 + "Hypothesis 1: more social support means less anxiety.")
        assert "Method: Correlation analysis" in out and "1  Go ahead with this plan" in out and not f.ran
        out = ask(d, f, "1")
        assert len(f.ran) == 1 and "The first hypothesis is supported." in out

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
        assert "exam stress.sav" in ask(d, f, "open exam stress") and "today Downloads" in " ".join(f.text.split())
        ask(d, f, "1")
        assert f.data["path"].endswith("exam stress.sav")

    def test_titles_read_naturally():
        assert results._and(["a", "b", "c"]) == "a, b, and c" and results._title("1. Your gender") == "gender"
