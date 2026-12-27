"""Define the public fixture input contract and handle report I/O. Independent validation imports neither the application nor the sample generator."""

import csv
import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
XML = ROOT / "tests" / "spss27"
SAMPLES = {ext: ROOT / "sample" / f"焦虑问卷_模拟.{ext}" for ext in ("sav", "xlsx")}
FIELDS = {"sav": ("gender", "grade", "age"), "xlsx": ("Q1", "Q2", "Q3")}
YEARS = ["大一", "大二", "大三", "大四"]
SCALES = ["焦虑", "社会支持"]
ITEMS = {
    "sav": [f"Q{i}" for i in range(1, 23)],
    "xlsx": [f"Q{q}_{i}" for q, k in [(4, 10), (5, 12)] for i in range(1, k + 1)],
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def hashes(paths):
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def write_json(path, obj):
    text = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def load_inputs(out):
    import numpy as np
    import pandas as pd
    import pyreadstat

    sav, meta = pyreadstat.read_sav(SAMPLES["sav"], user_missing=True)
    xlsx = pd.read_excel(SAMPLES["xlsx"], engine="openpyxl")
    require(sav.shape == xlsx.shape == (326, 26), "问卷应为 326 行、26 列")
    items = ITEMS["sav"]
    require(list(sav) == ["ID", *FIELDS["sav"], *items], "SAV 列名或顺序不符")
    require(np.array_equal(sav.ID, np.arange(1, 327)), "ID 或行序不符")
    labels = meta.variable_value_labels
    require(not meta.missing_ranges and labels["gender"] == {1: "男", 2: "女"}, "SAV 缺失或性别编码有变")
    require(labels["grade"] == dict(enumerate(YEARS, 1)), "年级编码有变")
    require(list(xlsx)[:4] == ["序号", "1、您的性别", "2、您的年级", "3、您的年龄"], "XLSX 表头不符")
    for i, item in enumerate(items):
        scale = int(i >= 10)
        limit = (5, 7)[scale]
        prefix, _, title = meta.column_names_to_labels[item].partition("：")
        require(prefix == SCALES[scale] and title, f"{item} 量表标签不符")
        header = xlsx.columns[i + 4]
        require(header.startswith(f"{scale + 4}、") and header.endswith("—" + title), f"{item} 题序不符")
        points = set(range(1, limit + 1))
        require(set(labels[item]) == points and sav[item].dropna().isin(points).all(), f"{item} 取值不符")

    # Preserve both encodings. Reverse sex coding only for cell-by-cell comparisons and require missing values in identical positions.
    xlsx.columns = sav.columns
    xlsx.gender = xlsx.gender.map({"女": 1, "男": 2})
    xlsx.grade = xlsx.grade.map({name: code for code, name in enumerate(YEARS, 1)})
    aligned = xlsx.assign(gender=3 - xlsx.gender)
    require(np.array_equal(sav.to_numpy(float), aligned.to_numpy(float), equal_nan=True), "两份问卷逐格不符")
    missing, sentinel = sav.Q5.isna(), sav.age == 999
    require(sav.isna().sum().sum() == missing.sum() == 3, "仅 Q5 缺 3 份")
    require(sentinel.sum() == 4 and not (missing & sentinel).any(), "年龄 999 应有 4 份且与 Q5 缺答不重叠")

    packages = ("numpy", "pandas", "pyreadstat", "openpyxl")
    write_json(out / "inputs.json", {
        "versions": {"python": platform.python_version(), **{p: version(p) for p in packages}},
        "sha256": hashes(SAMPLES.values()), "shape": sav.shape, "equal_cells": int(sav.size),
        "missing_q5": int(missing.sum()), "age_999": int(sentinel.sum()),
    })
    print(f"inputs   输入一致 / matched  {sav.size} cells (326 × 26)")
    return {"sav": sav, "xlsx": xlsx}
