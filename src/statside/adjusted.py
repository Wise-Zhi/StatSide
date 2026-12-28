"""One Pearson partial correlation with explicitly named control columns."""

from __future__ import annotations

import re
import unicodedata
from math import isfinite

from .lang import L


# Match the entire request after replacing field names with @ in source order.
# A control clause can precede or follow the analysis, never split the pair.
_JOIN = r"(?:和|与|及|跟|、|,|&|and)"
_CONTROLS = rf"@(?:(?:{_JOIN}|,and|以及)@)*"
_ADJUST = (
    rf"(?:(?:在)?(?:控制|调整|校正)(?:了)?{_CONTROLS}(?:的?影响)?(?:(?:以|之)?后)?(?:的)?"
    rf"|(?:把|将|以){_CONTROLS}(?:作为|设为|当作|为)控制变量"
    rf"|(?:after|while)?(?:controlling(?:for)?|adjustingfor|adjustedfor){_CONTROLS}"
    rf"|holding{_CONTROLS}constant)"
)
_START = r"(?:(?:请|帮我)?(?:计算|算(?:一下)?|求|分析|做|检验|看)?|(?:please)?(?:calculate|compute|find|run|test|show)?)"
_PAIR = rf"@(?:{_JOIN}|with)@"
_PEARSON = r"pearson(?:['’]s)?"
_ALL_RECORDS = r"(?:(?:用|使用|基于)(?:全部|所有)(?:记录|个案|观测值))?"
_ANALYSIS = (
    rf"{_ALL_RECORDS}{_START}(?:{_PAIR}(?:之间)?(?:的|(?:是否)?(?:还|仍然?)?有?|有没有)?"
    rf"(?:显著)?(?:{_PEARSON}|皮尔逊)?偏?相关(?:性|系数|分析)?(?:吗|呢|是多少)?"
    rf"|(?:whatis|what's|isthere)?(?:the|a)?(?:(?:{_PEARSON})?(?:partial)?|partial{_PEARSON})"
    rf"correlation(?:coefficient)?(?:between|of|for){_PAIR}"
    rf"|correlate{_PAIR}|(?:are)?{_PAIR}(?:still)?correlated"
    rf"|(?:does)?@(?:still)?correlatewith@)"
)
_REQUEST = re.compile(rf"(?:{_START}(?P<leading>{_ADJUST}),?{_ANALYSIS}|{_ANALYSIS},?{_ADJUST})")


def parse(question: str, profile: dict, setup: dict) -> dict | None:
    """Return explicit roles only. The caller must veto uncoded categorical controls."""
    from . import ai

    if not isinstance(question, str) or not isinstance(profile, dict) or not isinstance(setup, dict):
        return None
    q = " ".join(unicodedata.normalize("NFKC", question).lower().split()).rstrip(".。!?")
    if not q or "@" in q or ai._FULL_SAMPLE.search(q):
        return None
    try:
        # Never turn a list of group levels into a control column.
        variables = [v | {"levels": []} for v in profile["variables"]]
        fields, text = ai._match_request(q, {"variables": variables}, setup)
        match = _REQUEST.fullmatch(re.sub(r"\s+", "", text))
        if not match or len(fields) != text.count("@"):
            return None
        if match["leading"]:
            fields = fields[-2:] + fields[:-2]
        keys = [f["key"] for f in fields]
        for i, key in enumerate(keys):
            columns = [v for v in variables if v["name"].casefold() == key.casefold()]
            scales = [s for s in setup.get("scales", []) if s["id"].casefold() == key.casefold()]
            if len(columns) + len(scales) != 1 or (i >= 2 and not columns):
                return None
            if columns:
                v = columns[0]
                if v["role"] not in {"other", "demographic"} or v["kind"] not in {"numeric", "string"}:
                    return None
                if i < 2 and (v["kind"] != "numeric" or v["unique"] <= 2 or v["value_labels"]):
                    return None
        return {"mode": "adjust", "field": "", "levels": [], "limit": 0,
                "targets": keys[:2], "kind": "pearson", "controls": keys[2:]}
    except (ai._NameIssue, KeyError, TypeError, AttributeError):
        return None


def _columns(refs, controls):
    variables = [*refs, *controls]
    if (len(refs) != 2 or not controls or any(c.scale is not None for c in controls)
            or any(not v.continuous or v.is_string for v in variables)):
        raise ValueError("Expected two continuous targets and continuous control columns")
    columns = [v.column for v in variables]
    if len(set(c.casefold() for c in columns)) != len(columns):
        raise ValueError("Repeated variable")
    return columns


def syntax(refs, controls) -> str:
    """Use only column names already resolved by the plan."""
    a, b, *by = _columns(refs, controls)
    return (f"PARTIAL CORR\n  /VARIABLES={a} {b} BY {' '.join(by)}\n"
            "  /SIGNIFICANCE=TWOTAIL\n  /STATISTICS=DESCRIPTIVES\n  /MISSING=LISTWISE.")


