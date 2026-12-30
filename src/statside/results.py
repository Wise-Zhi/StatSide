"""Populate manuscript templates and three-line tables directly from SPSS output without recalculating values or using AI."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from math import isfinite

from . import anova, contrast, lang, sense
from . import free as free_
from .lang import L, live

NS = "{http://www.ibm.com/software/analytics/spss/xml/oms}"
COMMANDS = {
    "descriptives": {"Frequencies", "Descriptives"}, "reliability": {"Reliability"}, "correlation": {"Correlations", "Non Par Corr"},
    "ttest": {"T-Test"}, "paired": {"T-Test"}, "anova": {"Oneway"}, "chisq": {"Crosstabs"}, "regression": {"Regression"},
}
# Headers vary by output language. Accept both Chinese and English.
P = r"显著性|Sig"
P2 = r"(双尾|双侧|2-tailed|2-sided|Two-Sided)"
MEAN, SD, N, DF = r"^(平均值|均值|Mean)$", r"^(标准差|标准\s*偏差|Std\. ?Deviation)$", r"^(N|个案数)$", r"^(自由度|df)"
COHEN, POINT = r"^(Cohen|柯恩)", r"点估算|点估计|Point Estimate"

live(globals(), VAR=lambda: L("变量", "Variable"))


@dataclass(frozen=True, slots=True)
class _Level:
    """Match raw group codes without rounding to display precision or treating the string "1" as the number 1."""
    column: str
    value: float | str


class Cell:
    __slots__ = ("path", "value", "text")

    def __init__(self, path, value, text):
        self.path, self.value, self.text = path, value, text


class Table:
    def __init__(self, e: ET.Element, command: str = ""):
        self.element = e
        self.command = command
        self.kind = e.get("subType", "")
        self.cells = list(self._walk(e, ()))
        self.notes = [n.get("text", "") for n in e.iter(NS + "note")]

    def _walk(self, e, path):
        for c in e:
            tag = c.tag.removeprefix(NS)
            if tag == "cell":
                num = c.get("number")
                yield Cell(path, float(num) if num is not None else None, c.get("text", ""))
            elif tag in {"category", "group"}:
                var = c.get("varName")
                key = var
                if var and c.get("number"):
                    key = _Level(var, float(c.get("number")))
                elif var and c.get("string") is not None:
                    key = _Level(var, c.get("string").rstrip())
                elif var and tag == "group" and self.kind == "Crosstabulation":
                    # Group codes already include row and column variable names. Do not mistake names like Count or Total for headers.
                    yield from self._walk(c, path)
                    continue
                yield from self._walk(c, (*path, key or c.get("text", "")))
            elif tag == "dimension":
                yield from self._walk(c, path)

    def get(self, *want: str | _Level, last: str = "", unique: bool = False) -> float:
        """Each item in want must occur verbatim in the path. last is a regex for the final header level."""
        matches = (c for c in self.cells if all(w in c.path for w in want)
                   and (not last or isinstance(c.path[-1], str) and re.search(last, c.path[-1])))
        if unique or any(isinstance(w, _Level) for w in want):
            cell, = matches  # Group statistics require unique coordinates. Never silently take the first of several matches.
            value = cell.value
        else:
            value = next((c.value for c in matches if c.value is not None), None)
        if value is None:
            raise KeyError((self.kind, want, last))
        return value

    def rows(self) -> list[str | _Level]:
        return list(dict.fromkeys(c.path[0] for c in self.cells))


def num(x: float, d: int = 2) -> str:
    return f"{x:.{d}f}".replace("-", "−") if round(x, d) else f"{0:.{d}f}"


def bare(x: float, d: int = 2) -> str:
    """Follow APA style by omitting the leading zero for statistics bounded by 1 in magnitude, such as correlations, beta, and p."""
    return re.sub(r"^(−?)0\.", r"\1.", num(x, d))


def pval(p: float) -> str:
    return "p < .001" if p < 0.001 else f"p = {bare(p, 3)}"


def df(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else num(x)


def ms(t: Table, *want: str | _Level) -> str:
    return f"M = {num(t.get(*want, last=MEAN))}" + L("，", ", ") + f"SD = {num(t.get(*want, last=SD))}"


def _p(t: Table, *want: str) -> float:
    """Use only two-tailed results when newer SPSS versions report both one- and two-tailed tests."""
    try:
        return t.get(*want, last=P2)
    except KeyError:
        return t.get(*want, last=P)


def _table(tabs: list[Table], *kinds: str) -> Table:
    for t in tabs:
        if t.kind in kinds:
            return t
    raise KeyError(kinds)


def _only_table(tabs: list[Table], *kinds: str) -> Table:
    table, = (t for t in tabs if t.kind in kinds)
    return table


def _level(ref, i: int) -> _Level:
    if ref.is_string and ref.column_used == ref.column:  # SPSS groups by the original text when no numeric codes were assigned.
        return _Level(ref.column, str(ref.levels[i]).rstrip())
    return _Level(ref.column_used, float(ref.codes_used[i]))


def _levels(ref) -> list[_Level]:
    keys = [_level(ref, i) for i in range(len(ref.level_names))]
    if len(set(keys)) != len(keys):
        raise ValueError(ref.column_used)
    return keys


def _title(text: str) -> str:
    """Strip numbering and introductory wording from Wenjuanxing prompts for publication, leaving just the subject, such as gender."""
    return re.sub(r"^\s*\d+\s*(?:[、．:：]|\.(?!\d))\s*(?=\S)", "", text).removeprefix("您的").removeprefix("你的").removeprefix("Your ").removeprefix("your ") or text


def _tidy(refs: list) -> list:
    names = [_title(r.title) for r in refs]
    return refs if len(set(names)) < len(names) else [replace(r, title=n) for r, n in zip(refs, names)]


def _and(names: list[str]) -> str:
    if lang.now == "en":
        return " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + ", and " + names[-1]
    return "和".join([*(["、".join(names[:-1])] if names[1:] else []), names[-1]])


def star(p: float) -> str:
    return "***" if p < 0.001 else "**" if p < 0.01 else "*" if p < 0.05 else ""


def _pcell(p: float) -> str:
    return "<.001" if p < 0.001 else bare(p, 3)


def make_table(title: str, head: list[str], rows: list[list[str]], *notes: str) -> dict:
    """End the table note with definitions for only the significance markers used in the table."""
    used = {re.search(r"\**$", c)[0] for r in rows for c in r}
    stars = L("，", ", ").join(f"{s} p < {v}" for s, v in (("*", ".05"), ("**", ".01"), ("***", ".001")) if s in used)
    return {"title": title, "head": head, "rows": rows, "note": L("", " ").join(x for x in [*notes, stars + L("。", ".") if stars else ""] if x)}


def _maybe(f):
    """Leave unreadable supplementary values or tables blank so the main results remain available."""
    try:
        return f()
    except (KeyError, StopIteration, IndexError, TypeError, ValueError):
        return None


FREQ, PCT = r"^(频率|Frequency)$", r"^(有效百分比|Valid Percent)$"


def _frequency_sizes(tabs, column):
    """SPSS puts the variable on different axes for one and several frequency tables."""
    if not any(t.kind == "Statistics" for t in tabs):
        return []
    stats = _only_table(tabs, "Statistics")
    sizes = []
    for metric in ({"有效", "Valid"}, {"缺失", "Missing"}):
        value, = (c.value for c in stats.cells if len(c.path) == 3 and (
            c.path[0] == column and re.fullmatch(N, c.path[1]) and c.path[2] in metric
            or c.path[2] == column and re.fullmatch(N, c.path[0]) and c.path[1] in metric))
        if not isfinite(value) or not value.is_integer() or value < 0:
            raise ValueError(column)
        sizes.append(int(value))
    return sizes


def _descriptives(tabs, refs, extra):
    lines, rows, notes = [], [], []
    cat, con = [r for r in refs if not r.continuous], [r for r in refs if r.continuous]
    for r in refs:
        if r.continuous:
            t = next(t for t in tabs if t.kind == "Descriptive Statistics" and any(r.column in c.path for c in t.cells))
            lines.append(r.title + L("：", ": ") + ms(t, r.column) + L("，", ", ") + f"n = {df(t.get(r.column, last=N))}")
            n, m, s = df(t.get(r.column, last=N)), num(t.get(r.column, last=MEAN)), num(t.get(r.column, last=SD))
            lo, hi = (num(t.get(r.column, last=x)) for x in (r"^(最小值|Minimum)$", r"^(最大值|Maximum)$"))
            rows.append([r.title, "", n, "", m, s] if cat else [r.title, n, lo, hi, m, s])
        else:
            levels = _levels(r)
            t, = (t for t in tabs if t.kind == "Frequencies" and t.element.get("varName", r.column) == r.column
                  and any(x in levels for c in t.cells for x in c.path))
            valid = {x for c in t.cells if c.value is not None and re.search(PCT, c.path[-1])
                     for x in c.path if isinstance(x, _Level)}
            if valid.difference(levels):  # An unrecognized valid group code cannot be treated as a zero count caused by filtering.
                raise ValueError(r.column)
            parts = []
            for i, (key, name) in enumerate(zip(levels, r.level_names)):
                if any(key in c.path for c in t.cells):
                    n, pct = df(t.get(key, last=FREQ)), num(t.get(key, last=PCT), 1)
                else:  # SPSS omits this row when the user's filter excludes the entire group.
                    n, pct = "0", num(0, 1)
                parts.append(L(f"{name} {n} 人（{pct}%）", f"{name} {n} ({pct}%)"))
                rows.append([r.title if i == 0 else "", name, n, pct, *(["", ""] if con else [])])
            lines.append(r.title + L("：", ": ") + L("，", ", ").join(parts))
            sizes = _frequency_sizes(tabs, r.column)
            if sizes and (gone := sizes[1]):
                notes.append(L(f"{r.title}有 {df(gone)} 人缺失，百分比按有效人数计算。", f"{r.title} is missing for {df(gone)} people; percentages are based on valid answers."))
    head = [VAR, L("类别", "Category"), "n", "%", *(["M", "SD"] if con else [])] if cat else [VAR, "n", L("最小值", "Min"), L("最大值", "Max"), "M", "SD"]
    return L("样本情况已算好。", "The sample is described below."), lines, [], make_table(L("样本基本情况", "Sample Characteristics") if cat else L("各变量的描述统计", "Descriptive Statistics"), head, rows, *notes)


def _reliability(tabs, refs, extra):
    lines, low, rows = [], [], []
    cases = [t for t in tabs if t.kind == "Case Processing Summary"]
    for i, (r, t) in enumerate(zip(refs, [t for t in tabs if t.kind == "Reliability Statistics"], strict=True)):
        a = t.cells[0].value
        lines.append(L(f"{r.scale['name']}量表的内部一致性系数 Cronbach's α = {bare(a)}。", f"The internal consistency of the {r.scale['name']} scale was Cronbach's α = {bare(a)}."))
        n = _maybe(lambda: cases[i].cells[0].value) if len(cases) == len(refs) else None
        rows.append([r.scale["name"], df(t.get(last=r"^(项数|N of Items)$")), "" if n is None else df(n), bare(a)])
        if a < 0.7:
            low.append(L(f"{r.scale['name']}的 α 低于 .70，先检查反向题有没有标对，再看“删除项后的 Alpha”。", f"α for {r.scale['name']} is below .70. First check that the reverse-scored items are set correctly, then look at “Cronbach's Alpha if Item Deleted”."))
    table = make_table(L("各量表的内部一致性信度", "Internal Consistency of the Scales"), [L("量表", "Scale"), L("题数", "Items"), "n", "Cronbach's α"], rows)
    return (L("有量表的信度偏低。", "At least one scale has low reliability.") if low else L("信度可以接受（一般以 .70 为界）。", "Reliability is acceptable (the usual cut-off is .70).")), lines, low, table


def _correlation_cells(t: Table, kind):
    """Both procedures emit 'Correlations'. Verify the procedure and the statistic at each coordinate."""
    if kind in (None, "pearson") and t.command == "Correlations":
        labels = {"皮尔逊相关性", "Pearson Correlation"}
    elif kind == "spearman" and t.command == "Non Par Corr":
        labels = {"相关系数", "Correlation Coefficient"}
    else:
        raise ValueError

    cells = {}
    for c in t.cells:
        if kind == "spearman":
            method, row, label, col = c.path
            if method not in {"斯皮尔曼 Rho", "Spearman's rho"}:
                raise ValueError
        else:
            row, label, col = c.path
        if label in labels:
            stat = "r"
        elif re.match(P, label):
            stat = "p"
        elif re.fullmatch(N, label):
            stat = "n"
        else:
            raise ValueError
        key = row, col, stat
        if key in cells:
            raise ValueError
        cells[key] = c.value
    return cells


def _correlation(tabs, refs, extra):
    cells = _correlation_cells(_only_table(tabs, "Correlations"), extra)
    sym = "rs" if extra == "spearman" else "r"
    lines, hits, ns, pairs, coefficients = [], 0, [], [], []
    grid = [[""] * len(refs) for _ in refs]
    for i, a in enumerate(refs):
        grid[i][i] = "—"
        for j, b in enumerate(refs[i + 1:], i + 1):
            r, p, n = (cells[a.column, b.column, stat] for stat in ("r", "p", "n"))
            if (not all(isfinite(x) for x in (r, p, n)) or not -1 <= r <= 1
                    or not 0 <= p <= 1 or not n.is_integer() or n <= 2
                    or (r, p, n) != tuple(cells[b.column, a.column, k] for k in ("r", "p", "n"))):
                raise ValueError
            hits += p < 0.05
            how = L(f"呈显著{'正' if r > 0 else '负'}相关" if p < 0.05 else "相关不显著",
                    f"was significantly {'positively' if r > 0 else 'negatively'} correlated with" if p < 0.05 else "was not significantly correlated with")
            stat = f"{sym}({df(n - 2)}) = {bare(r)}"
            lines.append(L(f"{a.title}与{b.title}{how}，{stat}，{pval(p)}。", f"{a.title} {how} {b.title}, {stat}, {pval(p)}."))
            grid[j][i] = bare(r) + star(p)
            ns.append(n)
            pairs.append([a.title, b.title, int(n)])
            coefficients.append(r)
    moments = []
    if any(t.kind == "Descriptive Statistics" for t in tabs):
        stats = _only_table(tabs, "Descriptive Statistics")
        moments = [[stats.get(ref.column, last=x, unique=True) for x in (N, MEAN, SD)] for ref in refs]
    desc = [[num(m), num(sd)] for _, m, sd in moments]
    rows = [[f"{i}. {r.title}", *(desc[i - 1] if desc else []), *grid[i - 1]] for i, r in enumerate(refs, 1)]
    count = f"n = {df(ns[0])}" + L("。", ".") if len(set(ns)) == 1 else L(f"成对删除缺失值，各对 n = {df(min(ns))}–{df(max(ns))}。", f"Pairwise deletion of missing values; n = {df(min(ns))}–{df(max(ns))} per pair.")
    # SPSS reports M and SD per variable but computes correlations over valid pairs. Report both sample sizes if they differ.
    if desc:
        sizes = [n for n, _, _ in moments]
        if len(set(ns + sizes)) > 1:
            if len(set(ns)) == 1:
                count = L(f"相关系数的有效配对数 n = {df(ns[0])}。", f"The correlation uses n = {df(ns[0])} valid pairs.")
            labels = [df(x) for x in sizes]
            count += L(f"M 和 SD 按各变量的有效数据计算，依表中顺序为 {'、'.join(labels)} 份。",
                       f" M and SD use {_and(labels)} valid observations, respectively.")
    head = [VAR, *(["M", "SD"] if desc else []), *(str(i) for i in range(1, len(refs) + 1))]
    table = make_table(L(f"{_and([r.title for r in refs])}的相关", f"Correlation Between {_and([r.title for r in refs])}" if len(refs) == 2 else f"Correlations Among {_and([r.title for r in refs])}") if len(refs) < 4 else L("各变量的相关矩阵", "Correlation Matrix"), head, rows,
                       L("表中为 Spearman 等级相关系数。", "Values are Spearman rank correlations.") if extra == "spearman" else L("表中为 Pearson 相关系数。", "Values are Pearson correlations."), count)
    table["pair_counts"] = pairs
    table["pair_coefficients"] = coefficients
    table["descriptive_stats"] = moments
    return (L(f"{len(lines)} 组相关里有 {hits} 组显著。", f"{hits} of the {len(lines)} correlations are significant.") if len(lines) > 1 else (L("两者显著相关。", "The two are significantly correlated.") if hits else L("没有发现显著相关。", "No significant correlation was found."))), lines, [], table


def _t_rows(cells, requested):
    """Identify assumptions by their labels. Never substitute another row when the requested one is absent."""
    names = list(dict.fromkeys(c.path[0] for c in cells))
    labels = {
        "pooled": r"Equal variances assumed|假[定设]等方差|假[定设]方差相等",
        "welch": r"Equal variances not assumed|不假[定设]等方差|不假[定设]方差相等",
    }
    matches = {k: [n for n in names if re.fullmatch(pat, n.strip(), re.I)] for k, pat in labels.items()}
    if requested == "auto":
        pooled, = matches["pooled"]
        base = [c for c in cells if c.path[0] == pooled]
        # Only the significance before t belongs to Levene, even with one- and two-sided p columns.
        k = next(i for i, c in enumerate(base) if c.path[-1].strip() == "t")
        levene, = (c.value for c in base[:k] if re.search(P, c.path[-1]))
        if not 0 <= levene <= 1:
            raise ValueError("invalid Levene p")
        selected = "pooled" if levene > .05 else "welch"
    else:
        selected, levene = requested, None
    name, = matches[selected]
    after = [c for c in cells if c.path[0] == name]
    k, = (i for i, c in enumerate(after) if c.path[-1].strip() == "t")
    t = after[k].value
    df_, = (c.value for c in after[k + 1:] if re.search(DF, c.path[-1]))
    ps = [c for c in after[k + 1:] if re.search(P, " ".join(c.path[1:]))]
    twosided = [c for c in ps if re.search(P2, " ".join(c.path[1:]), re.I)]
    p, = (c.value for c in (twosided or ps) if not re.search(r"单侧|单尾|1-tailed|one-sided", " ".join(c.path[1:]), re.I))
    if not (isfinite(t) and isfinite(df_) and df_ > 0 and 0 <= p <= 1):
        raise ValueError("invalid t row")
    return selected, names.index(name), levene, after, t, df_, p


def _t_interval(cells, direction):
    def get(pattern):
        value, = (c.value for c in cells if re.fullmatch(pattern, c.path[-1].strip(), re.I))
        if not isfinite(value):
            raise ValueError("invalid estimate")
        return value

    diff = get(r"Mean Difference|平均值差值|均值差(?:值)?|平均值差异|平均差值")
    lo, hi = get(r"Lower|下限|下界"), get(r"Upper|上限|上界")
    if not lo <= diff <= hi:
        raise ValueError("invalid confidence interval")
    return (diff, lo, hi) if direction == 1 else (-diff, -hi, -lo)


def _ttest(tabs, refs, choice):
    g, *deps = refs
    groups, test = _only_table(tabs, "Group Statistics"), _only_table(tabs, "Independent Samples Test")
    effect = next((t for t in tabs if t.kind == "Independent Samples Effect Sizes"), None)
    lines, notes, hits, rows, uneven, contrasts = [], [], 0, [], [], []
    first, second = contrast.indices(g, choice)
    sign = 1 if first == 0 else -1
    names, levels = g.level_names, _levels(g)
    ordered = [names[first], names[second]]
    label = " − ".join(ordered)
    requested = choice["row"] if choice else "auto"
    for y in deps:
        stats = _outcome(groups, y.column)
        cells = _outcome(test, y.column).cells
        selected, pos, levene, row, t, d, p = _t_rows(cells, requested)
        t *= sign
        ma, mb = (stats.get(levels[i], last=MEAN) for i in (first, second))
        hits += p < 0.05
        high = ordered[0] if ma > mb else ordered[1]
        raw_d = _maybe(lambda: effect_size(_outcome(effect, y.column))) if effect else None
        size = num(sign * raw_d) if raw_d is not None else ""
        one, two = (f"{names[i]}{L('（', ' (')}{ms(stats, levels[i])}{L('）', ')')}" for i in (first, second))
        printed_t = num(t, 3) if choice else num(t)
        printed_df = num(d, 3) if choice and not float(d).is_integer() else df(d)
        parts = [f"t({printed_df}) = {printed_t}", pval(p)]
        if choice:
            diff, lo, hi = _t_interval(row, sign)
            if (ma - mb) * diff < 0 or t * diff < 0:
                raise ValueError("inconsistent group or t direction")
            parts += [L(f"均值差（{label}）", f"mean difference ({label})") + f" = {num(diff, 3)}",
                      f"95% CI [{num(lo, 3)}, {num(hi, 3)}]"]
            contrasts.append({"outcome": y.key, "groups": ordered, "row": selected, "difference": diff, "ci95": [lo, hi],
                              "t": t, "df": d, "p": _pcell(p), "cohen_d": sign * raw_d if raw_d is not None else None})
        if size:
            parts.append(f"Cohen's d = {size}")
        stat = L("，", ", ").join(parts)
        prefix = (contrast.name(selected) + L("，", ", ")) if choice else ""
        lines.append(L(f"{one}与{two}的{y.title}" + (f"差异显著，{high}更高" if p < 0.05 else "差异不显著") + f"，{prefix}{stat}。",
                       f"{one} and {two} " + (f"differed significantly in {y.title}, with {high} scoring higher" if p < 0.05 else f"did not differ significantly in {y.title}") + f", {prefix}{stat}."))
        which = [L("第一行", "first row"), L("第二行", "second row")][pos]
        if requested != "auto":
            notes.append(L(f"{y.title} · 按计划取{which} {contrast.name(selected)}。",
                           f"{y.title} · Prespecified {contrast.name(selected)}, {which}."))
        else:
            used = which + (L("（假定等方差）", " (equal variances assumed)") if selected == "pooled" else L("（不假定等方差）", " (equal variances not assumed)"))
            notes.append(L(f"{y.title} · 莱文检验 {pval(levene)}，本次取{used}。", f"{y.title} · Levene's test {pval(levene)}. This analysis used the {used}."))
            if selected == "welch":
                uneven.append(y.title)
        rows += _group_rows(stats, g, y, [printed_t + star(p), printed_df, _pcell(p), size], indices=[first, second])
    note = L(f"{_and(uneven)}方差不齐，t 和 df 为校正后的值。", f"Variances were unequal for {_and(uneven)}; t and df are corrected values.") if uneven else ""
    if choice:
        note = f"{contrast.name(requested)} · {label}" + L("。", ".") + note
        if sign < 0:
            original = " − ".join(names)
            has_d = any(c["cohen_d"] is not None for c in contrasts)
            effect_note = L("，所列 Cohen's d 也反号", ", as was each reported Cohen's d") if has_d else ""
            notes.append(L(f"SPSS 原表为{original}，报告为{label}。t 和均值差反号{effect_note}，置信区间两端交换后反号。df 和双侧 p 不变。",
                           f"SPSS used {original}. The report uses {label}. The t statistic and mean difference were negated{effect_note}. "
                           "The confidence limits were swapped and negated. Degrees of freedom and the two-sided p value are unchanged."))
        elif requested != "auto":
            notes[-1] += L(f"SPSS 原表和报告均为{label}。", f" SPSS and the report both use {label}.")
    table = make_table(_by(g, deps), [VAR, g.title, "n", "M", "SD", "t", "df", "p", "Cohen's d"], rows, note)
    if contrasts:
        table["contrasts"] = contrasts
    return _found(hits), lines, notes, _full(table)


def _by(g, deps) -> str:
    what = _and([y.title for y in deps])
    return L(f"不同{g.title}的{what}差异比较", f"{what} by {g.title}")


def _group_rows(stats: Table, g, y, tail: list[str], names: list[str] | None = None, *, indices=None) -> list[list[str]]:
    """Use one row per group and report test results only in the first row."""
    out = []
    labels = names or g.level_names
    for i, index in enumerate(indices or range(len(labels))):
        name, key = labels[index], _level(g, index)
        cells = [df(stats.get(key, last=N)), num(stats.get(key, last=MEAN)), num(stats.get(key, last=SD))]
        out.append([y.title if i == 0 else "", name, *cells, *(tail if i == 0 else [""] * len(tail))])
    return out


def _full(table: dict) -> dict:
    """Drop entirely empty columns, such as effect sizes omitted by older SPSS versions."""
    keep = [i for i in range(len(table["head"])) if i == 0 or any(r[i] for r in table["rows"])]
    return table | {"head": [table["head"][i] for i in keep], "rows": [[r[i] for i in keep] for r in table["rows"]]}


def effect_size(t: Table, *want: str) -> float:
    for c in t.cells:
        if all(w in c.path for w in want) and any(re.search(COHEN, x) for x in c.path) and re.search(POINT, c.path[-1]):
            return c.value
    raise KeyError("Cohen d")


def _found(yes) -> str:
    return L("发现显著差异。", "A significant difference was found.") if yes else L("没有发现显著差异。", "No significant difference was found.")


def _paired(tabs, refs, extra):
    a, b = refs
    stats, test = _table(tabs, "Paired Samples Statistics"), _table(tabs, "Paired Samples Test")
    k = next(i for i, c in enumerate(test.cells) if c.path[-1].strip() == "t")
    t, d, p = test.cells[k].value, test.cells[k + 1].value, _p(test)
    ma, mb = stats.get(a.column, last=MEAN), stats.get(b.column, last=MEAN)
    high = a.title if ma > mb else b.title
    size = next((num(effect_size(x)) for x in tabs if x.kind == "Paired Samples Effect Sizes"), "")
    rows = [[r.title, df(stats.get(r.column, last=N)), num(stats.get(r.column, last=MEAN)), num(stats.get(r.column, last=SD)), *tail]
            for r, tail in ((a, [num(t) + star(p), df(d), _pcell(p), size]), (b, [""] * 4))]
    one, two = (f"{r.title}{L('（', ' (')}{ms(stats, r.column)}{L('）', ')')}" for r in (a, b))
    stat = L("，", ", ").join([f"t({df(d)}) = {num(t)}", pval(p), *([f"Cohen's d = {size}"] if size else [])])
    return _found(p < 0.05), [
        L(f"{one}与{two}" + (f"差异显著，{high}更高" if p < 0.05 else "差异不显著") + f"，{stat}。",
          f"{one} and {two} " + (f"differed significantly, with {high} higher" if p < 0.05 else "did not differ significantly") + f", {stat}.")], [
        L("只有同一批人、同一种分数测两次，这个比较才有意义。", "This comparison only makes sense when the same people were measured twice on the same score.")], _full(
        make_table(L(f"{a.title}与{b.title}的配对比较", f"Paired Comparison of {a.title} and {b.title}"), [VAR, "n", "M", "SD", "t", "df", "p", "Cohen's d"], rows))


def _outcome(t: Table, column: str, *, allow_unnamed: bool = False) -> Table:
    """Use the whole table only for a single outcome with no outcome dimension. A grouping variable's varName does not identify the outcome."""
    if t.element.get("varName", column) != column:
        raise KeyError(column)
    variables = []
    for dim in t.element.findall(NS + "dimension"):
        named = dim.get("text", "").lower() in ("因变量", "变量", "dependent variable", "dependent variables", "variables")
        if named:
            allow_unnamed = False
        variables.extend(c for c in dim if (c.tag == NS + "category" or named and c.tag == NS + "group")
                         and (c.get("varName") or c.get("variable")) and "number" not in c.attrib and "string" not in c.attrib)
    if allow_unnamed and not variables:
        return t
    own, = (c for c in variables if c.get("varName") == column)
    return Table(own)


