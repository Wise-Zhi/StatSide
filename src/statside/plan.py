"""Validate the methods and variables selected in the analysis plan before generating SPSS syntax.

Common methods in METHODS use fixed templates. For other methods (method set to syntax), the AI writes syntax that free.py checks before execution on a copy of the data.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from . import anova, casework, clean, contrast, free, regression_terms, sense
from .data import CODED, Dataset, KEEP_NAME, RESERVED, REVERSED, _fit_bytes
from .lang import L, live

live(globals(), METHODS=lambda: {
    "descriptives": L("描述统计", "Descriptive statistics"), "reliability": L("信度分析", "Reliability analysis"), "correlation": L("相关分析", "Correlation analysis"), "ttest": L("独立样本 t 检验", "Independent-samples t test"),
    "paired": L("配对样本 t 检验", "Paired-samples t test"), "anova": L("单因素方差分析", "One-way ANOVA"), "chisq": L("卡方检验", "Chi-square test"), "regression": L("线性回归", "Linear regression"),
})
MAX_STEPS = 5
FREE = "syntax"  # AI-generated syntax
SYNTAX_FIELDS = {"method", "title", "reason", "syntax", "look", "outcome", "predictors"}


def correlation_kind(step):
    """Return the coefficient used by the SPSS syntax compiler."""
    return "spearman" if step.get("kind") == "spearman" else "pearson"


class PlanError(ValueError):
    """Invalid plan. The message can be shown directly to the user or the AI."""


class SpssSaid(PlanError):
    """SPSS cannot run the AI-generated syntax. Includes the original SPSS message."""


@dataclass
class Ref:
    """A scale or variable from the plan, resolved to the variable name used in syntax."""
    key: str
    title: str
    column: str
    continuous: bool
    levels: list
    level_names: list[str]
    is_string: bool = False
    scale: dict | None = None
    column_used: str = ""  # Variable name used in syntax, with coded replacements for string variables
    string_codes: list[int] | None = None  # Original recode positions when a scope omits levels

    @property
    def codes_used(self) -> list:
        if self.string_codes is not None:
            return self.string_codes
        return list(range(1, len(self.levels) + 1)) if self.is_string else self.levels


def _flat(text: str) -> str:
    """Collapse to one line. A newline can make SPSS interpret the remaining text as a new command."""
    return re.sub(r"\s+", " ", str(text)).strip()


def _q(text: str) -> str:
    return "'" + _flat(text).replace("'", "''") + "'"


def _code_syntax(r: Ref, new: str) -> list[str]:
    """Assign each group an explicit numeric code. AUTORECODE sorts by system locale, which can mismatch group labels, and fails on repeated runs."""
    if any(re.search(r"[\r\n]", x) for x in r.levels):
        raise PlanError(L(f"“{r.title}”的选项里有换行，请先在数据里改掉。", f"An option of “{r.title}” contains a line break. Please fix it in the data first."))
    if not new or new.casefold() == r.column.casefold():
        raise PlanError(L("分组编码需要单独的变量。", "The group code must use a separate variable."))
    raw = ["'" + x.replace("'", "''") + "'" for x in r.levels]
    return [L(f"* {r.column} 是文字，先转成数字编码.", f"* {r.column} is text; convert it to numeric codes first."),
            f"RECODE {r.column}\n  " + "\n  ".join(f"({x}={i})" for i, x in enumerate(raw, 1)) + f"\n  (ELSE=SYSMIS) INTO {new}.",
            f"VARIABLE LABELS {new} {_q(r.title + L(*CODED))}.",
            f"VALUE LABELS {new}\n  " + "\n  ".join(f"{i} {_q(x)}" for i, x in enumerate(r.levels, 1)) + "."]


def scoring_number(value) -> bool:
    """Accept finite numeric inputs that SPSS can represent without integer rounding."""
    return (type(value) in (float, int) and (not isinstance(value, int) or abs(value) <= 2**53)
            and math.isfinite(value))


def _n(x) -> str:
    x = float(x)
    return str(int(x)) if x.is_integer() else repr(x)


def _wrap(names: list[str], width: int = 90, indent: str = "    ", sep: str = " ") -> str:
    lines, cur = [], ""
    for i, n in enumerate(names):
        piece = n + (sep.rstrip() if sep.strip() and i < len(names) - 1 else "")
        if cur and len(cur) + len(piece) + 1 > width:
            lines.append(cur)
            cur = piece
        else:
            cur = f"{cur} {piece}".strip()
    lines.append(cur)
    return ("\n" + indent).join(lines)


class Context:
    def __init__(self, ds: Dataset, setup: dict):
        self.ds = ds
        self.missing: dict[str, list[float]] = {}
        for m in setup.get("missing", []):
            if not ds.has(m["variable"]) or ds.var(m["variable"]).kind != "numeric":
                raise PlanError(L(f"缺失值设置里的变量 {m['variable']} 不存在或不是数值。", f"The variable {m['variable']} in the missing-value settings does not exist or is not numeric."))
            if not scoring_number(m.get("value")) or m["value"] in self.missing.get(m["variable"], []):
                raise PlanError(L("缺失码必须是不重复的有限数值。", "Missing codes must be distinct finite numbers."))
            self.missing.setdefault(m["variable"], []).append(float(m["value"]))
        self.cleaned = clean.apply(ds, setup) if setup.get("clean") else None
        if self.cleaned and not self.cleaned["kept"]:
            raise PlanError(L("按现在的标准，所有答卷都会被剔除。请放宽一些。", "Every response would be removed under these rules. Please relax them."))
        self.taken = {v.name.upper() for v in ds.variables}
        self.scales: dict[str, dict] = {}
        for s in setup.get("scales", []):
            self._add_scale(s)

    def _new_name(self, base: str) -> str:
        # SPSS limits column names to 64 bytes. Keep the suffix to identify derived columns when reopening the file.
        stem, sep, kind = base.rpartition("_")
        if kind not in {"R", "code", "score"} or not sep:
            stem, sep, kind = base, "", ""
        k = 1
        while True:
            tail = sep + kind + (str(k) if k > 1 else "")
            name = _fit_bytes(stem, 64 - len(tail)) + tail
            if name.upper() not in self.taken:
                self.taken.add(name.upper())
                return name
            k += 1

    def _add_scale(self, s: dict) -> None:
        name = str(s.get("name", "")).strip() or s["id"]
        items, reverse = list(s["items"]), list(s.get("reverse", []))
        for n in items:
            if not self.ds.has(n) or self.ds.var(n).kind != "numeric":
                raise PlanError(L(f"量表“{name}”里的 {n} 不存在或不是数值。", f"{n} in the scale “{name}” does not exist or is not numeric."))
        if (not items or len(items) != len(set(items)) or len(reverse) != len(set(reverse))
                or s.get("score", "sum") not in ("mean", "sum") or s["id"] in self.scales):
            raise PlanError(L("请核对量表编号、题目和计分方式。", "Check the scale ID, items and scoring method."))
        if set(reverse) - set(items):
            raise PlanError(L(f"量表“{name}”的反向题不在题目里。", f"The reverse-scored items of “{name}” are not among its items."))
        lo, hi = s["min"], s["max"]
        if (lo is not None or hi is not None) and (
                not all(scoring_number(x) for x in (lo, hi))
                or lo >= hi or not math.isfinite(lo + hi)):
            raise PlanError(L(f"量表“{name}”的计分范围不对。", f"The score range of the scale “{name}” is wrong."))
        rev = {n: self._new_name(f"{n}_R") for n in reverse}
        self.scales[s["id"]] = {
            "id": s["id"], "name": name, "items": items, "reverse": rev, "lo": lo, "hi": hi,
            "method": "mean" if s.get("score") == "mean" else "sum", "column": self._new_name(f"{s['id']}_score"),
            "scored": [rev.get(n, n) for n in items],
        }

    def validate_scale(self, key: str) -> None:
        """An unresolved scoring key must not prevent inspecting or analysing raw fields."""
        scale = self.scales[key]
        lo, hi = scale["lo"], scale["hi"]
        if lo is None:
            if scale["reverse"]:
                raise PlanError(L(f"{key} 反向计分需要问卷规定的理论范围，请提供最低分和最高分。",
                                  f"Reverse scoring {key} requires the questionnaire's scoring range. Supply its minimum and maximum."))
            return
        for n in scale["items"]:
            v = self.valid(n)
            bad = v[(v < lo) | (v > hi)]
            if len(bad):
                raise PlanError(L(f"{n} 里有超出 {_n(lo)}–{_n(hi)} 的值（如 {_n(bad.iloc[0])}），请先核对数据或计分范围。", f"{n} has values outside {_n(lo)}–{_n(hi)} (such as {_n(bad.iloc[0])}). Please check the data or the score range."))

    def valid(self, name: str):
        s = self.ds.valid(name)
        if self.cleaned:
            s = s[self.cleaned["keep"].loc[s.index]]
        return s[~s.isin(self.missing[name])] if name in self.missing else s

    def ref(self, key: str) -> Ref:
        key = str(key)
        if key not in self.scales and not self.ds.has(key):  # The AI often uses the score column name as the scale name.
            key = next((k for k, s in self.scales.items() if s["column"].lower() == key.lower()), key)
        if key in self.scales:
            self.validate_scale(key)
            s = self.scales[key]
            return Ref(key, L(f"{s['name']}{'均分' if s['method'] == 'mean' else '总分'}", f"{s['name']} {'mean' if s['method'] == 'mean' else 'total'} score"), s["column"], True, [], [], scale=s)
        if not self.ds.has(key):
            raise PlanError(L(f"数据里没有“{key}”。", f"The data has no “{key}”."))
        v = self.ds.var(key)
        if v.kind == "date":
            raise PlanError(L(f"“{v.label or key}”是日期，这个版本还不能分析。", f"“{v.label or key}” is a date, which this version cannot analyse."))
        s = self.valid(key)
        levels = sorted(s.unique())
        is_string = v.kind == "string"
        labelled = sum(x in v.value_labels for x in levels) if levels else 0
        categorical = is_string or (levels and labelled == len(levels)) or len(levels) <= 2
        names = [str(v.value_labels.get(x, x if is_string else _n(x))) for x in levels]
        return Ref(key, v.label or key, key, not categorical, levels, names, is_string)


def _need_continuous(r: Ref, what: str) -> None:
    if not r.continuous:
        raise PlanError(L(f"“{r.title}”是分类变量，不能作为{what}。", f"“{r.title}” is categorical and cannot be used as {what}."))


def _need_groups(r: Ref, lo: int, hi: int) -> None:
    if r.scale or not lo <= len(r.levels) <= hi:
        got = L("连续分数", "continuous scores") if r.scale else L(f"{len(r.levels)} 个取值", f"{len(r.levels)} values")
        raise PlanError(L(f"“{r.title}”有{got}，这里需要 {lo}{'' if lo == hi else f'–{hi}'} 组。", f"“{r.title}” has {got}; {lo}{'' if lo == hi else f'–{hi}'} groups are needed here."))


def _refs(ctx: Context, step: dict, field: str, least: int = 1) -> list[Ref]:
    raw = step.get(field)
    raw = [raw] if isinstance(raw, str) else list(raw or [])
    keys = list(dict.fromkeys(raw))
    if len(keys) < least:
        raise PlanError(L(f"{METHODS[step['method']]}至少需要 {least} 个变量（{field}）。", f"{METHODS[step['method']]} needs at least {least} variables ({field})."))
    return casework.project(ctx, step, field, [ctx.ref(k) for k in keys])


def _coded(r: Ref, codes: dict[str, str], ctx: Context) -> str:
    """Convert string grouping variables to numeric codes first."""
    r.column_used = r.column
    if not r.is_string:
        return r.column
    if r.column not in codes:
        codes[r.column] = ctx._new_name(f"{r.column}_code")
    r.column_used = codes[r.column]
    return codes[r.column]


def _contrast(g: Ref, step: dict, question: str) -> dict:
    _need_groups(g, 2, 2)
    try:
        if question:
            return contrast.resolve(g, step, question)
        # A reviewed step, or a replay with no transcript, already has its
        # direction and row. Resolve only the two dictionary labels / raw codes.
        row = step.get("row", "auto")
        if row not in ("auto", "welch", "pooled"):
            raise PlanError(L("独立样本 t 的 row 只接受 auto、welch 或 pooled。", "Use auto, welch or pooled for row."))
        if "order" not in step:
            if row == "auto":
                return {}
            return {"row": row, "order": contrast._keys(g)}
        order = step["order"]
        if not isinstance(order, list) or len(order) != 2:
            raise PlanError(L("请按差值方向提供两组。", "Supply the two groups in subtraction order."))
        indices = [contrast._index(g, value) for value in order]
        if sorted(indices) != [0, 1]:
            raise PlanError(L("组别不能重复。", "The two groups must be distinct."))
        keys = contrast._keys(g)
        return {"row": row, "order": [keys[i] for i in indices]}
    except ValueError as exc:
        raise PlanError(str(exc)) from None


def _shared_contrast(group: Ref, question: str, ctx: Context, tests: list[dict]) -> bool:
    """Look for a shared instruction, not just 'both' in a list of groups."""
    shared = re.search(
        r"(?:都|均|统一|全部)\s*(?:按|用|选|报告|采用|使用|计算|做|取|是|为)"
        r"|(?:两项|各项|所有|全部|每个|每项)\s*(?:独立样本\s*)?(?:t\s*)?(?:检验|比较)"
        r"|\b(?:both|all|each|every)\s+(?:independent[- ](?:samples?\s+)?)?"
        r"(?:t[- ]?)?(?:tests?|comparisons?|contrasts?|outcomes?|measures?|items?)\b"
        r"|\b(?:both|all|each)\s+(?:use|using|report|take|with)\b"
        r"|\b(?:for|to|in)\s+(?:both|all|each)\s*(?=[.,;:]|$)", question, re.I)
    if not shared and (named := re.search(r"\bfor both\s+([^,;.!?\n]+?)\s+and\s+([^,;.!?\n]+?)\s*(?=[,;.!?\n]|$)", question, re.I)):
        fields = _outcome_names(ctx, tests)
        matched = [{key for key, names in fields.items() if any(re.fullmatch(n, part, re.I) for n in names)}
                   for part in named.groups()]
        if len(fields) == 2 and all(len(m) == 1 for m in matched) and set.union(*matched) == set(fields):
            shared = named
    if not shared or re.search(r"仅|只(?:对|有|在|给|限)|除外|例外|\b(?:only|except|respectively)\b", question, re.I):
        return False
    # An enumeration can precede one common instruction. An option attached
    # to an individual item must never be spread to the other comparisons.
    ordinal = (r"第\s*[一二三四五六七八九十\d]+\s*(?:项|条|步|个检验|次比较)|前者|后者"
               r"|\b(?:first|second|third|fourth|fifth|former|latter)\b(?!\s+row\b)"
               r"|\b(?:test|comparison|item)\s*#?\d+\b")
    prefix = question[:shared.start()]
    return not (re.search(ordinal, question[shared.start():], re.I)
                or (re.search(ordinal, prefix, re.I) and _contrast(group, {}, prefix)))


def _require_unambiguous_contrast(group: Ref, original: str) -> None:
    if _contrast(group, {}, original):
        raise PlanError(L("请逐项指定检验行和组序。若要求相同，可以说“两项都用 Welch，女减男”。",
                          "Specify the row and order for each comparison, or say that all use the same contrast."))


def _outcome_names(ctx: Context, tests: list[dict]) -> dict:
    from .ai import _terms

    fields = {}
    for test in tests:
        for ref in _refs(ctx, test, "targets"):
            names = {ref.key, ref.column, *_terms(ref.scale["name"] if ref.scale else ref.title)}
            fields[ref.key] = [rf"(?<![a-z0-9_]){re.escape(n)}(?![a-z0-9_])" if n.isascii()
                               else re.escape(n) for n in names if n]
    return fields


def _check_named_contrasts(ctx: Context, tests: list[dict], group: Ref, question: str) -> None:
    """A common instruction cannot extend a separate, outcome-specific choice."""
    fields = _outcome_names(ctx, tests)
    for clause in re.split(r"[，,；;。!?\n]|\.(?=\s|$)", question):
        hits = sum(any(re.search(pattern, clause, re.I) for pattern in patterns) for patterns in fields.values())
        if 0 < hits < len(fields):
            _require_unambiguous_contrast(group, clause)


def _comparison_request(ctx, steps: list[dict], original: str) -> str:
    """Only share an instruction across tests when its scope is unambiguous."""
    # Confirmed steps carry their own contrast, even when the same test is repeated.
    tests = [s for s in steps if s.get("method") == "ttest" and "selection" not in s]
    if not tests:
        return ""
    if not original or len(tests) < 2:
        return original
    if all(_shared_contrast(_refs(ctx, test, "group")[0], original, ctx, tests) for test in tests):
        for test in tests:
            _check_named_contrasts(ctx, tests, _refs(ctx, test, "group")[0], original)
        return original
    if all("row" in s and "order" in s for s in tests):
        return ""
    for test in tests:
        _require_unambiguous_contrast(_refs(ctx, test, "group")[0], original)
    return ""


def proposal_contrasts(ds: Dataset, setup: dict, items: list[dict], original: str) -> list[list[dict]]:
    """Resolve the original turn once across item boundaries, before any preview."""
    tests = [s for item in items for s in item["steps"] if s.get("method") == "ttest"]
    if not tests:
        return [item["steps"] for item in items]
    ctx = Context(ds, setup)
    # A single T-TEST command may compare several dependent variables.
    count = sum(len(s["targets"]) if isinstance(s.get("targets"), list) else 1 for s in tests)
    checked_groups = set()
    resolved = []
    for i, item in enumerate(items, 1):
        steps = []
        for step in item["steps"]:
            if step.get("method") == "ttest":
                try:
                    group = _refs(ctx, step, "group")[0]
                    if count > 1 and group.key not in checked_groups:
                        # Complete model fields are still unconfirmed at this point.
                        if _shared_contrast(group, original, ctx, tests):
                            _check_named_contrasts(ctx, tests, group, original)
                        else:
                            _require_unambiguous_contrast(group, original)
                        checked_groups.add(group.key)
                    choice = _contrast(group, step, original)
                    step = step | choice
                    # Preparation and selection parse the displayed caption again.
                    # It may abbreviate the request but cannot supply a new choice.
                    if _contrast(group, step, item["question"]) != choice:
                        raise PlanError(L("请在原问题中明确检验行和差值方向。",
                                          "Specify the test row and subtraction order in the original request."))
                except PlanError as e:
                    raise PlanError(L(f"第 {i} 条不成立：{e}", f"Item {i} does not work: {e}")) from None
            steps.append(step)
        resolved.append(steps)
    return resolved


def retain_contrast(ds: Dataset, setup: dict, steps: list[dict], original: str) -> list[dict]:
    """Preserve explicit choices before an agent paraphrases a request."""
    if not original or not any(s.get("method") == "ttest" for s in steps):
        return steps
    ctx = Context(ds, setup)
    q = _comparison_request(ctx, steps, original)
    return [s | _contrast(_refs(ctx, s, "group")[0], s, q)
            if s.get("method") == "ttest" and "selection" not in s else s for s in steps]


def _step(ctx: Context, step: dict, codes: dict[str, str], question: str = "") -> dict:
    method = step.get("method")
    reference, reference_note = {}, ""
    if "selection" in step:
        casework.validate(ctx, method, step["selection"])
    if method == FREE:
        return _free(ctx, step)
    if method not in METHODS:
        raise PlanError(L(f"这个版本不支持“{method}”。", f"This version does not support “{method}”."))
    used: list[Ref] = []
    choice = {}
    rows: list[tuple[str, str]] = []

    if method == "descriptives":
        used = _refs(ctx, step, "targets")
        cat = [r for r in used if not r.continuous]
        con = [r for r in used if r.continuous]
        parts = []
        if cat:
            parts.append(f"FREQUENCIES VARIABLES={_wrap([r.column for r in cat])}\n  /ORDER=ANALYSIS.")
        if con:
            parts.append(f"DESCRIPTIVES VARIABLES={_wrap([r.column for r in con])}\n  /STATISTICS=MEAN STDDEV MIN MAX.")
        code = "\n".join(parts)
        rows = [("变量", "、".join(r.title for r in used))]
        menu = ["分析 → 描述统计 → 频率（分类变量）", "分析 → 描述统计 → 描述（连续变量）"]
        read = "分类变量看“频率”和“有效百分比”，连续变量看“平均值”和“标准差”。"
        write = "样本共 __ 人，其中____（__%）……；____得分为 M = __，SD = __。"

    elif method == "reliability":
        used = _refs(ctx, step, "targets")
        if any(not r.scale for r in used):
            raise PlanError(L("信度分析的对象必须是量表，不能是单个变量。", "Reliability analysis needs a scale, not a single variable."))
        code = "\n".join(
            f"RELIABILITY\n  /VARIABLES={_wrap(r.scale['scored'])}\n  /SCALE({_q(r.scale['name'])}) ALL\n"
            f"  /MODEL=ALPHA\n  /STATISTICS=DESCRIPTIVE SCALE\n  /SUMMARY=TOTAL." for r in used)
        rows = [("量表", "、".join(f"{r.scale['name']}（{len(r.scale['items'])} 题）" for r in used))]
        menu = ["分析 → 刻度（标度） → 可靠性分析", "放入该量表全部题目，反向题要放反向计分后的变量", "统计 → 勾选“删除项后的标度”"]
        read = "看“可靠性统计”表里的 Cronbach's Alpha。一般认为 0.7 以上可以接受。再看“删除项后的 Alpha”有没有明显变高的题。"
        write = "____量表的内部一致性系数 Cronbach's α = __。"

    elif method == "correlation":
        used = _refs(ctx, step, "targets", 2)
        for r in used:
            _need_continuous(r, L("相关分析的变量", "a variable in a correlation analysis"))
        kind = correlation_kind(step)
        cols = _wrap([r.column for r in used])
        code = (f"NONPAR CORR\n  /VARIABLES={cols}\n  /PRINT=SPEARMAN TWOTAIL NOSIG\n  /MISSING=PAIRWISE." if kind == "spearman"
                else f"CORRELATIONS\n  /VARIABLES={cols}\n  /PRINT=TWOTAIL NOSIG\n  /STATISTICS DESCRIPTIVES\n  /MISSING=PAIRWISE.")
        rows = [("变量", "、".join(r.title for r in used)), ("系数", "Spearman" if kind == "spearman" else "Pearson")]
        menu = ["分析 → 相关 → 双变量", f"勾选 {'斯皮尔曼' if kind == 'spearman' else '皮尔逊'}，双尾"]
        read = "看两个变量交叉的格子：第一行是相关系数，第二行是显著性（双尾）。系数为负表示一个越高、另一个越低。相关不等于因果。"
        write = "____与____呈__相关，r = __，p = __。"

    elif method in {"ttest", "anova"}:
        g = _refs(ctx, step, "group")[0]
        deps = _refs(ctx, step, "targets")
        for r in deps:
            _need_continuous(r, L("要比较的分数", "the score to compare"))
        used = [g, *deps]
        cols = _wrap([r.column for r in deps])
        if method == "ttest":
            choice = _contrast(g, step, "" if "selection" in step else question)
            a, b = g.codes_used
            code = (f"T-TEST GROUPS={_coded(g, codes, ctx)}({_n(a)} {_n(b)})\n  /MISSING=ANALYSIS\n"
                    f"  /VARIABLES={cols}\n  /CRITERIA=CI(.95).")
            menu = ["分析 → 比较平均值（均值） → 独立样本 T 检验", f"检验变量：{'、'.join(r.title for r in deps)}",
                    f"分组变量：{g.title}，点“定义组”填 {_n(a)} 和 {_n(b)}"]
            read = ("先看“莱文方差等同性检验”的显著性：大于 .05 看第一行（假定等方差），否则看第二行。"
                    "再看那一行的 t、自由度和双尾显著性，最后回到“组统计”看哪组平均值高。")
            write = "____（M = __，SD = __）与____（M = __，SD = __）的____得分差异__显著，t(__) = __，p = __。"
        else:
            _need_groups(g, 3, 12)
            try:
                overall, pairs = anova.options(step)
            except ValueError as error:
                raise PlanError(str(error)) from None
            post = {"auto": "TUKEY GH", "tukey": "TUKEY", "games_howell": "GH", "none": ""}[pairs]
            code = (f"ONEWAY {cols} BY {_coded(g, codes, ctx)}\n  /STATISTICS DESCRIPTIVES HOMOGENEITY WELCH\n"
                    "  /MISSING ANALYSIS" + (f"\n  /POSTHOC={post} ALPHA(0.05)." if post else "."))
            menu = ["分析 → 比较平均值（均值） → 单因素 ANOVA 检验", f"因变量：{'、'.join(r.title for r in deps)}；因子：{g.title}",
                    "事后比较 → 勾选“图基”和“盖姆斯-豪厄尔”", "选项 → 勾选描述、方差齐性检验、韦尔奇"]
            read = ("先看“方差齐性检验”：大于 .05 就看 ANOVA 表的 F 和显著性，事后比较看 Tukey；"
                    "否则看 Welch 检验，事后比较看 Games-Howell。总体不显著时，不要再挑两两比较来写。")
            write = "不同____的____得分差异__显著，F(__, __) = __，p = __。事后比较显示……"
            if overall != "auto" or pairs != "auto":
                menu = [L("分析 → 比较平均值 → 单因素方差分析", "Analyze → Compare Means → One-way ANOVA"),
                        L("因变量 ", "Outcomes ") + ", ".join(r.title for r in deps),
                        L("分组 ", "Group ") + g.title, anova.describe(step)]
                read = anova.describe(step)
                write = L("按所选总体检验报告 F、自由度和 p 值。", "Report F, degrees of freedom and p for the selected test.")
        rows = [("分组", f"{g.title}（{'、'.join(g.level_names)}）"), ("比较", "、".join(r.title for r in deps))]
        if method == "anova" and ("omnibus" in step or "posthoc" in step):
            rows.append((L("方法", "Method"), anova.describe(step)))
        if choice:
            i, j = contrast.indices(g, choice)
            row = contrast.name(choice["row"])
            direction = f"{g.level_names[i]} − {g.level_names[j]}"
            rows.extend([(L("检验行", "Test row"), row), (L("均值差", "Mean difference"), direction)])
            read = L(f"取{row}，按{direction}报告。原表顺序相反时，均值差、t 和 d 反号，区间端点交换后反号。",
                     f"Report {row}, {direction}. If the output order is reversed, negate the difference, t and d and reverse and negate the interval endpoints.")
            # Keep the raw SPSS tables stable. Only generated numbers, never value labels, go in the syntax.
            left, right = (_n(g.codes_used[k]) for k in (i, j))
            code = L(f"* 报告选用{row}，组码 {left} 减 {right}.\n",
                     f"* Report {row}, group code {left} minus {right}.\n") + code
            if i == 1:
                code = L(f"* SPSS 命令按组码 {_n(a)} 减 {_n(b)}，报告反向，t 和均值差反号，区间端点交换后反号.\n",
                         f"* SPSS uses group codes {_n(a)} minus {_n(b)}, so the report negates t and the difference and reverses and negates the interval endpoints.\n") + code

    elif method == "paired":
        used = _refs(ctx, step, "targets", 2)
        if len(used) != 2:
            raise PlanError(L("配对样本 t 检验一次只能比较两个分数。", "A paired-samples t test compares two scores at a time."))
        for r in used:
            _need_continuous(r, L("要比较的分数", "the score to compare"))
        a, b = used
        code = f"T-TEST PAIRS={a.column} WITH {b.column} (PAIRED)\n  /CRITERIA=CI(.95)\n  /MISSING=ANALYSIS."
        rows = [("比较", f"{a.title} 与 {b.title}")]
        menu = ["分析 → 比较平均值（均值） → 成对样本 T 检验", f"变量 1：{a.title}；变量 2：{b.title}"]
        read = "看“成对样本检验”表的 t、自由度和双尾显著性，再看“成对样本统计”里哪次平均值高。只有同一批人测两次才能用它。"
        write = "____（M = __，SD = __）与____（M = __，SD = __）差异__显著，t(__) = __，p = __。"

    elif method == "chisq":
        used = _refs(ctx, step, "targets", 2)
        if len(used) != 2:
            raise PlanError(L("卡方检验一次只能放两个分类变量。", "A chi-square test takes two categorical variables at a time."))
        for r in used:
            _need_groups(r, 2, 12)
        a, b = used
        code = (f"CROSSTABS\n  /TABLES={a.column} BY {b.column}\n  /FORMAT=AVALUE TABLES\n"
                f"  /STATISTICS=CHISQ PHI\n  /CELLS=COUNT EXPECTED ROW\n  /COUNT ROUND CELL.")
        rows = [("变量", f"{a.title} × {b.title}")]
        menu = ["分析 → 描述统计 → 交叉表", f"行：{a.title}；列：{b.title}", "统计 → 勾选卡方、Phi 和克莱姆 V；单元格 → 勾选期望、行百分比"]
        read = "看“卡方检验”表的皮尔逊卡方和双侧显著性。先看表下的注释：期望计数小于 5 的单元格超过 20% 时，结果不可靠。"
        write = "____与____的关联__显著，χ²(__) = __，p = __，Cramér's V = __。"

    else:
        y = _refs(ctx, step, "outcome")[0]
        xs = _refs(ctx, step, "predictors")
        if not isinstance(step.get("controls", []), list):
            raise PlanError(L("控制变量必须使用列表。", "Controls must be a list."))
        controls = _refs(ctx, step, "controls", 0)
        if controls:
            if (set(r.key for r in xs) & set(r.key for r in controls)
                    or "reference" in step or len(controls) != len(step["controls"])):
                raise PlanError(L("预测变量和控制变量不能重复。", "Predictors and controls must be distinct."))
            xs += controls
        _need_continuous(y, L("因变量", "the outcome"))
        if y.key in {r.key for r in xs}:
            raise PlanError(L("因变量不能同时是自变量。", "The outcome cannot also be a predictor."))
        used = [y, *xs]
        terms, prefix = used, ""
        if "reference" in step:
            terms, reference, prefix, reference_note = regression_terms.compile_terms(ctx, step, used)
        else:
            for r in xs:
                regression_terms.check_continuous(ctx, r)
                if not r.continuous and len(r.levels) != 2:
                    raise PlanError(L(f"“{r.title}”有 {len(r.levels)} 个类别，请先确认参照组，再生成虚拟变量。",
                                      f"“{r.title}” has {len(r.levels)} categories. Confirm a reference group before generating indicators."))
        cols = _wrap([_coded(r, codes, ctx) for r in terms[1:]])
        code = (f"{prefix}REGRESSION\n  /MISSING LISTWISE\n  /STATISTICS COEFF OUTS CI(95) R ANOVA COLLIN TOL\n"
                f"  /DEPENDENT {y.column}\n  /METHOD=ENTER {cols}\n"
                f"  /SCATTERPLOT=(*ZRESID ,*ZPRED)\n  /RESIDUALS DURBIN NORMPROB(ZRESID).")
        rows = [(L("因变量", "Outcome"), y.title), (L("自变量", "Predictors"), L("、", ", ").join(r.title for r in xs))]
        if controls:
            rows[1] = (L("预测变量", "Focal predictors"), L("、", ", ").join(r.title for r in xs[:-len(controls)]))
            rows.append((L("控制变量", "Controls"), L("、", ", ").join(r.title for r in controls)))
        if reference:
            rows.append((L("分类控制", "Categorical control"), reference_note))
            menu = [reference_note, L("运行整段语法，临时生成指示变量后执行线性回归。",
                                      "Run the complete syntax to create temporary indicators and fit the linear regression.")]
            read = L("查看模型的整体 F 检验和调整后 R²。各指示变量的 B 表示对应组与参照组的调整后均值差。",
                     "Check the overall F test and adjusted R². Each indicator's B is the adjusted mean difference from the reference group.")
            write = reference_note + L("。整体检验 F(__, __) = __，p = __，调整后 R² = __。",
                                       ". The overall test gave F(__, __) = __, p = __, adjusted R² = __.")
        else:
            menu = ["分析 → 回归 → 线性", f"因变量：{y.title}；自变量：{'、'.join(r.title for r in xs)}", "统计 → 勾选置信区间、共线性诊断、德宾-沃森"]
            read = ("先看 ANOVA 表：显著才说明模型整体成立。再看“模型摘要”的调整后 R 方，"
                    "最后看“系数”表里每个自变量的 Beta 和显著性。VIF 大于 10 说明自变量之间重叠太多。")
            write = "回归模型显著，F(__, __) = __，p = __，调整后 R² = __；____能__向预测____，β = __，p = __。"

    roles = [sense.say_roles([used[0].title], [r.title for r in used[1:]])] if method == "regression" else []
    if method == "regression" and controls:
        roles.append(L("控制变量 ", "Controls ") + L("、", ", ").join(r.title for r in controls))
    if reference_note:
        roles.append(reference_note)
    return {"method": method, "title": METHODS[method], "rows": rows, "code": code, "menu": menu, **reference,
            **({"contrast": choice} if choice else {}),
            "read": read, "write": write, "roles": roles, "reason": str(step.get("reason", ""))[:300], "used": used}


def _free(ctx: Context, step: dict) -> dict:
    try:
        code = free.check(step.get("syntax") or "")
        free.axes(code, {**{v.name: [v.label or v.name, v.name] for v in ctx.ds.variables}, **{s["column"]: [s["name"], s["column"]] for s in ctx.scales.values()}})
    except free.Refused as e:
        raise PlanError(str(e)) from None
    if free.only_prepares(code):
        raise PlanError(L("这一步只整理了数据，没有分析。", "This step only prepares data and analyses nothing. ") + free.ALONE())
    if any(re.match(r"FACTOR\b", c, re.I) and not re.search(r"/\s*PRINT\b[^/]*\b(?:KMO|ALL)\b", c, re.I) for c in free.commands(code)):  # The AI often omits these required reporting details.
        raise PlanError(L("因子分析要报告 KMO 和 Bartlett 检验，在 /PRINT 里加上 KMO 再来。", "A factor analysis has to report KMO and Bartlett's test. Add KMO to /PRINT and call again."))
    roles = _roles(ctx, code, step)
    title = _flat(step.get("title") or "")[:80] or L("AI 写的分析", "Analysis written by the AI")
    used = [ctx.ref(k) for k, s in ctx.scales.items() if any(free.uses(code, n) for n in (s["column"], *s["reverse"].values()))]
    plainly = [v.name for v in ctx.ds.variables if free.uses(code, v.name)]
    return {"method": FREE, "title": title, "rows": [], "code": code, "menu": [], "read": "", "write": "", "reason": str(step.get("reason", ""))[:300], "used": used, "columns": plainly, "roles": roles, "color": step.get("look") == "color"}


def _roles(ctx: Context, code: str, step: dict) -> list[str]:
    """Compare dependent and independent variables in the syntax with the AI's description. Block execution if their roles are reversed."""
    commands = free.commands(code)
    found, charts = sense.roles(commands), sense.drawn(code, commands)
    if not found and not charts:
        return []
    column = {k.lower(): s["column"].lower() for k, s in ctx.scales.items()}
    same = lambda v: column.get(str(v).lower(), str(v).lower())
    y, xs = step.get("outcome"), step.get("predictors") or []
    if found and (not y or not xs):
        raise PlanError(L("这一步有因变量和自变量。先想清楚用户问的是谁影响谁，把因变量写进 outcome，自变量（包括分组、中介、调节）写进 predictors，再来。", "This step has an outcome and predictors. Work out from the question what explains what, put the dependent variable in outcome and the independent ones (including groups, mediators and moderators) in predictors, then call again."))
    ys, used = {v.lower() for a, _ in found for v in a}, {v.lower() for _, b in found for v in b}
    made = {}  # Count derived terms (centered variables and interactions) as references to the original variables.
    for c in free.commands(code):
        m = re.match(r"(?:IF\s*\(.*?\)\s*|COMPUTE\s+)([\w.@#$]+)\s*=\s*(.*)", c, re.I | re.S)
        for new, old in ([(m[1], m[2])] if m else [(v, x[0]) for x in re.findall(r"RECODE\s+(.*?)\bINTO\s+([^/.]*)", c, re.I | re.S) for v in x[1].split()]):
            made.setdefault(new.lower(), set()).update(w.lower() for w in re.findall(r"[^\W\d][\w.@#$]*", old))
    for _ in range(5):
        for new in made:
            made[new] |= {z for w in made[new] for z in made.get(w, ())}
    used |= {z for v in used for z in made.get(v, ())}
    ys |= {z for v in ys for z in made.get(v, ()) if z not in used}
    if found and (same(y) not in ys or not {same(x) for x in xs} <= used | ys):
        raise PlanError(L(f"因变量和自变量对不上。语法里因变量是 {'、'.join(sorted(ys))}，自变量是 {'、'.join(sorted(used))}；你写的 outcome 是 {y}，predictors 是 {'、'.join(map(str, xs))}。是不是搞反了？对照用户的问题改好。" + (L("散点图里 A WITH B 的 A 是横轴，放自变量。", "") if charts else ""),
                          f"The outcome and predictors do not match. In the syntax the dependent variable is {', '.join(sorted(ys))} and the independent ones are {', '.join(sorted(used))}; you gave outcome {y} and predictors {', '.join(map(str, xs))}. Are they swapped? Check the user's question and fix it." + (" In a scatterplot, A WITH B puts A, the predictor, on the horizontal axis." if charts else "")))
    named = {s["column"].lower(): ctx.ref(k).title for k, s in ctx.scales.items()
             if free.uses(code, s["column"])} | {v.name.lower(): v.label or v.name for v in ctx.ds.variables}
    from_ = lambda v: L("、", ", ").join(named[z] for z in sorted(made.get(v, ())) if z in named)
    call = lambda vs: [named.get(v.lower()) or v + (L(f"（由{from_(v.lower())}算出）", f" (computed from {from_(v.lower())})") if from_(v.lower()) else "") for v in vs]
    plain = sense.roles([c for c in commands if not re.match(r"GRAPH\b", c, re.I)])
    return [*(sense.say_roles(call(a), call(b)) for a, b in plain), *(sense.say_axes(call(a), call(b)) for a, b in charts)]


