"""Test the numeric comparator by modifying only an in-memory copy of the SAV numeric index. Leave original tables and product inputs unchanged."""

import numpy as np

from fixtures import XML, require, write_json
from numeric import compare, read_cells
from reference import alpha, scores


def perturb(method, cells):
    if method == "reliability":
        a, b = [("Reliability Statistics", i, "克隆巴赫 Alpha") for i in (1, 2)]
        cells[a], cells[b] = cells[b], cells[a]
    elif method == "anova":
        for key in list(cells):
            if key[0] == "ANOVA" and key[2].startswith("S2_score|"):
                del cells[key]
    elif method == "chisq":
        for table, n, path in list(cells):
            if table == "Crosstabulation" and path.startswith("gender|gender=1|"):
                a = table, n, path
                b = table, n, path.replace("gender=1", "gender=2")
                cells[a], cells[b] = cells[b], cells[a]
    elif method == "regression":
        cells["Coefficients", 1, "1=1|gender|未标准化系数|B"] *= -1
    elif method == "paired":
        cells["Paired Samples Test", 1, "配对 1|焦虑总分 - 社会支持总分|显著性 （双尾）"] = 0.0


def sensitivity(data):
    a, b = scores(data)
    keep = np.isfinite(a).all(axis=1)
    raw = data.loc[keep, "Q1":"Q10"].to_numpy(float)
    y = a[keep].sum(axis=1)
    X = np.column_stack([np.ones(len(y)), b[keep].sum(axis=1), data.gender[keep], data.age[keep]])
    valid = X[:, -1] != 999
    return {
        "alpha_correct": float(alpha(a[keep])), "alpha_without_reversal": float(alpha(raw)),
        "n_complete": len(y), "n_with_partial_sum": int(np.isfinite(np.nansum(a, axis=1)).sum()),
        "n_without_999": int(valid.sum()), "n_with_999": len(y),
        "age_B_without_999": float(np.linalg.lstsq(X[valid], y[valid], rcond=None)[0][-1]),
        "age_B_with_999": float(np.linalg.lstsq(X, y, rcond=None)[0][-1]),
    }


def run(out, data, expected):
    cases = {}
    for method, count in {"reliability": 2, "anova": 10, "chisq": 26, "regression": 1, "paired": 1}.items():
        name = f"sav_{method}"
        targets = expected[name]
        original = read_cells(XML / f"{name}.xml")
        cells = {k: original[k] for k in targets}
        perturb(method, cells)
        changed = {k for k in targets if cells.get(k) != original[k]}
        failed = {(r["table"], r["occurrence"], r["path"])
                  for r in compare(name, targets, cells) if not r["passed"]}
        cases[method] = {"expected": count, "detected": sorted(failed),
                         "passed": failed == changed and len(failed) == count}
    passed = sum(case["passed"] for case in cases.values())
    write_json(out / "controls.json", {"cases": cases, "sensitivity": sensitivity(data)})
    print(f"controls 负对照 / detected  {passed}/{len(cases)}")
    require(passed == 5, "负对照与预期不符，见 controls.json")
