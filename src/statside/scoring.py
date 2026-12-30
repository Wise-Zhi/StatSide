"""Typed scoring proposals. The model interprets the key, the host checks the data and consent."""
from __future__ import annotations

import re
from copy import deepcopy

from . import free, plan
from .data import DataError, RESERVED
from .lang import L

OMITTED = object()


def confirmed(desk, key):
    return desk.sure or key in desk.setup.get("_reviewed_scales", ())


def unresolved(ds, setup):
    """An incomplete key cannot confer consent or veto a separate, usable scale."""
    ctx = plan.Context(ds, setup)
    return key_issues(ctx, ctx.scales)


def key_issues(ctx, keys):
    """Check only keys covered by this review against the proposed missing-value rules."""
    issues = {}
    for key in keys:
        try:
            ctx.validate_scale(key)
        except plan.PlanError as error:
            issues[key] = str(error)
    return issues


def needs_review(desk, action) -> bool:
    """Follow field references, never words in a question, caption or reason."""
    if desk.sure or not desk.setup.get("scales"):
        return False
    scales = {k: s for k, s in plan.Context(desk.s.ds, desk.setup).scales.items() if not confirmed(desk, k)}
    fields = {n.casefold() for k, s in scales.items() for n in (k, s["column"])}

    def uses(value):
        if isinstance(value, list):
            return any(uses(item) for item in value)
        if not isinstance(value, dict):
            return False
        for key in ("targets", "group", "outcome", "predictors", "controls", "field"):
            names = value.get(key, [])
            if any(isinstance(n, str) and n.casefold() in fields for n in (names if isinstance(names, list) else [names])):
                return True
        code = value.get("syntax")
        if isinstance(code, str) and any(free.uses(code, n) for s in scales.values()
                                         for n in (s["column"], *s["reverse"].values())):
            return True
        return any(uses(value[k]) for k in ("batch", "steps", "selection", "approved_plan", "custom_syntax")
                   if k in value)

    return uses(action)


def _names(value):
    return (isinstance(value, list) and all(isinstance(n, str) and n for n in value)
            and len(value) == len(set(value)))