def _as_range(points: list[float], values) -> tuple[list[float], list[tuple[float, float]]]:
    """For more than three codes, try combining them into one range and one value. The range must exclude valid data."""
    normal = values[~values.isin(points)]
    for a, b, rest in ((0, -1, []), (1, -1, points[:1]), (0, -2, points[-1:])):
        lo, hi = points[a], points[b]
        if not ((normal >= lo) & (normal <= hi)).any():
            return rest, [(lo, hi)]
    return points, []


def _missing_syntax(ctx: Context, names: list[str]) -> tuple[list[str], dict]:
    """Keep the exact dictionary effects alongside the statements that cause them."""
    out, declarations = [], {}
    for n in names:
        if n not in ctx.missing:
            continue
        declared = ctx.ds.var(n).missing_ranges
        points = sorted({float(lo) for lo, hi in declared if lo == hi} | set(ctx.missing[n]))
        spans = [(lo, hi) for lo, hi in declared if lo != hi]
        if not spans and len(points) > 3:
            points, spans = _as_range(points, ctx.ds.valid(n))
        if len(spans) > 1 or len(points) > (1 if spans else 3):
            raise PlanError(L(f"{n} 的缺失值太多，SPSS 最多允许 3 个，或 1 段范围加 1 个。", f"{n} has too many missing values. SPSS allows at most 3, or 1 range plus 1."))
        lo_hi = [f"{'LO' if lo < -1e300 else _n(lo)} THRU {'HI' if hi > 1e300 else _n(hi)}" for lo, hi in spans]
        out.append(f"MISSING VALUES {n} ({', '.join(lo_hi + [_n(p) for p in points])}).")
        declarations[n] = (tuple(sorted(set(ctx.missing[n]))),
                           tuple(sorted([*spans, *((p, p) for p in points)])))
    return out, declarations