def _sample(desc, columns):
    """Use only the actual listwise N for each target and each fitted control."""
    rows = desc.element.findall("{*}dimension/{*}category")
    variables = {row.get("varName"): row for row in rows}
    if set(variables) != set(columns) or len(rows) != len(columns):
        raise ValueError("Unexpected descriptive variables")
    counts = set()
    for column in columns:
        n, = (c.value for c in desc.cells if c.path in {(column, "N"), (column, "个案数")})
        if n is None or not isfinite(n) or not n.is_integer() or n <= len(columns):
            raise ValueError("Invalid partial correlation sample size")
        counts.add(int(n))
    size, = counts
    return size, [variables[key] for key in columns[2:]]


_STATS = {
    "Correlation": "r", "相关性": "r", "相关": "r",
    "Significance(2-tailed)": "p", "显著性(双尾)": "p", "显著性(双侧)": "p",
    "df": "df", "自由度": "df",
}


def _matrix(matrix, columns, control_rows, df):
    a, b, *by = columns
    axis, = matrix.element.findall("{*}dimension")
    group, = axis.findall("{*}category")
    if axis.get("axis") != "row" or axis.get("text") not in {"Control Variables", "控制变量"}:
        raise ValueError("Missing control dimension")
    # SPSS 27 supplies varName for one control, but only a joined heading for several.
    labels = [row.get("text", "") for row in control_rows]
    if (not all(labels) or len(set(labels)) != len(labels) or any(" & " in s for s in labels)
            or group.get("text") != " & ".join(labels)
            or group.get("label") != (control_rows[0].get("label") if len(by) == 1 else None)
            or group.get("varName") != (by[0] if len(by) == 1 else None)):
        raise ValueError("Different control variables")
    control = group.get("varName") or group.get("text")

    # Table paths fall back to display text when varName is missing. Require raw
    # identities on both axes even when the displayed names happen to match.
    rows, = group.findall("{*}dimension")
    cols = group.findall(".//{*}dimension[@axis='column']")
    if rows.get("axis") != "row" or len(cols) != 6:  # Three statistics per target.
        raise ValueError("Unexpected partial correlation axes")
    for dim in (rows, *cols):
        left, right = (h.get("varName") for h in dim.findall("{*}category"))
        if {left, right} != {a, b}:
            raise ValueError("Unidentified partial correlation variable")
    values = {}
    for cell in matrix.cells:
        fitted, row, label, col = cell.path
        metric = _STATS.get(unicodedata.normalize("NFKC", label).replace(" (", "(")) if isinstance(label, str) else None
        key = row, col, metric
        if fitted != control or row not in (a, b) or col not in (a, b) or not metric or key in values:
            raise ValueError("Unexpected partial correlation cell")
        values[key] = cell.value
    r, p = values.get((a, b, "r")), values.get((a, b, "p"))
    if r is None or p is None or not -1 <= r <= 1 or not 0 <= p <= 1:
        raise ValueError("Invalid partial correlation or two-tailed significance")
    for row in (a, b):
        for col in (a, b):
            expected = (1, None, 0) if row == col else (r, p, df)
            if any(values.get((row, col, k), "") != v for k, v in zip(("r", "p", "df"), expected)):
                raise ValueError("Missing or inconsistent partial correlation evidence")
    return r, p


def read(tabs, refs, controls, *, control_titles=None):
    """Read one native Partial Corr command, preserving the unrounded coefficient."""
    from . import results

    columns = _columns(refs, controls)
    if any(t.command != "Partial Corr" or t.kind not in {"Notes", "Descriptive Statistics", "Correlations"}
           for t in tabs):
        raise ValueError("Unexpected procedure or table")
    n, control_rows = _sample(results._only_table(tabs, "Descriptive Statistics"), columns)
    df = n - len(columns)
    r, p = _matrix(results._only_table(tabs, "Correlations"), columns, control_rows, df)
    a, b = refs
    names = results._and(control_titles or [c.title for c in controls])
    pair = results._and([a.title, b.title])
    effect = (L("显著为正" if r > 0 else "显著为负", "significantly positive" if r > 0 else "significantly negative")
              if p < .05 else L("不显著", "not significant"))
    verdict = L(f"控制{names}后，偏相关{effect}。", f"Controlling for {names}, the partial correlation was {effect}.")
    stat = f"r({df}) = {results.bare(r)}" + L("，", ", ") + results.pval(p)
    line = L(f"控制{names}后，{pair}的 Pearson 偏相关{effect}，{stat}。",
             f"After controlling for {names}, the Pearson partial correlation between {pair} was {effect}, {stat}.")
    table = results.make_table(
        L(f"{pair}的偏相关", f"Partial Correlation Between {pair}"), [results.VAR, "1", "2"],
        [[f"1. {a.title}", "—", ""], [f"2. {b.title}", results.bare(r) + results.star(p), "—"]],
        L(f"控制{names}后的 Pearson 偏相关系数。仅纳入上述变量均无缺失的个案，n = {n}。",
          f"Pearson partial correlation controlling for {names}, with listwise deletion, n = {n}."))
    table.update(pair_counts=[[a.title, b.title, n]], coefficient=r, controls=[c.key for c in controls])
    return verdict, [line], [], table
