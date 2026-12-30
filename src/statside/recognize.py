"""Use fixed rules to identify demographic fields, group questionnaire items into scales, and flag potential issues.

These are suggestions. Include reverse scoring and missing values in syntax only after user confirmation.
"""

from __future__ import annotations

import re

import numpy as np

from .data import ANSWER_TIME, Dataset, Variable
from .lang import L

DEMOGRAPHIC = re.compile(
    r"性别|年级|年龄|专业|学历|学院|学校|民族|婚姻|职业|收入|户籍|生源|独生|政治面貌|居住|工龄|教龄|"
    r"\b(gender|sex|age|grade|major|education|income|marital|ethnic\w*|occupation|employment|religion|race|race/ethnicity|year of study|school|nationality)\b", re.I)
IDENTIFIER = re.compile(r"^(id|no|编号|序号|学号|被试号?|用户id)$|答卷编号|来自ip|^(respondent|participant|subject|response|case|student|record)[\s_]*(id|no|number)$|^ip[\s_]*address$", re.I)
ITEM = re.compile(r"^(.*?)(\d+)$")
MISSING_CODES = [-999, -99, -9, -8, -1, 88, 98, 99, 888, 998, 999, 9999]
MISSING_WORDS = re.compile(r"缺失|拒答|不适用|未回答|missing|refus|not applicable|no answer|\bn/?a\b", re.I)
MIN_ITEMS = 3


def _num(x: float) -> float | int:
    x = float(x)
    return int(x) if x.is_integer() else round(x, 4)


def suspicious_codes(ds: Dataset, v: Variable) -> list[dict]:
    """Detect possible missing-value codes such as 999 among the observations."""
    if v.kind != "numeric":
        return []
    s = ds.valid(v.name)
    found = []
    for code in MISSING_CODES:
        hits = int((s == code).sum())
        if not hits:
            continue
        label = str(v.value_labels.get(float(code), ""))
        rest = s[~s.isin(MISSING_CODES)]
        if label and not MISSING_WORDS.search(label):
            continue
        if not label:
            if rest.empty or hits / len(s) > 0.3:
                continue
            far = rest.min() >= 0 if code < 0 else code > 1.5 * rest.max()
            if not far:
                continue
        found.append({"value": code, "count": hits})
    return found


def _role(ds: Dataset, v: Variable) -> str:
    if IDENTIFIER.search(v.name.strip()) or IDENTIFIER.search(v.label.strip()):
        return "id"
    if v.kind == "date":
        return "other"
    if ANSWER_TIME.search(v.name.strip()) or ANSWER_TIME.search(v.label.strip()):
        return "duration"
    if DEMOGRAPHIC.search(v.name) or DEMOGRAPHIC.search(v.label[:20]):
        return "demographic"
    return "other"


def _is_item(ds: Dataset, v: Variable, codes: list[dict]) -> bool:
    if v.kind != "numeric" or not ITEM.match(v.name):
        return False
    s = ds.valid(v.name)
    s = s[~s.isin([c["value"] for c in codes])]
    if s.nunique() < 2 or s.nunique() > 11:
        return False
    return bool(((s % 1) == 0).all() and s.min() >= 0 and s.max() <= 10)


def _label_prefix(v: Variable) -> str:
    m = re.match(r"^(.{1,60}?)\s*(?:——|—|：|:|-)\s*\S", v.label)
    return m.group(1).strip() if m else ""


def _sustained_max(maxima: list[float], keep: int = 3) -> list[float]:
    """Without value labels, split by maximum value. Start a new scale only if the change persists for at least keep consecutive items."""
    out = list(maxima)
    i = 0
    while i < len(out):
        j = i
        while j < len(out) and out[j] == out[i]:
            j += 1
        if j - i < keep and i > 0:
            out[i:j] = [out[i - 1]] * (j - i)
        i = j
    return out


def _reverse_candidates(ds: Dataset, items: list[str]) -> tuple[list[str], str]:
    """Flag items whose loadings on the first principal component have the opposite sign to most others. This is suggestive only."""
    x = ds.frame[items].copy()
    for n in items:
        x.loc[~x.index.isin(ds.valid(n).index), n] = np.nan
    x = x.dropna()
    x = x.loc[:, x.std() > 0]
    if len(x) < 20:
        return [], "too_few"
    if x.shape[1] < MIN_ITEMS:
        return [], "low_variation"
    vals, vecs = np.linalg.eigh(np.corrcoef(x.to_numpy().T))
    load = vecs[:, -1] * np.sqrt(max(vals[-1], 0))
    if (load > 0).sum() < (load < 0).sum():
        load = -load
    return [n for n, w in zip(x.columns, load) if w < -0.2], "screened"


