"""Check native OMS inference against sufficient statistics, without replacing SPSS results."""

from __future__ import annotations

import math
import re
import unicodedata
from itertools import combinations
from typing import NamedTuple

from scipy import special

from . import adjusted, anova, contrast, results as r
from .lang import L


def _require(ok):
    if not ok:
        raise ValueError("inconsistent inference")


def _same(value, expected):
    _require(math.isfinite(value) and math.isfinite(expected)
             and math.isclose(value, expected, rel_tol=1e-8, abs_tol=1e-8))


def _probability(p, expected):
    # OMS stores unrounded probabilities even when the Viewer shows .000.
    _require(0 <= p <= 1 and 0 <= expected <= 1
             and math.isclose(p, expected, rel_tol=2e-7, abs_tol=1e-300))


def _number(cell):
    """Use the native value. Check recognizable display formats at their own precision."""
    x = cell.value
    _require(x is not None and math.isfinite(x))
    text = unicodedata.normalize("NFKC", cell.text or "").strip().replace("−", "-")
    match = re.fullmatch(r"([<>]?)\s*([-+]?(?:\d+[.,]?\d*|[.,]\d+))([eE][+-]?\d+)?\**", text)
    if match:
        op, mantissa, exponent = match.groups()
        mantissa = mantissa.replace(",", ".")
        shown = float(mantissa + (exponent or ""))
        digits = len(mantissa.partition(".")[2])
        # A single separator can also be a thousands separator in either locale.
        if not exponent and re.fullmatch(r"[-+]?[1-9]\d{0,2}\.\d{3}", mantissa):
            if abs(x - float(mantissa.replace(".", ""))) <= .5:
                return x
        if op:
            _require(x < shown if op == "<" else x > shown)
        else:
            unit = 10.0 ** (int(exponent[1:] if exponent else 0) - digits)
            _require(math.isfinite(shown) and math.isclose(x, shown, rel_tol=1e-12, abs_tol=.50000001 * unit))
    return x


def _matches(pattern, label):
    return isinstance(label, str) and re.search(pattern, label.strip(), re.I)


def _row(cells, pattern):
    return [c for c in cells if any(_matches(pattern, x) for x in c.path[:-1])]


def _field(cells, pattern, *, optional=False):
    found = [c for c in cells if _matches(pattern, c.path[-1])]
    if not found and optional:
        return None
    cell, = found
    if optional and cell.value is None and cell.text.strip() in {"", ".", "—"}:
        return None
    return _number(cell)


def _check(cells, pattern, expected, *, optional=False):
    value = _field(cells, pattern, optional=optional)
    if value is not None:
        _same(value, expected)
    return value


def _maybe_table(tabs, kind):
    return r._only_table(tabs, kind) if any(t.kind == kind for t in tabs) else None


def _outcome(t, column, unnamed=False):
    # Keep the exact cells supplied to verify, including raw group codes.
    cells = [r.Cell(c.path[1:], c.value, c.text) for c in t.cells if c.path[0] == column]
    if not cells and unnamed and r._outcome(t, column, allow_unnamed=True) is t:
        return t.cells
    _require(cells)
    return cells


def _count(n, minimum=1):
    _require(math.isfinite(n) and n >= minimum and n == int(n))
    return int(n)


def _two_sided(cells):
    def label(c):
        return " ".join(x for x in c.path[1:] if isinstance(x, str)) or c.path[-1]

    ps = [c for c in cells if _matches(r.P, c.path[-1]) or _matches(r.P2, c.path[-1])]
    both = [c for c in ps if _matches(r.P2, label(c))]
    p, = both or [c for c in ps if not _matches(r"单侧|单尾|1-tailed|one-sided", label(c))]
    return _number(p)


_SE = r"^(?:标准误差?(?:平均值|均值|差值)?|Std\.?\s*Error(?: Mean| Difference)?)$"
_DIFF = r"^(?:Mean Difference|平均值差值|均值差(?:值)?|平均值差异|平均差值)$"
_LOW = r"^(?:Lower(?: Bound)?|下限|下界)$"
_HIGH = r"^(?:Upper(?: Bound)?|上限|上界)$"


