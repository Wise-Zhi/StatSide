"""Convert a validated, ID-resolved scope proposal to the existing preview shape."""

from __future__ import annotations

import math

from . import casework, contrast, plan, regression_terms
from .data import Dataset
from .plan import PlanError

# recognize.recognize exposes level lists up to this size. Each split level
# must also fit in the twelve-step scope preview, with no truncation.
_MAX_LEVELS = 12


def _check_shape(raw):
    # Recheck after identifier resolution: two distinct tokens can now be the
    # same ID, or one can be None. Never mint an ID or canonicalize extra keys.
    from . import tools

    if not isinstance(raw, dict) or not isinstance(raw.get("method"), str):
        raise PlanError("Expected a typed scope proposal.")
    fields = tools.scope_fields(raw)
    extra = {"limit"} if raw.get("mode") in tools._LIMIT_MODES else set()
    if not fields or set(raw) != (set(tools._CORE) - {"request_id"}) | fields | extra:
        raise PlanError("Unexpected or missing scope proposal fields.")
    for key, value in raw.items():
        spec = tools._PROPOSE["inputSchema"]["properties"][key]
        if spec["type"] == "array":
            valid = (isinstance(value, list) and len(value) >= spec.get("minItems", 0)
                     and all(isinstance(v, str) and v.strip() for v in value)
                     and len(set(value)) == len(value))
        elif spec["type"] == "integer":
            valid = type(value) is int
        else:
            valid = (isinstance(value, str) and (value.strip() or key == "field" and value == "")
                     and ("enum" not in spec or value in spec["enum"]))
        if not valid:
            raise PlanError(f"Invalid or unresolved proposal field: {key}.")
    if not tools._valid_scope(raw) or not tools._valid_roles(raw):
        raise PlanError("Incompatible sample or variable roles.")


def _context(ds, setup):
    try:
        # Reuse the structured builder's dictionary and setup checks only.
        # No steps exist yet. In particular, no score-column aliases are legal.
        plan._tool_fields(ds, setup, [])
        if setup.get("clean"):
            raise PlanError("Scope review cannot be combined with cleaning.")
        return plan.Context(ds, setup)
    except PlanError:
        raise
    except (TypeError, ValueError, KeyError, OverflowError, AttributeError):
        raise PlanError("Invalid data dictionary or scoring settings.") from None


def _references(ctx, raw):
    ds = ctx.ds
    items = {k for scale in ctx.scales.values() for k in scale["items"]}
    keys = {raw[k] for k in ("field", "group", "outcome") if raw.get(k)}
    for k in ("targets", "controls", "predictors"):
        keys.update(raw.get(k, []))
    refs = {}
    for key in keys:
        # Context.ref also accepts generated score-column aliases. Only exact
        # dictionary IDs can cross this boundary, never aliases or hidden items.
        if key not in ctx.scales and (key not in ds.frame or key in items
                                     or ds.var(key).kind not in ("numeric", "string")):
            raise PlanError("Unknown or unavailable field ID.")
        ref = refs[key] = ctx.ref(key)
        if not ref.scale and not ref.levels:
            raise PlanError("A requested field has no valid observations.")
    return refs


def _selections(ctx, raw, refs):
    mode, field, levels = raw["mode"], raw["field"], raw["levels"]
    if mode == "all":
        yield {}, ctx.ds.frame.index
        return
    if mode in ("include", "split"):
        names = refs[field].level_names
        if not 2 <= len(names) <= _MAX_LEVELS or any(len(s) > 65 or s.isnumeric() for s in names):
            raise PlanError("Expected a labelled categorical selection field.")
        if mode == "split" and levels != names:
            raise PlanError("A split must include every level in dictionary order.")
    groups = [[name] for name in levels] if mode == "split" else [levels]
    for group in groups:
        sel = dict(mode=mode, field=field, levels=group, limit=raw.get("limit", 0), controls=[])
        # Reuse the execution boundary's checks on actual labels, numeric
        # codes, missing values, row limits and thresholds. No plan is built.
        rows, *_ = casework._resolve(ctx, raw["method"], sel)
        yield {"method": raw["method"], "selection": sel}, rows


def _contrast(group, row, order):
    casework._labels(group)
    if order and set(order) != set(group.level_names):
        raise PlanError("The contrast must name both exact group labels.")
    # The preview needs an order for an explicit row. An empty order keeps
    # SPSS's native code order, including after projection onto a subset.
    codes = contrast._keys(group)
    if group.is_string:
        # The executor accepts both codes and labels. Reject a raw code that
        # would also identify the opposite group on a subsequent lookup.
        try:
            for code in codes:
                contrast._index(group, code)
        except ValueError as error:
            raise PlanError(str(error)) from None
    elif any(not math.isfinite(c) or abs(c) >= 2**53 for c in codes) or len(set(codes)) != 2:
        raise PlanError("Unrepresentable group codes.")
    if row == "auto" and not order:
        return {}
    by_label = dict(zip(group.level_names, codes, strict=True))
    return {"row": row, "order": [by_label[label] for label in order] if order else codes}


