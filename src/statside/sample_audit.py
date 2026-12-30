"""Cross-check SPSS case counts and fixed-template estimates against the data snapshot.

Aggregate agreement cannot prove case identity. Never send case identifiers
to the UI, the model or a saved report.
"""

from itertools import combinations

from . import casework, contrast, plan, results
from .data import DataError
from .lang import L


def _mismatch():
    return DataError(L("样本人数、分组或统计量与数据核对不一致。已停用本次结果。请核对筛选、加权、分组、计分和缺失值设置，重新读取数据再分析。",
                       "The sample counts, groups or statistics could not be verified against the data. This result is blocked. Check filters, weights, groups, scoring and missing values, then reload the data and run again."))


def _counts(ctx, method, spec, table, selected=None, *, item_missing=None):
    """Match only fields with an explicit SPSS count. Never infer n from df."""
    refs, rows = results._tidy(spec.get("refs", [])), table.get("rows", [])
    if not refs or not rows:
        return []
    valid = {}

    def cases(ref):
        if ref.key not in valid:
            names = ref.scale["items"] if ref.scale else [ref.key]
            ids = None
            for name in names:
                present = ctx.valid(name).index
                if item_missing is not None and ref.scale and selected is not None:
                    # An item count describes the selected rows only. Missing items
                    # can overlap and must not be summed as excluded respondents.
                    if missing := len(selected) - len(present.intersection(selected)):
                        item_missing[name] = missing
                ids = present if ids is None else ids.intersection(present)
            valid[ref.key] = ids if selected is None else ids.intersection(selected)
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
            name = g.level_names[index]
            if method == "anova" and row[1] == f"{results._circled(index)} {name}":
                name = row[1]
            if row[1] != name or row[0] != (y.title if index == order[0] else ""):
                raise _mismatch()
            check(f"{y.title} · {row[1]}", len(cases(y).intersection(ids)), row[2])
            # The tool reply does not contain the full pivot. Retain the
            # measure and group so its summary agrees with /check and Word.
            counts[-1].update(measure=y.title, group=row[1])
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
            if group[0][0] != ref.title or any(not str(r[column]).isdigit() for r in group):
                raise _mismatch()
            if not ref.continuous:
                values = ctx.valid(ref.key).loc[cases(ref)]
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
    method = step["method"]
    if method != spec["method"] or step.get("selection") != spec.get("selection"):
        raise _mismatch()
    if "reference" in step or "reference" in spec or (method == "regression" and "indicators" in spec):
        if (method != "regression" or not step.get("reference") or not spec.get("indicators")
                or step["reference"] != spec.get("reference")
                or step["reference"] != (item.get("table") or {}).get("reference")):
            raise _mismatch()
    rows = ctx.ds.frame.index
    total = len(rows)
    if ctx.cleaned:
        rows = rows[ctx.cleaned["keep"]]
    audit = {"total": total, "kept": len(rows), "settings": bool(settings), "counts": []}
    if method == "syntax":
        if not item.get("free"):
            raise _mismatch()
        return audit
    table = item.get("table")
    scoped = "selection" in step or "selection" in spec
    if (settings or not table or not item.get("sources") or not item.get("lines")
            or not rows.is_unique or item.get("free")):
        raise _mismatch()
    try:
        if method == "correlation" and (step.get("kind") or "pearson") != (spec.get("kind") or "pearson"):
            raise _mismatch()
        if scoped:
            audit["scope"] = spec["scope_label"]
            prefix = spec["scope_label"] + " · "
            if (not table["title"].startswith(prefix)
                    or not spec.get("controls") and any(not line.startswith(prefix) for line in item["lines"])):
                raise _mismatch()
            if method == "correlation" and spec.get("controls"):
                audit["kept"], audit["counts"] = casework.verify(ctx, spec, table)
                return audit
            rows = casework.selected_rows(ctx, spec)
            audit["kept"] = len(rows)
        missing = {}
        counts = _counts(ctx, method, spec, table, rows, item_missing=missing)
        if not counts:
            raise _mismatch()
        casework.verify_procedure(ctx, step, spec, table, rows)
        if scoped and method == "correlation":
            counts[0]["label"] = audit["scope"]
        audit["counts"] = counts
        if missing:
            audit["item_missing"] = missing
        return audit
    except (KeyError, ValueError, IndexError, TypeError, AttributeError, ArithmeticError, StopIteration):
        raise _mismatch() from None


def attach(ds, saved, result):
    """Certify the entire batch together before returning any estimates."""
    try:
        items = result["steps"]
        if (items and not any(s.get("selection") for s in saved["steps"])
                and all(not i.get("table") and not i.get("lines") and not i.get("free") for i in items)):
            # Preserve a number-free parser diagnostic for Session's unreadable
            # result handler. Never attach an audit to a partial result.
            return
        ctx = plan.Context(ds, saved["setup"])
        if not items or result.get("problems") and any(s["method"] != "syntax" for s in saved["steps"]):
            raise _mismatch()
        audits = [_audit(ctx, step, spec, item, result.get("settings"))
                  for step, spec, item in zip(saved["steps"], saved["specs"], items, strict=True)]
    except (KeyError, ValueError, TypeError, AttributeError):
        raise _mismatch() from None
    for audit, item in zip(audits, result["steps"]):
        item["sample_audit"] = audit


def verify(ds, record):
    """Recompute before /check or export so stale totals cannot authorize an altered table."""
    result = record["result"]
    if result.get("settings"):
        raise DataError(L("SPSS 原表显示筛选、加权或拆分设置。未能核实样本，已暂停导出，请检查查看器后重新分析。",
                          "SPSS reported a filter, weight or split. The sample is unverified. Export paused. Check the Viewer and rerun.")
                        + "\n" + "\n".join([*result["settings"], *result.get("problems", [])]))
    try:
        ctx = plan.Context(ds, record["setup"])
        if not result["steps"] or result.get("problems") and any(s["method"] != "syntax" for s in record["steps"]):
            raise _mismatch()
        specs = record.get("_display_specs", record["specs"])
        for step, spec, item in zip(record["steps"], specs, result["steps"], strict=True):
            audit = _audit(ctx, step, spec, item, result.get("settings"))
            previous = item.get("sample_audit") or {}
            if previous != audit:
                raise _mismatch()
    except (KeyError, ValueError, TypeError, AttributeError):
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
    grouped = all("group" in c for c in counts)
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
    base = kept if audit.get("scope") else total
    if grouped:
        measures = {}
        for c in counts:
            measures.setdefault(c["measure"], []).append(c)
        if len(counts) <= 5 and len(measures) == 1:
            groups = L("、", ", ").join(f"{c['group']} {c['observed']}" for c in counts)
            return scope + L(f" · 有效 {sum(sizes)}/{base}（{groups}）", f" · {sum(sizes)}/{base} valid ({groups})")
        counts = [{"label": name, "observed": sum(c["observed"] for c in members)}
                  for name, members in measures.items()]
    if len(counts) > 1 and (grouped or min(sizes) != max(sizes)) and len(counts) <= 8:
        detail = L("、", ", ").join(f"{c['label']} n = {c['observed']}" for c in counts)
        return scope + L(" · 各项有效人数  ", " · Valid per measure  ") + detail
    if grouped:
        sizes = [c["observed"] for c in counts]
        label = str(min(sizes)) if min(sizes) == max(sizes) else f"{min(sizes)}–{max(sizes)}"
    return scope + L(f" · 有效 {label}/{base}", f" · {label}/{base} valid")
