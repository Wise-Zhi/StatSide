"""Offline base R checks on the bundled simulated survey.

SPSS 27's archived Pearson tables supply matching case counts only. The
subgroup Welch and Spearman benchmarks below were computed independently on
the same synthetic SAV using scipy.stats.ttest_ind(equal_var=False) and
spearmanr, with complete scale totals. No SciPy or StatSide code runs here.
"""

import os
from pathlib import Path
import shutil
import subprocess
from xml.etree import ElementTree

import pyreadstat
import pytest


ROOT = Path(__file__).resolve().parents[1]
SAV = ROOT / "sample" / "焦虑问卷_模拟.sav"
SCRIPT = ROOT / "validation" / "r_reference.R"
COLUMNS = ["gender", "grade", *(f"Q{i}" for i in range(1, 23))]


def _rscript():
    if executable := shutil.which("Rscript"):
        return executable
    if os.name == "nt" and (program_files := os.environ.get("ProgramFiles")):
        root = Path(program_files) / "R"
        for installation in sorted(root.glob("R-*"), reverse=True):
            for binary in ("bin/Rscript.exe", "bin/x64/Rscript.exe"):
                candidate = installation / binary
                if candidate.is_file():
                    return str(candidate)
    if os.environ.get("STATSIDE_REQUIRE_R") == "1":
        pytest.fail("The reference job requires Rscript on PATH or under Program Files/R.")
    pytest.skip("Rscript not found on PATH or under Program Files/R. Install R to run the reference checks.")


def _spss_n(filename, label, column):
    # The first table in selected_grade.xml is grade 1. Use the S1 diagonal
    # for anxiety alone and the S1/S2 cell for complete female pairs.
    xml = ElementTree.parse(ROOT / "tests" / "oms_scope" / filename)
    table = xml.find(".//{*}pivotTable[@subType='Correlations']")
    assert table is not None
    cell, = table.findall(
        "./{*}dimension/{*}category[@varName='S1_score']"
        f"/{{*}}dimension/{{*}}category[@text='{label}']"
        f"/{{*}}dimension/{{*}}category[@varName='{column}']/{{*}}cell"
    )
    return int(cell.attrib["number"])


@pytest.fixture(scope="module")
def r_reference():
    executable = _rscript()
    frame, meta = pyreadstat.read_sav(SAV, usecols=COLUMNS, user_missing=True)
    assert list(frame) == COLUMNS and len(frame) == 326
    assert meta.variable_value_labels["gender"] == {1: "男", 2: "女"}
    assert meta.variable_value_labels["grade"][1] == "大一"
    assert not meta.missing_ranges  # Only system-missing values in these columns.
    result = subprocess.run(
        [executable, "--vanilla", SCRIPT.name],
        cwd=SCRIPT.parent,
        input=frame.to_csv(index=False, na_rep="NA", lineterminator="\n").encode("ascii"),
        capture_output=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    lines = result.stdout.decode("ascii").splitlines()
    values = {name: float(value) for name, value in (line.split("=") for line in lines)}
    assert len(values) == len(lines)
    return values


def test_freshman_anxiety_welch_female_minus_male(r_reference):
    r = r_reference
    assert (r["female_n"], r["male_n"]) == (50, 40)
    assert r["female_n"] + r["male_n"] == _spss_n("selected_grade.xml", "N", "S1_score") == 90
    expected = {
        "female_mean": 28.26,
        "male_mean": 27.85,
        "difference": 0.41,
        "ci_low": -2.9182891627264973,
        "ci_high": 3.7382891627264976,
        "t": 0.24495524008765185,
        "df": 84.3405200943852,
        "welch_p": 0.8070861007450564,
    }
    assert {key: r[key] for key in expected} == pytest.approx(expected, rel=1e-10, abs=0)


def test_female_all_grades_anxiety_support_spearman(r_reference):
    r = r_reference
    assert r["pairs_n"] == _spss_n("pairs_female.xml", "个案数", "S2_score") == 175
    assert r["rho"] == pytest.approx(-0.3226033432632264, rel=1e-10, abs=0)
    assert r["spearman_p"] == pytest.approx(1.3364979222171542e-05, rel=1e-10, abs=0)