def _confidence_levels(cells):
    return {float(m.replace(",", ".")) for c in cells for x in c.path[:-1] if isinstance(x, str)
            for m in re.findall(r"(\d+(?:[.,]\d+)?)\s*[%％]", x)}


def _interval(cells, mean, se, df, required=False):
    bounds = [c for c in cells if _matches(_LOW, c.path[-1]) or _matches(_HIGH, c.path[-1])]
    if not bounds and not required:
        return None
    # A non-default confidence level must never be presented as a 95% interval.
    levels = _confidence_levels(bounds)
    if levels and levels != {95}:
        _require(not required)
        return None
    half = special.stdtrit(df, .975) * se
    lo = _check(bounds, _LOW, mean - half, optional=not required)
    hi = _check(bounds, _HIGH, mean + half, optional=not required)
    return lo, hi


class _Group(NamedTuple):
    n: int
    mean: float
    sd: float

    @property
    def variance_of_mean(self):
        return self.sd ** 2 / self.n


def _group(cells):
    n = _count(_field(cells, r.N), 2)
    mean, sd = _field(cells, r.MEAN), _field(cells, r.SD)
    _require(sd >= 0)
    se = sd / math.sqrt(n)
    _check(cells, _SE, se, optional=True)
    _interval(cells, mean, se, n - 1)
    return _Group(n, mean, sd)


def _welch_pair(a, b):
    u, v = a.variance_of_mean, b.variance_of_mean
    return math.sqrt(u + v), (u + v) ** 2 / (u ** 2 / (a.n - 1) + v ** 2 / (b.n - 1))


def _effect(cells, diff, sd):
    row = _row(cells, r.COHEN)
    _check(row, r"^(Standardizer|标准化量|标准化因子)$", sd, optional=True)
    return _check(row, r.POINT, diff / sd, optional=True)


def _t(cells, diff, se, df, *, paired=False, required_ci=False):
    _require(se > 0 and math.isfinite(se) and df > 0)
    t = _check(cells, r"^t$", diff / se)
    d = _check(cells, r.DF, df)
    p = _two_sided(cells)
    _probability(p, 2 * special.stdtr(d, -abs(t)))
    estimate = _check(cells, r.MEAN if paired else _DIFF, diff, optional=not required_ci)
    _check(cells, _SE, se, optional=True)
    ci = _interval(cells, diff, se, d, required_ci)
    return t, d, p, estimate, ci


def _reported(table, i, name, stat, df, p, digits=2):
    if table is not None:
        k = max(j for j, label in enumerate(table["head"]) if label == name)
        _require(table["rows"][i][k:k + 3] == [r.num(stat, digits) + r.star(p), df, r._pcell(p)])


def _reported_groups(table, start, groups, *, paired=False, effect=None):
    if table is None:
        return
    k = 1 if paired else 2
    for i, g in enumerate(groups, start):
        _require(table["rows"][i][k:k + 3] == [r.df(g.n), r.num(g.mean), r.num(g.sd)])
    if effect is not None:
        _require(table["head"][-1] == "Cohen's d" and table["rows"][start][-1] == r.num(effect))


def _levene(cells, d1, d2):
    f = _field(cells, r"^(F|Levene Statistic|莱文统计量?)$", optional=True)
    _check(cells, r"^(自由度|df)\s*1$", d1, optional=True)
    _check(cells, r"^(自由度|df)\s*2$", d2, optional=True)
    p = _field(cells, r.P)
    _require(0 <= p <= 1)
    if f is not None:
        _require(f >= 0)
        _probability(p, special.fdtrc(d1, d2, f))
    return p


