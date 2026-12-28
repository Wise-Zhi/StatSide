"""Check Word package delivery against recorded OMS output without starting SPSS."""

import io
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from statside import package, spss
from statside.data import DataError
from test_results import REAL, STEPS


@pytest.fixture
def correlation(sav, monkeypatch):
    s, _, setup = sav
    monkeypatch.setattr(spss, "home", lambda: None)
    xml = (REAL / "sav_correlation.xml").read_bytes()
    s.link = {"name": "Survey"}
    s.runner = lambda *_: xml
    s.run(s.prepare("Correlation", setup, [STEPS["correlation"]({"age": "age"})]))
    return s, setup, xml


def change_rerun(s, xml):
    # Change the raw coefficient in both cells while keeping the displayed -.342.
    changed = xml.replace(b'number="-0.34206331436655"', b'number="-0.3421"')
    assert changed != xml
    s.runner = lambda *_: changed


def test_changed_rerun_blocks_word_before_rendering_or_publishing(correlation, tmp_path):
    s, setup, xml = correlation
    prior = package.make(s, setup, tmp_path).file
    original = prior.read_bytes()
    change_rerun(s, xml)
    s.report = Mock(wraps=s.report)

    with pytest.raises(DataError, match="重跑.*不一样") as error:
        package.make(s, setup, tmp_path, word=True)

    assert "Word" in str(error.value)
    s.report.assert_not_called()
    assert list(tmp_path.iterdir()) == [prior]
    assert prior.read_bytes() == original


def test_changed_rerun_allows_separate_diagnostics_without_word(correlation, tmp_path):
    s, setup, xml = correlation
    change_rerun(s, xml)
    got = package.make(s, setup, tmp_path, word=False)

    assert got.same is False and "先别交出去" in got.said[0]
    with ZipFile(got.file) as archive:
        assert set(archive.namelist()) == {"data.sav", "analysis.sps", "results.txt", "README.txt"}
        assert got.said[0] in archive.read("README.txt").decode("utf-8-sig")


def test_matching_rerun_includes_valid_word_report(correlation, tmp_path):
    s, setup, _ = correlation
    got = package.make(s, setup, tmp_path, word=True)

    assert got.same is True
    with ZipFile(got.file) as archive, ZipFile(io.BytesIO(archive.read("report.docx"))) as report:
        assert report.testzip() is None
        assert "word/document.xml" in report.namelist()


def test_unknown_rerun_cannot_include_word(correlation, tmp_path, monkeypatch):
    s, setup, _ = correlation
    monkeypatch.setattr(package, "_check", lambda *_: (None, "Unknown result"))
    with pytest.raises(DataError, match="Unknown result"):
        package.make(s, setup, tmp_path, word=True)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("word", [False, True])
def test_invalid_record_blocks_both_packages_before_rerun(correlation, tmp_path, word):
    s, setup, _ = correlation
    next(iter(s.done.values()))["result"]["steps"][0]["lines"] = []
    s.runner = lambda *_: pytest.fail("Invalid results must not be rerun for export")

    with pytest.raises(DataError):
        package.make(s, setup, tmp_path, word=word)
    assert not list(tmp_path.iterdir())
