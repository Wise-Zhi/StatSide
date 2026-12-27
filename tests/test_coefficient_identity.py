"""Verify coefficient identity against original SPSS 27 OMS tables, independent of UI language."""

from copy import deepcopy
from io import BytesIO
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import pytest

from statside import lang, plan, results


REAL = Path(__file__).with_name("spss27")
COMMAND = {"pearson": "Correlations", "spearman": "Non Par Corr"}


def command(kind, language):
    file = "english_1" if language == "en" else "sav_correlation" + ("spearman" if kind == "spearman" else "")
    return ET.parse(REAL / f"{file}.xml").find(f".//{{*}}command[@command='{COMMAND[kind]}']")


@pytest.fixture(scope="module")
def specs():
    refs = [plan.Ref(k, k, k + "_score", True, [], []) for k in ("S1", "S2")]
    return {kind: {"method": "correlation", "refs": refs, "commands": 1, "kind": kind}
            for kind in (None, "pearson", "spearman", "unknown")}


def read(commands, *steps):
    root = ET.Element("outputTree")
    root.extend(commands)
    return results.read(ET.tostring(root, encoding="utf-8"), list(steps))["steps"]


def unverified(step):
    assert step["lines"] == [] and step["table"] is None
    assert lang.L("相关系数", "correlation coefficient") in step["verdict"]
    assert lang.L("核对", "check") in step["verdict"]
    assert "321" not in str(step) and "323" not in str(step)


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("requested", [None, "pearson", "spearman"])
def test_coefficient_identity(specs, language, requested, monkeypatch):
    monkeypatch.setattr(lang, "now", "en" if language == "zh" else "zh")
    genuine = requested or "pearson"
    other = "pearson" if genuine == "spearman" else "spearman"
    step, = read([command(genuine, language)], specs[requested])
    assert ("rs(321) = −.33" if genuine == "spearman" else "r(321) = −.34") in step["lines"][0]
    assert genuine.title() in step["table"]["note"]
    assert step["table"]["pair_counts"] == [["S1", "S2", 323]]
    stale, = read([command(other, language)], specs[requested])
    unverified(stale)


@pytest.mark.parametrize("kind", ["pearson", "spearman"])
@pytest.mark.parametrize("damage", ["missing command", "wrong command", "missing label", "unknown label",
                                    "duplicate table", "unknown request"])
def test_missing_or_conflicting_evidence(specs, kind, damage):
    c = command(kind, "en")
    pivot = c.find(".//{*}pivotTable[@subType='Correlations']")
    if damage == "missing command":
        del c.attrib["command"]
    elif damage == "wrong command":
        c.set("command", COMMAND["pearson" if kind == "spearman" else "spearman"])
    elif damage == "duplicate table":
        c.append(deepcopy(pivot))
    elif damage == "unknown request":
        kind = "unknown"
    else:
        label = "Pearson Correlation" if kind == "pearson" else "Spearman's rho"
        category = next(e for e in pivot.iter(results.NS + "category") if e.get("text") == label)
        category.set("text", "" if damage == "missing label" else "Kendall's Correlation")
    step, = read([c], specs[kind])
    unverified(step)


def test_nonparametric_heading_alone_does_not_identify_the_statistic(specs):
    c = command("spearman", "zh")
    c.find(".//{*}category[@text='相关系数']").set("text", "皮尔逊相关性")
    step, = read([c], specs["spearman"])
    unverified(step)


def test_do_not_borrow_a_later_matching_command(specs):
    for name in ("Correlations", "Unknown"):
        first = command("pearson", "zh")
        first.set("command", name)
        stale, genuine = read([first, command("spearman", "en")], specs["spearman"], specs["spearman"])
        unverified(stale)
        assert "rs(321)" in genuine["lines"][0]


@pytest.mark.parametrize("requested,stale,syntax", [
    ("spearman", "sav_correlation.xml", "NONPAR CORR"),
    ("pearson", "sav_correlationspearman.xml", "CORRELATIONS"),
])
def test_mismatch_reaches_report_as_warning_only(sav, requested, stale, syntax):
    session, _, setup = sav
    session.link = {"name": "demo"}

    def run(code, link):
        assert syntax in code
        return (REAL / stale).read_bytes()

    session.runner = run
    request = {"method": "correlation", "targets": ["S1", "S2"], "kind": requested}
    step, = session.run(session.prepare(requested.title(), setup, [request]))["steps"]
    unverified(step)
    with ZipFile(BytesIO(session.report({"setup": setup})[1])) as doc:
        body = "".join(ET.fromstring(doc.read("word/document.xml")).itertext())
    assert step["verdict"] in body
    assert all(value not in body for value in ("r(321)", "rs(321)", "p < .001"))