def _independent(spec, tabs, table):
    g, *deps = spec["refs"]
    choice = spec.get("contrast")
    requested = choice["row"] if choice else "auto"
    sign = 1 if contrast.indices(g, choice)[0] == 0 else -1
    stats = r._only_table(tabs, "Group Statistics")
    test = r._only_table(tabs, "Independent Samples Test")
    effect = _maybe_table(tabs, "Independent Samples Effect Sizes")
    for i, y in enumerate(deps):
        groups = _outcome(stats, y.column)
        a, b = (_group([c for c in groups if key in c.path]) for key in r._levels(g))
        diff, df = a.mean - b.mean, a.n + b.n - 2
        pooled = math.sqrt(((a.n - 1) * a.sd ** 2 + (b.n - 1) * b.sd ** 2) / df)
        _require(pooled > 0)
        estimates = {"pooled": (pooled * math.sqrt(1 / a.n + 1 / b.n), df),
                     "welch": _welch_pair(a, b)}
        cells = _outcome(test, y.column)
        selected, _, _, chosen, *_ = r._t_rows(cells, requested)
        checked = {}
        rows = {selected: chosen}
        # The other assumption may be omitted or unidentified on a localized export.
        other = "pooled" if selected == "welch" else "welch"
        pattern = (r"^(Equal variances assumed|假[定设](等方差|方差相等))$" if other == "pooled"
                   else r"^(Equal variances not assumed|不假[定设](等方差|方差相等))$")
        alternative = [c for c in cells if _matches(pattern, c.path[0])]
        if any(c.value is not None and _matches("^t$", c.path[-1]) for c in alternative):
            rows[other] = alternative
        for which, row in rows.items():
            start, = (j for j, c in enumerate(row) if c.path[-1].strip() == "t")
            if which == "pooled" and requested == "auto":
                equal = _levene(row[:start], 1, df) > .05
                _require(selected == ("pooled" if equal else "welch"))
            checked[which] = _t(row[start:], diff, *estimates[which],
                                required_ci=bool(choice) and which == selected)
        t, d, p, estimate, ci = checked[selected]
        size = _effect([c for c in effect.cells if c.path[0] == y.column], diff, pooled) if effect else None
        printed_df = r.num(d, 3) if choice and not float(d).is_integer() else r.df(d)
        _reported(table, 2 * i, "t", sign * t, printed_df, p, 3 if choice else 2)
        _reported_groups(table, 2 * i, (a, b) if sign == 1 else (b, a),
                         effect=sign * size if size is not None else None)
        if choice and table is not None:
            item = table["contrasts"][i]
            _require(item["row"] == selected and item["outcome"] == y.key and item["p"] == r._pcell(p))
            _same(item["t"], sign * t)
            _same(item["df"], d)
            _same(item["difference"], sign * estimate)
            _require(item["ci95"] == list(ci if sign == 1 else (-ci[1], -ci[0])))
            _require(item["cohen_d"] == (sign * size if size is not None else None))


def _correlation_p(coef, df, p):
    _require(-1 <= coef <= 1 and df > 0)
    if abs(coef) == 1:
        _probability(p, 0)
    else:
        t = abs(coef) * math.sqrt(df / ((1 - coef) * (1 + coef)))
        _probability(p, 2 * special.stdtr(df, -t))


def _paired(spec, tabs, table):
    stats = r._only_table(tabs, "Paired Samples Statistics")
    test = r._only_table(tabs, "Paired Samples Test").cells
    a, b = (_group([c for c in stats.cells if ref.column in c.path]) for ref in spec["refs"])
    _require(a.n == b.n)
    sd = _field(test, r.SD, optional=True)
    if sd is None:
        se = _field(test, _SE, optional=True)
        if se is not None:
            sd = se * math.sqrt(a.n)
    corr = _maybe_table(tabs, "Paired Samples Correlations")
    if corr:
        _check(corr.cells, r.N, a.n, optional=True)
        coef = _field(corr.cells, r"^(Correlation|相关性|相关)$", optional=True)
        if coef is not None:
            _require(-1 <= coef <= 1 and a.sd > 0 and b.sd > 0)
            covariance_sd = math.sqrt((a.sd - b.sd) ** 2 + 2 * (1 - coef) * a.sd * b.sd)
            if sd is None:
                sd = covariance_sd
            _same(sd, covariance_sd)
            if a.n > 2 and any(_matches(r.P, c.path[-1]) or _matches(r.P2, c.path[-1]) for c in corr.cells):
                _correlation_p(coef, a.n - 2, _two_sided(corr.cells))
    _require(sd is not None and sd > 0 and abs(a.sd - b.sd) - 1e-8 <= sd <= a.sd + b.sd + 1e-8)
    diff = a.mean - b.mean
    t, d, p, *_ = _t(test, diff, sd / math.sqrt(a.n), a.n - 1, paired=True)
    _reported(table, 0, "t", t, r.df(d), p)
    effect = _maybe_table(tabs, "Paired Samples Effect Sizes")
    size = _effect(effect.cells, diff, sd) if effect else None
    _reported_groups(table, 0, (a, b), paired=True, effect=size)