def _anova_value(t: Table, row: str, metric: str) -> float:
    """Identify a unique cell by test row and statistic. A single-row table may omit its row heading."""
    value, = (c.value for c in t.cells if re.search(metric, c.path[-1], re.I)
              and (len(c.path) == 1 or any(re.fullmatch(row, x, re.I) for x in c.path[:-1])))
    if value is None or not isfinite(value):
        raise ValueError((row, metric))
    return value


def _anova(tabs, refs, extra):
    g, *deps = refs
    levels = _levels(g)
    choices = extra if extra is not None else {}
    overall, posthoc = anova.options(choices)

    find = lambda *kinds: _only_table(tabs, *kinds)
    desc, homo = find("Descriptives"), find("Test of Homogeneity of Variance", "Tests of Homogeneity of Variances", "Test of Homogeneity of Variances")
    table, welch = find("ANOVA"), find("Robust Tests of Equality of Means")
    post = find("Multiple Comparisons") if posthoc != "none" else None
    lines, notes, hits, data, robust_names = [], [], 0, [], []
    methods = set()
    for y in deps:
        stats, hom, ordinary, robust = (
            _outcome(t, y.column, allow_unnamed=len(deps) == 1) for t in (desc, homo, table, welch))
        levene = _anova_value(hom, r"基于平均值|基于均值|Based on Mean", P)
        use_welch = anova.use_welch(choices, levene)
        if use_welch:
            f, d1, d2, p = (_anova_value(robust, r"韦尔奇|Welch", metric) for metric in
                            (r"^(统计量?|Statistic|F)$", r"^(自由度|df)\s*1$", r"^(自由度|df)\s*2$", P))
            name = "Welch F"
        else:
            f, d1, p = (_anova_value(ordinary, r"组间|Between Groups", metric) for metric in (r"^F$", DF, P))
            d2 = _anova_value(ordinary, r"组内|Within Groups", DF)
            name = "F"
            if d2 != sum(stats.get(key, last=N) for key in levels) - len(levels):
                raise ValueError(y.column)
        if d1 != len(levels) - 1 or d2 <= 0 or not 0 <= p <= 1 or not 0 <= levene <= 1:
            raise ValueError(y.column)
        hits += p < 0.05
        groups = L("；", "; ").join(n + L("（", " (") + ms(stats, key) + L("）", ")") for key, n in zip(levels, g.level_names))
        stat = f"{name}({df(d1)}, {df(d2)}) = {num(f)}"
        text = L(f"不同{g.title}的{y.title}差异{'' if p < 0.05 else '不'}显著，{stat}，{pval(p)}。各组：{groups}。",
                 f"The effect of {g.title} on {y.title} was {'' if p < 0.05 else 'not '}significant, {stat}, {pval(p)}. Groups: {groups}.")
        pairs = []
        selected = anova.comparisons(choices, use_welch, p)
        if selected != "none":
            comparisons = _outcome(post, y.column, allow_unnamed=len(deps) == 1)
            pairs = _posthoc(comparisons, levels, selected == "tukey")
            found = L("，", ", ").join(L(f"{g.level_names[i]}高于{g.level_names[j]}（{pval(q)}）", f"{g.level_names[i]} higher than {g.level_names[j]} ({pval(q)})") for i, j, q in pairs)
            how = "Tukey" if selected == "tukey" else "Games-Howell"
            methods.add(how)
            text += L(f"事后比较（{how}）" + (f"：{found}。" if found else "没有发现哪两组之间差异显著。"),
                      f" Post hoc comparisons ({how})" + (f": {found}." if found else " found no significant difference between any two groups."))
        if use_welch:
            robust_names.append(y.title)
        data.append((y, stats, [num(f) + star(p), f"{df(d1)}, {df(d2)}", _pcell(p)], pairs))
        lines.append(text)
        note = L(f"{y.title} · 方差齐性检验 {pval(levene)}，本次取{'Welch 检验' if use_welch else 'ANOVA 表'}。",
                 f"{y.title} · Test of equal variances {pval(levene)}. This analysis used the {'Welch test' if use_welch else 'ANOVA table'}.")
        if posthoc == "auto" and p >= .05:
            note += L("总体检验不显著。语法请求了事后比较，摘要未列出两两结果。",
                      " The overall test was not significant. The syntax requested post hoc comparisons. This summary omits pairwise results.")
        if posthoc == "none":
            note += L("未请求事后比较。", " No post hoc comparisons requested.")
        notes.append(note)
    names, rows = [f"{_circled(i)} {x}" for i, x in enumerate(g.level_names)] if methods else g.level_names, []
    for y, stats, tail, pairs in data:
        after = L("、", ", ").join(f"{_circled(i)}>{_circled(j)}" for i, j, _ in pairs)
        rows += _group_rows(stats, g, y, [*tail, after], names)
    robust_note = ""
    if robust_names:
        names = _and(robust_names)
        robust_note = (L(f"{names}方差不齐，F 为 Welch F。", f"Variances were unequal for {names}. F is Welch F.")
                       if overall == "auto" else L(f"{names}按指定方法报告 Welch F。", f"Welch F was requested for {names}."))
    table = make_table(_by(g, deps), [VAR, g.title, "n", "M", "SD", "F", "df", "p", L("事后比较", "Post hoc")], rows,
                       robust_note,
                       L(f"事后比较用 {' 或 '.join(sorted(methods, reverse=True))} 法，只列出差异显著的组。",
                         f"Post hoc tests used {' or '.join(sorted(methods, reverse=True))}. Only significant pairs are listed.") if methods else "")
    return _found(hits), lines, notes, _full(table)