def _label_bounds(v: Variable) -> tuple[float | None, float | None]:
    """Use only this item's dictionary and its own SPSS missing declarations."""
    if len(v.value_labels) < 3:
        return None, None
    points = [k for k, t in v.value_labels.items()
              if np.isfinite(k) and not MISSING_WORDS.search(str(t))
              and not any(a <= k <= b for a, b in v.missing_ranges)]
    return (float(min(points)), float(max(points))) if len(points) >= 2 else (None, None)


def recognize(ds: Dataset) -> dict:
    codes = {v.name: suspicious_codes(ds, v) for v in ds.variables}
    roles = {v.name: _role(ds, v) for v in ds.variables}

    runs: list[list[Variable]] = []
    last_prefix, last_no = None, None
    for v in ds.variables:
        if roles[v.name] != "other" or not _is_item(ds, v, codes[v.name]):
            last_prefix = None
            continue
        prefix, no = ITEM.match(v.name).groups()
        if prefix == last_prefix and int(no) > last_no:
            runs[-1].append(v)
        else:
            runs.append([v])
        last_prefix, last_no = prefix, int(no)

    groups: list[list[Variable]] = []
    for run in runs:
        maxima = []
        for v in run:
            s = ds.valid(v.name)
            maxima.append(float(s[~s.isin([c["value"] for c in codes[v.name]])].max()))
        smooth = _sustained_max(maxima)
        keys = []
        for v, m in zip(run, smooth):
            if len(v.value_labels) >= 3:
                keys.append((_label_prefix(v), tuple(sorted(v.value_labels.items()))))
            else:
                keys.append((_label_prefix(v), m))
        current: list[Variable] = []
        for v, k, prev in zip(run, keys, [None] + keys[:-1]):
            if current and k != prev:
                groups.append(current)
                current = []
            current.append(v)
        groups.append(current)

    scales, used_names = [], set()
    for g in groups:
        if len(g) < MIN_ITEMS:
            continue
        items = [v.name for v in g]
        # Conflicting item endpoints cannot establish a common reverse-scoring key.
        bounds = {_label_bounds(v) for v in g}
        lo, hi = next(iter(bounds)) if len(bounds) == 1 else (None, None)
        labelled = lo is not None
        prefix = _label_prefix(g[0])
        name = prefix if prefix and len(prefix) <= (30 if prefix.isascii() else 8) else L("量表", "Scale ") + str(len(scales) + 1)
        while name in used_names:
            name += "2"
        used_names.add(name)
        candidates, basis = _reverse_candidates(ds, items)
        scales.append({
            "id": f"S{len(scales) + 1}", "name": name, "items": items,
            "min": lo, "max": hi, "range_from_labels": labelled,
            "reverse": candidates, "reverse_basis": basis,
        })
    in_scale = {n for s in scales for n in s["items"]}

    variables = []
    for v in ds.variables:
        # The dictionary and /clean both describe the original SPSS snapshot.
        # Candidate codes are suggestions, even when a code looks unusual.
        clean = ds.valid(v.name)
        info = {
            "name": v.name, "label": v.label, "kind": v.kind,
            "role": "item" if v.name in in_scale else roles[v.name],
            "valid": int(len(clean)), "missing": int(len(ds.frame) - len(clean)), "unique": int(clean.nunique()),
            "value_labels": {str(_num(k) if isinstance(k, (int, float)) else k): str(t) for k, t in v.value_labels.items()},
        }
        if v.kind == "numeric" and len(clean):
            info |= {"min": _num(clean.min()), "max": _num(clean.max())}
        if info["role"] in {"demographic", "other"} and info["unique"] <= 12 and v.kind != "date":
            info["levels"] = sorted((_num(x) if v.kind == "numeric" else str(x)) for x in clean.unique())
        variables.append(info)

    warnings = []
    text_items = [v.name for v in ds.variables if v.kind == "string" and re.match(r"^Q\d+_\d+$", v.name)
                  and 2 <= ds.valid(v.name).nunique() <= 11]
    if len(text_items) >= MIN_ITEMS:
        warnings.append(L("量表题是文字选项（如“比较符合”），没法直接计分。请在问卷星重新下载，选择按选项序号或分数导出。",
                          "The scale items are stored as text (such as “Agree”) and cannot be scored. Export the survey again with numeric values."))
    if not scales and not text_items:
        warnings.append(L("没有认出量表题。题目列名最好是 Q1、Q2 这样连续编号。", "No scale items were recognised. Item columns are best numbered in order, such as Q1, Q2."))
    return {
        "filename": ds.filename, "source": ds.source, "rows": int(len(ds.frame)), "renamed": ds.renamed,
        "variables": variables, "scales": scales, "warnings": warnings,
        "missing_codes": [{"variable": n, **c} for n, cs in codes.items() for c in cs],
    }
