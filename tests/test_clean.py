"""Test data cleaning against planted row indices or independent row-by-row calculations without calling the code under test.

A minimal interpreter runs the generated syntax row by row using the SPSS manual's missing-value rules.
It checks that local counts cover the same respondents SPSS would flag. It cannot replace SPSS itself.
"""

import copy
import io
import math
import re

import numpy as np
import pandas as pd
import pytest

from statside import clean, plan
from statside.data import ANSWER_TIME, KEEP_LABELS, Dataset, Variable, drop_derived, load, seconds, to_sav_bytes
from statside.recognize import recognize

NAN = float("nan")
A, B = [f"焦虑{i}" for i in range(1, 9)], [f"Q{i}" for i in range(1, 7)]
ITEMS = A + B


# ---------- Minimal SPSS interpreter ----------

class Spss:
    """Support only the commands needed for cleaning. None represents a missing value."""

    def __init__(self, frame, declared=()):
        self.rows = [{k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in r.items()} for r in frame.to_dict("records")]
        self.user = {k: list(rs) for k, rs in dict(declared).items()}
        self.runs = []

    def user_missing(self, name, x):
        return x is not None and not isinstance(x, str) and any(lo <= x <= hi for lo, hi in self.user.get(name, []))

    def run(self, syntax):
        block, temp = [], None
        for c in re.split(r"\.[ \t]*(?:\n+|$)", syntax):
            c = c.strip()
            if not c or c.startswith("*"):
                continue
            word = c.split()[0]
            if c == "TEMPORARY":
                assert temp is None, "TEMPORARY 不能连着用两次"
                self.flush(block)
                temp = list(self.rows)
            elif word == "SELECT":
                assert temp is not None, "没有 TEMPORARY 的 SELECT IF 会永久删掉数据"
                temp = [r for r in temp if self.value(re.match(r"SELECT IF \((.+)\)$", c, re.S)[1], r) == 1]
            elif word in {"COMPUTE", "IF", "DO", "END"}:
                block.append(c)
            elif word == "MISSING":
                n, spec = re.match(r"MISSING VALUES (\S+) \((.+)\)", c).groups()
                self.user[n] = [tuple(float(x) for x in p.split(" THRU ")) if "THRU" in p else (float(p),) * 2 for p in spec.split(", ")]
            elif c == "EXECUTE":
                self.flush(block)
            elif word in {"VARIABLE", "VALUE", "RECODE"}:
                pass
            else:
                self.flush(block)
                self.runs.append((word, temp if temp is not None else list(self.rows)))
                temp = None
        assert temp is None

    def flush(self, block):
        scratch = {}
        for r in self.rows:
            skip = False
            for c in block:
                if c.startswith("DO IF"):
                    skip = self.value(c[5:], r | scratch) != 1
                elif c == "END IF":
                    skip = False
                elif not skip:
                    cond, target, expr = re.match(r"(?:IF (\(.+\)) |COMPUTE )(\S+) = ([^=]+)$", c, re.S).groups()
                    for n in re.findall(r"#\w+", c):
                        scratch.setdefault(n, 0)
                    if cond is None or self.value(cond, r | scratch) == 1:
                        (scratch if target[0] == "#" else r)[target] = self.value(expr, r | scratch)
        block.clear()

    def value(self, text, row):
        self.toks = re.findall(r"'(?:[^']|'')*'|<>|<=|>=|[()=<>,+\-]|[^\s()=<>,+\-']+", text)
        self.row = row
        out = self.logic()
        assert not self.toks, text
        return out

    def logic(self):
        out = [self.relation()]
        while self.toks and self.toks[0] == "AND":
            self.toks.pop(0)
            out.append(self.relation())
        return out[0] if len(out) == 1 else 0 if 0 in out else None if None in out else 1

    def relation(self):
        a = self.total()
        if self.toks and self.toks[0] in {"=", "<>", "<", ">", "<=", ">="}:
            op, b = self.toks.pop(0), self.total()
            if a is None or b is None:
                return None
            assert isinstance(a, str) == isinstance(b, str)
            a, b = (x.rstrip() if isinstance(x, str) else x for x in (a, b))
            return int({"=": a == b, "<>": a != b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]) if not isinstance(a, str) or op in {"=", "<>"} else None
        return a

    def total(self):
        a = self.atom()
        while self.toks and self.toks[0] in "+-":
            op, b = self.toks.pop(0), self.atom()
            a = None if a is None or b is None else a + b if op == "+" else a - b
        return a

    def atom(self, raw=False):
        t = self.toks.pop(0)
        if t == "(":
            out = self.logic()
            assert self.toks.pop(0) == ")"
            return out
        if t[0] == "'":
            return t[1:-1].replace("''", "'")
        if re.fullmatch(r"\d+(\.\d+)?", t):
            return float(t)
        if self.toks and self.toks[0] == "(":
            args = []
            while self.toks.pop(0) != ")":
                args.append(self.atom(raw=t in {"VALUE", "SYSMIS"}))
                if self.toks[0] not in {",", ")"}:
                    raise AssertionError(self.toks[:3])
            good = [x for x in args if x is not None]
            if t in {"MIN", "MAX"}:
                assert len(args) > 1
                return (min if t == "MIN" else max)(good) if good else None
            if t.startswith("SUM."):
                return sum(good) if len(good) >= int(t[4:]) else None
            return {"NVALID": lambda: len(good), "NMISS": lambda: len(args) - len(good), "VALUE": lambda: args[0], "SYSMIS": lambda: int(args[0] is None),
                    "ANY": lambda: int(any(args[0] == x for x in args[1:]))}[t]()
        x = self.row[t]
        return None if not raw and self.user_missing(t, x) else x


