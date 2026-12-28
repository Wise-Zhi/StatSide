"""Compile a confirmed correlation scope and verify each group against the data snapshot.

Only numeric column names and codes resolved from the local data dictionary
can enter a selection expression. No model-supplied syntax is accepted here.
"""
from __future__ import annotations

import math
import re

from .data import DataError
from .lang import L


def _invalid():
    from .plan import PlanError
    return PlanError(L("无法核实样本范围，已暂停。请核对分组标签和有效数据。",
                       "Cannot verify the requested sample. Check group labels and valid cases."))


def _label(field: str, labels: list[str]) -> str:
    return f"{field} = " + L("、", ", ").join(labels)


def _adjustment(ctx, sources):
    """Expand labelled factors using a displayed, deterministic reference group."""
    from .plan import Ref, _flat

    controls, descriptions, commands, indicators = [], [], [], {}
    for i, raw in enumerate(sources, 1):
        if raw.scale or raw.is_string or not re.fullmatch(r"[^\W\d]\w*", raw.column):
            raise _invalid()
        labels = ctx.ds.var(raw.key).value_labels
        if raw.continuous:
            if any(c in labels for c in raw.levels):
                raise _invalid()
            controls.append(raw)
            descriptions.append(raw.key)
            continue
        if (not 2 <= len(raw.levels) <= 8 or len(set(raw.level_names)) != len(raw.levels)
                or any(c not in labels or not math.isfinite(c) or not float(c).is_integer()
                       or abs(c) >= 2**53 for c in raw.levels)
                or any(not s.strip() or len(s) > 65 or _flat(s) != s for s in raw.level_names)):
            raise _invalid()
        ref = raw.level_names[0]
        descriptions.append(raw.key + L(f"（类别，参照 {ref}）", f" (categorical, reference {ref})"))
        for j, (code, label) in enumerate(zip(raw.levels[1:], raw.level_names[1:]), 2):
            name = ctx._new_name(f"SS_G{i}_{j}")
            commands.append(f"COMPUTE {name}=({raw.column}={int(code)}).")
            commands.append(f"IF (MISSING({raw.column})) {name}=$SYSMIS.")
            indicators[name] = (raw.key, int(code))
            controls.append(Ref(name, f"{raw.title} ({label} vs {ref})", name, True, [], []))
    if len(controls) > 12:
        raise _invalid()
    prefix = "TEMPORARY.\n" + "\n".join(commands) + "\n" if commands else ""
    return controls, descriptions, prefix, indicators


def compile_step(ctx, step: dict, details: dict, spec: dict) -> None:
    """Bind one requested slice to one SPSS procedure, with no persistent filter."""
    from . import plan
    sel = step["selection"]
    if ctx.cleaned or step["method"] != "correlation" or len(spec["refs"]) != 2:
        raise _invalid()
    mode = sel["mode"]
    if mode == "adjust":
        from . import adjusted
        controls = [ctx.ref(key) for key in sel["controls"]]
        if (not controls or len(controls) > 8 or step["kind"] != "pearson"
                or len({r.key for r in [*controls, *spec["refs"]]}) != 2 + len(controls)):
            raise _invalid()
        details["columns"] = [c.key for c in controls]
        spec["control_titles"] = [c.title for c in controls]
        controls, descriptions, prefix, indicators = _adjustment(ctx, controls)
        details["code"] = prefix + adjusted.syntax(spec["refs"], controls)
        spec["controls"] = controls
        spec["indicators"] = indicators
        title = L("偏相关 · 控制 ", "Partial correlation · controlling for ") + L("、", ", ").join(descriptions)
    else:
        if mode in {"first", "last"}:
            n, size = sel["limit"], len(ctx.ds.frame)
            if type(n) is not int or not 3 <= n < size:
                raise _invalid()
            condition = f"$CASENUM <= {n}" if mode == "first" else f"$CASENUM > {size - n}"
            title = (L(f"当前顺序前 {n} 份", f"First {n} cases in the current order") if mode == "first"
                     else L(f"当前顺序后 {n} 份", f"Last {n} cases in the current order"))
        elif mode in {"split", "include"}:
            field, labels = sel["field"], sel["levels"]
            group = ctx.ref(field)
            if (group.continuous or group.is_string or group.scale or not labels
                    or not re.fullmatch(r"[^\W\d]\w*", group.column)
                    or len(set(group.level_names)) != len(group.levels)
                    or not set(labels) < set(group.level_names)
                    or any(not isinstance(x, str) or not x.strip() or len(x) > 65
                           or plan._flat(x) != x for x in labels)):
                raise _invalid()
            codes = [group.levels[group.level_names.index(x)] for x in labels]
            if not all(math.isfinite(c) and float(c).is_integer() and abs(c) < 2**53 for c in codes):
                raise _invalid()
            choices = ", ".join(str(int(c)) for c in codes)
            condition = (f"{group.column} = {choices}" if len(codes) == 1
                         else f"ANY({group.column}, {choices})")
            details["columns"] = [field]
            title = _label(field, labels)
            spec["codes"] = codes
        else:
            raise _invalid()
        details["code"] = f"TEMPORARY.\nSELECT IF ({condition}).\n" + details["code"]
        spec["condition"] = condition
    spec["selection"] = sel
    spec["scope_label"] = title
    details["title"] += " · " + title
    details["rows"] = [(L("范围", "Scope"), title), *details["rows"]]