def _score_syntax(s: dict) -> list[str]:
    out = [f"COMPUTE {new} = {_n(s['lo'] + s['hi'])} - {old}." for old, new in s["reverse"].items()]
    out += [f"VARIABLE LABELS {new} {_q(old + L(*REVERSED))}." for old, new in s["reverse"].items()]
    func = "MEAN" if s["method"] == "mean" else "SUM"
    out.append(f"COMPUTE {s['column']} = {func}.{len(s['items'])}({_wrap(s['scored'], sep=', ')}).")
    out.append(f"VARIABLE LABELS {s['column']} {_q(s['name'] + (L('均分', ' mean score') if func == 'MEAN' else L('总分', ' total score')))}.")
    return out


def _tool_fields(ds: Dataset, setup: dict, steps: list[dict]) -> None:
    """Accept exact dictionary IDs. Keep custom syntax separate from all fixed templates."""
    from .intent import FIELDS

    def invalid():
        raise PlanError(L("分析参数与方法或当前数据不符，请核对字段、组别和计分设置。",
                          "Check the method, fields, groups and scoring against the active data."))

    def names(values, *, empty=False):
        return (isinstance(values, list) and (empty or bool(values))
                and all(isinstance(k, str) and k for k in values) and len(values) == len(set(values)))

    def identifier(key):
        return (isinstance(key, str) and re.fullmatch(r"[^\W\d][\w.@#$]*", key)
                and not key.endswith(".") and key.upper() not in RESERVED)

    columns = [v.name for v in ds.variables]
    if (not isinstance(setup, dict) or not ds.frame.index.is_unique or columns != list(ds.frame.columns)
            or not all(identifier(k) for k in columns) or len({k.upper() for k in columns}) != len(columns)
            or any(not isinstance(setup.get(k, []), list) for k in ("scales", "missing", "clean"))):
        invalid()
    known = set(columns)
    occupied = {k.upper() for k in columns}
    for scale in setup.get("scales", []):
        if (not isinstance(scale, dict) or not identifier(scale.get("id")) or scale["id"].upper() in occupied
                or not names(scale.get("items")) or not names(scale.get("reverse", []), empty=True)
                or not set(scale["items"]) <= known or scale.get("score", "sum") not in ("sum", "mean")
                or not ((scale["min"] is None and scale["max"] is None)
                        or scoring_number(scale["min"]) and scoring_number(scale["max"]))):
            invalid()
        occupied.add(scale["id"].upper())
    for missing in setup.get("missing", []):
        if not isinstance(missing, dict) or missing.get("variable") not in known or not scoring_number(missing["value"]):
            invalid()
    known.update(s["id"] for s in setup.get("scales", []))
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("method"), str):
            invalid()
        method = step["method"]
        if method == FREE:
            # This only compiles a preview. _free still runs the full SPSS
            # safety and role checks. Execution needs the local syntax review.
            if (len(steps) != 1 or set(step) - SYNTAX_FIELDS
                    or not isinstance(step.get("syntax"), str) or step.get("look", "paper") not in ("paper", "color")
                    or any(not isinstance(step.get(k, ""), str) for k in ("title", "reason"))
                    or ("outcome" in step and not isinstance(step["outcome"], str))
                    or ("predictors" in step and not names(step["predictors"]))):
                invalid()
            if re.search(r"^[ \t+./-]*(?:SQL\b|ODBC\b|SELECT(?!\s+IF\b)\s+)", step["syntax"], re.I | re.M):
                raise PlanError(L("自拟语法不能访问数据库或执行 SQL。", "Custom syntax cannot query databases or run SQL."))
            continue
        if method not in METHODS:
            invalid()
        fields = FIELDS[method]
        if (set(step) - fields - {"method", "title", "reason", "selection", "reference"}
                or any(not isinstance(step.get(k, ""), str) for k in ("title", "reason"))):
            invalid()
        for key in fields - {"row", "order", "kind", "controls", "omnibus", "posthoc"}:
            values = step.get(key)
            if key in {"outcome", "group"}:
                values = [values]
            if not names(values) or not set(values) <= known:
                invalid()
        if method == "regression" and "controls" in step:
            controls = step["controls"]
            if (not names(controls, empty=True) or not set(controls) <= known
                    or set(controls).intersection([step["outcome"], *step["predictors"]])):
                invalid()
        if method == "correlation" and step.get("kind", "pearson") not in ("pearson", "spearman"):
            invalid()
        if "group" in step and step["group"] in step["targets"]:
            invalid()
        if "selection" in step:
            sel = step["selection"]
            if (not isinstance(sel, dict) or not names(sel.get("controls"), empty=True)
                    or not set(sel["controls"]) <= known):
                invalid()
        if "reference" in step:
            regression_terms.validate_step(ds, step)


