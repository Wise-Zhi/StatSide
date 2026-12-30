"""Remember reviewed scales, reverse-keyed items, scoring, missing values, and exclusion criteria.

Store settings in a small local file without responses or filenames. Identify questionnaires
by their full set of items. Adding or removing an item creates a new questionnaire.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

from . import plan
from .clean import TITLES
from .data import Dataset

DEFAULT = Path(os.environ.get("STATSIDE_HOME") or Path.home() / ".statside") / "remembered.json"
KEEP = 200
TOLERATE = 0.05  # If the fraction of out-of-range values exceeds this threshold, assume scoring changed and skip reuse.


def fingerprint(ds: Dataset) -> str:
    text = json.dumps(sorted([v.name, v.label.strip(), v.kind, sorted(v.value_labels.items()),
                              sorted(v.missing_ranges)] for v in ds.variables), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _fits(ds: Dataset, setup: dict) -> bool:
    # Validate stored structure just like an incoming typed key. Do not run
    # old exclusions or require a still-unresolved reverse key for other fields.
    key = {"scales": setup["scales"], "missing": setup["missing"]}
    plan._tool_fields(ds, key, [])
    ctx = plan.Context(ds, key)
    for s in setup["scales"]:
        # A v2 entry is a complete key, unlike a tool proposal with optional fields.
        if ("score" not in s or "reverse" not in s or not isinstance(s["name"], str)
                or not s["name"].strip() or not s["name"].isprintable()):
            return False
        if s["min"] is None and s["max"] is None:
            continue
        total = bad = 0
        for n in s["items"]:
            v = ctx.valid(n)
            total, bad = total + len(v), bad + int(((v < s["min"]) | (v > s["max"])).sum())
        if bad > TOLERATE * total:
            return False
    return all(c["id"] in TITLES for c in setup["clean"])


class Memory:
    def __init__(self, path: Path | None):
        self.path, self.lock = path, threading.Lock()

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError, AttributeError):
            return {}  # Treat missing or corrupt files and disabled storage as empty memory.

    def _write(self, d: dict) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False  # A failure to save settings must not interrupt analysis.

    def count(self) -> int:
        return len(self._read()) if self.path else 0

    def save(self, ds: Dataset, setup: dict, shown: list[dict]) -> bool:
        """shown lists missing-value codes displayed this time so newly encountered codes can be flagged separately next time."""
        if not self.path:
            return False
        pick = lambda rows, *keys: [{k: r.get(k) for k in keys} for r in rows or []]
        scales = pick(setup.get("scales"), "id", "name", "items", "reverse", "min", "max", "score", "range_from_labels")
        for scale in scales:
            if scale["score"] is None:
                scale["score"] = "sum"
        entry = {"version": 2, "at": time.time(), "scales": scales,
                 "missing": pick(setup.get("missing"), "variable", "value"), "clean": pick(setup.get("clean"), "id", "value"),
                 "shown": pick(shown, "variable", "value")}
        with self.lock:
            d = self._read()
            d[fingerprint(ds)] = entry
            newest = sorted(d.items(), key=lambda kv: kv[1].get("at", 0) if isinstance(kv[1], dict) else 0)[-KEEP:]
            return self._write(dict(newest))

    def recall(self, ds: Dataset, codes: list[dict]) -> dict | None:
        """codes lists missing-value codes detected in the current data. Return settings ready to populate the page."""
        e = self._read().get(fingerprint(ds)) if self.path else None
        try:
            # Earlier releases stored observed extrema as if they were a scoring key.
            if e.get("version") != 2 or not _fits(ds, e):
                return None
            same = lambda m: (m["variable"], float(m["value"]))
            shown, now = {same(m) for m in e["shown"]}, [{"variable": m["variable"], "value": m["value"]} for m in codes]
            # Similar questionnaires need not share missing codes or case exclusions.
            old = [m for m in e["missing"] if ds.has(m["variable"]) and (ds.valid(m["variable"]) == m["value"]).any()]
            fresh = [m for m in now if same(m) not in shown and same(m) not in {same(x) for x in old}]
            return {"scales": e["scales"], "missing": [], "clean": [], "at": e["at"],
                    "missing_suggestions": old + fresh, "clean_suggestions": e["clean"]}
        except (KeyError, TypeError, ValueError, AttributeError):
            return None

    def drop(self, ds: Dataset) -> None:
        """Mark this questionnaire as unreviewed."""
        with self.lock:
            d = self._read() if self.path else {}
            if d.pop(fingerprint(ds), None):
                self._write(d)

    def forget(self) -> None:
        with self.lock:
            if self.path:
                self.path.unlink(missing_ok=True)
