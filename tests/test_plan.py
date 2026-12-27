import copy
import re

import pytest

from statside.plan import PlanError, build


def names(p):
    f = lambda word: next(v["name"] for v in p["variables"] if word in v["label"])
    return f("性别"), f("年级"), f("年龄")


@pytest.mark.parametrize("order", [("ttest", "chisq"), ("chisq", "ttest"), ("ttest", "descriptives"),
                                   ("ttest", "chisq", "ttest", "descriptives")])
@pytest.mark.parametrize("raw", ["gender", "年级" * 10])
def test_recode_target_is_independent_of_later_raw_uses(sav, order, raw):
    s, _, setup = sav
    ds = copy.deepcopy(s.ds)
    v = ds.var("gender")
    ds.frame["gender"] = ds.frame.gender.map(v.value_labels)
    ds.frame.rename(columns={"gender": raw}, inplace=True)
    v.name, v.kind, v.value_labels = raw, "string", {}
    steps = {"ttest": dict(method="ttest", group=raw, targets=["S1"]),
             "chisq": dict(method="chisq", targets=[raw, "grade"]),
             "descriptives": dict(method="descriptives", targets=[raw])}
    built = build(ds, setup, [steps[m] for m in order])
    syntax = built["syntax"]
    recodes = re.findall(r"^RECODE (\w+)\n.*?\bINTO (\w+)\.", syntax, re.M | re.S)
    assert len(recodes) == 1 and recodes[0][0] == raw
    target = recodes[0][1]
    assert target.casefold() != raw.casefold() and target.endswith("_code")
    assert len(target.encode("utf-8")) <= 64
    assert syntax.index("INTO " + target) < syntax.index("T-TEST")
    assert re.findall(r"T-TEST GROUPS=(\w+)\(", syntax) == [target] * order.count("ttest")
    for method, spec in zip(order, built["specs"]):
        assert spec["refs"][0].column_used == (target if method == "ttest" else raw)
    if "chisq" in order:
        assert f"/TABLES={raw} BY grade" in syntax


def test_long_derived_names_keep_suffix_even_after_a_collision(sav):
    from statside.plan import Context
    s, _, setup = sav
    ctx = Context(s.ds, setup)
    values = [ctx._new_name("反" * 21 + "_R") for _ in range(15)]
    assert len(set(values)) == 15
    assert all(len(x.encode("utf8")) <= 64 and re.search(r"_R\d*$", x) for x in values)


def test_every_method_builds(survey):
    s, p, setup = survey
    g, y, age = names(p)
    steps = [
        {"method": "descriptives", "targets": [g, age, "S1"]}, {"method": "reliability", "targets": ["S1", "S2"]},
        {"method": "correlation", "targets": ["S1", "S2"], "kind": "spearman"}, {"method": "ttest", "group": g, "targets": ["S1"]},
        {"method": "anova", "group": y, "targets": ["S1", "S2"]}, {"method": "paired", "targets": ["S1", "S2"]},
        {"method": "chisq", "targets": [g, y]}, {"method": "regression", "outcome": "S1", "predictors": ["S2", g, age]},
    ]
    for st in steps:
        out = build(s.ds, setup, [st])
        assert out["steps"][0]["menu"] and out["steps"][0]["read"] and out["steps"][0]["write"]


def test_syntax_shape(survey):
    """In interactive mode, blank lines or missing periods break commands."""
    s, p, setup = survey
    g, y, age = names(p)
    out = build(s.ds, setup, [{"method": "ttest", "group": g, "targets": ["S1"]},
                              {"method": "descriptives", "targets": [age]}], "男女有差别吗？\n\nEXECUTE.")
    for block in out["syntax"].strip().split("\n\n"):
        assert block.endswith("."), block
    assert out["syntax"].splitlines()[0].startswith("* 研究问题")
    assert "\nEXECUTE.\n\n* 第" in out["syntax"]


