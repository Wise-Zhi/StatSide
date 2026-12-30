"""A single explicitly referenced factor in a listwise linear regression."""

from __future__ import annotations

import math
import re

from . import casework
from .data import RESERVED
from .lang import L


def _invalid():
    from .plan import PlanError
    return PlanError(L("无法核实分类变量、参照组或虚拟变量。请核对各组名称和完整个案中的组别。",
                       "Cannot verify the categorical predictor, reference group or indicators. "
                       "Check the group labels and the levels present among complete cases."))


def validate_step(ds, step):
    """Only the dedicated regression shape can carry a reference."""
    choice = step.get("reference")
    xs = step.get("predictors")
    if (set(step) != {"method", "outcome", "predictors", "reference"} or step["method"] != "regression"
            or not isinstance(step["outcome"], str) or not isinstance(xs, list)
            or not all(isinstance(x, str) and x for x in xs) or len(set(xs)) != len(xs)
            or not isinstance(choice, dict) or set(choice) != {"field", "level"}
            or not all(isinstance(x, str) and x for x in choice.values()) or choice["field"] not in xs):
        raise _invalid()
    if (not ds.frame.index.is_unique or len({str(c).upper() for c in ds.frame}) != len(ds.frame.columns)
            or len({v.name.upper() for v in ds.variables}) != len(ds.variables)):
        raise _invalid()


def check_continuous(ctx, ref):
    """Partial value labels must not silently turn a categorical predictor into a trend."""
    if ref.continuous and not ref.scale:
        labels = ctx.ds.var(ref.key).value_labels
        if any(code in labels for code in ref.levels):
            raise _invalid()


def resolve(ctx, step, refs):
    """Resolve exact names against the active dictionary, never against parsed numeric labels."""
    validate_step(ctx.ds, step)
    choice = step["reference"]
    if [r.key for r in refs] != [step["outcome"], *step["predictors"]]:
        raise _invalid()
    factor = next(r for r in refs[1:] if r.key == choice["field"])
    if (factor.scale or factor.continuous or len(factor.levels) < 3
            or choice["level"] not in factor.level_names):
        raise _invalid()
    for ref in refs:
        if not ref.title.isprintable():
            raise _invalid()
        if ref.scale:
            continue
        if not re.fullmatch(r"[^\W\d]\w*", ref.key) or ref.key.upper() in RESERVED:
            raise _invalid()
        if ref.continuous:
            check_continuous(ctx, ref)
            continue
        casework._labels(ref)
        if ref is not factor and len(ref.levels) != 2:
            raise _invalid()
        if any(len(label) > 65 for label in ref.level_names):
            raise _invalid()
    if factor.is_string:
        if any(not isinstance(v, str) or not v.isprintable() or " ".join(v.split()) != v for v in factor.levels):
            raise _invalid()
    else:
        variable = ctx.ds.var(factor.key)
        declared = {v for v in variable.value_labels if v not in ctx.missing.get(factor.key, ())
                    and not any(lo <= v <= hi for lo, hi in variable.missing_ranges)}
        if (declared != set(factor.levels)
                or any(not math.isfinite(v) or not float(v).is_integer() or abs(v) >= 2**53
                       or not isinstance(variable.value_labels[v], str) for v in factor.levels)):
            raise _invalid()
    return factor


def description(factor, level):
    return L(f"{factor.title}以“{level}”为参照组", f"The reference group for {factor.title} is “{level}”")


def expand(refs, spec):
    """Use generated names only to find OMS cells. Derive captions from original levels."""
    from .plan import Ref

    choice, indicators = spec["reference"], spec["indicators"]
    factor, = (r for r in refs[1:] if r.key == choice["field"])
    base = choice["level"]
    if factor.continuous or base not in factor.level_names or len(factor.levels) < 3:
        raise _invalid()
    pairs = [(code, label) for code, label in zip(factor.levels, factor.level_names, strict=True) if label != base]
    if (not isinstance(indicators, dict) or list(indicators.values()) != [(factor.key, code) for code, _ in pairs]
            or any(not isinstance(name, str) or not re.fullmatch(r"SS_R[0-9]+_[0-9]+", name) for name in indicators)):
        raise _invalid()
    terms = []
    for name, (_, label) in zip(indicators, pairs, strict=True):
        title = L(f"{factor.title}（{label}相对{base}）", f"{factor.title} ({label} vs {base})")
        terms.append(Ref(name, title, name, True, [], [], column_used=name))
    pos = refs.index(factor)
    return [*refs[:pos], *terms, *refs[pos + 1:]]


def compile_terms(ctx, step, refs):
    from .plan import _n, _q

    factor = resolve(ctx, step, refs)
    level = step["reference"]["level"]
    indicators, commands = {}, ["TEMPORARY."]
    for i, (value, label) in enumerate(zip(factor.levels, factor.level_names, strict=True), 1):
        if label == level:
            continue
        name = ctx._new_name(f"SS_R{refs.index(factor)}_{i}")
        code = value if factor.is_string else int(value)
        indicators[name] = (factor.key, code)
        literal = _q(code) if factor.is_string else _n(code)
        missing = f"MISSING({factor.column})"
        if factor.is_string:
            missing += f" OR {factor.column}=''"
        commands += [f"COMPUTE {name}=({factor.column}={literal}).", f"IF ({missing}) {name}=$SYSMIS."]
    meta = {"reference": step["reference"].copy(), "indicators": indicators}
    terms = expand(refs, meta)
    casework.check_regression_design(ctx, refs, meta["reference"])
    return terms, meta, "\n".join(commands) + "\n", description(factor, level)