def _posthoc(cells, levels, groups, mse, tukey):
    """Check selected pairwise estimates, uncertainty and reciprocal adjusted p-values."""
    method = r"^(图基|Tukey)" if tukey else r"^(盖姆斯|Games[\s–-]*Howell)"
    pairs = {}
    for c in _row(cells, method):
        pair = tuple(x for x in c.path if isinstance(x, r._Level))
        pairs.setdefault(pair, []).append(c)
    comparisons = math.comb(len(groups), 2)
    residual_df = sum(g.n - 1 for g in groups)
    for i, j in combinations(range(len(groups)), 2):
        a, b = groups[i], groups[j]
        if tukey:
            se, df = math.sqrt(mse * (1 / a.n + 1 / b.n)), residual_df
        else:
            se, df = _welch_pair(a, b)
        # The studentized range is the maximum of the pairwise contrasts.
        # Its tail lies between the single-pair probability and the union bound.
        raw = 2 * special.stdtr(df, -abs(a.mean - b.mean) / se)
        ps = []
        for x, y in ((i, j), (j, i)):
            row = pairs[levels[x], levels[y]]
            diff = groups[x].mean - groups[y].mean
            _check(row, r"^(平均值差|均值差|Mean Difference)", diff)
            _check(row, _SE, se, optional=True)
            p = _field(row, r.P)
            _require(0 <= p <= 1 and raw - 1e-5 <= p <= comparisons * raw + 1e-5)
            ps.append(p)
            lo, hi = (_field(row, label, optional=True) for label in (_LOW, _HIGH))
            if lo is not None and hi is not None:
                _same((lo + hi) / 2, diff)
                _require(lo <= diff <= hi)
                if _confidence_levels(row) == {95} and abs(p - .05) > 1e-5:
                    _require((p < .05) == (lo > 0 or hi < 0))
        _probability(*ps)