def _circled(i: int) -> str:
    return L(chr(0x2460 + i), f"({i + 1})")  # Use circled numbers for up to 12 ANOVA groups.


def _posthoc(post: Table, levels: list[_Level], tukey: bool) -> list[tuple[int, int, float]]:
    """Return significant pairwise differences as (higher group, lower group, p)."""
    method = r"图基|Tukey" if tukey else r"盖姆斯|Games[\s–-]*Howell"
    index = {key: i for i, key in enumerate(levels)}
    diffs, ps = {}, {}
    for c in post.cells:
        if not any(isinstance(x, str) and re.match(method, x, re.I) for x in c.path[:-1]):
            continue
        if re.search(P, c.path[-1]):
            values = ps
        elif re.search(r"平均值差|均值差|Mean Difference", c.path[-1]):
            values = diffs
        else:
            continue
        pair = tuple(index[x] for x in c.path if isinstance(x, _Level))
        if pair in values or c.value is None or not isfinite(c.value):
            raise ValueError(pair)
        values[pair] = c.value
    expected = {(i, j) for i in index.values() for j in index.values() if i != j}
    if diffs.keys() != expected or ps.keys() != expected or any(not 0 <= p <= 1 for p in ps.values()):
        raise ValueError(method)
    return [(i, j, p) for (i, j), p in ps.items() if p < 0.05 and diffs[i, j] > 0]


