"""Compile explicit copy operations and compare the returned SPSS file with the approved edits.

No detection rules or model text enter SPSS. No operation selects, deletes, reorders or imputes cases.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from . import plan
from .data import DataError, Dataset, _load_sav
from .lang import L


def invalid():
    return DataError(L("清洗提案的字段或参数无效。没有提交，请重新说明要处理的列和值。",
                       "Invalid cleaning fields or arguments. Nothing submitted. Restate the columns and values."))


def number(value):
    # Round-trip the literal through the SPSS numeric syntax without precision loss.
    if (type(value) not in (int, float) or not -2**53 < value < 2**53
            or not math.isfinite(value) or float(plan._n(value)) != value):
        raise invalid()
    return value


@dataclass(frozen=True)
class Edit:
    op: str
    field: str
    lo: float
    hi: float
    count: int

    @property
    def target(self):
        return self.field + "_rev" if self.op == "reverse" else self.field

    def describe(self, valid=None):
        a, b = plan._n(self.lo), plan._n(self.hi)
        if self.op == "missing":
            what = L(f"{self.field} = {a} → 系统缺失", f"{self.field} = {a} → system missing")
        elif self.op == "outside":
            what = L(f"{self.field} < {a} 或 > {b} → 系统缺失",
                     f"{self.field} < {a} or > {b} → system missing")
        else:
            what = L(f"新增 {self.target} = {a} + {b} − {self.field}，范围外留空",
                     f"New {self.target} = {a} + {b} − {self.field}, blank outside the range")
        detail = what + L(f" · {self.count} 行", f" · {self.count} rows")
        if self.op == "outside" and valid is not None:
            detail += L(f" · 范围内 {valid - self.count} 行", f" · {valid - self.count} in range")
        return detail


def _affected(ds, op, name, low, high):
    values = ds.valid(name)
    if op == "missing":
        return values[values == low]
    inside = values.between(low, high)
    return values[inside if op == "reverse" else ~inside]


def compile_edits(ds: Dataset, actions, available) -> tuple[Edit, ...]:
    """Accept only concrete, inspected columns. One operation per source, no implicit order."""
    if not isinstance(actions, list) or len(actions) > 12:
        raise invalid()
    names = {x.casefold() for x in ds.frame}
    seen, edits = set(), []
    for item in actions:
        if not isinstance(item, dict):
            raise invalid()
        name, op = item.get("field"), item.get("op")
        if (op not in ("missing", "outside", "reverse") or not isinstance(name, str)
                or name not in available or name in seen or not ds.has(name)
                or ds.var(name).kind != "numeric" or not name.isidentifier()
                or len(name.encode("utf-8")) > 64):
            raise invalid()
        seen.add(name)
        if op == "missing":
            if set(item) != {"field", "op", "value"}:
                raise invalid()
            low = high = number(item["value"])
        else:
            if set(item) != {"field", "op", "low", "high"}:
                raise invalid()
            low, high = number(item["low"]), number(item["high"])
            if low >= high:
                raise invalid()
        edit = Edit(op, name, low, high, len(_affected(ds, op, name, low, high)))
        if op == "reverse" and (edit.target.casefold() in names or len(edit.target.encode("utf-8")) > 64):
            raise invalid()
        edits.append(edit)
    return tuple(edits)


def expected(ds: Dataset, edits):
    """Materialize the contract for comparison only. SPSS must create the actual copy."""
    out = ds.frame.copy()
    for e in edits:
        hit = _affected(ds, e.op, e.field, e.lo, e.hi)
        if e.op == "reverse":
            out[e.target] = float(e.lo) + float(e.hi) - hit
        else:
            out.loc[hit.index, e.field] = math.nan
    return out


def syntax(edits, target: Path) -> str:
    if not edits or any(c in str(target) for c in "\n\r\x00"):
        raise invalid()
    lines = ["TEMPORARY."]
    for e in edits:
        n, a, b = e.field, plan._n(e.lo), plan._n(e.hi)
        if e.op == "reverse":
            lines += [f"COMPUTE {e.target} = $SYSMIS.",
                      f"IF (NOT MISSING({n}) AND RANGE({n}, {a}, {b})) {e.target} = ({a}) + ({b}) - {n}."]
        else:
            test = f"{n} = {a}" if e.op == "missing" else f"({n} < {a} OR {n} > {b})"
            lines.append(f"IF (NOT MISSING({n}) AND {test}) {n} = $SYSMIS.")
    literal = target.as_posix().replace("'", "''")
    lines.extend([f"XSAVE OUTFILE='{literal}'.", "EXECUTE.", ""])
    return "\n".join(lines)


def verify(ds: Dataset, edits, path: Path):
    frame, variables = _load_sav(str(path))
    added = variables[len(ds.variables):]
    if (variables[:len(ds.variables)] != ds.variables or not frame.equals(expected(ds, edits))
            or any(v.kind != "numeric" or v.value_labels or v.missing_ranges for v in added)):
        raise DataError(L("副本与已确认的操作不一致，没有交付。请检查 SPSS 输出。",
                          "The copy differed from the approved edits. It was withheld. Check SPSS output."))
    return Dataset(path.name, "sav", frame, variables)
