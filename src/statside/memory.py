"""记住核对过的设置：量表、反向题、计分、缺失值和剔除标准。

存在本机一个小文件里，没有任何答案，也不记文件名。认的是整份问卷的题目，题目有增减就当作新问卷。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

from .clean import TITLES
from .data import Dataset

DEFAULT = Path(os.environ.get("STATSIDE_HOME") or Path.home() / ".statside") / "remembered.json"
KEEP = 200
TOLERATE = 0.05  # 超出计分范围的值多于这个比例，说明计分方式变了，不沿用


def fingerprint(ds: Dataset) -> str:
    text = json.dumps(sorted([v.name, v.label.strip(), v.kind] for v in ds.variables), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _fits(ds: Dataset, setup: dict) -> bool:
    for s in setup["scales"]:
        if not s["items"] or not set(s["reverse"]) <= set(s["items"]) or not s["min"] < s["max"]:
            return False
        total = bad = 0
        for n in s["items"]:
            v = ds.valid(n)
            v = v[~v.isin([m["value"] for m in setup["missing"] if m["variable"] == n])]
            total, bad = total + len(v), bad + int(((v < s["min"]) | (v > s["max"])).sum())
        if bad > TOLERATE * total:
            return False
    return all(ds.has(m["variable"]) for m in setup["missing"]) and all(c["id"] in TITLES for c in setup["clean"])


class Memory:
    def __init__(self, path: Path | None):
        self.path, self.lock = path, threading.Lock()

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError, AttributeError):
            return {}  # 文件没有、坏了或没启用，都当作什么也没记住

    def _write(self, d: dict) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False  # 记不住不影响分析

    def count(self) -> int:
        return len(self._read()) if self.path else 0

    def save(self, ds: Dataset, setup: dict, shown: list[dict]) -> bool:
        """shown 是这次给用户看过的缺失编码，下次出现新的编码才知道要另外提示。"""
        if not self.path:
            return False
        pick = lambda rows, *keys: [{k: r.get(k) for k in keys} for r in rows or []]
        entry = {"at": time.time(), "scales": pick(setup.get("scales"), "id", "name", "items", "reverse", "min", "max", "score"),
                 "missing": pick(setup.get("missing"), "variable", "value"), "clean": pick(setup.get("clean"), "id", "value"),
                 "shown": pick(shown, "variable", "value")}
        with self.lock:
            d = self._read()
            d[fingerprint(ds)] = entry
            newest = sorted(d.items(), key=lambda kv: kv[1].get("at", 0) if isinstance(kv[1], dict) else 0)[-KEEP:]
            return self._write(dict(newest))

    def recall(self, ds: Dataset, codes: list[dict]) -> dict | None:
        """codes 是这次数据里认出的缺失编码。返回可以直接填进页面的设置。"""
        e = self._read().get(fingerprint(ds)) if self.path else None
        try:
            if not _fits(ds, e):
                return None
            same = lambda m: (m["variable"], float(m["value"]))
            shown, now = {same(m) for m in e["shown"]}, [{"variable": m["variable"], "value": m["value"]} for m in codes]
            # 以前勾过、这次数据里还有的；加上这次新冒出来的，按默认勾上
            old = [m for m in e["missing"] if ds.has(m["variable"]) and (ds.valid(m["variable"]) == m["value"]).any()]
            fresh = [m for m in now if same(m) not in shown and same(m) not in {same(x) for x in old}]
            return {"scales": e["scales"], "missing": old + fresh, "clean": e["clean"], "at": e["at"]}
        except (KeyError, TypeError, ValueError, AttributeError):
            return None

    def drop(self, ds: Dataset) -> None:
        """这份问卷当作没核对过。"""
        with self.lock:
            d = self._read() if self.path else {}
            if d.pop(fingerprint(ds), None):
                self._write(d)

    def forget(self) -> None:
        with self.lock:
            if self.path:
                self.path.unlink(missing_ok=True)