# ---------- Test data ----------

def survey(n=240, seed=1, text_time=False):
    rng = np.random.default_rng(seed)
    f = rng.normal(0, 1, n)
    d = {"编号": np.arange(1001, 1001 + n).astype(float), "性别": rng.choice([1.0, 2.0], n), "年龄": rng.integers(18, 26, n).astype(float)}
    for i, name in enumerate(A):
        x = np.clip(np.round(3 + f + rng.normal(0, 1, n)), 1, 5)
        d[name] = 6 - x if i in (2, 5) else x
    for name in B:
        d[name] = np.clip(np.round(4 + f + rng.normal(0, 1.2, n)), 1, 7)
    secs = rng.integers(60, 400, n)
    d["所用时间"] = [f"{s}秒" for s in secs] if text_time else secs.astype(float)
    df = pd.DataFrame(d)
    flat = [len(set(r)) == 1 for r in df[A].to_numpy()]  # Eliminate chance uniform responses so only planted rows trigger the rule.
    df.loc[flat, A[0]], df.loc[flat, A[1]] = 1.0, 2.0
    return df


def plant(df, text_time=False):
    """Insert known problematic responses and return the rows each rule should flag."""
    df = df.copy()
    df.loc[10, A] = 5.0                      # Choosing 5 for both positive and reverse-keyed items is inconsistent.
    df.loc[11, ITEMS] = 3.0                  # All items answered 3
    df.loc[12, A] = 3.0                      # Midpoint responses on this scale alone do not count.
    df.loc[13, B] = 7.0                      # Maximum scores on a scale without reverse-keyed items do not count.
    df.loc[20, ITEMS[:3]] = NAN              # Missing 3 of 14 items (21.4%)
    df.loc[21, ITEMS[:2]] = NAN              # 14.3% missing does not qualify.
    df.loc[22, ITEMS] = NAN                  # All items missing
    df.loc[[30, 31, 32], "所用时间"] = ["27秒", "9秒", "28秒"] if text_time else [27.0, 9.0, 28.0]  # 14 items at 2 seconds each = 28 seconds
    answers = ["性别", "年龄", *ITEMS]
    df.loc[[40, 41], answers] = df.loc[5, answers].to_numpy()
    df.loc[42, answers] = df.loc[6, answers].to_numpy()
    return df, {"same": [10, 11], "fast": [30, 31], "blank": [20, 22], "dup": [40, 41, 42]}


