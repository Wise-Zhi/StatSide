"""Cross-check SPSS case counts against the data snapshot and the scoring rules.

These checks establish counts, not case identity, research intent or model accuracy.
They never send case identifiers to the UI, the model or a saved report.
"""

from itertools import combinations

from . import casework, contrast, plan, results
from .data import DataError
from .lang import L


def _mismatch():
    return DataError(L("样本人数或分组与预期不一致。已停用本次结果。请核对筛选、加权、分组和缺失值设置，重新读取数据再分析。",
                       "The sample counts or groups disagree with the analysis plan. This result is blocked. Check filters, weights, groups and missing values, then reload the data and run again."))


def _counts(ctx, method, spec, table):
    """Match only fields with an explicit SPSS count. Never infer n from df."""
    refs, rows = results._tidy(spec.get("refs", [])), table.get("rows", [])
    if not refs or not rows:
        return []
    valid = {}

    def cases(ref):
        if ref.key not in valid:
            names = ref.scale["items"] if ref.scale else [ref.key]
            ids = ctx.valid(names[0]).index
            for name in names[1:]:
                ids = ids.intersection(ctx.valid(name).index)
            valid[ref.key] = ids
        return valid[ref.key]

    counts = []

    def check(label, expected, actual):
        if not str(actual).isdigit() or int(actual) != expected:
            raise _mismatch()
        counts.append({"label": label, "expected": int(expected), "observed": int(actual)})

    if method == "correlation":
        for (a, b), (x, y, n) in zip(combinations(refs, 2), table["pair_counts"], strict=True):
            if (a.title, b.title) != (x, y):
                raise _mismatch()
            check(f"{x} × {y}", len(cases(a).intersection(cases(b))), n)
    elif method in {"ttest", "anova"}:
        g, *targets = refs
        order = contrast.indices(g, spec.get("contrast")) if method == "ttest" else range(len(g.levels))
        group = ctx.valid(g.key)
        cells = [(y, index) for y in targets for index in order]
        for (y, index), row in zip(cells, rows, strict=True):
            ids = group[group == g.levels[index]].index
            if method == "ttest" and row[1] != g.level_names[index]:
                raise _mismatch()
            check(f"{y.title} · {row[1]}", len(cases(y).intersection(ids)), row[2])
    elif method == "paired":
        a, b = refs
        n = len(cases(a).intersection(cases(b)))
        for ref, row in zip(refs, rows, strict=True):
            check(ref.title, n, row[1])
    elif method == "descriptives":
        column = table["head"].index("n")
        groups = []
        for row in rows:
            if row[0]:
                groups.append([])
            groups[-1].append(row)
        for ref, group in zip(refs, groups, strict=True):
            if any(not str(r[column]).isdigit() for r in group):
                raise _mismatch()
            if not ref.continuous:
                values = ctx.valid(ref.key)
                for value, label, row in zip(ref.levels, ref.level_names, group, strict=True):
                    if label != row[1] or (values == value).sum() != int(row[column]):
                        raise _mismatch()
            check(ref.title, len(cases(ref)), sum(int(r[column]) for r in group))
    elif method == "reliability":
        if all(row[2] for row in rows):
            for ref, row in zip(refs, rows, strict=True):
                check(ref.title, len(cases(ref)), row[2])
    elif method == "chisq":
        a, b = refs
        check(f"{a.title} × {b.title}", len(cases(a).intersection(cases(b))), rows[-1][-1])
    elif method == "regression" and "residual_n" in table:
        ids = cases(refs[0])
        for ref in refs[1:]:
            ids = ids.intersection(cases(ref))
        check(refs[0].title, len(ids), table["residual_n"])
    return counts


def _audit(ctx, step, spec, item, settings):
    try:
        if "selection" in step or "selection" in spec:
            if (settings or step.get("selection") != spec.get("selection") or not item.get("sources")
                    or not item.get("table") or not item.get("lines")):
                raise _mismatch()
            kept, counts = casework.verify(ctx, spec, item["table"])
            return {"total": len(ctx.ds.frame), "kept": kept, "settings": False,
                    "scope": spec["scope_label"], "counts": counts}
        counts = _counts(ctx, step["method"], spec, item.get("table") or {})
    except (KeyError, ValueError, IndexError, TypeError, AttributeError):
        raise _mismatch() from None
    total = len(ctx.ds.frame)
    left = int(ctx.cleaned["keep"].sum()) if ctx.cleaned else total
    return {"total": total, "kept": left, "settings": bool(settings), "counts": counts}


