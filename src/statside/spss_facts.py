"""Read-only facts about the active SPSS snapshot. No prompt or language input here."""
from __future__ import annotations

import json

from . import plan, scoring
from .data import DataError
from .lang import L


def _binding(desk):
    return (desk._publication_source(), id(desk.chat), id(desk.s.ds), desk.sure,
            json.dumps(desk.setup, sort_keys=True))


def inspect(desk, fields: list[str]) -> dict:
    """Expose dictionary labels and aggregate counts only, never individual rows."""
    if (not isinstance(fields, list) or not 1 <= len(fields) <= 40
            or not all(isinstance(k, str) and k for k in fields) or len(set(fields)) != len(fields)):
        raise DataError(L("请指定不重复的字段 ID。", "Use distinct field IDs."))
    # A live snapshot can outlast its requesting chat even when the SAV is identical.
    source = _binding(desk)

    def check_source():
        if _binding(desk) != source:
            raise DataError(L("聊天、数据或计分已切换。请重新查询。",
                              "The chat, data or scoring changed. Request the dictionary again."))

    desk._require_context()
    check_source()
    ctx = plan.Context(desk.s.ds, desk.setup)
    variables = {v["name"]: v for v in desk.s.profile["variables"]}
    scales = {s["id"]: s for s in desk.setup.get("scales", [])}
    facts = []
    for field in fields:
        if field in scales and field not in variables:
            scale = scales[field]
            facts.append({"id": field, "name": scale["name"], "source": "scoring setup",
                          "score": scale.get("score", "sum"), "items": list(scale["items"]),
                          "min": scale["min"], "max": scale["max"], "range_from_labels": bool(scale.get("range_from_labels")),
                          "reversed": list(scale["reverse"]), "confirmed": scoring.confirmed(desk, field)})
            continue
        if field not in variables or field in scales or variables[field]["role"] == "id":
            raise DataError(L("字段不存在、重复或是个人标识。请用字典里的 ID。", "Unknown, ambiguous or identifying field. Use the dictionary ID."))
        var = ctx.ds.var(field)
        values = ctx.valid(field)
        row = {"id": field, "label": var.label, "type": var.kind, "nonmissing_n": int(values.notna().sum())}
        if var.kind == "numeric":
            row["declared_missing_ranges"] = [list(pair) for pair in var.missing_ranges]
            row["additional_missing_codes"] = list(ctx.missing.get(field, []))
            row["possible_missing_codes_not_applied"] = [m["value"] for m in desk.s.profile.get("missing_codes", [])
                                                         if m["variable"] == field and m["value"] not in row["additional_missing_codes"]]
        # Only codes explicitly labelled in the data file may be enumerated.
        # Never turn a raw free-text column into a list of names or responses.
        if var.kind == "numeric" and 0 < len(var.value_labels) <= 25:
            row["coded_levels"] = [{"code": float(code), "label": str(label),
                                     "nonmissing_n": int((values == code).sum())}
                                    for code, label in var.value_labels.items()]
        facts.append(row)
    check_source()
    return {"source": "active SPSS snapshot", "snapshot_id": desk.stamp, "rows": len(ctx.ds.frame), "fields": facts,
            "note": "Counts are per field, before procedure-specific exclusions. Use SPSS output for final analysis n."}