def candidate(desk, scales, missing):
    """Validate a detached replacement before displaying it. Omitted fields are preserved."""
    def invalid():
        raise DataError(L("请核对量表编号、题目、反向题、理论范围、计分方式和缺失码。",
                          "Check scale IDs, items, reversed items, theoretical bounds, scoring and missing codes."))

    if not isinstance(scales, list) or (not scales and missing is OMITTED):
        invalid()
    proposal = deepcopy(desk.setup)
    ds = desk.s.ds
    available = {v["name"] for v in desk.s.profile["variables"] if v["role"] != "id" and v["kind"] == "numeric"}
    if missing is not OMITTED:
        if not isinstance(missing, list):
            invalid()
        seen = set()
        for rule in missing:
            if (not isinstance(rule, dict) or set(rule) != {"variable", "value"}
                    or not isinstance(rule["variable"], str) or rule["variable"] not in available
                    or not plan.scoring_number(rule["value"])):
                invalid()
            key = rule["variable"], rule["value"]
            if key in seen or not ds.valid(key[0]).eq(key[1]).any():
                raise DataError(L("请提供当前数据中尚未声明缺失的实际编码，每个编码只列一次。",
                                  "List each observed code once. Omit codes already declared missing in SPSS."))
            seen.add(key)
        if any((m["variable"], m["value"]) not in seen for m in desk.s.live_missing()):
            raise DataError(L("SPSS 已写入缺失声明，请重新载入活动数据后再调整。",
                              "SPSS has applied missing declarations. Reload the active data before changing them."))
        proposal["missing"] = deepcopy(missing)
    by_id = {s["id"]: s for s in proposal["scales"]}
    occupied = {v.name.upper() for v in ds.variables} | {k.upper() for k in by_id}
    changed = set()
    for rule in scales:
        if (not isinstance(rule, dict) or not {"id", "name", "reverse"} <= set(rule)
                or set(rule) - {"id", "name", "reverse", "items", "min", "max", "score"}
                or not isinstance(rule["id"], str) or rule["id"] in changed
                or not isinstance(rule["name"], str) or not rule["name"].strip()
                or any(not c.isprintable() for c in rule["name"]) or not _names(rule["reverse"])
                or rule.get("score", "sum") not in ("sum", "mean")
                or ("min" in rule) != ("max" in rule)):
            invalid()
        key = rule["id"]
        current = by_id.get(key)
        if current is None:
            if (not {"items", "min", "max", "score"} <= set(rule) or not key.isidentifier()
                    or key.upper() in occupied or key.upper() in RESERVED or len(key.encode()) > 64):
                invalid()
            current = {"id": key, "items": []}
            proposal["scales"].append(current)
            occupied.add(key.upper())
        items = rule.get("items", current["items"])
        if (not items or not _names(items) or not set(items) <= available
                or not set(rule["reverse"]) <= set(items)):
            invalid()
        if "min" in rule:
            if not plan.scoring_number(rule["min"]) or not plan.scoring_number(rule["max"]) or rule["min"] >= rule["max"]:
                invalid()
            current["range_from_labels"] = False
        elif set(items) - set(current["items"]):
            # An inherited range is not evidence for newly added items.
            current.update(min=None, max=None, range_from_labels=False)
        current.update(deepcopy(rule))
        current["name"] = rule["name"].strip()
        current["reverse"] = [name for name in items if name in rule["reverse"]]
        current.pop("reverse_basis", None)
        current.pop("doubt", None)
        changed.add(key)
    names = [s["name"].casefold() for s in proposal["scales"]]
    if len(names) != len(set(names)):
        invalid()
    ctx = plan.Context(ds, proposal)
    for key in changed:
        ctx.validate_scale(key)
    plan._missing_syntax(ctx, list(ctx.missing))
    return proposal


def item_names(names, *, compact=False):
    """Abbreviate only an exact, consecutive display list, never scoring inputs."""
    if compact and len(names) >= 4:
        first = re.fullmatch(r"([^0-9].*?)([0-9]{1,8})", names[0])
        if first and not first[1][-1].isdigit():
            prefix, start = first[1], int(first[2])
            if all(name == f"{prefix}{start + i}" for i, name in enumerate(names)):
                return f"{names[0]}–{names[-1]}"
    return ", ".join(names)


def details(scale, issues=None, *, reverse_status=None, compact=False):
    items = item_names(scale["items"], compact=compact)
    reverse = reverse_status or ", ".join(scale["reverse"]) or L("无", "none")
    method = L("均分", "mean") if scale.get("score") == "mean" else L("总分", "sum")
    bounds = (f"{plan._n(scale['min'])}–{plan._n(scale['max'])}" if scale["min"] is not None
              else L("理论范围未提供", "theoretical range not supplied"))
    row = L(f"{scale['id']} {scale['name']} · 题目 {items} · 反向题 {reverse} · {bounds} · {method}",
            f"{scale['id']} {scale['name']} · items {items} · reversed {reverse} · {bounds} · {method}")
    if issues and scale["id"] in issues:
        row += L(" · 暂不确认。", " · Excluded from confirmation. ") + issues[scale["id"]]
    return row


def missing_summary(rules):
    codes = ", ".join(f"{m['variable']} = {plan._n(m['value'])}" for m in rules) or L("无", "none")
    return L(f"额外缺失码 {codes}。保留 SPSS 已声明的缺失值。",
             f"Additional missing codes {codes}. SPSS missing declarations are retained.")


def suggestions(profile, setup):
    active = {(m["variable"], m["value"]) for m in setup["missing"]}
    hints = [*profile.get("missing_codes", []), *(profile.get("saved") or {}).get("missing_suggestions", [])]
    return ", ".join(dict.fromkeys(f"{m['variable']} = {plan._n(m['value'])}" for m in hints
                                  if (m["variable"], m["value"]) not in active))