def _anova(spec, tabs, table):
    g, *deps = spec["refs"]
    levels = r._levels(g)
    k = len(levels)
    _require(k >= 2)
    for i, y in enumerate(deps):
        def cells(*kinds):
            return _outcome(r._only_table(tabs, *kinds), y.column, unnamed=len(deps) == 1)

        stats = cells("Descriptives")
        groups = [_group([c for c in stats if level in c.path]) for level in levels]
        n = sum(a.n for a in groups)
        mean = math.fsum(a.n * a.mean for a in groups) / n
        ssb = math.fsum(a.n * (a.mean - mean) ** 2 for a in groups)
        ssw = math.fsum((a.n - 1) * a.sd ** 2 for a in groups)
        d1, d2 = k - 1, n - k
        msb, mse = ssb / d1, ssw / d2
        _require(mse > 0 and math.isfinite(mse))
        total = [c for c in _row(stats, r"^(总计|合计|Total)$") if not any(isinstance(x, r._Level) for x in c.path)]
        if total:
            _check(total, r.N, n)
            _check(total, r.MEAN, mean, optional=True)
            _check(total, r.SD, math.sqrt((ssb + ssw) / (n - 1)), optional=True)
        hom = cells("Test of Homogeneity of Variance", "Tests of Homogeneity of Variances",
                    "Test of Homogeneity of Variances")
        base = _row(hom, r"^(基于平均值|基于均值|Based on Mean)$") or [c for c in hom if len(c.path) == 1]
        welch = anova.use_welch(spec, _levene(base, d1, d2))
        ordinary = cells("ANOVA")
        between = _row(ordinary, r"^(组间|Between Groups)$")
        within = _row(ordinary, r"^(组内|Within Groups)$")
        combined = _row(ordinary, r"^(总计|合计|Total)$")
        for row, ss, df in ((between, ssb, d1), (within, ssw, d2), (combined, ssb + ssw, n - 1)):
            _check(row, r"^(平方和|Sum of Squares)$", ss, optional=True)
            _check(row, r.DF, df, optional=row is combined or welch)
            _check(row, r"^(均方|Mean Square)$", ss / df, optional=True)
        f = _check(between, "^F$", msb / mse, optional=welch)
        p = _field(between, r.P, optional=welch)
        if p is not None:
            _probability(p, special.fdtrc(d1, d2, msb / mse))

        robust = cells("Robust Tests of Equality of Means")
        row = _row(robust, "^(韦尔奇|Welch)$") or [c for c in robust if len(c.path) == 1]
        if welch or any(c.value is not None for c in row):
            weights = [1 / a.variance_of_mean for a in groups]
            total_w = math.fsum(weights)
            weighted = math.fsum(w * a.mean for w, a in zip(weights, groups)) / total_w
            numerator = math.fsum(w * (a.mean - weighted) ** 2 for w, a in zip(weights, groups)) / d1
            correction = math.fsum((1 - w / total_w) ** 2 / (a.n - 1) for w, a in zip(weights, groups))
            expected = numerator / (1 + 2 * (k - 2) * correction / (k ** 2 - 1))
            denominator_df = (k ** 2 - 1) / (3 * correction)
            _check(row, r"^(自由度|df)\s*1$", d1, optional=not welch)
            df = _check(row, r"^(自由度|df)\s*2$", denominator_df, optional=not welch)
            statistic = _check(row, r"^(统计量?|Statistic|F)$", expected, optional=not welch)
            prob = _field(row, r.P, optional=not welch)
            if prob is not None:
                _probability(prob, special.fdtrc(d1, denominator_df, expected))
            if welch:
                f, d2, p = statistic, df, prob
        _reported(table, i * k, "F", f, f"{r.df(d1)}, {r.df(d2)}", p)
        _reported_groups(table, i * k, groups)
        selected = anova.comparisons(spec, welch, p)
        if selected != "none":
            _posthoc(cells("Multiple Comparisons"), levels, groups, mse, selected == "tukey")


def _correlation(spec, tabs, table):
    refs = spec["refs"]
    cols = [ref.column for ref in refs]
    matrix = r._only_table(tabs, "Correlations")
    desc = _maybe_table(tabs, "Descriptive Statistics")
    for c in matrix.cells:
        if c.path[-3] in cols and c.path[-1] in cols:
            _require(not _matches(r"单侧|单尾|1-tailed|one-sided", c.path[-2]))
            if c.value is not None:
                _number(c)
    if spec.get("controls"):
        columns = adjusted._columns(refs, spec["controls"])
        n, controls = adjusted._sample(desc, columns)
        for column in columns:
            row = [c for c in desc.cells if c.path[0] == column]
            _check(row, r.N, n)
            _field(row, r.MEAN, optional=True)
            sd = _field(row, r.SD, optional=True)
            _require(sd is None or sd > 0)
        df = n - len(columns)
        coef, p = adjusted._matrix(matrix, columns, controls, df)
        pairs = [(0, 1, coef, p, n, df)]
    else:
        values = r._correlation_cells(matrix, spec.get("kind"))
        sizes = {}
        for col in cols:
            if (col, col, "r") in values:
                _same(values[col, col, "r"], 1)
            if (col, col, "n") in values:
                sizes[col] = _count(values[col, col, "n"], 3)
        pairs = []
        for i, j in combinations(range(len(cols)), 2):
            a, b = cols[i], cols[j]
            coef, p, n = (values[a, b, key] for key in ("r", "p", "n"))
            n = _count(n, 3)
            _require(n <= min(sizes.get(a, n), sizes.get(b, n)))
            for key, value in zip(("r", "p", "n"), (coef, p, n)):
                if (b, a, key) in values:
                    _require(values[b, a, key] == value)
            pairs.append((i, j, coef, p, n, n - 2))
        if desc:
            for i, col in enumerate(cols):
                row = [c for c in desc.cells if c.path[0] == col]
                if col in sizes:
                    _check(row, r.N, sizes[col], optional=True)
                sd = _field(row, r.SD, optional=True)
                _require(sd is None or sd > 0)
                mean = _field(row, r.MEAN, optional=True)
                if table is not None and mean is not None and sd is not None:
                    _require(table["rows"][i][1:3] == [r.num(mean), r.num(sd)])
    for index, (i, j, coef, p, n, df) in enumerate(pairs):
        _correlation_p(coef, df, p)
        if table is not None:
            _require(table["pair_counts"][index][-1] == n)
            _require(table["rows"][j][i - len(cols)] == r.bare(coef) + r.star(p))
            if "coefficient" in table:
                _same(table["coefficient"], coef)
            if "pair_coefficients" in table:
                _same(table["pair_coefficients"][index], coef)