def evaluate(ds, setup, syntax):
    """Run the generated COMPUTE statements in pandas to verify scoring."""
    df = ds.frame.copy()
    for m in setup["missing"]:
        df.loc[df[m["variable"]] == m["value"], m["variable"]] = float("nan")
    for new, expr in re.findall(r"^COMPUTE (\S+) = (.+?)\.$", syntax, re.M | re.S):
        if m := re.fullmatch(r"(\S+) - (\S+)", expr):
            df[new] = float(m[1]) - df[m[2]]
        else:
            f, k, cols = re.fullmatch(r"(SUM|MEAN)\.(\d+)\((.+)\)", expr, re.S).groups()
            x = df[[c.strip() for c in cols.split(",")]]
            df[new] = x.sum(axis=1).where(x.notna().sum(axis=1) >= int(k)) if f == "SUM" else x.mean(axis=1).where(x.notna().sum(axis=1) >= int(k))
    return df


@pytest.mark.parametrize("score", ["sum", "mean"])
def test_scoring_is_right(survey, score):
    s, p, setup = survey
    setup = copy.deepcopy(setup)
    for sc in setup["scales"]:
        sc["score"] = score
    df = evaluate(s.ds, setup, build(s.ds, setup, [{"method": "correlation", "targets": ["S1", "S2"]}])["syntax"])
    a = setup["scales"][0]
    raw = s.ds.frame[a["items"]].copy()
    for n in a["reverse"]:
        raw[n] = raw[n].map({1: 5, 2: 4, 3: 3, 4: 2, 5: 1})
    want = raw.sum(axis=1, skipna=False) / (1 if score == "sum" else 10)
    assert (df["S1_score"] - want).abs().max() < 1e-9
    assert df["S1_score"].isna().sum() == 3
    assert df["S1_score"].corr(df["S2_score"]) < -0.2  # The simulated data were generated with a negative correlation.


@pytest.mark.parametrize("step,why", [
    ({"method": "ttest", "group": "grade", "targets": ["S1"]}, "4 个取值"),
    ({"method": "anova", "group": "gender", "targets": ["S1"]}, "2 个取值"),
    ({"method": "ttest", "group": "gender", "targets": ["grade"]}, "分类变量"),
    ({"method": "correlation", "targets": ["gender", "S1"]}, "分类变量"),
    ({"method": "correlation", "targets": ["S1", "S1"]}, "至少需要 2 个"),
    ({"method": "regression", "outcome": "S1", "predictors": ["grade"]}, "虚拟变量"),
    ({"method": "regression", "outcome": "S1", "predictors": ["S1"]}, "不能同时"),
    ({"method": "reliability", "targets": ["age"]}, "必须是量表"),
    ({"method": "ttest", "group": "gender", "targets": ["nope"]}, "没有"),
    ({"method": "DELETE FILE"}, "不支持"),
])
def test_wrong_plans_are_refused(sav, step, why):
    s, _, setup = sav
    with pytest.raises(PlanError, match=why):
        build(s.ds, setup, [step])


def test_unconfirmed_missing_code_blocks_scoring_range(sav):
    s, _, setup = sav
    bad = copy.deepcopy(setup)
    bad["scales"][0]["max"] = 4
    with pytest.raises(PlanError, match="超出"):
        build(s.ds, bad, [{"method": "reliability", "targets": ["S1"]}])


def test_quotes_and_newlines_cannot_break_out(sav):
    s, _, setup = sav
    setup = copy.deepcopy(setup)
    setup["scales"][0]["name"] = "焦'虑'.\n\nERASE FILE='x'."
    out = build(s.ds, setup, [{"method": "reliability", "targets": ["S1"]}])["syntax"]
    assert not re.search(r"^\s*ERASE", out, re.M)
    assert "'焦''虑''. ERASE FILE=''x''.'" in out


def test_declared_missing_values_are_kept(sav):
    s, _, setup = sav
    s.ds.var("age").missing_ranges = [(888.0, 888.0)]
    out = build(s.ds, setup, [{"method": "descriptives", "targets": ["age"]}])["syntax"]
    assert "MISSING VALUES age (888, 999)." in out
