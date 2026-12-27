"""Check the installation without an SPSS license or API key. Read only the bundled practice files."""

import io
import zipfile
from pathlib import Path

from . import plan, report, word
from .server import Session


def check() -> None:
    import deepseek_harness_runtime
    import openpyxl
    from deepseek_harness import DeepSeekHarness

    here = Path(__file__).parent
    runtime = Path(deepseek_harness_runtime.__file__).parent / "runtime"
    if not callable(DeepSeekHarness) or not any(runtime.rglob("deepseek-harness-sdk-runtime-win-x64.exe")):
        raise RuntimeError("Missing AI runtime")
    for name in ("STATSIDE.xml", "STATSIDE.py", "spss_worker.py", "inside.py"):
        if not (here / "worker" / name).is_file():
            raise FileNotFoundError(name)
    for lang, sav, doc in (("zh", "练习数据.sav", "练习问卷.docx"), ("en", "practice_data.sav", "questionnaire.docx")):
        sample = here / "sample" / lang
        session = Session()
        profile = session.open(sav, (sample / sav).read_bytes())
        if not profile["rows"] or not profile["scales"] or not word.read(sample / doc):
            raise RuntimeError(f"Invalid practice files ({lang})")
        scales = profile["scales"]
        syntax = plan.build(session.ds, {"scales": scales, "missing": profile["missing_codes"]},
                            [{"method": "descriptives", "targets": [scales[0]["id"]]}])["syntax"]
        if "DESCRIPTIVES" not in syntax:
            raise RuntimeError("No descriptive syntax")
    workbook = openpyxl.Workbook()
    workbook.active.append(["age", "score"])
    for i in range(1, 8):
        workbook.active.append([18 + i, i])
    data = io.BytesIO()
    workbook.save(data)
    if Session().open("test.xlsx", data.getvalue())["rows"] != 7:
        raise RuntimeError("Excel reader failed")
    with zipfile.ZipFile(io.BytesIO(report.build({"title": "StatSide", "rows": 7}))) as docx:
        if docx.testzip() or "word/document.xml" not in docx.namelist():
            raise RuntimeError("Word writer failed")
