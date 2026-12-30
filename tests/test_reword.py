"""Language changes reread only OMS output from the current session. Handle recorded SPSS 27 output and Word reports in memory."""

import json
import weakref
import zlib
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest

from statside import ai, lang, plan, results, spss
from statside.data import DataError
from statside.server import Session
from test_report import W, grid, paragraphs, parts

REAL = Path(__file__).with_name("spss27")
PAIR = {"method": "paired", "targets": ["S1", "S2"]}
CORR = {"method": "correlation", "targets": ["S1", "S2", "age"]}


def forbidden(*args, **kwargs):
    pytest.fail("换语言不应执行分析、调用模型、访问网络或读写文件")


@pytest.fixture(autouse=True)
def local(monkeypatch):
    previous = lang.now
    lang.use("zh")
    monkeypatch.setattr(spss, "run", forbidden)
    monkeypatch.setattr(ai, "ask_model", forbidden)
    monkeypatch.setattr(ai, "ask_offline", forbidden, raising=False)
    monkeypatch.setattr("socket.create_connection", forbidden)
    yield
    lang.use(previous)


def oms(name):
    return (REAL / f"{name}.xml").read_bytes()


def run(s, setup, steps, *outputs, question="原问题"):
    s.link = {"name": "Demo", "cases": 326, "variables": 26}
    left = iter(outputs)
    # Deliberately return different output for the custom syntax trial. Only the actual run's batch may be used for rewriting.
    s.runner = lambda syntax, link: oms("sav_paired") if link.get("hidden") else next(left)
    ready = s.prepare(question, setup, deepcopy(steps), limit=99)
    got = s.run({"id": ready["id"], "setup": setup})
    s.runner = forbidden
    assert not list(left)
    return ready["id"], got


def test_round_trip_and_real_report(survey, monkeypatch):
    s, profile, setup = survey
    setup = deepcopy(setup)
    setup["scales"][0]["name"] = "量表1"
    sex = next(v["name"] for v in profile["variables"] if "性别" in v["label"])
    ext = Path(s.ds.filename).suffix[1:]
    xml = oms(f"{ext}_ttest").replace(b"</outputTree>", b"<!--private-oms-marker--></outputTree>")
    pid, got = run(s, setup, [{"method": "ttest", "group": sex, "targets": ["S1"]}], xml)
    assert set(got) == {"steps", "settings", "problems", "report"}
    assert "private-oms-marker" not in json.dumps([got, s.sent({"setup": setup})])
    original = deepcopy(s.done[pid])
    assert "独立样本检验" in got["steps"][0]["sources"]
    plans, first, link = deepcopy((s.plans, s.first, s.link))
    monkeypatch.setattr(s, "trial", forbidden)
    monkeypatch.setattr(s, "prepare", forbidden)
    for language in ("en", "zh", "en", "zh"):
        lang.use(language)
        setup["scales"][0]["name"] = lang.L("量表1", "Scale 1")
        expected_setup = deepcopy(setup)
        with monkeypatch.context() as guard:
            guard.setattr("builtins.open", forbidden)
            guard.setattr("io.open", forbidden)
            assert s.reword(setup) is True
        assert setup == expected_setup
        item = s.done[pid]
        step, = item["result"]["steps"]
        assert item["titles"] == [lang.L("独立样本 t 检验", "Independent-samples t test")]
        assert item["scoring"][0]["name"] == setup["scales"][0]["name"]
        assert step["sources"] == got["steps"][0]["sources"]
        assert [r[1:] for r in step["table"]["rows"]] == [r[1:] for r in got["steps"][0]["table"]["rows"]]
        assert lang.L("差异不显著", "did not differ significantly") in step["lines"][0]
        assert lang.L("第一行", "first row") in step["notes"][0]
        assert lang.L("量表1总分", "Scale 1 total score") in step["lines"][0]
        assert "p = .155" in step["lines"][0]
        for key in ("syntax", "head", "batches", "specs", "digest", "rules", "setup", "sample", "steps", "question"):
            assert item[key] == original[key]
        assert (s.plans, s.first, s.link) == (plans, first, link)
        if language == "zh":
            assert item["result"] == original["result"]

        name, body = s.report({"setup": setup})
        assert name.endswith(lang.L("分析报告.docx", "analysis report.docx"))
        text = "\n".join(paragraphs(body))
        assert item["titles"][0] in text and step["lines"][0] in text and step["notes"][0] in text
        assert lang.L("量表与计分", "Scales and Scoring") in text and "原问题" in text
        assert lang.L("did not differ significantly", "差异不显著") not in text
        with ZipFile(BytesIO(body)) as doc:
            for part in doc.namelist():
                content = doc.read(part)
                assert b"private-oms-marker" not in content and original["_oms"][0] not in content
        scoring, table = parts(body)["word/document.xml"].iter(W + "tbl")
        assert grid(scoring)[1][0] == setup["scales"][0]["name"]
        assert grid(table) == [step["table"]["head"], *step["table"]["rows"]]

    s.done.clear()
    assert s.reword(setup) is True and not s.done
    assert "_oms" not in s.plans[pid] and s.plans == plans


