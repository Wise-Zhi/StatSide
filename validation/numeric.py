"""Read OMS number attributes directly. Compare only at predefined hierarchy levels without searching the entire XML for approximate matches."""

import math
import xml.etree.ElementTree as ET
from collections import Counter
from numbers import Integral

import scipy

from fixtures import XML, hashes, require, write_csv, write_json
from reference import calculate

COUNTS = {"reliability": 168, "anova": 144, "chisq": 36, "regression": 49, "paired": 12}


def read_cells(path):
    seen, cells = Counter(), {}

    def visit(node, parts):
        tag = node.tag.split("}")[-1]
        if tag in ("category", "group"):
            label = node.get("varName") or node.get("text", "")
            if "number" in node.attrib:
                label += "=" + node.get("number")
            parts = (*parts, label)
        if tag == "cell" and "number" in node.attrib:
            key = table, seen[table], "|".join(parts)
            require(key not in cells, f"{path.name} 重复坐标 {key}")
            cells[key] = float(node.get("number"))
        for child in node:
            visit(child, parts)

    for pivot in ET.parse(path).findall(".//{*}pivotTable"):
        table = pivot.get("subType")
        if table not in {"Notes", "Homogeneous Subsets", "Collinearity Diagnostics"}:
            seen[table] += 1
            visit(pivot, ())
    return cells


def compare(filename, expected, observed):
    for (table, occurrence, path), target in expected.items():
        value = observed.get((table, occurrence, path), math.nan)
        error = abs(float(target) - value)
        is_p = "显著性" in path.split("|")[-1]
        if isinstance(target, Integral):
            tolerance = 0.0
        elif is_p:
            tolerance = 1e-6 if table == "Multiple Comparisons" else 1e-6 * abs(target)
        else:
            tolerance = 1e-10 + 1e-8 * abs(target)
        ok = math.isfinite(value) and math.isfinite(target) and error <= tolerance
        if is_p:
            ok = ok and 0 <= value <= 1 and 0 <= target <= 1
            ok = ok and all((value < c) == (target < c) for c in (.05, .01, .001))
        yield dict(file=filename, table=table, occurrence=occurrence, path=path,
                   independent=float(target), oms=value, abs_error=error,
                   tolerance=float(tolerance), passed=bool(ok))


def run(out, inputs):
    expected, files, rows = {}, {}, []
    for ext, data in inputs.items():
        values = calculate(ext, data)
        require({k: len(v) for k, v in values.items()} == COUNTS, f"{ext} 独立计算覆盖数有变")
        for method, cells in values.items():
            path = XML / f"{ext}_{method}.xml"
            expected[path.stem] = cells
            checks = list(compare(path.name, cells, read_cells(path)))
            rows.extend(checks)
            files[path.name] = {
                "cells": len(checks), "failed": sum(not r["passed"] for r in checks),
                "max_abs_error": max((r["abs_error"] for r in checks if math.isfinite(r["abs_error"])), default=None),
            }

    failed = sum(not r["passed"] for r in rows)
    write_csv(out / "numeric.csv", rows)
    write_json(out / "numeric_summary.json", {
        "scipy": scipy.__version__, "sha256": hashes(XML / name for name in files),
        "files": files, "cells": len(rows), "failed": failed,
    })
    print(f"numeric  原表坐标 / OMS cells  {len(rows) - failed}/{len(rows)}")
    require(len(rows) == 818 and not failed, "原表核验失败，见 numeric.csv 的 passed 列")
    return expected  # Independent values at full precision. Downstream steps do not read files from the previous run.