def dataset(df):
    return Dataset("x.sav", "sav", df, [Variable(c, kind="numeric" if pd.api.types.is_numeric_dtype(df[c]) else "string") for c in df.columns])


def setup(*rules, missing=()):
    out = {"scales": [{"id": "S1", "name": "焦虑", "items": A, "min": 1, "max": 5, "reverse": [A[2], A[5]]},
                      {"id": "S2", "name": "支持", "items": B, "min": 1, "max": 7, "reverse": []}], "missing": list(missing)}
    if rules:
        out["clean"] = [r if isinstance(r, dict) else {"id": r, "value": None} for r in rules]
    return out


def marked(ds, st, order=None):
    """Run the generated syntax in the minimal interpreter and return the retained IDs."""
    syntax = plan.build(ds, st, [{"method": "ttest", "group": "性别", "targets": ["S1"]}, {"method": "descriptives", "targets": ["性别", "S2"]}])["syntax"]
    s = Spss(ds.frame if order is None else ds.frame.iloc[order], {v.name: v.missing_ranges for v in ds.variables if v.missing_ranges})
    s.run(syntax)
    return s


# ---------- Detection accuracy ----------

@pytest.mark.parametrize("text_time", [False, True])
def test_audit_finds_exactly_the_planted_rows(text_time):
    df, want = plant(survey(text_time=text_time), text_time)
    out = clean.audit(dataset(df), setup())
    assert out["rows"] == 240
    got = {c["id"]: c for c in out["checks"]}
    assert {k: [x["row"] - 1 for x in c["cases"]] for k, c in got.items()} == want
    assert {k: c["count"] for k, c in got.items()} == {k: len(v) for k, v in want.items()}
    assert all(c["suggest"] for c in got.values())
    assert (got["fast"]["value"], got["fast"]["unit"]) == (28, "秒") and (got["blank"]["value"], got["blank"]["unit"]) == (20, "%")
    assert got["same"]["cases"][0]["who"] == "编号 1011"


def test_thresholds_are_recomputed_and_stay_visible_at_zero():
    df, _ = plant(survey())
    out = clean.audit(dataset(df), setup({"id": "fast", "value": 100}, {"id": "blank", "value": 14}))
    got = {c["id"]: c for c in out["checks"]}
    assert got["fast"]["count"] == sum(1 for x in df["所用时间"] if x < 100)
    assert got["blank"]["count"] == sum(1 for r in df[ITEMS].to_numpy().tolist() if sum(x != x for x in r) / 14 > 0.14)
    none = clean.audit(dataset(survey()), setup())["checks"]
    assert [(c["id"], c["count"], c["suggest"]) for c in none] == [("fast", 0, False), ("blank", 0, False)]


def test_sensible_extreme_answers_are_not_suggested():
    """Many respondents may legitimately select the lowest option throughout a scale without reverse-keyed items. Allow a warning but no exclusion recommendation."""
    rng = np.random.default_rng(3)
    df = pd.DataFrame(np.clip(rng.integers(0, 4, (200, 12)), 0, 3).astype(float), columns=[f"症状{i}" for i in range(1, 13)])
    df.iloc[:9] = 0.0
    st = {"scales": [{"id": "S1", "name": "症状", "items": list(df), "min": 0, "max": 3, "reverse": []}], "missing": []}
    same = next(c for c in clean.audit(dataset(df), st)["checks"] if c["id"] == "same")
    assert same["count"] == 9 and not same["suggest"] and "真实想法" in same["why"]


def test_too_many_hits_are_not_suggested():
    df = survey()
    df.loc[:59, ITEMS[:5]] = NAN  # A quarter of respondents skipped the item, suggesting skip logic.
    blank = next(c for c in clean.audit(dataset(df), setup())["checks"] if c["id"] == "blank")
    assert blank["count"] == 60 and not blank["suggest"]