@pytest.mark.parametrize("unexpected_settings", [False, True])
def test_mixed_batches_preserve_verified_tables_and_reject_unexpected_settings(sav, unexpected_settings):
    s, _, setup = sav
    lang.use("en")
    steps = [
        {"method": "descriptives", "targets": ["gender", "age", "S1"]},
        {"method": "reliability", "targets": ["S1", "S2"]}, CORR,
        {"method": "correlation", "targets": ["S1", "S2"], "kind": "spearman"},
        {"method": "ttest", "group": "gender", "targets": ["S1", "S2"]},
        {"method": "syntax", "syntax": "T-TEST GROUPS=gender(1 2)\n  /VARIABLES=S1_score.",
         "outcome": "S1", "predictors": ["gender"], "title": "Custom test"},
        PAIR,
    ]
    extra = b"""<command command="Notes">
        <pivotTable subType="Warnings"><dimension><category text="Warning"><cell text="Original warning"/></category></dimension></pivotTable>
        <pivotTable subType="Notes"><dimension><category text="Weight"><cell text="wt"/></category></dimension></pivotTable>
        </command></outputTree>"""
    batches = [oms(n) for n in ("english_1", "sav_ttest", "sav_paired")]
    if unexpected_settings:
        batches = [b.replace(b"</outputTree>", extra) for b in batches]
        with pytest.raises(DataError):
            run(s, setup, steps, *batches)
        assert s.analysis_hold and not s.done
        return
    pid, got = run(s, setup, steps, *batches)
    assert len(steps) > plan.MAX_STEPS and all(t["lines"] or t.get("free") for t in got["steps"])
    before = deepcopy(s.done[pid])
    assert [zlib.decompress(b) for b in before["_oms"]] == batches
    assert before["digest"] == [d for xml in batches for d in results.digest(xml)]
    lang.use("zh")
    assert s.reword(setup) is True
    item = s.done[pid]
    assert item["titles"] == ["描述统计", "信度分析", "相关分析", "相关分析", "独立样本 t 检验", "Custom test", "配对样本 t 检验"]
    now = item["result"]
    assert not now["problems"] and not now["settings"]
    assert "Independent Samples Test" in now["steps"][4]["sources"]
    custom = now["steps"][5]
    assert "因变量" in custom["roles"][0] and "SPSS 算好了" in custom["verdict"]
    assert [t["title"] for t in custom["tables"]] == [t["title"] for t in got["steps"][5]["tables"]]
    assert "独立样本检验" in custom["text"] and "配对样本检验" not in custom["text"]
    assert "t(322)" in now["steps"][-1]["lines"][0]
    assert item["batches"] == before["batches"] and item["digest"] == before["digest"]
    lang.use("en")
    assert s.reword(setup) is True
    assert s.done[pid] == before


@pytest.mark.parametrize("content", [b"<chartTitle/>", b'<textBlock text="Output"><line>N = 326</line></textBlock>', b""])
def test_custom_output_without_tables_requires_actual_output(sav, content):
    s, _, setup = sav
    xml = b'<outputTree xmlns="http://www.ibm.com/software/analytics/spss/xml/oms">' + content + b"</outputTree>"
    pid, _ = run(s, setup, [{"method": "syntax", "syntax": "FREQUENCIES VARIABLES=gender."}], xml)
    before = deepcopy(s.done[pid])
    lang.use("en")
    assert s.reword(setup) is bool(content)
    if content:
        step = s.done[pid]["result"]["steps"][0]
        assert "SPSS has finished" in step["verdict"]
        assert step["charts"] or step["texts"] == ["N = 326"]
    else:
        assert s.done[pid] == before


def test_desk_can_switch_and_report_with_no_live_connection(sav, monkeypatch):
    from statside.desk import Desk

    s, _, setup = sav
    desk = Desk(forbidden, store=None, cfg=ai.Config(), window=object())
    desk.s, desk.key, desk.setup = s, ("", "Demo"), setup
    monkeypatch.setattr(lang, "remember", lambda home: None)
    setup["scales"][0]["name"] = "量表1"
    s.link = {"name": "Demo"}
    s.runner = lambda syntax, link: oms("sav_paired")
    ready, _ = desk.do("比较", [PAIR])
    s.link, s.runner = None, forbidden
    chat = deepcopy(desk.chat)
    for language in ("en", "zh"):
        desk.speak(language)
        desk.catch_up()
        line = s.done[ready["id"]]["result"]["steps"][0]["lines"][0]
        # The scale name supplied by the user remains in its original language.
        assert lang.L("量表1总分", "量表1 total score") in line
        assert setup["scales"][0]["name"] == "量表1"
        assert line in paragraphs(s.report({"setup": setup})[1])
        assert desk.chat == chat