def _chisq(spec, tabs, table):
    tests = r._only_table(tabs, "Chi Square Tests")
    measures = r._only_table(tabs, "Symmetric Measures")
    counts = _maybe_table(tabs, "Crosstabulation")
    valid = r"^(有效个案数|N of Valid Cases)$"
    value = r"^(值|Value)$"
    n = _count(_field(_row(tests.cells, valid), value))
    _check(_row(measures.cells, valid), value, n, optional=True)
    pearson = _row(tests.cells, r"^(皮尔逊卡方|Pearson Chi-Square)$")
    x = _field(pearson, value)
    df = _count(_field(pearson, r.DF))
    p = _field(pearson, r"^(渐进|渐近|Asymp)")
    _require(x >= 0 and [x, df, p] == [c.value for c in tests.cells[:3]])
    aa, bb = map(r._levels, spec["refs"])
    _require(len(aa) >= 2 and len(bb) >= 2 and df == (len(aa) - 1) * (len(bb) - 1))
    if counts:
        observed, expected = {}, {}
        for c in counts.cells:
            pair = tuple(x for x in c.path if isinstance(x, r._Level))
            if len(pair) != 2:
                continue
            if "计数" in c.path or "Count" in c.path:
                target = observed
            elif "期望计数" in c.path or "Expected Count" in c.path:
                target = expected
            else:
                continue
            _require(pair not in target)
            target[pair] = _number(c)
        _require(all(_count(v, 0) == v for v in observed.values()) and sum(observed.values()) == n)
        rows = {a: sum(observed[a, b] for b in bb) for a in aa}
        cols = {b: sum(observed[a, b] for a in aa) for b in bb}
        parts = []
        for a in aa:
            for b in bb:
                e = rows[a] * cols[b] / n
                _require(e > 0)
                if (a, b) in expected:
                    _same(expected[a, b], e)
                parts.append((observed[a, b] - e) ** 2 / e)
        _same(x, math.fsum(parts))
    _probability(p, special.chdtrc(df, x))
    for pattern, divisor in ((r"克莱姆|Cram[eé]r", min(len(aa), len(bb)) - 1), ("^Phi$", 1)):
        row = _row(measures.cells, pattern)
        if not row and pattern == "^Phi$":
            continue
        effect = _field(row, value)
        if pattern == "^Phi$" and df == 1:
            effect = abs(effect)
        _require(effect >= 0)
        _same(effect, math.sqrt(x / (n * divisor)))
        if pattern != "^Phi$":
            _require(effect <= 1)
            if table is not None:
                note = table["note"]
                _require(f"χ²({df}, N = {n}) = {r.num(x)}{r.star(p)}" in note
                         and r.pval(p) in note and f"V = {r.bare(effect)}" in note)
        prob = _field(row, r.P, optional=True)
        if prob is not None:
            _probability(prob, p)


def verify(spec: dict, tabs: list, table: dict | None) -> None:
    """Verify a single reader's native procedure. Leave the report and OMS tables unchanged."""
    check = {"ttest": _independent, "paired": _paired, "anova": _anova,
             "correlation": _correlation, "chisq": _chisq}.get(spec["method"])
    if check is None:
        return
    try:
        check(spec, tabs, table)
    except (ArithmeticError, AttributeError, IndexError, KeyError, StopIteration, TypeError, ValueError) as exc:
        raise ValueError(L("SPSS 原表的统计量不完整或相互矛盾。",
                           "SPSS statistics are incomplete or inconsistent.")) from exc
