"""Compile a confirmed scope and verify each procedure against the data snapshot.

Only numeric column names and codes resolved from the local data dictionary
can enter a selection expression. No model-supplied syntax is accepted here.
"""
from __future__ import annotations

import math
import re
import unicodedata
from copy import deepcopy
from dataclasses import replace
from itertools import combinations

from . import anova
from .data import RESERVED, DataError
from .lang import L


def _invalid():
    from .plan import PlanError
    return PlanError(L("无法核实样本范围，已暂停。请核对分组标签和有效数据。",
                       "Cannot verify the requested sample. Check group labels and valid cases."))


def _label(field: str, labels: list[str]) -> str:
    return f"{field} = " + L("、", ", ").join(labels)


def _labels(ref):
    """Preserve the dictionary spelling, but reject ambiguous or multiline labels."""
    names = ref.level_names
    if (len(names) != len(ref.levels)
            or len({unicodedata.normalize("NFKC", x).casefold() for x in names}) != len(names)
            or any(not x or x != " ".join(x.split()) or not x.isprintable() for x in names)):
        raise _invalid()


def validate(ctx, method, sel):
    from .plan import METHODS
    if (ctx.cleaned or not isinstance(method, str) or method not in METHODS or not ctx.ds.frame.index.is_unique
            or not isinstance(sel, dict) or set(sel) != {"mode", "field", "levels", "limit", "controls"}
            or not isinstance(sel["mode"], str) or not isinstance(sel["field"], str)
            or type(sel["limit"]) is not int
            or any(not isinstance(sel[k], list) or any(not isinstance(x, str) for x in sel[k])
                   or len(set(sel[k])) != len(sel[k]) for k in ("controls", "levels"))):
        raise _invalid()
    mode = sel["mode"]
    if mode == "adjust":
        if method != "correlation" or not sel["controls"] or sel["field"] or sel["levels"] or sel["limit"]:
            raise _invalid()
    elif sel["controls"] or mode not in {"first", "last", "include", "split", "at_least", "at_most"}:
        raise _invalid()


def _resolve(ctx, method, sel):
    """Resolve the command and row index together, before any procedure drops missing cases."""
    validate(ctx, method, sel)
    index = ctx.ds.frame.index
    mode, field, labels, n = (sel[k] for k in ("mode", "field", "levels", "limit"))
    if mode in {"first", "last"}:
        if field or labels or not (3 if method == "correlation" else 1) <= n < len(index):
            raise _invalid()
        if mode == "first":
            return index[:n], f"$CASENUM <= {n}", L(f"当前顺序前 {n} 份", f"First {n} cases in the current order"), []
        return index[-n:], f"$CASENUM > {len(index) - n}", L(f"当前顺序后 {n} 份", f"Last {n} cases in the current order"), []
    if (not ctx.ds.has(field) or field not in ctx.ds.frame or field in ctx.scales
            or field.upper() in RESERVED or not re.fullmatch(r"[^\W\d]\w*", field)
            or ctx.ds.var(field).kind != "numeric"):
        raise _invalid()
    if mode in {"at_least", "at_most"}:
        from pandas.api.types import is_float_dtype, is_integer_dtype

        raw = ctx.ds.frame[field]
        if (method == "correlation" or labels or not -1_000_000 <= n <= 1_000_000
                or not (is_float_dtype(raw) or is_integer_dtype(raw))):
            raise _invalid()
        values = ctx.valid(field)
        if (not all(map(math.isfinite, raw.dropna())) or not ctx.ref(field).continuous
                or any(v in ctx.ds.var(field).value_labels for v in values.unique())):
            raise _invalid()
        if mode == "at_least":
            rows, op, title = values[values >= n].index, ">=", f"{field} ≥ {n}"
        else:
            rows, op, title = values[values <= n].index, "<=", f"{field} ≤ {n}"
        if rows.empty:
            raise _invalid()
        return rows, f"NOT MISSING({field}) AND {field} {op} {n}", title, []
    if mode not in {"include", "split"} or n or not labels or (mode == "split" and len(labels) != 1):
        raise _invalid()
    group = ctx.ref(field)
    dictionary = ctx.ds.var(field).value_labels
    _labels(group)
    if (group.continuous or group.is_string or group.scale or not set(labels) < set(group.level_names)
            or any(len(x) > 65 for x in labels)
            or any(dictionary.get(c) != name or not math.isfinite(c) or not float(c).is_integer()
                   or abs(c) >= 2**53 for c, name in zip(group.levels, group.level_names))):
        raise _invalid()
    codes = [int(group.levels[group.level_names.index(x)]) for x in labels]
    choices = ", ".join(map(str, codes))
    condition = f"{field} = {choices}" if len(codes) == 1 else f"ANY({field}, {choices})"
    values = ctx.valid(field)
    return values[values.isin(codes)].index, condition, _label(field, labels), codes


