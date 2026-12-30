"""Address sealed SPSS results by ID. An ID is never an execution or file permit."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import zlib

from . import results, sample_audit
from .data import DataError
from .lang import L


def unavailable():
    return DataError(L("所选记录或步骤无效、重复或已失效。请重新查看记录，未改用其他结果。",
                       "Invalid, repeated or expired result ID or step. List results again. No substitute was used."))


def _source(desk):
    was_held = desk.s.analysis_hold
    if issue := desk.s.hold_message() or desk._history_issue() or desk._stale_request():
        # A live-data or history mismatch changes the answer binding. Preserve
        # the host's original reason before the model can submit any more text.
        box = getattr(desk, "_turn_box", None)
        if box is not None and not was_held and desk.s.analysis_hold and not box.scope_block:
            box.scope_block = issue
        raise DataError(issue)
    if not desk.key:
        raise unavailable()
    return desk.s


def _index(session, setup):
    session.ensure_reportable(setup)
    records = session._included(setup)
    found = {r["record_ref"]: r for r in records}
    if len(found) != len(records):
        raise unavailable()
    return found


def _get(index, ref, step=None):
    if not isinstance(ref, str):
        raise unavailable()
    name, slash, suffix = ref.partition("/")
    if slash:
        if step is not None or not suffix.isascii() or not suffix.isdecimal() or len(suffix) > 6:
            raise unavailable()
        step = int(suffix)
        if str(step) != suffix:
            raise unavailable()
    run = index.get(name)
    if not run or (step is not None and (type(step) is not int or not 1 <= step <= len(run["steps"]))):
        raise unavailable()
    return run, step


def _describe(run, i, *, evidence=False):
    step, item = run["steps"][i], run["result"]["steps"][i]
    summary = {"id": f"{run['record_ref']}/{i + 1}", "step": i + 1, "method": step["method"],
               "title": run["titles"][i], "sample": sample_audit.summary(item),
               "arguments": {k: v for k, v in step.items() if k not in {"method", "syntax", "reason", "title", "reference"}}}
    if step["method"] == "correlation":
        from .plan import correlation_kind
        summary["arguments"]["kind"] = correlation_kind(step)
    if reference := step.get("reference"):
        summary["arguments"]["reference"] = {k: reference[k] for k in ("field", "level")}
    if evidence:
        # Custom syntax can print arbitrary case-level data. Never send raw logs, rows or paths.
        summary.update(sources=item.get("sources", []), viewer_only=bool(item.get("free")))
        if not item.get("free"):
            summary.update(table=item["table"], statements=item["lines"], notes=item.get("notes", []))
    return deepcopy(summary)


def catalog(desk):
    session = _source(desk)
    with session.lock:
        return {"records": [{"record_ref": ref, "steps": [_describe(run, i) for i in range(len(run["steps"]))]}
                            for ref, run in _index(session, desk.setup).items()]}


def _positions(run, n):
    return range(len(run["steps"])) if n is None else [n - 1]


def _project(run, n, *, replay=False):
    if n is None:
        return run
    i = n - 1
    # Only create this view *after* checking the original, sealed record. It is never put into done.
    result = run["result"] | {"steps": [run["result"]["steps"][i]]}
    view = run | {"record_ref": f"{run['record_ref']}/{n}", "result": result, "steps": [run["steps"][i]],
                  "titles": [run["titles"][i]]}
    if replay:
        for raw, (_, specs) in zip(run["_oms"], run["batches"], strict=True):
            if i < len(specs):
                view["digest"] = results.step_digest(zlib.decompress(raw), specs, i)
                break
            i -= len(specs)
        else:
            raise unavailable()
    return view


@dataclass(frozen=True)
class Selection:
    """An ordered selection, bound to both the public ID and the original sealed content."""
    ids: tuple[str, ...]
    seals: tuple[bytes, ...]

    @classmethod
    def choose(cls, desk, ids, *, seen=None, step=None):
        if not isinstance(ids, list) or not ids or not all(isinstance(x, str) for x in ids):
            raise unavailable()
        session = _source(desk)
        names, seals, used = [], [], set()
        with session.lock:
            index = _index(session, desk.setup)
            for ref in ids:
                run, n = _get(index, ref, step)
                key = run["record_ref"]
                for i in _positions(run, n):
                    identity = (key, i, run["_record_id"])
                    if identity in used:
                        raise unavailable()
                    if seen is not None and identity not in seen:
                        raise DataError("Call read_result on every selected record or step in this turn first.")
                    used.add(identity)
                names.append(key if n is None else f"{key}/{n}")
                seals.append(run["_record_id"])
        return cls(tuple(names), tuple(seals))

    def resolve(self, session, setup, *, replay=False):
        with session.lock:
            index = _index(session, setup)
            selected = []
            for ref, seal in zip(self.ids, self.seals, strict=True):
                run, n = _get(index, ref)
                if run["_record_id"] != seal:
                    raise unavailable()
                selected.append(_project(run, n, replay=replay))
            if not selected:
                raise unavailable()
            return selected

    def review_selection(self, desk, kind):
        """Describe the sealed selection without rows, tables, custom code, paths or past messages."""
        session = _source(desk)
        with session.lock:
            index = _index(session, desk.setup)
            available = {(key, i): _describe(r, i) for key, r in index.items() for i in range(len(r["steps"]))}
            steps = []
            for ref, seal in zip(self.ids, self.seals, strict=True):
                run, n = _get(index, ref)
                if run["_record_id"] != seal:
                    raise unavailable()
                steps.extend(available[run["record_ref"], i] for i in _positions(run, n))
            if not steps:
                raise unavailable()
            return {"format": kind, "ids": list(self.ids), "selected_steps": steps,
                    "available_step_ids": [s["id"] for s in available.values()],
                    "available_steps": list(available.values())}


def evidence(desk, ref, step, seen):
    session = _source(desk)
    with session.lock:
        run, n = _get(_index(session, desk.setup), ref, step)
        reply = {"record_ref": run["record_ref"],
                 "steps": [_describe(run, i, evidence=True) for i in _positions(run, n)]}
        seen.update((run["record_ref"], i, run["_record_id"]) for i in _positions(run, n))
        return reply


def selected(session, setup, selection, *, replay=False):
    if selection is None:
        # Low-level explicit whole-session report API. Desktop tools always provide a selection.
        session.ensure_reportable(setup)
        return session._included(setup)
    if type(selection) is not Selection:
        raise unavailable()
    return selection.resolve(session, setup, replay=replay)