def _crosstab(t: Table, a, b, n: float, stats: str) -> dict:
    # Each axis needs one explicit group code or total marker. Never interpret an unknown code as a total.
    aa, bb = _levels(a), _levels(b)
    counts, shares = {}, {}
    for c in t.cells:
        if any(x in ("计数", "Count") for x in c.path[:-1]):
            values = counts
        elif any(isinstance(x, str) and re.fullmatch(r"占 .*百分比|% within .*", x) for x in c.path[:-1]):
            values = shares
        else:
            continue
        at = tuple(x if isinstance(x, _Level) else None for x in c.path
                   if isinstance(x, _Level) or x in ("总计", "合计", "Total"))
        if len(at) != 2 or at in values or c.value is None:
            raise ValueError(at)
        values[at] = c.value

    expected = {(i, j) for i in [*aa, None] for j in [*bb, None]}
    if counts.keys() != expected or not shares.keys() <= expected or counts[None, None] != n:
        raise ValueError(t.kind)
    if any(x < 0 or not x.is_integer() for x in counts.values()):
        raise ValueError(t.kind)
    for j in [*bb, None]:
        if sum(counts[i, j] for i in aa) != counts[None, j]:
            raise ValueError(j)
    rows = []
    for i, name in zip(aa, a.level_names):
        total = counts[i, None]
        if total <= 0 or sum(counts[i, j] for j in bb) != total:
            raise ValueError(i)
        row = [name]
        for j in bb:
            pct = shares[i, j]
            if not 0 <= pct <= 100 or abs(pct - 100 * counts[i, j] / total) > 0.05:  # Show row percentages to one decimal place.
                raise ValueError((i, j))
            row.append(f"{df(counts[i, j])}{L('（', ' (')}{num(pct, 1)}%{L('）', ')')}")
        rows.append([*row, df(total)])
    rows.append([L("合计", "Total"), *(df(counts[None, j]) for j in [*bb, None])])
    return make_table(L(f"{a.title}与{b.title}的交叉表", f"{a.title} by {b.title}"), [a.title, *b.level_names, L("合计", "Total")], rows, L("括号内为行百分比。", "Row percentages are in parentheses."), stats)


