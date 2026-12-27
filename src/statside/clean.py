"""Flag suspicious survey responses and let the user decide which to exclude.

Never delete data. Add one flag column in SPSS and filter temporarily before each statistical command, preserving the user's filter.
Each rule has two implementations that must agree. One counts cases here and the other generates an expression for SPSS to evaluate.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import plan
from .data import ANSWER_TIME, KEEP_LABELS, Dataset, Variable, seconds
from .lang import L, live
from .recognize import IDENTIFIER

ORDER = ("same", "fast", "blank", "dup")  # Check duplicates last so the first remaining response is kept after invalid responses are excluded.
live(globals(), TITLES=lambda: {"same": L("所有题选同一个答案", "Same answer to every item"), "fast": L("答得太快", "Finished too fast"), "blank": L("漏答太多", "Too many unanswered items"), "dup": L("重复提交", "Submitted twice")})
SECONDS_PER_ITEM = 2
MIN_FLAT = 5         # Identical answers across fewer than five items are common and do not warrant a flag.
MIN_SAME_ANSWERS = 10  # Require at least 10 matching items before checking for duplicate submissions.
MAX_SHARE = 0.10     # If a rule flags over 10% of respondents, the questionnaire itself is likely responsible. Do not suggest exclusion automatically.
MAX_GROUPS = 200
MAX_CASES = 200
ADMIN = re.compile(r"(提交|开始|结束|创建|更新).{0,4}(时间|日期)|^来源|ip\b|ip地址|浏览器|设备|时间戳|timestamp|(?:start|end|recorded)[\s_]*(?:date|time)|browser|^(?:status|progress|finished|userlanguage|distributionchannel|locationlatitude|locationlongitude)$", re.I)
AGE = re.compile(r"年龄|\bage\b", re.I)


@dataclass
class Found:
    """Results for one rule. Pass the flag column to write() to generate equivalent SPSS syntax."""
    mask: pd.Series
    rule: str
    why: str
    suggest: bool
    write: object
    value: float | int | None = None
    unit: str = ""
    groups: list = field(default_factory=list)  # Row labels for each group, used only for duplicate submissions


# ---------- Read settings ----------

def _rules(setup: dict) -> dict[str, float | int | None]:
    out = {}
    for r in setup.get("clean") or []:
        rid = r.get("id") if isinstance(r, dict) else None
        if rid not in TITLES:
            raise plan.PlanError(L("清理设置里有不认识的规则。", "The cleaning settings contain an unknown rule."))
        value = r.get("value")
        if value is not None and rid in {"fast", "blank"}:
            top = 86400 if rid == "fast" else 100
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                    or not (0 < value <= top if rid == "fast" else 0 <= value < top):
                raise plan.PlanError(L("最短作答时间要大于 0 秒。", "The minimum completion time must be more than 0 seconds.") if rid == "fast" else L("漏答比例要在 0 到 100 之间。", "The share of unanswered items must be between 0 and 100."))
            value = int(value) if float(value).is_integer() else float(value)
        out[rid] = value if rid in {"fast", "blank"} else None
    return out


def _codes(setup: dict) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for m in setup.get("missing") or []:
        out.setdefault(m["variable"], []).append(float(m["value"]))
    return out


def _scales(ds: Dataset, setup: dict) -> list[dict]:
    for s in setup.get("scales") or []:
        for n in s["items"]:
            if not ds.has(n) or ds.var(n).kind != "numeric":
                raise plan.PlanError(L(f"量表“{s.get('name', '')}”里的 {n} 不存在或不是数值。", f"{n} in the scale “{s.get('name', '')}” does not exist or is not numeric."))
        lo, hi = s.get("min"), s.get("max")
        if not all(isinstance(x, (int, float)) for x in (lo, hi)) or not lo < hi:
            raise plan.PlanError(L(f"量表“{s.get('name', '')}”的计分范围不对。", f"The score range of the scale “{s.get('name', '')}” is wrong."))
    return [s for s in setup.get("scales") or [] if s["items"]]


def _clean_column(ds: Dataset, name: str, codes: dict) -> pd.Series:
    """Replace missing-value codes with NaN without changing the row count."""
    s = ds.valid(name)
    return s[~s.isin(codes.get(name, []))].reindex(ds.frame.index).astype(float)


def _items(scales: list[dict]) -> list[str]:
    return list(dict.fromkeys(n for s in scales for n in s["items"]))


def _call(func: str, names: list[str]) -> str:
    return f"{func}({plan._wrap(names, sep=', ')})"


# ---------- Four rules ----------

def _same(ds, setup, scales, codes, _value) -> Found | None:
    items = _items(scales)
    x = pd.DataFrame({n: _clean_column(ds, n, codes) for n in items}, index=ds.frame.index)
    mask, strong = (pd.Series(False, index=ds.frame.index) for _ in range(2))
    conditions, mixed = [], False
    for s in scales:
        names, rev = s["items"], set(s.get("reverse") or [])
        if len(names) < MIN_FLAT or not rev or not set(names) - rev:
            continue
        mixed = True
        part, mid = x[names], (float(s["min"]) + float(s["max"])) / 2
        hit = part.notna().all(axis=1) & (part.min(axis=1) == part.max(axis=1)) & (part.min(axis=1) != mid)
        mask |= hit
        strong |= hit  # Choosing the same extreme for oppositely worded items is contradictory.
        conditions.append(f"NVALID({plan._wrap(names, sep=', ')}) = {len(names)}\n    AND {_call('MIN', names)}\n    = {_call('MAX', names)}"
                          f"\n    AND {_call('MIN', names)} <> {plan._n(mid)}")
    if len(items) >= MIN_FLAT:
        need = math.ceil(0.8 * len(items))
        flat = (x.notna().sum(axis=1) >= need) & (x.min(axis=1) == x.max(axis=1))
        mask |= flat
        strong |= flat & (mixed and len(items) >= MIN_SAME_ANSWERS)
        conditions.append(f"{_call('NVALID', items)} >= {need}\n    AND {_call('MIN', items)}\n    = {_call('MAX', items)}")
    if not conditions:
        return None
    why = (L("量表里有正着问和反着问的题，全选一样说明没认真看题。", "The scales mix items worded both ways, so the same answer throughout means the items were not read.") if mixed
           else L("全部量表题选了同一个数。但题目都是同一个方向，也可能是真实想法，请自己判断。", "Every scale item has the same answer. But the items all point the same way, so it may be a real opinion. Please judge for yourself."))
    write = lambda keep: [f"IF ({c}) {keep} = 0." for c in conditions]
    return Found(mask, L("量表题（含反向计分题）全部选择同一答案", "the same answer to every scale item (including reverse-scored items)") if mixed else L("量表题全部选择同一答案", "the same answer to every scale item"), why,
                 bool(mask.any() and strong[mask].all()), write)


def _duration(ds: Dataset, codes: dict) -> tuple[Variable, pd.Series, float] | None:
    """Find the completion time column. Return the variable, times in seconds, and seconds per unit for numeric values."""
    for v in ds.variables:
        if v.kind == "date" or v.value_labels or not (ANSWER_TIME.search(v.name.strip()) or ANSWER_TIME.search(v.label.strip())):
            continue
        unit = 60 if re.search(r"分钟|分\)|分）|\bmin", f"{v.name} {v.label}", re.I) else 1
        if v.kind == "numeric":
            s = _clean_column(ds, v.name, codes) * unit
        else:
            s = ds.valid(v.name).map(lambda t: seconds(str(t), unit)).reindex(ds.frame.index).astype(float)
        s = s.where(s > 0)
        if s.notna().sum() * 2 >= len(s):
            return v, s, unit
    return None


def _questions(ds: Dataset) -> list[Variable]:
    """Keep actual answers only. Exclude system fields such as IDs, timestamps, and sources, along with our computed columns."""
    out = []
    for v in ds.variables:
        texts = (v.name.strip(), v.label.strip())
        if v.kind == "date" or any(p.search(t) for p in (IDENTIFIER, ADMIN, ANSWER_TIME) for t in texts):
            continue
        s = ds.frame[v.name].dropna()
        if v.kind == "numeric" and len(s) >= 20 and s.is_unique and (s.is_monotonic_increasing or s.is_monotonic_decreasing):
            continue  # Unlabeled sequence numbers
        out.append(v)
    return out


def _fast(ds, setup, scales, codes, value) -> Found | None:
    got = _duration(ds, codes)
    if not got:
        return None
    v, secs, unit = got
    items = _items(scales)
    count = len(items) or len(_questions(ds))
    limit = value if value is not None else max(1, SECONDS_PER_ITEM * count)
    mask = secs < limit
    n = v.name
    if v.kind == "numeric":
        write = lambda keep: [f"IF ({n} > 0 AND {n} < {plan._n(limit / unit)}) {keep} = 0."]
    else:
        # For text durations, list the exact strings for short times so SPSS need not parse them.
        texts = sorted(set(ds.frame.loc[mask, n].astype(str)))
        write = lambda keep: [f"IF (ANY({n},\n    {plan._wrap([_text(t) for t in texts], sep=', ')})) {keep} = 0."] if texts else []
    what = L(f"{len(items)} 道量表题", f"{len(items)} scale items") if items else L(f"{count} 道题", f"{count} items")
    why = L(f"{what}，认真读完每题至少要 {SECONDS_PER_ITEM} 秒左右。", f"{what}: reading each one properly takes about {SECONDS_PER_ITEM} seconds or more.") + (
        L(f"大家一般用 {round(float(secs.median()))} 秒。", f" The typical time is {round(float(secs.median()))} seconds.") if secs.notna().any() else "")
    return Found(mask, L(f"作答时间少于 {plan._n(limit)} 秒", f"a completion time under {plan._n(limit)} seconds"), why, bool(mask.any()), write, limit, L("秒", "seconds"))


def _blank(ds, setup, scales, codes, value) -> Found | None:
    items = _items(scales)
    if not items:
        return None
    limit = 20 if value is None else value
    lost = pd.DataFrame({n: _clean_column(ds, n, codes) for n in items}).isna().sum(axis=1)
    allowed = math.floor(len(items) * limit / 100 + 1e-9)
    mask = lost > allowed
    write = lambda keep: [f"IF ({_call('NMISS', items)} > {allowed}) {keep} = 0."]
    return Found(mask, L(f"量表题漏答超过 {plan._n(limit)}%", f"more than {plan._n(limit)}% of the scale items unanswered"), L(f"{len(items)} 道量表题里漏答了 {allowed + 1} 道或更多，得分算不出来或不可靠。", f"{allowed + 1} or more of the {len(items)} scale items are unanswered, so the score cannot be computed or trusted."),
                 bool(mask.any()), write, limit, "%")


def _text(t: str) -> str:
    return "'" + t.replace("'", "''") + "'"


def _dup(ds, setup, scales, codes, _value) -> Found | None:
    cols = _questions(ds)
    none = pd.Series(False, index=ds.frame.index)
    if len(cols) < MIN_SAME_ANSWERS:
        return None
    raw = pd.DataFrame({v.name: ds.frame[v.name] if v.kind == "numeric" else ds.frame[v.name].map(lambda t: "" if pd.isna(t) else str(t).rstrip())
                        for v in cols}, index=ds.frame.index)
    ids = np.column_stack([pd.factorize(raw[c], use_na_sentinel=True)[0] for c in raw.columns]).astype(np.int32)
    answered = pd.DataFrame({v.name: raw[v.name].notna() & (raw[v.name] != "") & ~raw[v.name].isin(codes.get(v.name, [])) for v in cols}).sum(axis=1)
    items = _items(scales)
    enough = answered >= MIN_SAME_ANSWERS
    if len(items) >= MIN_FLAT:  # Identical response patterns are common among straightliners. Let the straightlining rule handle them.
        x = pd.DataFrame({n: _clean_column(ds, n, codes) for n in items})
        enough &= ~(x.min(axis=1) == x.max(axis=1))
    _, inverse, counts = np.unique(ids, axis=0, return_inverse=True, return_counts=True)
    inverse = inverse.reshape(-1)
    groups = []
    for g in np.flatnonzero(counts > 1):
        rows = np.flatnonzero(inverse == g)
        if not enough.iloc[rows[0]]:
            continue
        # When chance matches are common, one-item differences should be even more common. Their absence suggests a duplicate submission.
        if (np.count_nonzero(ids != ids[rows[0]], axis=1) == 1).any():
            continue
        groups.append((list(ds.frame.index[rows]), rows[0]))
    if len(groups) <= MAX_GROUPS:
        groups = [(rows, _match(cols, raw.iloc[at])) for rows, at in groups if _match_count(cols, raw, at) == len(rows)]
    groups.sort(key=lambda g: g[0][0])
    mask = none.copy()
    for rows, _ in groups:
        mask.loc[rows[1:]] = True

    def write(keep):
        if len(groups) > MAX_GROUPS:
            raise plan.PlanError(L(f"有 {len(groups)} 组重复答卷，像是同一份数据拼了两次。请先在原始表格里去掉重复的行。", f"There are {len(groups)} sets of duplicate responses, as if the same data had been pasted together twice. Please remove the repeated rows in the original table first."))
        out = []
        for i, (_, test) in enumerate(groups, 1):
            # Match answers by content so sorting rows in SPSS cannot change which respondents are excluded.
            out += [f"DO IF ({keep} = 1 AND {test}).", f"COMPUTE #dup{i} = #dup{i} + 1.", f"IF (#dup{i} > 1) {keep} = 0.", "END IF."]
        return out

    return Found(mask, L("作答内容与另一份完全相同（重复提交，仅保留一份）", "answers identical to another response (submitted twice; one copy kept)"), L(f"{len(cols)} 项作答和另一份一模一样，像是同一个人交了两次。会保留第一份。", f"{len(cols)} answers are identical to another response, as if one person submitted twice. The first copy is kept."),
                 0 < len(groups) <= MAX_GROUPS, write, groups=[g for g, _ in groups])


def _usable(v: Variable, value) -> bool:
    return v.kind == "numeric" or not re.search(r"[\r\n]", value) and len(value) <= 60


def _match(cols: list[Variable], row: pd.Series) -> str:
    """Build a condition matching only this response pattern. VALUE() ignores missing-value settings."""
    parts = []
    for v in cols:
        x = row[v.name]
        if not _usable(v, x):
            continue
        parts.append(f"{v.name} = {_text(x)}" if v.kind != "numeric" else f"SYSMIS({v.name})" if pd.isna(x) else f"VALUE({v.name}) = {plan._n(x)}")
    return plan._wrap([p if i == 0 else f"AND {p}" for i, p in enumerate(parts)])


def _match_count(cols: list[Variable], raw: pd.DataFrame, at: int) -> int:
    """Long strings that cannot be included in syntax are skipped. Verify that the remaining condition still matches only this group."""
    row, ok = raw.iloc[at], np.ones(len(raw), dtype=bool)
    for v in cols:
        if _usable(v, row[v.name]):
            ok &= (raw[v.name].isna() if pd.isna(row[v.name]) else raw[v.name] == row[v.name]).to_numpy()
    return int(ok.sum())


CHECKS = {"same": _same, "fast": _fast, "blank": _blank, "dup": _dup}


def _run(ds: Dataset, setup: dict, only: set | None = None) -> dict[str, Found]:
    rules, scales, codes = _rules(setup), _scales(ds, setup), _codes(setup)
    out = {}
    for rid in ORDER:
        if only is None or rid in only:
            f = CHECKS[rid](ds, setup, scales, codes, rules.get(rid))
            if f:
                out[rid] = f
    return out


# ---------- Public interface ----------

def _who(ds: Dataset):
    for v in ds.variables:
        text = v.label.strip() or v.name.strip()
        if (IDENTIFIER.search(v.name.strip()) or IDENTIFIER.search(v.label.strip())) and "ip" not in text.lower() and v.kind != "date":
            title = re.sub(r"^\s*\d+\s*[、.．:：]\s*", "", text)[:12]
            def name(i):
                x = ds.frame.at[i, v.name]
                return "" if pd.isna(x) or str(x).strip() == "" else f"{title} {plan._n(x) if v.kind == 'numeric' else str(x).strip()}"
            return name
    return lambda i: ""


def _odd_values(ds: Dataset, setup: dict) -> list[dict]:
    codes, out = _codes(setup), []

    def add(v, s, why):
        for x, n in s.value_counts().sort_index().items():
            out.append({"variable": v.name, "title": v.label or v.name, "value": int(x) if float(x).is_integer() else float(x), "count": int(n), "why": why(x)})

    in_scale = set()
    for scale in _scales(ds, setup):
        lo, hi = float(scale["min"]), float(scale["max"])
        for n in scale["items"]:
            in_scale.add(n)
            s = _clean_column(ds, n, codes).dropna()
            add(ds.var(n), s[(s < lo) | (s > hi)], lambda x: L(f"这题只有 {plan._n(lo)}–{plan._n(hi)} 分，多半是录入错误。", f"This item only goes from {plan._n(lo)} to {plan._n(hi)}, so this is probably a typing error."))
    for v in ds.variables:
        if v.name in in_scale or v.kind != "numeric" or v.value_labels or not (AGE.search(v.name) or AGE.search(v.label[:20])):
            continue
        s = _clean_column(ds, v.name, codes).dropna()
        if s.nunique() > 5:
            add(v, s[(s < 0) | (s > 100) | ((s < 10) & (s.median() >= 16))], lambda x: L(f"年龄不太可能是 {plan._n(x)}。", f"An age of {plan._n(x)} is unlikely."))
    return out


def audit(ds: Dataset, setup: dict) -> dict:
    who, rows, checks = _who(ds), len(ds.frame), []
    place = {label: i for i, label in enumerate(ds.frame.index, 1)}
    for rid, f in _run(ds, setup).items():
        hit = list(ds.frame.index[f.mask])
        if not hit and f.value is None:
            continue
        many = rid != "dup" and len(hit) > MAX_SHARE * rows
        checks.append({
            "id": rid, "title": TITLES[rid], "count": len(hit), "value": f.value, "unit": f.unit,
            "why": f.why + (L("中的人太多，可能是问卷设计或反向题设置的原因，先别急着剔除。", " Too many responses match, so the cause may be the questionnaire design or the reverse-scoring settings. Do not remove them yet.") if many else ""),
            "cases": [{"row": place[i], "who": who(i)} for i in hit[:MAX_CASES]], "suggest": bool(f.suggest and not many),
        })
    return {"rows": rows, "checks": checks, "values": _odd_values(ds, setup)}


def apply(ds: Dataset, setup: dict) -> dict:
    """Apply exclusions in a fixed order regardless of the order in which the user selected rules."""
    chosen, rows = _rules(setup), len(ds.frame)
    keep, steps = pd.Series(True, index=ds.frame.index), []
    found = _run(ds, setup, set(chosen)) if chosen else {}
    for rid, f in found.items():
        hit = f.mask & keep
        if rid == "dup":  # Keep the first remaining response in each group.
            hit = pd.Series(False, index=keep.index)
            for g in f.groups:
                hit.loc[[i for i in g if keep[i]][1:]] = True
        keep &= ~hit
        steps.append({"id": rid, "title": TITLES[rid], "rule": f.rule, "count": int(hit.sum())})
    kept = int(keep.sum())
    text = ""
    done = [s for s in steps if s["count"]]
    if done:
        rate = f"{(kept * 2000 + rows) // (2 * rows) / 10:.1f}%"
        text = L(f"共有问卷 {rows} 份。{'依次' if len(done) > 1 else ''}剔除" + "、".join(f"{s['rule']}的问卷 {s['count']} 份" for s in done)
                 + f"，共剔除 {rows - kept} 份，保留有效问卷 {kept} 份，有效率为 {rate}。",
                 f"A total of {rows} responses were collected. Responses were excluded{' in this order' if len(done) > 1 else ''} for "
                 + "; ".join(f"{s['rule']} (n = {s['count']})" for s in done)
                 + f". This removed {rows - kept} responses and left {kept} valid responses ({rate}).")
    elif steps:
        text = L(f"共有问卷 {rows} 份。按“" + "”“".join(s["rule"] for s in steps) + "”的标准检查，没有需要剔除的问卷，全部保留。",
                 f"A total of {rows} responses were collected. They were checked for " + "; ".join(s["rule"] for s in steps) + ". None met these criteria, so all were kept.")
    return {"keep": keep, "kept": kept, "removed": rows - kept, "steps": steps, "text": text}


def used_columns(ds: Dataset, setup: dict) -> list[str]:
    """Identify variables used by the flagging syntax so their missing values can be declared first."""
    codes, chosen = _codes(setup), _rules(setup)
    out = _items(_scales(ds, setup)) if chosen.keys() & {"same", "blank"} else []
    got = _duration(ds, codes) if "fast" in chosen else None
    return out + ([got[0].name] if got else [])


def marker_syntax(ds: Dataset, setup: dict, name: str, removed: int) -> list[str]:
    out = [L(f"* 标记要剔除的 {removed} 份答卷，只做标记，不删除数据.", f"* Mark the {removed} responses to exclude. They are only marked; no data is deleted."), f"COMPUTE {name} = 1."]
    for f in _run(ds, setup, set(_rules(setup))).values():
        out += f.write(name)
    return [*out, f"VARIABLE LABELS {name} '{L(*KEEP_LABELS)}'.", L(f"VALUE LABELS {name} 1 '纳入分析' 0 '剔除'.", f"VALUE LABELS {name} 1 'Included' 0 'Excluded'.")]


def select_syntax(code: str, name: str) -> str:
    """Insert a temporary filter before each statistical command. Continuation lines are indented, so an unindented line starts a command."""
    return re.sub(r"^(?=\S)", f"TEMPORARY.\nSELECT IF ({name} = 1).\n", code, flags=re.M)
