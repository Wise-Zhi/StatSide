"""Read and process survey data (.sav, .xlsx, or .csv) locally."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import pyreadstat

from .lang import L

RESERVED = {"ALL", "AND", "BY", "EQ", "GE", "GT", "LE", "LT", "NE", "NOT", "OR", "TO", "WITH"}
KEEP_NAME, KEEP_LABELS = "statside_keep", ("纳入分析（统计侧边栏标记）", "Included in analysis (marked by statside)")
REVERSED, CODED = ("（反向计分后）", " (reverse-scored)"), ("（数字编码）", " (numeric code)")  # Labels for columns we add end with this suffix.
_SPENT = r"(?:您的|本次|总|问卷|答题|作答|填写|填答|答卷|回答|完成)*"
# Match survey completion time only. Durations such as daily phone use are unrelated.
ANSWER_TIME = re.compile(
    rf"^(?:{_SPENT}(?:所用时间|所花时间|用时|时长|耗时)|(?:答题|作答|填写|填答|答卷)时间|duration|(?:total|completion|answer)_?time|time_?spent)"
    r"[\s_(（]*(?:in[\s_]*)?(?:秒钟?|分钟?|s|sec\w*|min\w*)?[\s_)）]*$", re.I)
MAX_NAME_BYTES = 60  # SPSS allows 64 bytes. Reserve space for suffixes such as _R and _code.


class DataError(ValueError):
    """A data issue that can be shown directly to the user."""


@dataclass
class Variable:
    name: str
    label: str = ""
    kind: str = "numeric"  # numeric / string / date
    value_labels: dict = field(default_factory=dict)
    missing_ranges: list = field(default_factory=list)  # [(lo, hi)] ranges of user-defined missing values declared in the data


@dataclass
class Dataset:
    filename: str
    source: str
    frame: pd.DataFrame
    variables: list[Variable]
    renamed: bool = False

    def var(self, name: str) -> Variable:
        for v in self.variables:
            if v.name == name:
                return v
        raise KeyError(name)

    def has(self, name: str) -> bool:
        return any(v.name == name for v in self.variables)

    def valid(self, name: str) -> pd.Series:
        """Return values excluding system-missing and declared missing values."""
        s = self.frame[name].dropna()
        v = self.var(name)
        if v.kind == "string":
            return s[s.astype(str).str.strip() != ""]
        if v.kind == "numeric":
            for lo, hi in v.missing_ranges:
                s = s[~((s >= lo) & (s <= hi))]
        return s


def seconds(text: str, unit: float = 1) -> float:
    """Convert durations such as 123 seconds, 2 minutes 5 seconds, or 0:02:05 to seconds. Apply unit to bare numbers and return NaN for unrecognized input."""
    t = re.sub(r"\s+", "", text)
    if re.fullmatch(r"\d+(\.\d+)?", t):
        return float(t) * unit
    m = (re.fullmatch(r"(\d+):(\d\d):(\d\d)", t)
         or re.fullmatch(r"(?:(\d+)(?:小时|时|h))?(?:(\d+)(?:分钟?|m|min))?(?:(\d+(?:\.\d+)?)(?:秒钟?|s|sec))?", t, re.I))
    if not m or not any(m.groups()):
        return float("nan")
    h, mi, s = (float(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + s


def _fit_bytes(name: str, limit: int = MAX_NAME_BYTES) -> str:
    while len(name.encode("utf-8")) > limit:
        name = name[:-1]
    return name


def clean_names(headers: list[str]) -> list[str]:
    """Convert Excel headers to valid SPSS variable names. Wenjuanxing headers for options under question 4 become Q4_1, Q4_2, etc."""
    numbered = [re.match(r"^\s*[Qq]?(\d+)\s*[、.．:：]\s*\S", h) for h in headers]
    counts: dict[str, int] = {}
    for m in numbered:
        if m:
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    seen: dict[str, int] = {}
    out: list[str] = []
    used: set[str] = set()
    for i, (h, m) in enumerate(zip(headers, numbered), 1):
        if m:
            num = m.group(1)
            seen[num] = seen.get(num, 0) + 1
            name = f"Q{num}_{seen[num]}" if counts[num] > 1 else f"Q{num}"
        else:
            name = re.sub(r"[^\w@#$.]", "_", h.strip(), flags=re.UNICODE).strip("_.")
            if not name or not (name[0].isalpha() or name[0] == "@"):
                name = f"V{i}_{name}".strip("_") if name else f"V{i}"
            if name.upper() in RESERVED:
                name += "_1"
        name = _fit_bytes(name).rstrip("_.")
        base, k = name, 2
        while name.upper() in used:
            name = f"{base}_{k}"
            k += 1
        used.add(name.upper())
        out.append(name)
    return out


def _kind(s: pd.Series) -> str:
    if pd.api.types.is_datetime64_any_dtype(s):
        return "date"
    if pd.api.types.is_numeric_dtype(s):
        return "numeric"
    first = s.dropna()
    if len(first) and not isinstance(first.iloc[0], (str, int, float, np.number)):
        return "date"
    return "string"


def _load_sav(path: str) -> tuple[pd.DataFrame, list[Variable]]:
    last: Exception | None = None
    for enc in (None, "gb18030"):
        try:
            df, meta = pyreadstat.read_sav(path, user_missing=True, encoding=enc)
            break
        except Exception as e:  # pyreadstat raises different exception types for corrupt files and encoding errors.
            last = e
    else:
        raise DataError(L(f"这个 .sav 文件读不了：{last}", f"This .sav file cannot be read: {last}"))
    variables = []
    for name in df.columns:
        ranges = [
            (r["lo"], r["hi"]) for r in meta.missing_ranges.get(name, [])
            if isinstance(r["lo"], (int, float)) and isinstance(r["hi"], (int, float))
        ]
        variables.append(Variable(
            name=name, label=meta.column_names_to_labels.get(name) or "", kind=_kind(df[name]),
            value_labels=dict(meta.variable_value_labels.get(name, {})), missing_ranges=ranges,
        ))
    return df, variables


def _level_order(text: str) -> tuple:
    """Sort Chinese labels for years 1 through 4 of college by year instead of character code."""
    digits = "一二三四五六七八九"
    return tuple((0, digits.index(c)) if c in digits else (1, ord(c)) for c in text)


def _code_text_options(df: pd.DataFrame, variables: list[Variable]) -> None:
    """Encode text options such as male and female as numbers with value labels. Skip scale items because the score for a response cannot be inferred."""
    for v in variables:
        if v.kind != "string" or re.match(r"^Q\d+_\d+$", v.name) or ANSWER_TIME.search(v.name) or ANSWER_TIME.search(v.label.strip()):
            continue
        levels = sorted(df[v.name].dropna().unique(), key=_level_order)
        if not 2 <= len(levels) <= 12 or len(df) < 5 * len(levels):
            continue
        df[v.name] = df[v.name].map({t: float(i) for i, t in enumerate(levels, 1)})
        v.kind, v.value_labels = "numeric", {float(i): t for i, t in enumerate(levels, 1)}


def _load_table(path: str, ext: str) -> tuple[pd.DataFrame, list[Variable], bool]:
    try:
        if ext == ".csv":
            try:
                df = pd.read_csv(path, encoding="utf-8-sig")
            except UnicodeDecodeError:
                df = pd.read_csv(path, encoding="gb18030")
        else:
            df = pd.read_excel(path)
    except Exception as e:
        raise DataError(L(f"这个表格读不了：{e}", f"This table cannot be read: {e}"))
    df = df.dropna(axis=1, how="all").dropna(axis=0, how="all").reset_index(drop=True)
    headers = [str(c) for c in df.columns]
    names = clean_names(headers)
    df.columns = names
    for n in names:
        if _kind(df[n]) == "string":
            num = pd.to_numeric(df[n], errors="coerce")
            if num.notna().sum() == df[n].notna().sum() and num.notna().any():
                df[n] = num
            else:
                df[n] = df[n].map(lambda x: x if pd.isna(x) else str(x).strip())
    variables = [Variable(name=n, label=h if h != n else "", kind=_kind(df[n])) for n, h in zip(names, headers)]
    _code_text_options(df, variables)
    return df, variables, names != headers


def load(filename: str, content: bytes) -> Dataset:
    ext = Path(filename).suffix.lower()
    if ext not in {".sav", ".zsav", ".xlsx", ".csv"}:
        raise DataError(L("目前支持 .sav、.xlsx 和 .csv 文件。旧版 .xls 请先另存为 .xlsx。", "I can open .sav, .xlsx and .csv files. Save old .xls files as .xlsx first."))
    if not content:
        raise DataError(L("这个文件是空的。", "This file is empty."))
    fd, path = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
        if ext in {".sav", ".zsav"}:
            df, variables = _load_sav(path)
            renamed = False
        else:
            df, variables, renamed = _load_table(path, ext)
    finally:
        os.unlink(path)
    if df.empty:
        raise DataError(L("文件里没有数据行。", "There are no rows of data in this file."))
    return Dataset(filename=filename, source=ext.lstrip("."), frame=df, variables=variables, renamed=renamed)


def drop_derived(ds: Dataset) -> None:
    """Remove previously computed columns so reloading reuses their names without accumulating extra columns."""
    mine = [v.name for v in ds.variables
            if re.fullmatch(r"S\d+_score\d*", v.name) or (re.search(r"_R\d*$", v.name) and v.label.endswith(REVERSED))
            or (re.search(r"_code\d*$", v.name) and v.label.endswith(CODED))
            or (re.fullmatch(KEEP_NAME + r"\d*", v.name) and v.label in KEEP_LABELS)]
    ds.variables = [v for v in ds.variables if v.name not in mine]
    ds.frame = ds.frame.drop(columns=mine)


def to_sav_bytes(ds: Dataset) -> bytes:
    """Create a .sav copy of Excel or CSV data with variable names matching the generated syntax."""
    df = ds.frame.copy()
    for v in ds.variables:
        if v.kind == "date":
            df[v.name] = df[v.name].map(lambda x: "" if pd.isna(x) else str(x))
    fd, path = tempfile.mkstemp(suffix=".sav")
    os.close(fd)
    try:
        pyreadstat.write_sav(
            df, path, column_labels={v.name: _fit_bytes(v.label, 250) for v in ds.variables if v.label},
            variable_value_labels={v.name: v.value_labels for v in ds.variables if v.value_labels},
        )
        return Path(path).read_bytes()
    finally:
        os.unlink(path)