def _chisq(tabs, refs, extra):
    a, b = refs
    tests, sym = _only_table(tabs, "Chi Square Tests"), _only_table(tabs, "Symmetric Measures")
    x2, d, p = (c.value for c in tests.cells[:3])
    valid = ("有效个案数", "N of Valid Cases")
    n, = (c.value for c in tests.cells if any(x in valid for x in c.path))
    sym_n = [c.value for c in sym.cells if any(x in valid for x in c.path)]
    if sym_n and sym_n != [n]:
        raise ValueError(sym.kind)
    v = next(c.value for c in sym.cells if any(re.search(r"克莱姆|Cramer", x) for x in c.path))
    notes = []
    m = re.search(r"\(([\d.]+)%\)", " ".join(tests.notes))
    if m and float(m.group(1)) > 20:
        notes.append(L(f"有 {m.group(1)}% 的单元格期望计数小于 5，超过 20%，这个结果不可靠，建议合并类别。", f"{m.group(1)}% of the cells have an expected count below 5, which is more than 20%. The result is not reliable; consider merging categories."))
    stats = f"χ²({df(d)}, N = {df(n)}) = {num(x2)}"
    tail = L(f"，{pval(p)}，Cramér's V = {bare(v)}。", f", {pval(p)}, Cramér's V = {bare(v)}.")
    table = None
    if any(t.kind == "Crosstabulation" for t in tabs):
        cross = _only_table(tabs, "Crosstabulation")
        table = _crosstab(cross, a, b, n, stats + star(p) + tail)
    if table and star(p):
        table["note"] += L("", " ") + f"{star(p)} p < {'.001' if p < 0.001 else '.01' if p < 0.01 else '.05'}" + L("。", ".")
    return (L("两者有显著关联。", "The two are significantly associated.") if p < 0.05 else L("没有发现显著关联。", "No significant association was found.")), [
        L(f"{a.title}与{b.title}的关联{'' if p < 0.05 else '不'}显著，{stats}{tail}", f"The association between {a.title} and {b.title} was {'' if p < 0.05 else 'not '}significant, {stats}{tail}")], notes, table