def test_clearing_done_releases_the_only_cached_copy(sav, monkeypatch):
    s, _, setup = sav
    # bytes does not support weak references. Track the cache lifetime through a read-only view.
    compress = zlib.compress
    monkeypatch.setattr(zlib, "compress", lambda xml: memoryview(compress(xml)))
    pid, got = run(s, setup, [PAIR], oms("sav_paired"))
    cached = weakref.ref(s.done[pid]["_oms"][0])
    lang.use("en")
    assert s.reword(setup) and cached() is not None
    s.done.clear()
    assert cached() is None and s.plans[pid] and got["steps"]


def test_repeated_run_uses_only_the_last_output_and_new_data_starts_empty(sav):
    s, _, setup = sav
    pid, _ = run(s, setup, [PAIR], oms("sav_paired"))
    second, _ = run(s, setup, [CORR], oms("sav_correlation"))
    bad = oms("sav_paired").replace(b'number="-31.004062022626"', b'number="-28.25"')
    assert bad != oms("sav_paired")
    s.runner = lambda syntax, link: bad
    with pytest.raises(DataError):
        s.run({"id": pid})
    assert s.analysis_hold and list(s.done) == [pid, second]
    # A valid rerun can carry a new timestamp or other non-numeric XML.
    updated = oms("sav_paired").replace(b"</outputTree>", b"<!-- second run --></outputTree>")
    s.runner = lambda syntax, link: updated
    s.run({"id": pid})
    s.runner = forbidden
    lang.use("en")
    assert s.reword(setup) is True and list(s.done) == [second, pid]
    assert zlib.decompress(s.done[pid]["_oms"][0]) == updated != oms("sav_paired")
    assert "t(322) = −31.00" in s.done[pid]["result"]["steps"][0]["lines"][0]
    s.open("new.sav", s.content)
    assert not s.done and s.reword(setup) is True


def test_only_matching_runs_change_in_completion_order(sav):
    s, _, setup = sav
    assert Session().reword({}) is True
    other = setup | {"missing": [*setup["missing"], {"variable": "Q1", "value": 999}]}
    first, _ = run(s, setup, [PAIR], oms("sav_paired"), question="first")
    middle, _ = run(s, other, [PAIR], oms("sav_paired"), question="excluded")
    last, _ = run(s, setup, [CORR], oms("sav_correlation"), question="last")
    old = s.done[middle]
    old.pop("_oms")  # Missing output for another configuration should not block this language change.
    before = deepcopy(s.done)
    lang.use("en")
    assert s.reword({}) is True and s.done == before
    assert s.reword(setup) is True
    assert list(s.done) == [first, middle, last]
    assert s.done[middle] is old and old == before[middle]
    assert s._report_size(setup) == {"count": 2, "skipped": 1}
    assert [r["titles"] for r in s._included(setup)] == [["Paired-samples t test"], ["Correlation analysis"]]
    text = "\n".join(paragraphs(s.report({"setup": setup})[1]))
    assert text.index("Research question: first") < text.index("Research question: last")
    assert "Research question: excluded" not in text


@pytest.mark.parametrize("failure", ["missing", "corrupt", "truncated", "wrong", "swapped", "invalid", "unreadable", "partial"])
def test_cannot_rebuild_keeps_every_completed_run(sav, monkeypatch, failure):
    s, _, setup = sav
    run(s, setup, [CORR], oms("sav_correlation"))
    pid, _ = run(s, setup, [PAIR], oms("sav_paired"))
    item = s.done[pid]
    if failure == "missing":
        item.pop("_oms")
    elif failure == "corrupt":
        item["_oms"] = (b"broken",)
    elif failure == "truncated":
        item["_oms"] = ()
    elif failure == "wrong":
        # The statistical tables and values match, but the dataset in the notes and the execution log differ.
        assert results.digest(oms("xlsx_paired")) == item["digest"]
        item["_oms"] = (zlib.compress(oms("xlsx_paired")),)
    elif failure == "swapped":
        item["steps"][0]["targets"].reverse()  # Swapping two variables invalidates the original table even if the method and command count match.
    elif failure == "invalid":
        item["steps"][0]["targets"][0] = "NoSuchVariable"
    elif failure == "unreadable":
        read = results.read
        monkeypatch.setattr(results, "read", lambda xml, specs: read(b"<outputTree/>" if specs[0]["method"] == "paired" else xml, specs))
    else:
        read = results.read

        def partial(xml, specs):
            output = read(xml, specs)
            if specs[0]["method"] == "paired":
                output["steps"][0]["table"] = None
            return output

        monkeypatch.setattr(results, "read", partial)
    before = deepcopy(s.done)
    lang.use("en")
    assert s.reword(setup) is False
    assert list(s.done) == list(before) and s.done == before