def selected_rows(ctx, spec):
    """Rebind the original labels on every audit, including after a language change."""
    rows, condition, title, codes = _resolve(ctx, spec.get("method"), spec.get("selection"))
    if (spec.get("codes", []) != codes or spec.get("condition") != condition
            or spec.get("scope_label") != title):
        raise _invalid()
    return rows


def selected_n(ctx, spec) -> int:
    """Raw selected count for preview. Missing outcomes do not change this number."""
    return len(selected_rows(ctx, spec))


def ttest_counts(ctx, group, target, spec=None):
    """Preview complete group/score pairs. Never substitute these for output counts."""
    rows = selected_rows(ctx, spec) if spec is not None else ctx.ds.frame.index
    levels = ctx.ref(group)
    group_values = ctx.valid(group)
    included = group_values[group_values.isin(levels.levels)].index.intersection(rows)
    valid = included.intersection(_values(ctx, ctx.ref(target)).dropna().index)
    return len(valid), len(rows)


def project(ctx, step, field, refs):
    """Use the levels SPSS will actually see without changing the data dictionary."""
    method = step["method"]
    if "selection" not in step or (field != "group" and method not in {"chisq", "descriptives"}):
        return refs
    rows, *_ = _resolve(ctx, method, step["selection"])
    if method == "chisq":
        for ref in refs:
            if ref.scale:
                raise _invalid()
            rows = rows.intersection(ctx.valid(ref.key).index)
    out = []
    for ref in refs:
        if ref.scale or (method == "descriptives" and ref.continuous):
            out.append(ref)
            continue
        _labels(ref)
        present = set(ctx.valid(ref.key).reindex(rows).dropna())
        keep = [i for i, level in enumerate(ref.levels) if level in present]
        if not keep:
            raise _invalid()
        out.append(replace(ref, levels=[ref.levels[i] for i in keep],
                           level_names=[ref.level_names[i] for i in keep],
                           string_codes=[i + 1 for i in keep] if ref.is_string else None))
    return out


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
    """TEMPORARY expires after one procedure, including inside multi-procedure steps."""
    sel, method = step["selection"], step["method"]
    validate(ctx, method, sel)
    if method == "correlation" and len(spec["refs"]) != 2:
        raise _invalid()
    mode = sel["mode"]
    if mode == "adjust":
        from . import adjusted
        controls = [ctx.ref(key) for key in sel["controls"]]
        if (not controls or len(controls) > 8 or step.get("kind") != "pearson"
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
        rows, condition, title, codes = _resolve(ctx, method, sel)
        if method == "regression":
            for predictor in spec["refs"][1:]:
                if not predictor.continuous:
                    _labels(predictor)
                    if set(ctx.valid(predictor.key).reindex(rows).dropna()) != set(predictor.levels):
                        raise _invalid()
        if sel["field"]:
            details["columns"] = [sel["field"]]
        if codes:
            spec["codes"] = codes
        prefix = f"TEMPORARY.\nSELECT IF ({condition}).\n"
        # Fixed templates indent every continuation. Skip the explicit contrast comment.
        details["code"], count = re.subn(r"^(?=[A-Z])", lambda _: prefix, details["code"], flags=re.M)
        if count != spec["commands"]:
            raise _invalid()
        spec["condition"] = condition
    spec["selection"] = deepcopy(sel)
    spec["scope_label"] = title
    details["title"] += " · " + title
    details["rows"] = [(L("范围", "Scope"), title), *details["rows"]]


def _items(ctx, ref):
    s = ref.scale
    raw = []
    for name in s["items"]:
        col = ctx.valid(name)
        raw.append(s["lo"] + s["hi"] - col if name in s["reverse"] else col)
    return raw


def _values(ctx, ref):
    """Build complete-case scores independently, using the exact scoring/NA settings."""
    if not ref.scale:
        return ctx.valid(ref.key)
    items = _items(ctx, ref)
    total = sum(items)
    return total / len(items) if ref.scale["method"] == "mean" else total


def _check_labels(tab, ref):
    """Verify both recorded codes and any native value labels before relabelling a table."""
    from . import results as r

    expected = dict(zip(r._levels(ref), ref.level_names, strict=True))
    seen = set()
    for category in tab.element.iter(r.NS + "category"):
        if category.get("varName") != ref.column_used:
            continue
        if "number" in category.attrib:
            key = r._Level(ref.column_used, float(category.get("number")))
        elif "string" in category.attrib:
            key = r._Level(ref.column_used, category.get("string").rstrip())
        else:
            continue
        if key not in expected and tab.kind == "Frequencies":
            # SPSS can also include rows for missing codes. The reader checks every valid code.
            continue
        if key not in expected or category.get("label", expected[key]) != expected[key]:
            raise _invalid()
        displayed = category.get("text")
        if displayed in ref.level_names and displayed != expected[key]:
            raise _invalid()
        seen.add(key)
    # A zero-count level can be omitted in FREQUENCIES. The snapshot audit
    # independently checks the actual count of every omitted level.
    if tab.kind != "Frequencies" and seen != expected.keys():
        raise _invalid()


def capture(spec, tabs, table):
    """Keep unrounded aggregate evidence before the OMS reader discards the native tables."""
    from . import results as r

    method, refs = spec["method"], spec["refs"]
    if not table or any(t.command not in r.COMMANDS[method] for t in tabs):
        raise _invalid()

    def only(*kinds):
        return r._only_table(tabs, *kinds)

    def moments(t, key):
        return [t.get(key, last=metric, unique=True) for metric in (r.N, r.MEAN, r.SD)]

    evidence = []
    if method in {"ttest", "anova"}:
        group, *targets = refs
        independent = method == "ttest"
        desc = only("Group Statistics" if independent else "Descriptives")
        _check_labels(desc, group)
        for y in targets:
            def outcome(t):
                return r._outcome(t, y.column, allow_unnamed=not independent and len(targets) == 1)

            stats = outcome(desc)
            groups = [moments(stats, key) for key in r._levels(group)]
            if independent:
                choice = spec.get("contrast", {}).get("row", "auto")
                row, _, _, _, t, df, _ = r._t_rows(outcome(only("Independent Samples Test")).cells, choice)
                evidence.append([groups, row, t, df])
            else:
                hom = outcome(only("Test of Homogeneity of Variance", "Tests of Homogeneity of Variances",
                                   "Test of Homogeneity of Variances"))
                welch = anova.use_welch(spec, r._anova_value(hom, r"基于平均值|基于均值|Based on Mean", r.P))
                if welch:
                    test = outcome(only("Robust Tests of Equality of Means"))
                    f = r._anova_value(test, r"韦尔奇|Welch", r"^(统计量?|Statistic|F)$")
                else:
                    f = r._anova_value(outcome(only("ANOVA")), r"组间|Between Groups", r"^F$")
                evidence.append([groups, welch, f])
    elif method == "paired":
        stats, test = only("Paired Samples Statistics"), only("Paired Samples Test")
        t, = (c.value for c in test.cells if c.path[-1].strip() == "t")
        evidence = [[moments(stats, ref.column) for ref in refs], t]
    elif method == "descriptives":
        frequencies = [t for t in tabs if t.kind == "Frequencies"]
        for ref in refs:
            if ref.continuous:
                stats = only("Descriptive Statistics")
                lo, hi = (stats.get(ref.column, last=metric, unique=True)
                          for metric in (r"^(最小值|Minimum)$", r"^(最大值|Maximum)$"))
                evidence.append(dict(moments=moments(stats, ref.column), low=lo, high=hi))
                continue
            keys = r._levels(ref)
            freq, = (t for t in frequencies if any(key in c.path for key in keys for c in t.cells))
            frequencies.remove(freq)
            _check_labels(freq, ref)
            shares = [freq.get(key, last=r.PCT) if any(key in c.path for c in freq.cells) else None
                      for key in keys]
            evidence.append(dict(shares=shares, sizes=r._frequency_sizes(tabs, ref.column)))
        if frequencies:
            raise _invalid()
    elif method == "reliability":
        cases = [t for t in tabs if t.kind == "Case Processing Summary"]
        stats = [t for t in tabs if t.kind == "Reliability Statistics"]
        items = [t for t in tabs if t.kind == "Item Statistics"]
        for ref, count, stat, item in zip(refs, cases, stats, items, strict=True):
            n, = (c.value for c in count.cells if any(x in ("有效", "Valid") for x in c.path)
                  and re.fullmatch(r.N, c.path[-1]))
            alpha = stat.get(last=r"^(克隆巴赫\s*Alpha|Cronbach['’]s Alpha)$", unique=True)
            if (stat.get(last=r"^(项数|N of Items)$", unique=True) != len(ref.scale["items"])
                    or item.rows() != ref.scale["scored"] or alpha != stat.cells[0].value):
                raise _invalid()
            evidence.append([n, alpha, [moments(item, name) for name in ref.scale["scored"]]])
    elif method == "chisq":
        # The crosstab reader already checks the full integer grid and both margins.
        for ref in refs:
            _check_labels(only("Crosstabulation"), ref)
        evidence = [c.value for c in only("Chi Square Tests").cells[:2]]
    else:
        raise _invalid()
    table["selection_stats"] = evidence


def _match(actual, expected):
    if (not math.isfinite(expected) or not math.isfinite(actual)
            or not math.isclose(actual, expected, abs_tol=1e-7, rel_tol=1e-7)):
        raise _invalid()


def _moments(values, evidence, printed=None):
    from .results import num

    n, mean, sd = evidence
    if len(values) < 2 or n != len(values) or (printed is not None and printed != [num(mean), num(sd)]):
        raise _invalid()
    _match(mean, values.mean())
    _match(sd, values.std(ddof=1))


def _descriptives(frame, refs, table, evidence):
    from .results import num

    rows = iter(table["rows"])
    for i, (ref, item) in enumerate(zip(refs, evidence, strict=True)):
        values = frame[i].dropna()
        if ref.continuous:
            row = next(rows)
            _moments(values, item["moments"], row[-2:])
            _match(item["low"], values.min())
            _match(item["high"], values.max())
            if "%" not in table["head"] and row[2:4] != [num(item["low"]), num(item["high"])]:
                raise _invalid()
        else:
            n = len(values)
            if not n or item["sizes"] and item["sizes"] != [n, len(frame) - n]:
                raise _invalid()
            for level, pct in zip(ref.levels, item["shares"], strict=True):
                row = next(rows)
                observed = int((values == level).sum())
                if pct is None and observed:
                    raise _invalid()
                if pct is not None:
                    _match(pct, 100 * observed / n)
                if row[3] != num(pct or 0, 1):
                    raise _invalid()
    if next(rows, None) is not None:
        raise _invalid()


def _correlations(frame, spec, table):
    """SPSS computes the correlation and, for Spearman, the ranks on each valid pair."""
    import numpy as np
    from .results import bare

    stats, rows = table["descriptive_stats"], table["rows"]
    if stats:
        for i, (evidence, row) in enumerate(zip(stats, rows, strict=True)):
            _moments(frame[i].dropna(), evidence, row[1:3])
    estimates = table["pair_coefficients"]
    if spec.get("selection") and estimates != [table["coefficient"]]:
        raise _invalid()
    for (i, j), shown in zip(combinations(frame.columns, 2), estimates, strict=True):
        pair = frame[[i, j]].dropna()
        if len(pair) < 3 or not np.isfinite(pair.to_numpy(dtype=float)).all():
            raise _invalid()
        if spec.get("kind") == "spearman":
            pair = pair.rank(method="average")
        values = pair.to_numpy(dtype=float)
        if any(np.ptp(col) <= np.finfo(float).eps * max(1, np.abs(col).max()) * 100 for col in values.T):
            raise _invalid()
        _match(shown, np.corrcoef(values.T)[0, 1])
        if rows[j][i + (3 if stats else 1)].rstrip("*") != bare(shown):
            raise _invalid()


def _group_test(samples, method, evidence):
    """Check the actual SPSS test row in its native group order."""
    import numpy as np

    n = np.array([len(x) for x in samples], dtype=float)
    means = np.array([x.mean() for x in samples])
    variances = np.array([x.var(ddof=1) for x in samples])
    within = np.dot(n - 1, variances) / (n.sum() - len(n))
    if method == "ttest":
        row, t, df = evidence
        if row == "welch":
            terms = variances / n
            variance = terms.sum()
            if variance <= 0:
                raise _invalid()
            _match(df, variance**2 / (terms**2 / (n - 1)).sum())
        elif row == "pooled":
            variance = within * (1 / n).sum()
            _match(df, n.sum() - 2)
        else:
            raise _invalid()
        if variance <= 0:
            raise _invalid()
        _match(t, (means[0] - means[1]) / math.sqrt(variance))
        return
    welch, f = evidence
    k = len(samples)
    if welch:
        if (variances <= 0).any():
            raise _invalid()
        weights = n / variances
        correction = ((1 - weights / weights.sum())**2 / (n - 1)).sum()
        denominator = 1 + 2 * (k - 2) * correction / (k**2 - 1)
    else:
        weights, denominator = n, within
    if denominator <= 0:
        raise _invalid()
    between = np.dot(weights, (means - np.average(means, weights=weights))**2)
    _match(f, between / (k - 1) / denominator)


def _probability(actual, expected):
    """Keep the same significance decisions even very close to a reporting boundary."""
    if (not 0 <= actual <= 1 or not math.isclose(actual, expected, abs_tol=1e-300, rel_tol=2e-7)
            or any((actual < cut) != (expected < cut) for cut in (.05, .01, .001))):
        raise _invalid()


def _indicator_frame(complete, refs, reference):
    """Expand the original factor after listwise deletion, independently of any compiled codes."""
    import pandas as pd

    columns = []
    for i, ref in enumerate(refs):
        values = complete[i]
        if not ref.continuous and set(values) != set(ref.levels):
            raise _invalid()
        if ref.key == reference["field"]:
            for code, label in zip(ref.levels, ref.level_names, strict=True):
                if label != reference["level"]:
                    columns.append(values.eq(code).astype(float))
        else:
            columns.append(values)
    return pd.concat(columns, axis=1, ignore_index=True)


def check_regression_design(ctx, refs, reference):
    """Reject absent groups or a singular design before producing runnable syntax."""
    import numpy as np
    import pandas as pd
    from .plan import PlanError

    raw = pd.concat([_values(ctx, ref) for ref in refs], axis=1, ignore_index=True).dropna()
    for i, ref in enumerate(refs):
        if not ref.continuous and set(raw[i]) != set(ref.levels):
            raise PlanError(L(f"“{ref.title}”有组别在完整个案中没有有效样本，无法估计组间差异。",
                              f"A level of “{ref.title}” has no complete cases. Its contrast cannot be estimated."))
    frame = _indicator_frame(raw, refs, reference)
    x = pd.get_dummies(frame.iloc[:, 1:], drop_first=True, dtype=float).to_numpy(dtype=float)
    if (len(raw) <= len(frame.columns) or raw[0].nunique() < 2 or not np.isfinite(x).all()
            or np.linalg.matrix_rank(x - x.mean(axis=0)) != x.shape[1]):
        raise PlanError(L("完整个案不足或预测变量完全共线，无法估计这组回归系数。",
                          "Too few complete cases or exact collinearity prevent estimation of these coefficients."))


def _regression(values, refs, table, evidence):
    """Independent listwise OLS with an intercept, using the original predictor coding."""
    import numpy as np
    from scipy.special import fdtrc, stdtr
    from . import results

    for i, ref in enumerate(refs[1:], 1):
        if not ref.continuous:
            _labels(ref)
            if len(ref.levels) != 2 or set(values[i]) != set(ref.levels):
                raise _invalid()
            if ref.is_string:
                values[i] = values[i].map(dict(zip(ref.levels, ref.codes_used)))
    y = values[0].to_numpy(dtype=float)
    x = values.iloc[:, 1:].to_numpy(dtype=float)
    n, p = x.shape
    df = n - p - 1
    if df <= 0 or not np.isfinite(x).all() or not np.isfinite(y).all() or not np.ptp(y):
        raise _invalid()
    # Centre the design before solving, then transform the intercept and its
    # variance back to the original units. This also handles large group codes.
    centered = x - x.mean(axis=0)
    scale = np.linalg.norm(centered, axis=0)
    if not (scale > 0).all():
        raise _invalid()
    z = centered / scale
    if np.linalg.matrix_rank(z) != p:
        raise _invalid()
    q, r = np.linalg.qr(z, mode="reduced")
    inverse = np.linalg.inv(r) / scale[:, None]
    slopes = inverse @ (q.T @ (y - y.mean()))
    coeff = np.r_[y.mean() - x.mean(axis=0) @ slopes, slopes]
    fitted = y.mean() + centered @ slopes
    residual = y - fitted
    ss = np.sum((y - y.mean()) ** 2)
    explained = np.sum((fitted - y.mean()) ** 2)
    error = residual @ residual
    mse = error / df
    if not (mse > 0 and explained > 0):
        raise _invalid()
    f = explained / p / mse
    for actual, expected_row in zip(evidence["sums"], ((explained, p, explained / p),
                                                      (error, df, mse), (ss, n - 1)), strict=True):
        for value, expected_value in zip(actual, expected_row, strict=True):
            _match(value, expected_value)
    _match(evidence["f"], f)
    _probability(evidence["p"], fdtrc(p, df, f))
    _match(evidence["r"], math.sqrt(explained / ss))
    _match(evidence["r2"], explained / ss)
    _match(evidence["adjusted"], 1 - mse / (ss / (n - 1)))
    _match(evidence["error"], math.sqrt(mse))
    if evidence["durbin_watson"] is not None:
        _match(evidence["durbin_watson"], np.sum(np.diff(residual) ** 2) / error)
    variances = np.sum(inverse ** 2, axis=1)
    constant = 1 / n + np.sum((x.mean(axis=0) @ inverse) ** 2)
    errors = np.sqrt(mse * np.r_[constant, variances])
    for i, (b, se, term, row) in enumerate(zip(coeff, errors, evidence["terms"], table["rows"], strict=True)):
        _match(term["b"], b)
        _match(term["se"], se)
        _match(term["t"], b / se)
        _probability(term["p"], 2 * stdtr(df, -abs(b / se)))
        if i:
            _match(term["beta"], b * scale[i - 1] / math.sqrt(ss))
            _match(term["vif"], variances[i - 1] * scale[i - 1] ** 2)
        elif term["beta"] is not None or term["vif"] is not None:
            raise _invalid()
        if row != results._coef_row(refs[i].title if i else row[0], term):
            raise _invalid()
    series = (fitted, residual, (fitted - fitted.mean()) / fitted.std(ddof=1), residual / math.sqrt(mse))
    for col, (count, mean, sd, low, high) in zip(series, evidence["residuals"], strict=True):
        if count != n:
            raise _invalid()
        _match(mean, col.mean())
        _match(sd, col.std(ddof=1))
        # SPSS 27 records the extrema at single precision.
        _match(low, col.min())
        _match(high, col.max())


def _chisq(values, refs, table, evidence):
    import numpy as np
    import pandas as pd

    a, b = refs
    counts = pd.crosstab(values[0], values[1]).reindex(index=a.levels, columns=b.levels).to_numpy()
    if (table["head"][1:-1] != b.level_names or table["head"][0] != a.title
            or [row[0] for row in table["rows"][:-1]] != a.level_names
            or table["rows"][-1][1:-1] != [str(x) for x in counts.sum(axis=0)]):
        raise _invalid()
    for observed, row in zip(counts, table["rows"][:-1], strict=True):
        if row[-1] != str(observed.sum()):
            raise _invalid()
        for cell, n in zip(row[1:-1], observed, strict=True):
            if not re.match(rf"^{n}\s*[(（]", cell):
                raise _invalid()
    expected = np.outer(counts.sum(axis=1), counts.sum(axis=0)) / len(values)
    if not (expected > 0).all():
        raise _invalid()
    x2, df = evidence
    _match(x2, ((counts - expected)**2 / expected).sum())
    _match(df, (len(a.levels) - 1) * (len(b.levels) - 1))


def verify_procedure(ctx, step, spec, table, selected):
    """Independently check native aggregates from exactly the rows used by each template."""
    import pandas as pd
    from . import contrast, plan, results

    method = spec["method"]
    fields = (["group", "targets"] if method in {"ttest", "anova"} else
              ["outcome", "predictors"] if method == "regression" else ["targets"])
    original = [ref for field in fields for ref in plan._refs(ctx, step, field)]
    if method == "regression":
        if step.get("controls", []) != spec.get("regression_controls", []):
            raise _invalid()
        original.extend(plan._refs(ctx, step, "controls", 0))
    for current, saved in zip(original, spec["refs"], strict=True):
        # Titles can be translated on replay. Scoring, codes and reference levels cannot change.
        if current.scale and saved.scale:
            current = replace(current, title=saved.title, scale=current.scale | {"name": saved.scale["name"]})
        if not current.continuous:
            _labels(current)
        column = saved.column_used if current.is_string else current.column
        if replace(current, column_used=column) != saved:
            raise _invalid()
    refs, rows = results._tidy(spec["refs"]), table["rows"]
    if method != "correlation":
        evidence = table["selection_stats"]
    if method == "reliability":
        for ref, (n, alpha, stats), row in zip(refs, evidence, rows, strict=True):
            items = pd.concat(_items(ctx, ref), axis=1).reindex(selected).dropna()
            k = len(ref.scale["items"])
            variance = items.sum(axis=1).var()
            if (n != len(items) or k < 2 or not variance > 0
                    or row != [ref.scale["name"], str(k), str(len(items)), results.bare(alpha)]):
                raise _invalid()
            _match(alpha, k / (k - 1) * (1 - items.var().sum() / variance))
            for (_, col), moments in zip(items.items(), stats, strict=True):
                _moments(col, moments)
        return

    frame = pd.concat([_values(ctx, ref) for ref in refs], axis=1, ignore_index=True).reindex(selected)
    if method == "correlation":
        _correlations(frame, spec, table)
    elif method in {"ttest", "anova"}:
        group, *targets = refs
        order = range(len(group.levels))
        if method == "anova" and anova.options(step) != anova.options(spec):
            raise _invalid()
        if method == "ttest":
            choice = spec.get("contrast") or {}
            if ("order" in step or "row" in step) and plan._contrast(group, step, "") != choice:
                raise _invalid()
            order = contrast.indices(group, choice)
        for i, (target, (stats, *test)) in enumerate(zip(targets, evidence, strict=True)):
            samples = [frame.loc[frame[0] == level, i + 1].dropna() for level in group.levels]
            for j, index in enumerate(order):
                _moments(samples[index], stats[index], rows[i * len(order) + j][3:5])
            if method == "ttest" and choice:
                c = table["contrasts"][i]
                if (c["outcome"] != target.key or c["row"] != test[0]
                        or c["groups"] != [group.level_names[k] for k in order]):
                    raise _invalid()
                left, right = (samples[k] for k in order)
                _match(c["difference"], left.mean() - right.mean())
                _match(c["t"], test[1] if order[0] == 0 else -test[1])
            if method == "anova" and step.get("omnibus", "auto") != "auto":
                if test[0] is not (step["omnibus"] == "welch"):
                    raise _invalid()
            _group_test(samples, method, test)
    elif method == "descriptives":
        _descriptives(frame, refs, table, evidence)
    elif method == "paired":
        complete = frame.dropna()
        stats, t = evidence
        for i, (moments, row) in enumerate(zip(stats, rows, strict=True)):
            _moments(complete[i], moments, row[2:4])
        diff = complete[0] - complete[1]
        if not diff.std() > 0:
            raise _invalid()
        _match(t, diff.mean() * math.sqrt(len(diff)) / diff.std())
    elif method == "regression":
        complete = frame.dropna().copy()
        if "reference" in step:
            from . import regression_terms
            regression_terms.resolve(ctx, step, original)
            if any(name.upper() in ctx.taken for name in spec["indicators"]):
                raise _invalid()
            complete = _indicator_frame(complete, refs, step["reference"])
            refs = regression_terms.expand(refs, spec)
        _regression(complete, refs, table, evidence)
    elif method == "chisq":
        _chisq(frame.dropna(), refs, table, evidence)
    else:
        raise _invalid()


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
    rows = ctx.ds.frame.index if sel["mode"] == "adjust" else selected_rows(ctx, spec)
    values = pd.concat(cols, axis=1).reindex(rows)
    selected = len(values)
    complete = values.dropna()
    if len(complete) <= len(refs) or not np.isfinite(complete.to_numpy(dtype=float)).all():
        raise _invalid()
    if spec["kind"] == "spearman":
        complete = complete.rank(method="average")
    x = complete.to_numpy(dtype=float)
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