def test_natural_ties_are_not_called_duplicates():
    """Identical true/false answers are normal when most of the class answers correctly."""
    rng = np.random.default_rng(5)
    x = (rng.random((300, 12)) < 0.93).astype(float)
    df = pd.DataFrame(x, columns=[f"K{i}" for i in range(1, 13)])
    assert df.duplicated().sum() > 50
    st = {"scales": [{"id": "S1", "name": "知识", "items": list(df), "min": 0, "max": 1, "reverse": []}], "missing": []}
    assert "dup" not in [c["id"] for c in clean.audit(dataset(df), st)["checks"]]
    few = survey()[["编号", "性别", "年龄", *A[:4]]]
    assert "dup" not in [c["id"] for c in clean.audit(dataset(few), {"scales": [], "missing": []})["checks"]]


def test_file_pasted_twice_is_reported_but_not_run():
    df = survey()
    ds = dataset(pd.concat([df, df], ignore_index=True))
    dup = next(c for c in clean.audit(ds, setup())["checks"] if c["id"] == "dup")
    assert dup["count"] == 240 and len(dup["cases"]) == 200 and not dup["suggest"]
    with pytest.raises(plan.PlanError, match="拼了两次"):
        plan.build(ds, setup("dup"), [{"method": "reliability", "targets": ["S1"]}])


def test_different_free_text_means_different_people():
    df, want = plant(survey())
    df["建议"] = [f"第{i}条" for i in range(len(df))]
    assert "dup" not in [c["id"] for c in clean.audit(dataset(df), setup())["checks"]]
    df["建议"] = "无"
    df.loc[[5, 40, 41], "建议"] = "食堂'太'贵"
    df["提交时间"] = [f"2026/12/{i % 28 + 1} 10:{i % 60}" for i in range(len(df))]
    got = next(c for c in clean.audit(dataset(df), setup())["checks"] if c["id"] == "dup")
    assert [c["row"] - 1 for c in got["cases"]] == want["dup"]
    left = [r["编号"] for r in marked(dataset(df), setup("dup")).runs[0][1]]
    assert len(left) == 237 and not {1041.0, 1042.0, 1043.0} & set(left)


def test_odd_values():
    df = survey()
    df.loc[3, A[0]], df.loc[[4, 7], B[1]] = 55.0, 0.0
    df.loc[8, "年龄"], df.loc[9, "年龄"], df.loc[10, "年龄"] = 200.0, 2.0, 999.0
    out = clean.audit(dataset(df), setup(missing=[{"variable": "年龄", "value": 999}]))["values"]
    assert [(v["variable"], v["value"], v["count"]) for v in out] == [(A[0], 55, 1), (B[1], 0, 2), ("年龄", 2, 1), ("年龄", 200, 1)]


def test_no_scales_all_missing_and_one_row():
    df = survey()
    empty = {"scales": [], "missing": []}
    assert {c["id"] for c in clean.audit(dataset(df), empty)["checks"]} == {"fast"}
    df[ITEMS] = NAN
    got = {c["id"]: c for c in clean.audit(dataset(df), setup())["checks"]}
    assert set(got) == {"fast", "blank"} and got["blank"]["count"] == 240 and not got["blank"]["suggest"]
    with pytest.raises(plan.PlanError, match="所有答卷"):
        plan.build(dataset(df), setup("blank"), [{"method": "descriptives", "targets": ["性别"]}])
    clean.audit(dataset(survey().head(1)), setup())
    assert clean.audit(dataset(pd.DataFrame({"性别": [1.0, 2.0]})), empty) == {"rows": 2, "checks": [], "values": []}


# ---------- Exclusions ----------

def test_apply_counts_in_order_and_writes_text():
    df, want = plant(survey())
    df.loc[10, "所用时间"] = 5.0  # Count a row matching two rules under the first rule only.
    df.loc[5, "所用时间"] = 5.0   # The first response was too fast. Keep one of the two duplicates.
    out = clean.apply(dataset(df), setup("dup", "fast", "same", "blank"))
    assert [(s["id"], s["count"]) for s in out["steps"]] == [("same", 2), ("fast", 3), ("blank", 2), ("dup", 2)]
    gone = {10, 11, 30, 31, 5, 20, 22, 41, 42}
    assert set(np.flatnonzero(~out["keep"])) == gone
    assert (out["kept"], out["removed"]) == (231, 9)
    assert "共有问卷 240 份" in out["text"] and "保留有效问卷 231 份，有效率为 96.3%" in out["text"]
    assert clean.apply(dataset(df), setup()) ["removed"] == 0
    assert "全部保留" in clean.apply(dataset(survey()), setup("blank"))["text"]