def build(ds: Dataset, setup: dict, steps: list[dict], question: str = "", limit: int = MAX_STEPS,
          *, structured: bool = False) -> dict:
    """Validate the plan and generate syntax. Raise PlanError on any invalid step without returning partial syntax."""
    if not isinstance(steps, list) or not steps:
        raise PlanError(L("没有分析步骤。", "There are no analysis steps."))
    if len(steps) > limit:
        raise PlanError(L(f"一次最多 {limit} 步，请分开做。", f"At most {limit} steps at a time. Please split them up."))
    if structured:
        # Do not even embed the transcript as an SPSS comment. It belongs to
        # the execution record and never to the program, including its header.
        question = ""
        try:
            _tool_fields(ds, setup, steps)
        except PlanError:
            raise
        except (TypeError, ValueError, KeyError, OverflowError, AttributeError):
            raise PlanError(L("分析参数或计分设置无效。", "Invalid analysis or scoring settings.")) from None
    else:
        for step in steps:
            if "reference" in step:
                regression_terms.validate_step(ds, step)
    ctx = Context(ds, setup)
    codes: dict[str, str] = {}
    request = _comparison_request(ctx, steps, question) if question else ""
    done = [_step(ctx, s, codes, request) for s in steps]
    for d in done:
        for r in d["used"]:
            r.column_used = r.column_used or r.column
    specs = [{"method": d["method"], "refs": d["used"], "kind": s.get("kind"), "syntax": d["code"] if d["method"] == FREE else "", "roles": d.get("roles", []),
              **({"contrast": d["contrast"]} if d.get("contrast") else {}),
              "commands": (len(d["used"]) if d["method"] == "reliability" else
                           len({r.continuous for r in d["used"]}) if d["method"] == "descriptives" else
                           len(re.findall(r"\.$", d["code"], re.M)) if d["method"] == FREE else 1)}
             for d, s in zip(done, steps)]

    for step, details, spec in zip(steps, done, specs):
        if step["method"] == "anova":
            spec.update({k: step[k] for k in ("omnibus", "posthoc") if k in step})
        if step["method"] == "regression" and step.get("controls"):
            # "controls" in a compiled spec belongs to partial correlations.
            spec["regression_controls"] = step["controls"].copy()
        if "reference" in details:
            spec.update(reference=details["reference"].copy(), indicators=details.pop("indicators"))
        if "selection" in step:
            if structured and step["selection"]["mode"] == "adjust":
                # The legacy partial-correlation compiler uses the first
                # category as a baseline. No such choice was authorized here.
                for key in step["selection"]["controls"]:
                    control = ctx.ref(key)
                    if control.scale or not control.continuous:
                        raise PlanError(L("偏相关的控制项需要连续变量，不能自动选择参照组。",
                                          "Partial correlation needs continuous controls without an implicit reference."))
            casework.compile_step(ctx, step, details, spec)

    removed = ctx.cleaned["removed"] if ctx.cleaned else 0
    keep = ctx._new_name(KEEP_NAME) if removed else ""
    if removed:
        for d in done:
            if "reference" in d:
                # Keep the filter and all dummy transforms in one temporary block.
                d["code"] = d["code"].replace("TEMPORARY.\n", f"TEMPORARY.\nSELECT IF ({keep} = 1).\n", 1)
            elif d["method"] != FREE:
                d["code"] = clean.select_syntax(d["code"], keep)
    for d in done:
        if d["method"] == FREE:
            d["code"] = free.wrap(d["code"], keep, tuple(r.scale["column"] for r in d["used"] if r.scale and r.scale["method"] == "sum" and free.uses(d["code"], r.scale["column"])), d.get("color", False))

    used = {r.key: r for d in done for r in d["used"]}
    scales = [r.scale for r in used.values() if r.scale]
    columns = list(dict.fromkeys([n for s in scales for n in s["items"]] + [k for k, r in used.items() if not r.scale] + [n for d in done for n in d.pop("columns", [])]))
    if removed:
        columns = list(dict.fromkeys(columns + clean.used_columns(ds, setup)))
    prep: list[str] = []
    missing, declarations = _missing_syntax(ctx, columns)
    if missing:
        prep += [L("* 把这些编码当作缺失值.", "* Treat these codes as missing values."), *missing]
    if removed:
        prep += clean.marker_syntax(ds, setup, keep, removed)
    # Chi-square tests and descriptive statistics reuse the original string column. Do not use the last step's column name as the coding target.
    for old, target in codes.items():
        prep += _code_syntax(ctx.ref(old), target)
    for s in scales:
        prep += [L(f"* 计算 {_flat(s['name'])} 得分（任何一题缺失则不计分）.", f"* Compute the {_flat(s['name'])} score (not computed if any item is missing)."), *_score_syntax(s)]
    if scales or codes or removed:
        prep.append("EXECUTE.")

    lines, batches = [], [[]]  # Run each AI-generated block separately to isolate errors and identify the failing block.
    if question.strip():
        lines += [L("* 研究问题：", "* Research question: ") + _flat(question).rstrip(".") + " .", ""]
    if prep:
        lines += [*prep, ""]
    head = "\n".join(lines)
    for i, d in enumerate(done, 1):
        mine = d["method"] == FREE
        name = d["title"].rstrip(".。") + (L("（语法由 AI 编写）", " (syntax written by the AI)") if mine else "")
        part = [L(f"* 第 {i} 步：{name}.", f"* Step {i}: {name}."), d["code"], ""]
        lines += part
        if batches[-1] and (mine or done[batches[-1][-1][0]]["method"] == FREE):
            batches.append([])
        batches[-1].append((i - 1, "\n".join(part)))
        d.pop("used")
    return {"steps": done, "specs": specs, "sample": {"kept": ctx.cleaned["kept"], "removed": removed} if removed else None,
            "syntax": "\n".join(lines).rstrip() + "\n",
            "missing_variables": list(declarations), "_missing_declarations": declarations,
            "head": head,
            "batches": [((head + "\n" if not n and head else "") + "\n".join(x for _, x in b).rstrip() + "\n", [specs[i] for i, _ in b]) for n, b in enumerate(batches)],
            "scoring": [{"name": s["name"], "items": len(s["items"]), "reverse": list(s["reverse"])} for s in scales]}