def _values(ctx, ref):
    """Build complete-case scores independently, using the exact scoring/NA settings."""
    if not ref.scale:
        return ctx.valid(ref.key)
    s = ref.scale
    raw = []
    for name in s["items"]:
        col = ctx.valid(name)
        raw.append(s["lo"] + s["hi"] - col if name in s["reverse"] else col)
    total = sum(raw)
    return total / len(raw) if s["method"] == "mean" else total


def expected(ctx, spec):
    """Calculate audit evidence only. All published numbers still come from SPSS."""
    import numpy as np
    import pandas as pd

    sel = spec["selection"]
    refs = [*spec["refs"], *spec.get("controls", [])]
    cols = []
    for r in refs:
        if r.key in spec.get("indicators", {}):
            name, code = spec["indicators"][r.key]
            cols.append(ctx.valid(name).eq(code).astype(float))
        else:
            cols.append(_values(ctx, r))
    values = pd.concat(cols, axis=1).reindex(ctx.ds.frame.index)
    if sel["mode"] in {"include", "split"}:
        values = values.loc[values.index.isin(ctx.valid(sel["field"])[lambda s: s.isin(spec["codes"])].index)]
    elif sel["mode"] == "first":
        values = values.iloc[:sel["limit"]]
    elif sel["mode"] == "last":
        values = values.iloc[-sel["limit"]:]
    selected = len(values)
    complete = values.dropna()
    if len(complete) <= len(refs):
        raise _invalid()
    if spec["kind"] == "spearman":
        complete = complete.rank(method="average")
    x = complete.to_numpy(dtype=float)
    if not np.isfinite(x).all():
        raise _invalid()
    y = x[:, :2]
    if sel["mode"] == "adjust":
        design = np.column_stack((np.ones(len(x)), x[:, 2:]))
        if np.linalg.matrix_rank(design) < design.shape[1]:
            raise _invalid()
        y = y - design @ np.linalg.lstsq(design, y, rcond=None)[0]
    if any(np.ptp(col) <= np.finfo(float).eps * max(1, np.abs(col).max()) * 100 for col in y.T):
        raise _invalid()
    coefficient = float(np.corrcoef(y.T)[0, 1])
    if not math.isfinite(coefficient):
        raise _invalid()
    return selected, len(complete), coefficient


def verify(ctx, spec, table):
    """Counts alone cannot detect a label swap between groups of equal size."""
    selected, n, ref = expected(ctx, spec)
    pair, = table["pair_counts"]
    if (n != pair[2] or not math.isclose(table["coefficient"], ref, abs_tol=1e-7, rel_tol=1e-7)
            or table.get("controls", []) != [c.key for c in spec.get("controls", [])]):
        raise DataError(L("分组、有效人数或相关系数与数据核对不符。本次不出报告，请检查筛选和计分。",
                          "The sample, valid pairs or correlation disagree with the data. Check filters and scoring. Report blocked."))
    return selected, [{"label": spec["scope_label"], "expected": n, "observed": pair[2]}]