def _regression_native(tabs, refs):
    """Bind displayed cells and audit evidence to the same single-model coordinates."""
    summary, anova, coef, residuals = (_only_table(tabs, kind) for kind in
                                       ("Model Summary", "ANOVA", "Coefficients", "Residuals Statistics"))
    model, = summary.rows()
    if anova.rows() != [model] or coef.rows() != [model]:
        raise ValueError("Ambiguous regression model")
    constant, = {c.path[1] for c in coef.cells if c.path[1] in {"(Constant)", "(常量)", "（常量）"}}
    names = [constant, *(ref.column_used for ref in refs[1:])]
    if len(set(names)) != len(names) or {c.path[1] for c in coef.cells} != set(names):
        raise ValueError("Unexpected regression terms")
    terms = []
    for name in names:
        def value(metric):
            cell, = (c for c in coef.cells if c.path[1] == name and re.fullmatch(metric, c.path[-1]))
            if not isfinite(cell.value):
                raise ValueError(metric)
            return cell.value

        terms.append(dict(b=value("B"), se=value(r"标准\s*错误|标准误差?|Std\. ?Error"),
                          t=value("t"), p=value(r"显著性|Sig\.?"),
                          beta=None if name == constant else value("Beta|贝塔"),
                          vif=None if name == constant else value("VIF")))
    # ANOVA df do not establish the listwise sample size. All four residual
    # summaries must state the same positive integer N independently.
    moments = [[_anova_value(residuals, row, metric) for metric in
                (N, MEAN, SD, r"^(最小值|Minimum)$", r"^(最大值|Maximum)$")]
               for row in (r"预测值|Predicted Value", r"残差|Residual",
                           r"标准预测值|Std\. Predicted Value", r"标准残差|Std\. Residual")]
    n, = {row[0] for row in moments}
    if (not n.is_integer() or n <= len(names) or len(residuals.rows()) < 4
            or any(c.value != n for c in residuals.cells if re.fullmatch(N, c.path[-1]))):
        raise ValueError("Invalid residual sample")
    sums = [[_anova_value(anova, row, metric) for metric in
             (r"^(平方和|Sum of Squares)$", r"^(自由度|df)$", r"^(均方|Mean Square)$")[:size]]
            for row, size in ((r"回归|Regression", 3), (r"残差|Residual", 3), (r"总计|Total", 2))]
    dw = r"^(德宾[-–－]沃森|Durbin[-–]Watson)$"
    return dict(terms=terms, residuals=moments, sums=sums,
                f=_anova_value(anova, r"回归|Regression", "^F$"),
                p=_anova_value(anova, r"回归|Regression", r"^(显著性|Sig\.?)$"),
                r=summary.get(last=r"^R$", unique=True),
                r2=summary.get(last=r"^(R 方|R Square)$", unique=True),
                adjusted=summary.get(last=r"^(调整后 R 方|Adjusted R Square)$", unique=True),
                durbin_watson=summary.get(last=dw, unique=True) if any(re.match(dw, c.path[-1]) for c in summary.cells) else None,
                error=summary.get(last=r"^(标准估算的错误|估计标准误差|Std\. Error of the Estimate)$", unique=True))


def _regression(tabs, refs, extra):
    description, indicators = "", {}
    if extra:
        from . import regression_terms
        reference, indicators = extra["reference"], extra["indicators"]
        factor, = (r for r in refs[1:] if r.key == reference["field"])
        description = regression_terms.description(factor, reference["level"])
        refs = regression_terms.expand(refs, extra)
        coef = _only_table(tabs, "Coefficients")
        names = [c.get("varName") for c in coef.element.iter(NS + "category")]
        if any(names.count(name) != 1 for name in indicators):
            raise ValueError("Missing or ambiguous indicator in regression coefficients")
    y, *xs = refs
    native = _regression_native(tabs, refs)
    f, p, adj = native["f"], native["p"], native["adjusted"]
    reg, residual, _ = native["sums"]
    stat = f"F({df(reg[1])}, {df(residual[1])}) = {num(f)}"
    lines = [L(f"回归模型{'' if p < 0.05 else '不'}显著，{stat}，{pval(p)}，调整后 R² = {bare(adj)}。",
               f"The regression model was {'' if p < 0.05 else 'not '}significant, {stat}, {pval(p)}, adjusted R² = {bare(adj)}.")]
    intercept, *terms = native["terms"]
    notes, hits, rows, codes = [], 0, [_coef_row(L("（常量）", "(Constant)"), intercept)], []
    if description:
        lines[0] = description + L("。", ". ") + lines[0]
        notes.append(L("各指示变量的 B 表示控制其他变量后，该组与参照组的因变量均值差。",
                       "Each indicator's B is the adjusted difference in the mean outcome between that group and the reference group."))
    for r, term in zip(xs, terms, strict=True):
        beta, px, t, vif = term["beta"], term["p"], term["t"], term["vif"]
        hits += px < 0.05
        how = L(f"显著{'正' if beta > 0 else '负'}向预测{y.title}" if px < 0.05 else f"对{y.title}的预测不显著",
                f" significantly {'positively' if beta > 0 else 'negatively'} predicted {y.title}" if px < 0.05 else f" did not significantly predict {y.title}")
        if r.key in indicators:
            how = L(f"的{y.title}调整后均值差异{'' if px < .05 else '不'}显著",
                    f" showed {'a significant' if px < .05 else 'no significant'} adjusted mean difference in {y.title}")
        lines.append(r.title + how + L("，", ", ") + L("，", ", ").join([f"β = {bare(beta)}", f"t = {num(t)}", pval(px)]) + L("。", "."))
        rows.append(_coef_row(r.title, term))
        if vif > 10:
            notes.append(L(f"{r.title}的 VIF = {num(vif, 1)}，和其他自变量重叠太多。", f"VIF for {r.title} = {num(vif, 1)}: it overlaps too much with the other predictors."))
        if not r.continuous:
            codes.append(r.title + L("：", ": ") + L("，", ", ").join(f"{n} = {str(float(x)).removesuffix('.0')}" for n, x in zip(r.level_names, r.codes_used)) + L("。", "."))
            notes.append(L(f"{r.title}的 β 以“{r.level_names[0]}”为参照，正数表示“{r.level_names[1]}”更高。", f"β for {r.title} uses “{r.level_names[0]}” as the reference; a positive value means “{r.level_names[1]}” is higher."))
    model = L("，", ", ").join([f"R² = {bare(native['r2'])}", L("调整后", "adjusted") + f" R² = {bare(adj)}", stat, pval(p)]) + L("。", ".")
    table = make_table(L(f"{_and([r.title for r in xs])}对{y.title}的回归分析", f"Regression of {y.title} on {_and([r.title for r in xs])}") if len(xs) < 4 else L(f"{y.title}的回归分析", f"Regression Analysis of {y.title}"),
                       [VAR, "B", "SE", "β", "t", "p", "VIF"], rows, L(f"因变量为{y.title}。", f"Outcome: {y.title}."), model, *codes)
    table.update(residual_n=int(native["residuals"][0][0]), selection_stats=native)
    if description:
        table["reference"] = extra["reference"].copy()
    if p >= 0.05:
        return L("模型整体不显著。", "The model as a whole is not significant."), lines, [
            L("整体检验未达到显著水平。请结合分析计划、各系数的估计和不确定性解读。",
              "The overall test was not significant. Interpret coefficient estimates and their uncertainty in light of the analysis plan."), *notes], table
    verdict = (L(f"整体回归检验显著，{len(xs)} 个非截距系数中有 {hits} 个显著。",
                 f"The overall regression test was significant. {hits} of {len(xs)} non-intercept coefficients were significant.")
               if description else L(f"整体回归检验显著，{len(xs)} 个预测变量中有 {hits} 个系数显著。",
                                     f"The overall regression test was significant. Coefficients for {hits} of {len(xs)} predictors were significant."))
    return verdict, lines, [
        *notes, L("回归结果本身不能证明因果关系。", "Regression alone cannot establish causation.")], table