@pytest.mark.parametrize("rule", [{"id": "x"}, {"id": "fast", "value": 0}, {"id": "fast", "value": NAN}, {"id": "blank", "value": 100}, {"id": "blank", "value": "20"}, {"id": "blank", "value": True}, "same2"])
def test_bad_rules_are_refused(rule):
    with pytest.raises(plan.PlanError):
        clean.apply(dataset(survey()), setup() | {"clean": [rule]})


# ---------- Agreement between generated syntax and local decisions ----------

@pytest.mark.parametrize("text_time", [False, True])
@pytest.mark.parametrize("rules", [("same",), ("fast",), ("blank",), ("dup",), ("same", "fast", "blank", "dup")])
def test_spss_marks_the_same_people(rules, text_time):
    df, want = plant(survey(text_time=text_time), text_time)
    df.loc[50, A[:4]] = 9.0  # Treat user-defined missing values as unanswered items.
    ds, st = dataset(df), setup(*rules, missing=[{"variable": a, "value": 9} for a in A[:4]])
    gone = sorted({i for r in rules for i in want[r]} | ({50} if "blank" in rules else set()))
    s = marked(ds, st)
    assert [r["编号"] for r in s.rows] == list(df["编号"])  # No rows removed
    assert [w for w, _ in s.runs] == ["T-TEST", "FREQUENCIES", "DESCRIPTIVES"]
    for _, rows in s.runs:
        assert sorted(set(df["编号"]) - {r["编号"] for r in rows}) == [1001 + i for i in gone]


def test_sorting_in_spss_does_not_remove_the_wrong_people():
    df, want = plant(survey())
    ds, answers = dataset(df), ["性别", "年龄", *ITEMS]
    order = np.random.default_rng(9).permutation(len(df))
    left = pd.DataFrame(marked(ds, setup("dup"), order).runs[0][1])
    assert len(left) == 237
    everyone = {tuple(-1 if x != x else x for x in r) for r in df[answers].to_numpy().tolist()}
    assert {tuple(-1 if x is None or x != x else x for x in r) for r in left[answers].to_numpy().tolist()} == everyone  # One copy of each response pattern remains.


def test_syntax_is_repeatable_and_never_deletes():
    df, _ = plant(survey())
    ds, st = dataset(df), setup("same", "dup")
    steps = [{"method": "descriptives", "targets": ["性别", "S1"]}, {"method": "reliability", "targets": ["S1", "S2"]}]
    out, plain = plan.build(ds, st, steps), plan.build(ds, setup(), steps)
    assert out["sample"] == {"kept": 235, "removed": 5} and plain["sample"] is None
    assert [s["commands"] for s in out["specs"]] == [s["commands"] for s in plain["specs"]] == [2, 2]
    assert out["syntax"].count("TEMPORARY.\nSELECT IF (statside_keep = 1).\n") == 4
    assert max(map(len, out["syntax"].splitlines())) < 256  # The manual limits lines to 256 characters.
    assert "statside_keep" not in plain["syntax"] and "TEMPORARY" not in plain["syntax"]
    assert not re.search(r"^\s*(FILTER|USE|DELETE|N OF CASES|SORT)\b", out["syntax"], re.M)
    s = Spss(df)
    s.run(out["syntax"])
    first = [r["statside_keep"] for r in s.rows]
    s.run(out["syntax"])
    assert [r["statside_keep"] for r in s.rows] == first and first.count(0) == 5