def attach(ds, saved, result):
    ctx = plan.Context(ds, saved["setup"])
    if result.get("problems") and any(s.get("selection") for s in saved["steps"]):
        raise _mismatch()
    for step, spec, item in zip(saved["steps"], saved["specs"], result["steps"], strict=True):
        item["sample_audit"] = _audit(ctx, step, spec, item, result.get("settings"))


def verify(ds, record):
    """Recompute before /check or export so stale totals cannot authorize an altered table."""
    result = record["result"]
    if result.get("settings"):
        raise DataError(L("SPSS 原表显示筛选、加权或拆分设置。未能核实样本，已暂停导出，请检查查看器后重新分析。",
                          "SPSS reported a filter, weight or split. The sample is unverified. Export paused. Check the Viewer and rerun.")
                        + "\n" + "\n".join([*result["settings"], *result.get("problems", [])]))
    ctx = plan.Context(ds, record["setup"])
    try:
        specs = record.get("_display_specs", record["specs"])
        for step, spec, item in zip(record["steps"], specs, result["steps"], strict=True):
            audit = _audit(ctx, step, spec, item, result.get("settings"))
            previous = item.get("sample_audit") or {}
            if step["method"] != spec["method"] or previous != audit:
                raise _mismatch()
            if step["method"] != "syntax" and (not item.get("table") or not item.get("sources")):
                raise _mismatch()
            if step["method"] in {"ttest", "anova", "paired", "descriptives", "chisq"} and not audit["counts"]:
                raise _mismatch()
            if step["method"] == "correlation":
                if ((step.get("kind") or "pearson") != (spec.get("kind") or "pearson")
                        or not audit["counts"] or not item.get("lines")):
                    raise DataError(L("没有可核对的相关分析原表或方法不符。请重新分析，已暂停导出。",
                                      "The correlation table or requested method could not be verified. Export paused. Rerun the analysis."))
    except (KeyError, ValueError, TypeError):
        raise _mismatch() from None


def summary(item, detailed=False):
    """Give a short statement of scope in the first answer, with evidence in /check."""
    audit = item.get("sample_audit")
    if not audit:
        return ""
    total, kept, counts = audit["total"], audit["kept"], audit["counts"]
    if not counts:
        return L("未自动核验人数，请查看 SPSS 原表。", "Case counts not verified. Inspect the SPSS table.")
    if audit.get("scope"):
        scope = audit["scope"] + L(f" · 选入 {kept}/{total}", f" · selected {kept}/{total}")
    elif audit["settings"]:
        scope = L("请核对 SPSS 设置", "Check SPSS settings")
    elif kept != total:
        scope = L(f"剔除后保留 {kept}/{total}", f"Kept {kept}/{total} after exclusions")
    else:
        scope = L("当前数据，未另筛选", "Current data, no extra filter")
    table = item.get("table") or {}
    grouped = table.get("head", [])[2:3] == ["n"] and "df" in table["head"]
    if detailed:
        if grouped:
            # /check places each expected count next to its group in table order.
            return scope + L(f" · 共 {total} 份", f" · {total} cases")
        details = []
        for c in counts:
            label = c["label"] + "  " if len(counts) > 1 else ""
            details.append(label + L(f"预计 {c['expected']} · 原表 {c['observed']}",
                                     f"expected {c['expected']} · SPSS {c['observed']}"))
        return scope + L(f" · 共 {total} 份", f" · {total} cases") + "\n  " + "\n  ".join(details)
    sizes = [c["observed"] for c in counts]
    label = str(min(sizes)) if min(sizes) == max(sizes) else f"{min(sizes)}–{max(sizes)}"
    if grouped:
        rows = table["rows"]
        if len(rows) <= 5 and all(not row[0] for row in rows[1:]):
            groups = L("、", ", ").join(f"{row[1]} {row[2]}" for row in rows)
            return scope + L(f" · 有效 {sum(sizes)}/{total}（{groups}）", f" · {sum(sizes)}/{total} valid ({groups})")
        return scope + L(f" · 共 {total} 份 · 各组有效 {label}", f" · {total} cases · {label} valid per group")
    base = kept if audit.get("scope") else total
    return scope + L(f" · 有效 {label}/{base}", f" · {label}/{base} valid")
