"""Read-only identity checks at SPSS submission and publication boundaries."""
from __future__ import annotations

import tempfile
from pathlib import Path

from . import history_view, spss
from .data import DataError, Dataset, _load_sav
from .lang import L


def changed() -> str:
    return L("当前 SPSS 数据已变化或无法核实。已暂停分析和导出，请重新载入活动数据并重新提问。",
             "The active SPSS data changed or could not be verified. Analysis and export paused. Reload the active data and ask again.")


def _matches(actual, expected):
    return (isinstance(actual, dict) and history_view.matches(actual, expected)
            and actual.get("cases", 0) > 0 and actual.get("variables", 0) > 0
            and actual["cases"] == expected.get("cases"))


def read(expected: dict, bridge, *, raw=False):
    """Never select another document. None denotes the one-shot SPSS client."""
    expected = dict(expected)
    with tempfile.TemporaryDirectory(prefix="statside-verify-", ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "snapshot.sav"
        req = dict(op="snapshot", file=path.as_posix(), active_only=True,
                   name=expected["name"], path=expected["path"])
        if bridge is None:
            with spss._lock:
                out = spss._call(req, path.parent)
        else:
            if not _matches(bridge(op="state", chat=False).get("data"), expected):
                raise DataError(changed())
            out = bridge(**req)
        if not out.get("done") or not _matches(out, expected):
            raise DataError(changed())
        if raw:
            result = path.read_bytes()
        else:
            # Parse the worker's temporary SAV in place instead of copying it to another file.
            frame, variables = _load_sav(str(path))
            result = Dataset(path.name, "sav", frame, variables)
        if bridge is not None and not _matches(bridge(op="state", chat=False).get("data"), expected):
            raise DataError(changed())
        return out, result