def _coef_row(title, term):
    p = term["p"]
    return [title, num(term["b"], 3), num(term["se"], 3),
            "" if term["beta"] is None else bare(term["beta"]), num(term["t"]) + star(p),
            _pcell(p), "" if term["vif"] is None else num(term["vif"])]


READERS = {"descriptives": _descriptives, "reliability": _reliability, "correlation": _correlation, "ttest": _ttest,
           "paired": _paired, "anova": _anova, "chisq": _chisq, "regression": _regression}


HEADS = re.compile(r"^(N|n|个案数|有效|有效个案数?|总计|频率|Valid|Total|Frequency|Valid N.*|Count|计数|Cases)$")
STOPPED = re.compile(r"执行停止|執行停止|停止执行|Execution of this command stops|command (?:is|was|will) not (?:be )?executed", re.I)
AT_MOST = 7000  # Maximum character count for tables shown to the AI.


def _grid(e: ET.Element) -> dict:
    """AI-generated analyses can produce arbitrary tables. Copy row labels, column labels, and displayed cell text verbatim."""
    cells: dict[tuple, dict] = {}
    heads: list[str] = []
    people: set[int] = set()

    def walk(x, row, col, axis):
        for c in x:
            tag = c.tag.removeprefix(NS)
            if tag == "cell":
                r, h, text = L("，", ", ").join(row), L("，", ", ").join(col), " ".join(c.get("text", "").split())
                cells.setdefault(r, {})[h] = text
                if h not in heads:
                    heads.append(h)
                n = c.get("number")
                if n is not None and float(n).is_integer() and any(HEADS.match(y) for y in (*row, *col)):
                    people.add(int(float(n)))
            elif tag == "dimension":
                walk(c, row, col, c.get("axis", axis))
            elif tag in {"category", "group"}:
                name = " ".join((c.get("label") or c.get("text") or "").split())
                walk(c, *((row, (*col, name)) if axis == "column" else ((*row, name), col)), axis)
            elif tag not in {"note", "footnote"}:
                walk(c, row, col, axis)
    walk(e, (), (), "row")
    return {"title": " ".join(e.get("text", "").split()), "head": ["", *heads], "rows": [[r, *(v.get(h, "") for h in heads)] for r, v in cells.items()], "people": sorted(people)}


def _tree(xml: bytes) -> ET.Element:
    """If SPSS only computes new variables and produces no output, the returned file contains just a closing tag."""
    return ET.fromstring(b"<outputTree/>" if xml.strip() in (b"", b"</outputTree>") else xml)


def free(xml: bytes) -> dict:
    """Collect tables, the chart count, and SPSS errors from AI-generated syntax."""
    root = _tree(xml)
    stopped = False
    tables, said, charts = [], [], sum(1 for _ in root.iter(NS + "chartTitle")) or sum(1 for _ in root.iter(NS + "chart"))
    for t in root.iter(NS + "pivotTable"):
        g = _grid(t)
        if t.get("subType") == "Warnings":
            told = [c for r in g["rows"] for c in r if c.strip() and not c.strip().isdigit()]
            said += [c for c in told if not STOPPED.fullmatch(c.strip("。. "))]
            stopped = stopped or any(STOPPED.search(c) for c in told)
        elif t.get("subType") != "Notes" and g["rows"]:
            tables.append(g)
    errors, texts = list(dict.fromkeys(said)) or [L("命令没有执行。", "The command was not executed.")] if stopped else [], []  # In practice, SPSS reports most errors in the Warnings table rather than the log.
    for b in root.iter(NS + "textBlock"):  # In the log, each line of an error message starts with >.
        block: list[str] = []
        for x in [*((y.text or "").strip() for y in b.iter(NS + "line")), ""]:
            if x.startswith(">"):
                block.append(x.lstrip("> "))
                continue
            if any(re.search(r"^(?:Error|错误|錯誤)|错误号\s*\d|錯誤\s*\D{0,3}\d|Error # ?\d", y) or STOPPED.search(y) for y in block):  # Chinese SPSS may give the column number before the error number, as in column 12, error 4023.
                errors += [y for y in block if not STOPPED.fullmatch(y.strip("。. "))]
            block = []
        if not re.fullmatch(r"Log|日志|日誌", b.get("text", "")):  # Macros such as PROCESS return a block of text instead of a table.
            words = "\n".join((x.text or "").rstrip() for x in b.iter(NS + "line") if not (x.text or "").lstrip().startswith(">")).strip("\n")
            texts += [words] if words.strip() and not re.fullmatch(r"\s*\[[^\]\n]+\][^\n]*", words) else []  # A bracketed dataset name followed by a path only identifies the active data.
    text = "\n\n".join("\n".join([t["title"], " | ".join(t["head"]), *(" | ".join(r) for r in t["rows"])]) for t in tables)
    text = "\n\n".join(x for x in (text, *texts) if x)
    people = {n for t in tables for n in t["people"]} | {int(n) for x in texts for n in re.findall(r"^\s*(?:Sample\s+size|Size|N)\s*[:=]\s*(\d+)", x, re.I | re.M)}
    tests = sum(any(re.search(P, x[1]) for x in ((0, h) for h in t["head"])) for t in tables) + sum(bool(re.search(r"\bp\b", x)) for x in texts)
    return {"tables": tables, "texts": texts, "people": sorted(people), "charts": charts, "errors": errors, "said": list(dict.fromkeys(said)), "tests": tests,
            "text": text if len(text) <= AT_MOST else text[:AT_MOST] + L("\n（表太长，后面的在查看器里）", "\n(cut here; the rest is in the Output Viewer)")}


def digest(xml: bytes) -> list[str]:
    """Check commands, coordinates, and cell values table by table. Ignore timestamps in notes and model numbers reassigned by SPSS on each run."""
    root = _tree(xml)
    commands = {t: c.get("command", "") for c in root.iter(NS + "command") for t in c.iter(NS + "pivotTable")}

    def content(e):
        for c in e:
            tag = c.tag.removeprefix(NS)
            if tag == "cell":
                yield re.sub(r"^MOD_\d+$", "MOD", c.get("number") or c.get("text", ""))
            elif tag in {"dimension", "group", "category"}:
                key = tuple((k, c.get(k)) for k in ("varName", "number", "string") if k in c.attrib)
                label = key or re.sub(r"^MOD_\d+$", "MOD", c.get("text", ""))
                yield (tag, c.get("axis"), label, tuple(content(c)))
            else:
                yield from content(c)

    return [t.get("subType", "") + "\t" + repr((commands.get(t, ""), t.get("varName"), *content(t)))
            for t in root.iter(NS + "pivotTable") if t.get("subType") != "Notes"] + free(xml)["texts"]