def _regression(ctx, raw, refs, sample):
    # Preserve separate roles up to the ENTER compiler. A reference is chosen
    # locally only for the one supported unresolved categorical control.
    xs = [*raw["predictors"], *raw["controls"]]
    factors = []
    for key in xs:
        ref = refs[key]
        regression_terms.check_continuous(ctx, ref)
        if not ref.continuous:
            casework._labels(ref)
            if len(ref.levels) < 2:
                raise PlanError("A predictor has no variation.")
            if len(ref.levels) > 2:
                factors.append(key)
    if raw["mode"] == "all" and factors:
        if len(factors) != 1 or factors[0] not in raw["controls"]:
            raise PlanError("Full-sample regression review requires exactly one multi-level control.")
        # Validate every possible choice against the same dictionary as the
        # later reference step. Never store a default or return a chosen level.
        factor = refs[factors[0]]
        if len(factor.levels) > _MAX_LEVELS:
            raise PlanError("The reference levels are not available in the data profile.")
        variables = [refs[raw["outcome"]], *(refs[k] for k in xs)]
        for label in factor.level_names:
            candidate = dict(method="regression", outcome=raw["outcome"], predictors=xs,
                             reference={"field": factor.key, "level": label})
            regression_terms.resolve(ctx, candidate, variables)
        return sample
    if factors:
        raise PlanError("A selected regression cannot also carry an unresolved reference.")
    if raw["mode"] == "all":
        step = {k: sample[k] for k in ("method", "outcome", "predictors", "controls")}
        return {"mode": "all", "batch": [step]}
    return sample


def typed_sample(ds: Dataset, setup: dict, raw: dict) -> dict:
    """Return an independent sample or raise PlanError, without reading a question.

    Pass the output of ProposalBox.take() after dropping request_id and
    resolving identifiers. This function grants no approval and runs no model.

    Only a validated, explicitly unrestricted scope can become a batch.
    A pending reference remains a separate, non-executable offer.
    """
    _check_shape(raw)
    method, mode = raw["method"], raw["mode"]
    ctx = _context(ds, setup)
    refs = _references(ctx, raw)
    targets = [refs[key] for key in raw.get("targets", [])]
    if method in ("ttest", "anova", "paired", "correlation", "regression"):
        measures = [refs[raw["outcome"]]] if method == "regression" else targets
        for ref in measures:
            plan._need_continuous(ref, "a continuous measure")
            regression_terms.check_continuous(ctx, ref)
    if method == "reliability" and any(not r.scale for r in targets):
        raise PlanError("Reliability requires scale IDs.")

    sample = {k: v.copy() if isinstance(v, list) else v for k, v in raw.items()}
    if mode != "all":
        sample.setdefault("limit", 0)
    if method == "correlation" and mode != "all":
        # The legacy correlation branch is distinguished by *absence* of method.
        del sample["method"]
        if mode == "adjust":
            # The current adjustment compiler would otherwise pick the first
            # category as the baseline without a user choice.
            controls = [refs[k] for k in raw["controls"]]
            if len(controls) > 8 or any(r.scale or not r.continuous for r in controls):
                raise PlanError("Partial correlation needs continuous controls without an implicit reference.")
            casework._adjustment(ctx, controls)
            return sample
    elif mode != "all":
        sample = {"group": "", "outcome": "", "targets": [], "predictors": [], "controls": [], **sample}

    if method == "regression":
        sample = _regression(ctx, raw, refs, sample)
    if method == "ttest":
        del sample["row"], sample["order"]
    for step, rows in _selections(ctx, raw, refs):
        if method in ("ttest", "anova"):
            group = refs[raw["group"]]
            projected = casework.project(ctx, step, "group", [group])[0] if step else group
            if method == "anova":
                plan._need_groups(projected, 3, 12)
            else:
                plan._need_groups(projected, 2, 2)
                if mode == "split" and projected.levels != group.levels:
                    raise PlanError("Every stratum must retain the same comparison groups.")
                sample["contrast"] = _contrast(projected, raw["row"], raw["order"])
        elif method in ("chisq", "descriptives"):
            selected = casework.project(ctx, step, "targets", targets) if step else targets
            if method == "chisq":
                for ref in selected:
                    plan._need_groups(ref, 2, 12)
        elif method == "regression" and step:
            for key in [*sample["predictors"], *sample["controls"]]:
                ref = refs[key]
                if not ref.continuous and set(ctx.valid(key).reindex(rows).dropna()) != set(ref.levels):
                    raise PlanError("A categorical predictor lost a level in the selected sample.")
    if mode == "all" and method not in ("regression", "ttest"):
        # A plain full-sample correlation has already proved controls == [].
        step = {k: v for k, v in sample.items() if k not in {"mode", "field", "levels", "controls"}}
        return {"mode": "all", "batch": [step]}
    return sample