def test_marker_never_overwrites_user_columns_and_is_dropped_on_reread():
    df, _ = plant(survey())
    df["STATSIDE_KEEP"] = 7.0
    ds = dataset(df)
    out = plan.build(ds, setup("same"), [{"method": "descriptives", "targets": ["性别"]}])["syntax"]
    assert "COMPUTE statside_keep2 = 1." in out
    ds.frame["statside_keep2"] = 1.0
    ds.variables.append(Variable("statside_keep2", KEEP_LABELS[0]))
    drop_derived(ds)
    assert ds.has("STATSIDE_KEEP") and not ds.has("statside_keep2")


def test_groups_and_ranges_use_the_remaining_people():
    df = survey()
    df["班级"] = [1.0, 2.0] * 120
    df.loc[7, "班级"], df.loc[7, A[0]], df.loc[7, "所用时间"] = 3.0, 55.0, 4.0
    step = [{"method": "ttest", "group": "班级", "targets": ["S1"]}]
    with pytest.raises(plan.PlanError, match="超出"):
        plan.build(dataset(df), setup(), step)
    assert "GROUPS=班级(1 2)" in plan.build(dataset(df), setup("fast"), step)["syntax"]


def test_many_missing_codes_become_a_range():
    df = survey()
    df.loc[[1, 2, 3, 4], A[0]], df.loc[5, A[0]] = [22.0, 33.0, 44.0, 55.0], 0.0
    st = setup(missing=[{"variable": A[0], "value": x} for x in (0, 22, 33, 44, 55)])
    assert f"MISSING VALUES {A[0]} (22 THRU 55, 0)." in plan.build(dataset(df), st, [{"method": "reliability", "targets": ["S1"]}])["syntax"]


# ---------- Completion time ----------

def test_answer_time_column_is_told_apart_from_questions():
    yes = ["所用时间", "答题用时（秒）", "用时", "作答时长", "Duration (in seconds)", "Duration__in_seconds_", "总用时_分钟", "totaltime"]
    no = ["每天手机使用时长", "5、完成作业所用时间", "睡眠时长", "提交答卷时间", "学习时间"]
    assert [bool(ANSWER_TIME.search(x)) for x in yes + no] == [True] * len(yes) + [False] * len(no)


def test_seconds():
    assert [seconds(t) for t in ("123秒", "2分5秒", "1小时1分1秒", "0:02:05", " 45 ")] == [123, 125, 3661, 125, 45]
    assert seconds("2", 60) == 120 and all(math.isnan(seconds(t)) for t in ("", "很久", "2:05", "3天"))


def test_minutes_column():
    df, _ = plant(survey())
    df["作答用时_分钟"] = df.pop("所用时间") / 60
    ds = dataset(df)
    assert next(c for c in clean.audit(ds, setup())["checks"] if c["id"] == "fast")["count"] == 2
    assert len(marked(ds, setup("fast")).runs[0][1]) == 238


def test_excel_with_text_times_round_trips():
    """In Wenjuanxing exports, parse durations such as 64 seconds as times even when few distinct values make them look like option codes."""
    df, want = plant(survey(text_time=True), True)
    df["所用时间"] = df["所用时间"].where(df.index.isin([30, 31, 32]), "90秒")
    df = df.rename(columns={"编号": "序号"})
    b = io.BytesIO()
    df.to_excel(b, index=False)
    ds = load("a.xlsx", b.getvalue())
    assert ds.var("所用时间").kind == "string"
    p = recognize(load("a.sav", to_sav_bytes(ds)))
    assert next(v for v in p["variables"] if v["name"] == "所用时间")["role"] == "duration"
    again = load("a.sav", to_sav_bytes(ds))
    got = next(c for c in clean.audit(again, setup())["checks"] if c["id"] == "fast")
    assert [c["row"] - 1 for c in got["cases"]] == want["fast"] and got["cases"][0]["who"] == "序号 1031"


def test_sample_survey_needs_no_cleaning():
    from conftest import opened
    for ext in (".sav", ".xlsx"):
        s, _, st = opened(ext)
        before = copy.deepcopy(s.ds.frame)
        out = clean.audit(s.ds, st)
        assert [(c["id"], c["count"]) for c in out["checks"]] == [("blank", 0)] and out["values"] == []
        pd.testing.assert_frame_equal(before, s.ds.frame)