def step_digest(xml: bytes, specs: list[dict], i: int) -> list[str]:
    """Re-use the exact procedure boundaries checked by read(). Never guess from a table caption."""
    if len(specs) == 1:
        return digest(xml)
    from .data import DataError
    entries = list(_tree(xml).iter(NS + "command"))
    commands = {"Partial Corr"}.union(*COMMANDS.values())
    entries = [c for c in entries if c.get("command") in commands or any(
        t.get("subType") not in {"Notes", "Warnings"} for t in c.iter(NS + "pivotTable"))]
    if [c.get("command") for c in entries] != list(_procedure_order(specs)):
        raise DataError(L("无法分离原表，未打包。", "The source procedures cannot be separated. Nothing was packaged."))
    start = len(list(_procedure_order(specs[:i])))
    end = len(list(_procedure_order(specs[:i + 1])))
    part = ET.Element(NS + "outputTree")
    part.extend(entries[start:end])
    return digest(ET.tostring(part, encoding="utf-8"))


def _mine(xml: bytes, spec: dict) -> dict:
    got = free(xml)
    pairs = sense.pairs(got["tables"])
    if not got["tables"] and not got["charts"] and got["texts"]:
        got["said"].append(L("结果在查看器的文字输出里。", "The results are in the text output in the Output Viewer."))
    what = L("、", " and ").join(x for x in (L(f"{len(got['tables'])} 张表", f"{len(got['tables'])} table" + "s" * (len(got["tables"]) != 1)) if got["tables"] else "", L(f"{got['charts']} 张图", f"{got['charts']} chart" + "s" * (got["charts"] != 1)) if got["charts"] else "") if x)
    return {"verdict": L(f"SPSS 算好了，查看器里有 {what}。", f"SPSS has finished. The Output Viewer has {what}.") if what else L("SPSS 算好了，结果在查看器里。", "SPSS has finished. The result is in the Output Viewer."), "lines": [], "table": None, "free": True, "tests": got["tests"],
            "notes": [L("这段代码是 AI 自己写的，不是 SPSS 现成的功能。写进论文前请对照查看器核对，最好请老师看一眼。", "The AI wrote this code itself; it is not a ready-made SPSS feature. Check it against the Output Viewer, and ideally have your supervisor look at it, before using it in a paper.") if free_.own(spec.get("syntax", "")) else L("用的是 SPSS 自带的功能，选项是 AI 填的。写进论文前请对照查看器核对。", "This uses a built-in SPSS feature with options chosen by the AI. Check it against the Output Viewer before using it in a paper."), *got["said"]],
            "roles": spec.get("roles", []), "compared": sense.say_pairs(pairs), "order": sorted({(a, b) for _, a, b, *_ in pairs}),
            "tables": got["tables"], "texts": got["texts"], "people": got["people"], "text": got["text"], "charts": got["charts"]}


def _procedure_order(specs):
    """Expected statistical commands only. TEMPORARY and SELECT IF produce no tables."""
    for spec in specs:
        method = spec["method"]
        if method == "descriptives":
            if any(not ref.continuous for ref in spec["refs"]):
                yield "Frequencies"
            if any(ref.continuous for ref in spec["refs"]):
                yield "Descriptives"
        elif method == "correlation":
            if spec.get("controls"):
                yield "Partial Corr"
            else:
                yield "Non Par Corr" if spec.get("kind") == "spearman" else "Correlations"
        elif method in COMMANDS:
            command, = COMMANDS[method]
            yield from [command] * spec["commands"]


def read(xml: bytes, specs: list[dict]) -> dict:
    """specs comes from plan.build and lists the method, variables, and command count for each step."""
    root = _tree(xml)
    commands = []
    for c in root.iter(NS + "command"):
        name = c.get("command", "")
        commands.append((name, [Table(t, name) for t in c.iter(NS + "pivotTable")]))
    problems, active = [], []
    if all(s["method"] != "syntax" for s in specs):
        procedures = {"Partial Corr"}.union(*COMMANDS.values())
        observed = [name for name, tabs in commands
                    if name in procedures or any(t.kind not in {"Notes", "Warnings"} for t in tabs)]
        if observed != list(_procedure_order(specs)):
            problems.append(L("SPSS 原表的分析步骤或顺序与确认的范围不一致。",
                              "The SPSS procedures or their order differ from the confirmed plan."))
    for _, tabs in commands:
        for t in tabs:
            if t.kind == "Warnings":
                problems += [c.text for c in t.cells if c.text.strip()]
            if t.kind == "Notes":
                active += [c.path[-1] + L("：", ": ") + c.text for c in t.cells
                           if re.fullmatch(r"过滤器|权重|拆分文件|Filter|Weight|Split File", c.path[-1]) and c.text and not c.text.startswith("<")]
    out, k = [], 0
    for s in specs:
        if s["method"] == "syntax":  # Each block of AI-generated syntax runs separately.
            out.append(_mine(xml, s))
            continue
        mine: list[Table] = []
        procedures = []
        need = s["commands"]
        while need and k < len(commands):
            name, tabs = commands[k]
            k += 1
            # An unidentified correlation table still occupies its step. Never borrow the next one's output.
            if name in COMMANDS[s["method"]] or (s["method"] == "correlation" and any(t.kind == "Correlations" for t in tabs)):
                procedures.append(tabs)
                mine += tabs
                need -= 1
        try:
            if s["method"] == "reliability":
                # Each scale is a separate procedure. Check boundaries before
                # consuming the flattened tables in the reader.
                for tabs in procedures:
                    for kind in ("Case Processing Summary", "Reliability Statistics", "Item Statistics"):
                        _only_table(tabs, kind)
            extra = s.get("contrast") if s["method"] == "ttest" else s.get("kind")
            if s["method"] == "anova":
                extra = s
            if s["method"] == "regression":
                extra = s if "reference" in s else None
            refs = _tidy(s["refs"])
            if s.get("controls"):
                from . import adjusted
                verdict, lines, notes, table = adjusted.read(mine, refs, s["controls"], control_titles=s["control_titles"])
            else:
                verdict, lines, notes, table = READERS[s["method"]](mine, refs, extra)
                if s["method"] == "correlation":
                    if s.get("selection"):
                        table["coefficient"], = table["pair_coefficients"]
                elif s["method"] != "regression" and table:
                    from . import casework
                    casework.capture(s, mine, table)
            # All fixed templates, including adjusted correlations, converge here
            # while the native tables are still available and before any labelling.
            from . import inference
            inference.verify(s, mine, table)
            if title := s.get("scope_label"):
                table["title"] = title + " · " + table["title"]
                if not s.get("controls"):
                    lines = [title + " · " + line for line in lines]
            # Use the original SPSS table names in the current Viewer language. Keep line breaks in titles from acting as UI controls.
            sources = list(dict.fromkeys(" ".join((t.element.get("text") or t.kind).split())
                                         for t in mine if t.kind and t.kind not in {"Notes", "Warnings"}))
            out.append({"verdict": verdict, "lines": lines, "notes": notes, "table": table, "sources": sources})
        except (KeyError, StopIteration, IndexError, TypeError, ValueError, ArithmeticError):
            if s["method"] == "correlation":
                verdict = L("无法确认 SPSS 表中的相关系数与指定的方法相符。请在输出窗口核对系数类型和数值。",
                            "I could not verify the correlation coefficient for the requested method. Please check its type and value in the SPSS Output Viewer.")
            else:
                verdict = L("结果已在 SPSS 的输出窗口里，但我没能自动读懂，请直接看表格。", "The result is in the SPSS Output Viewer, but I could not read it. Please look at the tables there.")
            out.append({"verdict": verdict, "lines": [], "notes": [], "table": None})
    warn = [L(f"SPSS 里设置了{a}，结果只反映这个设置下的数据。", f"SPSS has this setting on: {a}. The results only reflect the data under it.") for a in dict.fromkeys(active)]
    return {"steps": out, "problems": [] if any(x.get("free") for x in out) else list(dict.fromkeys(problems)), "settings": warn}
