"""Read-only aggregate queries and one proposed set of copy operations for /clean."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math
import unicodedata

from . import clean_copy, package, plan, tools
from .data import DataError
from .lang import L


_FIELDS = {"type": "array", "items": {"type": "string", "minLength": 1}, "uniqueItems": True,
           "minItems": 1, "maxItems": 40}
_NUMBER = {"type": "number"}
_CHECK = {"type": "object", "additionalProperties": False, "required": ["op", "field"],
          "properties": {"op": {"type": "string", "enum": ["equal", "inside", "outside"]},
                         "field": {"type": "string"},
                         "value": dict(_NUMBER, description="Exact observed code for equal, including declared codes."),
                         "low": dict(_NUMBER, description="Lower inclusive bound for inside or outside."),
                         "high": dict(_NUMBER, description="Upper inclusive bound for inside or outside.")}}
_ACTION = {"type": "object", "additionalProperties": False, "required": ["op", "field"],
           "properties": {"op": {"type": "string", "enum": ["missing", "outside", "reverse"]},
                          "field": {"type": "string"},
                          "value": dict(_NUMBER, description="Required only for missing. Exact numeric code."),
                          "low": dict(_NUMBER, description="Required for BOTH outside and reverse. Inclusive minimum."),
                          "high": dict(_NUMBER, description="Required for BOTH outside and reverse. Inclusive maximum.")}}


@dataclass(frozen=True)
class Count:
    field: str
    op: str
    lo: float
    hi: float
    count: int

    @property
    def fields(self):
        return (self.field,)


@dataclass(frozen=True)
class Repeated:
    fields: tuple[str, ...]
    rows: int
    extra: int


def _count(ds, item, fields):
    """Read a code frequency or an interval count without preparing an edit."""
    if not isinstance(item, dict):
        raise clean_copy.invalid()
    name, op = item.get("field"), item.get("op")
    if not isinstance(name, str) or name not in fields or ds.var(name).kind != "numeric":
        raise clean_copy.invalid()
    if op == "equal" and set(item) == {"op", "field", "value"}:
        code = clean_copy.number(item["value"])
        return Count(name, op, code, code, int(ds.frame[name].eq(code).sum()))
    if op not in ("inside", "outside") or set(item) != {"op", "field", "low", "high"}:
        raise clean_copy.invalid()
    low, high = clean_copy.number(item["low"]), clean_copy.number(item["high"])
    if low > high:
        raise clean_copy.invalid()
    inside = ds.valid(name).between(low, high)
    return Count(name, op, low, high, int((inside if op == "inside" else ~inside).sum()))


def _stats(ds, name):
    """Use SPSS missing declarations only. Never apply inferred missing codes, scales or filters."""
    var, values = ds.var(name), ds.valid(name)
    raw = ds.frame[name]
    facts = {"field": name, "valid": len(values), "distinct": int(values.nunique())}
    if var.kind == "numeric":
        facts.update(system_missing=int(raw.isna().sum()), declared_missing=int(raw.notna().sum()) - len(values),
                     declared_ranges=var.missing_ranges)
        if len(values):
            a, b = float(values.min()), float(values.max())
            if math.isfinite(a) and math.isfinite(b):
                facts.update(min=a, max=b, n_at_min=int((values == a).sum()), n_at_max=int((values == b).sum()))
        if 0 < len(var.value_labels) <= 25:
            facts["labelled_codes"] = [{"code": float(x), "n": int((raw == x).sum())}
                                       for x in var.value_labels if math.isfinite(float(x))]
    else:
        facts.update(blank_or_null=len(raw) - len(values))
    return facts


class Receiver:
    """One isolated Harness turn. No paths, files, execution, individual values or callbacks to Desk."""

    def __init__(self, session, ds):
        self.request_id = tools.new_request_id()
        self.off = self.sealed = False
        self.ds = ds
        hidden = set(package.personal(session))
        allowed = {v["name"] for v in session.profile["variables"]} - hidden
        self.columns = {v.name: {"field": v.name, "label": v.label[:160], "type": v.kind}
                        for v in ds.variables if v.name in allowed}
        self.facts, self.checks = {}, {}
        self.shown = ()
        self.mode = "review"
        self.preview = None
        columns = dict(_FIELDS, items={"type": "string", "enum": list(self.columns)})
        self.tools = [
            tools._tool("inspect_clean", "Read SPSS aggregates for listed fields. No inferred missing codes. "
                        "Optional checks count matches only. Use equal and value to count ANY numeric code, "
                        "including a declared missing code. Inside and outside count nonmissing values relative "
                        "to [low, high]. No scoring or editing. "
                        "Use only user-supplied limits. Returns match_counts and check_ids in request order. "
                        "Only IDs chosen in preview_clean.show_counts will be displayed.",
                        {"fields": columns}, {"checks": {"type": "array", "maxItems": 12, "items": _CHECK}}),
            tools._tool("count_duplicates", "Count exact repeated combinations of these fields, including blanks. "
                        "No case details. Matching values alone do not prove duplicate submissions. Return the "
                        "check_id in show_counts with all these fields in evidence to show this result.", {"fields": columns}),
            tools._tool("preview_clean", "Required final tool for EVERY answer, including a question or read-only check. "
                        "Finish with one audit/clarification or proposed copy. No execution. "
                        "Use only inspected fields. Use actions=[] except when proposing edits in review mode. "
                        "For clarify, exit or handoff send evidence=[] and no counts. "
                        "missing takes value, outside and reverse take low and high inclusive. One operation "
                        "per numeric field. Existing missings are preserved. reverse adds <field>_rev.",
                        {"request_id": {"type": "string", "enum": [self.request_id]},
                         "message": {"type": "string", "minLength": 1, "maxLength": 1000,
                                     "description": "Brief qualitative advice or question. No numeric claims. "
                                     "With actions, the user sees only the structured preview."},
                         "evidence": dict(columns, minItems=0, maxItems=40, description="Exact field IDs ONLY. No statistics or explanations."),
                         "actions": {"type": "array", "maxItems": 12, "items": _ACTION}},
                        {"mode": {"type": "string", "enum": ["review", "count", "clarify", "exit", "handoff"],
                                  "description": "review for an audit or copy preview, count for selected checks, "
                                                 "clarify for a question without evidence, exit to stop cleaning, "
                                                 "handoff to pass the user's own message to regular chat."},
                         "show_counts": {"type": "array", "items": {"type": "string"}, "uniqueItems": True,
                                         "maxItems": 12, "description": "For count questions return the exact "
                                         "check_ids that answer the user. Never show guessed cutoffs or extra queries."}}),
        ]
        if not self.columns:
            # No empty enums or unconstrained query tools for a fully withheld dictionary.
            finish = self.tools[-1]
            self.tools = [finish]
            props = finish["inputSchema"]["properties"]
            props["mode"]["enum"] = ["clarify", "exit", "handoff"]
            for key in ("evidence", "actions", "show_counts"):
                props[key] = {"type": "array", "maxItems": 0, "items": {"type": "string"}}

    def _names(self, names, limit):
        if (not isinstance(names, list) or not 1 <= len(names) <= limit
                or any(not isinstance(n, str) or n not in self.columns for n in names)
                or len(set(names)) != len(names)):
            raise clean_copy.invalid()
        return names

    def _record(self, check):
        key = f"{self.request_id}-{len(self.checks) + 1}"
        self.checks[key] = check
        return key

    def _finish(self, args):
        required = {"request_id", "message", "actions", "evidence"}
        if set(args) - {"mode", "show_counts"} != required or args["request_id"] != self.request_id:
            raise clean_copy.invalid()
        mode, message = args.get("mode", "review"), args["message"]
        ids, actions = args.get("show_counts", []), args["actions"]
        if (mode not in ("review", "count", "clarify", "exit", "handoff")
                or not isinstance(message, str) or not message.strip() or len(message) > 1000
                or any(unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in message)
                or not isinstance(ids, list) or len(ids) > 12
                or any(not isinstance(k, str) or k not in self.checks for k in ids)
                or len(set(ids)) != len(ids) or not isinstance(actions, list)
                or (mode != "review" and actions) or (mode == "count" and not ids)):
            raise clean_copy.invalid()
        shown = tuple(dict.fromkeys(self.checks[k] for k in ids))
        if mode in ("clarify", "exit", "handoff"):
            if args["evidence"] != [] or shown:
                raise clean_copy.invalid()
            evidence = ()
        else:
            evidence = tuple(self._names(args["evidence"], 40))
            checked = {n for check in shown for n in check.fields}
            if not checked <= set(evidence) <= self.facts.keys() | checked:
                raise clean_copy.invalid()
        # A duplicate-pattern query authorizes its own counts, never a source edit.
        edits = clean_copy.compile_edits(self.ds, actions, self.facts.keys() & set(evidence)) if actions else ()
        self.mode, self.shown = mode, shown
        prose = "" if edits or mode in ("exit", "handoff") else message.strip()
        self.preview = (prose, evidence, edits)
        self.sealed = True
        return {"recorded": True, "executed": False, "next": "Stop now."}, False

    def call(self, name, args):
        if self.off or self.sealed or not isinstance(args, dict):
            self.preview = None
            return {"error": "This turn is closed. Stop."}, True
        try:
            if ((name == "inspect_clean" and set(args) in ({"fields"}, {"fields", "checks"}))
                    or (name == "count_duplicates" and set(args) == {"fields"})):
                names = self._names(args["fields"], 40)
                if name == "inspect_clean":
                    checks = args.get("checks", [])
                    if not isinstance(checks, list) or len(checks) > 12:
                        raise clean_copy.invalid()
                    # Multiple queries can address the same field. No data are transformed here.
                    queried = [_count(self.ds, item, names) for item in checks]
                    # A rejected batch never grants evidence for a later proposal.
                    fresh = {n: _stats(self.ds, n) for n in names if n not in self.facts}
                    self.facts.update(fresh)
                    ids = [self._record(query) for query in queried]
                    return {"rows": len(self.ds.frame), "fields": [deepcopy(self.facts[n]) for n in names],
                            "match_counts": [item.count for item in queried], "check_ids": ids}, False
                x = self.ds.frame[names]
                repeated = Repeated(tuple(names), int(x.duplicated(keep=False).sum()), int(x.duplicated().sum()))
                return {"fields": names, "rows_in_repeated_patterns": repeated.rows, "extra_rows": repeated.extra,
                        "check_id": self._record(repeated)}, False
            if name == "preview_clean":
                return self._finish(args)
            raise clean_copy.invalid()
        except (DataError, ValueError, TypeError, KeyError, OverflowError):
            if name == "inspect_clean":
                return {"error": "Use listed numeric fields. For an exact count use equal with value. "
                        "For inside or outside supply low and high. No edit operations in checks."}, True
            return {"error": "Use bare inspected field IDs in evidence. clarify/exit/handoff require empty arrays. "
                    "Use one plain sentence. missing needs value only. "
                    "outside and reverse each need low AND high. For show_counts use only check_ids "
                    "from this turn with corresponding evidence fields. No operation executed."}, True

    def lines(self):
        for name in self.preview[1]:
            if name not in self.facts:
                continue
            f = self.facts[name]
            if "system_missing" in f:
                counts = L(f"系统缺失 {f['system_missing']} · 已声明缺失 {f['declared_missing']}",
                           f"system missing {f['system_missing']} · user-missing {f['declared_missing']}")
                if f["declared_ranges"]:
                    codes = ", ".join(plan._n(a) if a == b else f"{plan._n(a)}…{plan._n(b)}"
                                      for a, b in f["declared_ranges"])
                    counts += f" ({codes})"
                if "min" in f:
                    counts += f" · {plan._n(f['min'])} – {plan._n(f['max'])}"
            else:
                counts = L(f"空白 {f['blank_or_null']}", f"blank {f['blank_or_null']}")
            yield f"  {name}  {counts}"
        for item in self.shown:
            if isinstance(item, Repeated):
                yield "  " + ", ".join(item.fields) + L(
                    f" · 重复组合涉及 {item.rows} 行，各组合首行以外共 {item.extra} 行",
                    f" · {item.rows} rows in repeated patterns, {item.extra} extra rows")
                continue
            lo, hi = plan._n(item.lo), plan._n(item.hi)
            if item.op == "equal":
                test = f"{item.field} = {lo}"
            elif item.op == "outside":
                test = f"{item.field} < {lo} " + L("或", "or") + f" > {hi}"
            else:
                test = f"{lo} ≤ {item.field} ≤ {hi}"
            yield f"  {test}  ·  {item.count} " + L("行", "rows")
