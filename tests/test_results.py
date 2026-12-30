"""spss27/ contains actual SPSS 27 output for simulated survey data with file paths removed. Compute expected values independently from the raw data."""

import re
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy import special

from conftest import opened
from statside import plan, results

REAL = Path(__file__).with_name("spss27")


def set_number(cell, value):
    """Keep native and Viewer values consistent on an in-memory copy of the recording."""
    digits = len(cell.get("text").partition(".")[2])
    cell.set("number", str(float(value)))
    cell.set("text", f"{value:.{digits}f}")


def reject_levene(node, p=.01):
    """Give the first Levene test the requested probability with its actual degrees of freedom."""
    def metric(label):
        return node.find(f".//{{*}}category[@text='{label}']/{{*}}cell")

    if metric("莱文统计") is None:
        statistic, d1, d2 = metric("F"), 1, float(metric("自由度").get("number"))
    else:
        statistic = metric("莱文统计")
        d1, d2 = (float(metric(f"自由度 {j}").get("number")) for j in (1, 2))
    set_number(statistic, special.fdtri(d1, d2, 1 - p))
    set_number(metric("显著性"), p)


def unequal_t_xml(xml):
    root = ET.fromstring(xml)
    reject_levene(root.find(".//{*}pivotTable[@subType='Independent Samples Test']"), .001)
    return ET.tostring(root, encoding="unicode")


@lru_cache(maxsize=64)
def _adjusted_p(distance, se, df):
    from scipy.stats import studentized_range

    return studentized_range.sf(np.sqrt(2) * distance / se, 4, df)


def significant_anova(root, column="S2_score", *, welch=False):
    """Translate the four samples in memory, keeping recorded Ns, SDs and pairwise SEs.

    These means give a single significant comparison in the selected procedure.
    S1 uses Games-Howell (3 > 1). S2 tests the opposite direction (1 > 3).
    """
    def outcome(kind):
        pivot = root.find(f".//{{*}}pivotTable[@subType='{kind}']")
        return pivot.find(f"./{{*}}dimension/{{*}}category[@varName='{column}']")

    def cells(node):
        return list(node.iter(results.NS + "cell"))

    def replace(node, values):
        for cell, value in zip(cells(node), values, strict=True):
            if value is not None:
                set_number(cell, value)

    if welch:
        reject_levene(outcome("Test of Homogeneity of Variance"))
    if column == "S1_score":
        means = np.array([27.18, 30.046, 30.575, 27.207])
    elif welch:
        means = np.array([58.586, 56.825, 53.075, 54.42])
    else:
        means = np.array([58.57, 56.82, 53.093, 54.43])
    axis = outcome("Descriptives").find("{*}dimension")
    groups = axis.findall("{*}group/{*}category")
    total = axis.find("{*}category[@text='总计']")
    n, original, sd, _, lower, upper, low, high = np.array(
        [[float(c.get("number")) for c in cells(row)] for row in groups]).T
    delta = means - original
    for i, row in enumerate(groups):
        replace(row, [None, means[i], None, None, lower[i] + delta[i], upper[i] + delta[i],
                      low[i] + delta[i], high[i] + delta[i]])

    grand = np.average(means, weights=n)
    within = np.sum((n - 1) * sd**2)
    between = np.sum(n * (means - grand)**2)
    total_sd = np.sqrt((between + within) / (n.sum() - 1))
    se = total_sd / np.sqrt(n.sum())
    width = special.stdtrit(n.sum() - 1, .975) * se
    replace(total, [None, grand, total_sd, se, grand - width, grand + width,
                    min(low + delta), max(high + delta)])

    d2 = n.sum() - 4
    f = (between / 3) / (within / d2)
    replace(outcome("ANOVA"), [between, 3, between / 3, f, special.fdtrc(3, d2, f),
                                within, d2, within / d2, between + within, n.sum() - 1])
    variance = sd**2 / n
    weights = 1 / variance
    weighted = np.average(means, weights=weights)
    df = 5 / np.sum((1 - weights / weights.sum())**2 / (n - 1))
    robust = np.sum(weights * (means - weighted)**2) / (3 + 4 / df)
    replace(outcome("Robust Tests of Equality of Means"), [robust, 3, df, special.fdtrc(3, df, robust)])

    # Translation leaves every interval width unchanged. Recompute both directions of each pair.
    for method in outcome("Multiple Comparisons").find("{*}dimension"):
        for first in method.findall("{*}dimension/{*}category"):
            i = int(first.get("number")) - 1
            for second in first.findall("{*}dimension/{*}category"):
                j = int(second.get("number")) - 1
                old, error, _, lo, hi = (float(c.get("number")) for c in cells(second))
                diff = means[i] - means[j]
                pair_df = d2
                if "豪厄尔" in method.get("text"):
                    v = variance[[i, j]]
                    pair_df = v.sum()**2 / np.sum(v**2 / (n[[i, j]] - 1))
                p = _adjusted_p(abs(diff), error, pair_df)
                replace(second, [diff, None, p, lo + diff - old, hi + diff - old])

    # An unrequested homogeneous-subsets table would still describe the original sample.
    for parent in root.iter():
        for subset in parent.findall(f"./{{*}}pivotTable[@subType='Homogeneous Subsets'][@varName='{column}']"):
            parent.remove(subset)


@pytest.fixture(scope="module", params=[".sav", ".xlsx"])
def case(request):
    s, p, setup = opened(request.param)
    find = lambda w: next(v["name"] for v in p["variables"] if w in v["label"])
    ctx = plan.Context(s.ds, setup)
    score = {}
    for k in ("S1", "S2"):
        x = ctx.scales[k]
        items = [(x["hi"] + x["lo"] - ctx.valid(n)) if n in x["reverse"] else ctx.valid(n) for n in x["items"]]
        score[k + "_items"] = pd.concat(items, axis=1).dropna()
        score[k] = score[k + "_items"].sum(axis=1)
    for w, n in (("sex", "性别"), ("grade", "年级"), ("age", "年龄")):
        score[w] = ctx.valid(find(n))
    score["sex_names"] = ctx.ref(find("性别")).level_names
    names = {"sex": find("性别"), "grade": find("年级"), "age": find("年龄")}

    def read(file, step, change=lambda t: t):
        xml = change((REAL / f"{request.param[1:]}_{file}.xml").read_text(encoding="utf-8"))
        out = results.read(xml.encode(), plan.build(s.ds, setup, [step])["specs"])
        assert out["problems"] == []
        return out
    return read, score, names


def one(out):
    (step,) = out["steps"]
    assert step["lines"], step["verdict"]
    return "\n".join(step["lines"])


def said(text, pattern):
    m = re.search(pattern, text)
    assert m, (pattern, text)
    return [float(x.replace("−", "-")) for x in m.groups()]


def groups(y, g):
    y = y.dropna()
    g = g.reindex(y.index)
    return [y[g == k] for k in sorted(g.dropna().unique())]


def near(got, want, d=2):
    assert abs(got - want) <= 0.5 * 10**-d + 1e-9, (got, want)


def test_reliability(case):
    read, d, _ = case
    text = one(read("reliability", {"method": "reliability", "targets": ["S1", "S2"]}))
    for k, got in zip(("S1", "S2"), re.findall(r"α = (\.\d+)", text), strict=True):
        x = d[k + "_items"]
        n = x.shape[1]
        near(float(got), n / (n - 1) * (1 - x.var().sum() / x.sum(axis=1).var()))


def test_correlation(case):
    read, d, _ = case
    df, r = said(one(read("correlation", {"method": "correlation", "targets": ["S1", "S2"]})), r"r\((\d+)\) = (−?\.\d+)")
    near(r, d["S1"].corr(d["S2"]))
    assert df == len(d["S1"].index.intersection(d["S2"].index)) - 2
    _, r = said(one(read("correlationspearman", {"method": "correlation", "targets": ["S1", "S2"], "kind": "spearman"})), r"rs\((\d+)\) = (−?\.\d+)")
    both = d["S1"].index.intersection(d["S2"].index)
    near(r, d["S1"][both].rank().corr(d["S2"][both].rank()))


@pytest.mark.parametrize("language", ["zh", "en"])
def test_pairwise_correlation_and_description_have_distinct_sample_sizes(case, language):
    from statside import lang, tools
    old = lang.now
    try:
        lang.use(language)
        read, d, _ = case
        step = read("correlation", {"method": "correlation", "targets": ["S1", "S2"]})["steps"][0]
        note = step["table"]["note"]
        assert lang.L("相关系数的有效配对数 n = 323", "The correlation uses n = 323 valid pairs.") in note
        assert lang.L("M 和 SD 按各变量的有效数据计算，依表中顺序为 323、326 份", "M and SD use 323 and 326 valid observations, respectively") in note
        assert tools.people(step) == {lang.L("全部", "all"): 323}
    finally:
        lang.use(old)


def t_equal(a, b):
    sp = ((len(a) - 1) * a.var() + (len(b) - 1) * b.var()) / (len(a) + len(b) - 2)
    return (a.mean() - b.mean()) / np.sqrt(sp * (1 / len(a) + 1 / len(b))), (a.mean() - b.mean()) / np.sqrt(sp)


def test_ttest(case):
    read, d, n = case
    first, second = d["sex_names"]
    step = {"method": "ttest", "group": n["sex"], "targets": ["S1"]}
    out = read("ttest", step)
    text = one(out)
    a, b = groups(d["S1"], d["sex"])
    t, size = t_equal(a, b)
    near(said(text, r"t\(321\) = (−?[\d.]+)")[0], t)
    near(said(text, r"d = (−?[\d.]+)")[0], size)
    near(said(text, rf"^{first}（M = ([\d.]+)")[0], a.mean())
    near(said(text, rf"与{second}（M = ([\d.]+)")[0], b.mean())
    assert "p = .155" in text and "不显著" in text and "第一行" in out["steps"][0]["notes"][0]


def test_ttest_uses_second_row_when_variances_differ(case):
    read, d, n = case
    out = read("ttest", {"method": "ttest", "group": n["sex"], "targets": ["S1"]}, unequal_t_xml)
    a, b = groups(d["S1"], d["sex"])
    va, vb = a.var() / len(a), b.var() / len(b)
    df, t = said(one(out), r"t\(([\d.]+)\) = (−?[\d.]+)")
    near(t, (a.mean() - b.mean()) / np.sqrt(va + vb))
    near(df, (va + vb) ** 2 / (va**2 / (len(a) - 1) + vb**2 / (len(b) - 1)))
    assert "第二行" in out["steps"][0]["notes"][0]


def test_paired(case):
    read, d, _ = case
    both = d["S1"].index.intersection(d["S2"].index)
    x = d["S1"][both] - d["S2"][both]
    text = one(read("paired", {"method": "paired", "targets": ["S1", "S2"]}))
    df, t = said(text, r"t\((\d+)\) = (−?[\d.]+)")
    near(t, x.mean() / (x.std() / np.sqrt(len(x))))
    near(said(text, r"d = (−?[\d.]+)")[0], x.mean() / x.std())
    assert df == len(x) - 1 and "社会支持总分更高" in text


def test_anova(case):
    read, d, n = case
    out = read("anova", {"method": "anova", "group": n["grade"], "targets": ["S1", "S2"]})
    for key, line in zip(("S1", "S2"), out["steps"][0]["lines"], strict=True):
        g = groups(d[key], d["grade"])
        N, k, gm = sum(map(len, g)), len(g), d[key].mean()
        between = sum(len(x) * (x.mean() - gm) ** 2 for x in g) / (k - 1)
        within = sum((len(x) - 1) * x.var() for x in g) / (N - k)
        d1, d2, f = said(line, r"F\((\d+), (\d+)\) = ([\d.]+)")
        assert (d1, d2) == (k - 1, N - k)
        near(f, between / within)
        for got, x in zip(re.findall(r"M = ([\d.]+)", line), g, strict=True):
            near(float(got), x.mean())
    assert "事后比较" not in "".join(out["steps"][0]["lines"])


def test_chisq(case):
    read, d, n = case
    text = one(read("chisq", {"method": "chisq", "targets": [n["sex"], n["grade"]]}))
    o = pd.crosstab(d["sex"], d["grade"]).values
    e = o.sum(1, keepdims=True) * o.sum(0, keepdims=True) / o.sum()
    x2 = ((o - e) ** 2 / e).sum()
    df, N, got, v = said(text, r"χ²\((\d+), N = (\d+)\) = ([\d.]+).*V = (\.\d+)")
    assert (df, N) == (3, o.sum())
    near(got, x2)
    near(v, np.sqrt(x2 / o.sum()))


def test_regression(case):
    read, d, n = case
    out = read("regression", {"method": "regression", "outcome": "S1", "predictors": ["S2", n["sex"], n["age"]]})
    z = pd.concat([d["S1"], d["S2"], d["sex"], d["age"]], axis=1).dropna()
    z = ((z - z.mean()) / z.std()).values
    beta = np.linalg.lstsq(z[:, 1:], z[:, 0], rcond=None)[0]
    lines = out["steps"][0]["lines"]
    r2, N = 1 - ((z[:, 0] - z[:, 1:] @ beta) ** 2).sum() / (z[:, 0] ** 2).sum(), len(z)
    f, adj = said(lines[0], r"= ([\d.]+)，p < .001，调整后 R² = (\.\d+)")
    near(f, r2 / 3 / ((1 - r2) / (N - 4)))
    near(adj, 1 - (1 - r2) * (N - 1) / (N - 4))
    for line, b in zip(lines[1:], beta, strict=True):
        near(said(line, r"β = (−?\.\d+)")[0], b)


def test_descriptives(case):
    read, d, n = case
    text = one(read("descriptives", {"method": "descriptives", "targets": [n["sex"], n["age"], "S1"]}))
    assert f"{d['sex_names'][0]} {int((d['sex'] == d['sex'].min()).sum())} 人" in text
    m, sd, count = said(text, r"年龄：M = ([\d.]+)，SD = ([\d.]+)，n = (\d+)")
    near(m, d["age"].mean())
    near(sd, d["age"].std())
    assert count == len(d["age"].dropna())


def test_active_split_is_reported(case):
    read, _, n = case
    split = lambda x: re.sub(r'(<category text="拆分文件"><cell text=")[^"]*', r"\1性别", x)
    out = read("ttest", {"method": "ttest", "group": n["sex"], "targets": ["S1"]}, split)
    assert "拆分文件：性别" in out["settings"][0]


def test_unreadable_output_never_invents_numbers(case):
    read, _, n = case
    out = read("ttest", {"method": "ttest", "group": n["sex"], "targets": ["S1"]}, lambda x: x.replace("Independent Samples Test", "Other"))
    assert out["steps"][0]["lines"] == [] and "没能自动读懂" in out["steps"][0]["verdict"]


# ---------- Three-line tables with expected values extracted independently from XML ----------

def raw(file, ext, table, *path, nth=0, root=None):
    """Locate a cell by exact text. Each path element must match an ancestor's text, varName, or varName=number."""
    if root is None:
        root = ET.fromstring((REAL / f"{ext[1:]}_{file}.xml").read_text(encoding="utf-8"))
    found = []

    def walk(e, above):
        me = {e.get("text"), e.get("varName"), f"{e.get('varName')}={e.get('number')}"} if e.get("text") else set()
        if e.tag.endswith("}cell"):
            if e.get("number") and set(path) <= above:
                found.append(float(e.get("number")))
            return
        for c in e:
            walk(c, above | me)

    for t in root.iter():
        if t.tag.endswith("}pivotTable") and t.get("subType") == table:
            walk(t, set())
    return found[nth]


def same(cell, want, d=2):
    text = cell.rstrip("*").replace("−", "-")
    assert len(text.partition(".")[2]) == d, cell
    near(float(text), want, d)


STEPS = {
    "descriptives": lambda n: {"method": "descriptives", "targets": [n["sex"], n["age"], "S1"]},
    "reliability": lambda n: {"method": "reliability", "targets": ["S1", "S2"]},
    "correlation": lambda n: {"method": "correlation", "targets": ["S1", "S2", n["age"]]},
    "correlationspearman": lambda n: {"method": "correlation", "targets": ["S1", "S2"], "kind": "spearman"},
    "ttest": lambda n: {"method": "ttest", "group": n["sex"], "targets": ["S1"]},
    "paired": lambda n: {"method": "paired", "targets": ["S1", "S2"]},
    "anova": lambda n: {"method": "anova", "group": n["grade"], "targets": ["S1", "S2"]},
    "chisq": lambda n: {"method": "chisq", "targets": [n["sex"], n["grade"]]},
    "regression": lambda n: {"method": "regression", "outcome": "S1", "predictors": ["S2", n["sex"], n["age"]]},
}


@pytest.fixture(params=[".sav", ".xlsx"])
def table(request, case_for):
    read, n = case_for(request.param)
    return lambda file, change=lambda x: x: (read(file, STEPS[file](n), change)["steps"][0]["table"], request.param, n)


@pytest.fixture(scope="module")
def case_for():
    made = {}

    def get(ext):
        if ext not in made:
            s, p, setup = opened(ext)
            n = {k: next(v["name"] for v in p["variables"] if w in v["label"]) for k, w in (("sex", "性别"), ("grade", "年级"), ("age", "年龄"))}

            def read(file, step, change):
                xml = change((REAL / f"{ext[1:]}_{file}.xml").read_text(encoding="utf-8"))
                return results.read(xml.encode(), plan.build(s.ds, setup, [step])["specs"])
            made[ext] = read, n
        return made[ext]
    return get


@pytest.mark.parametrize("file", STEPS)
def test_every_table_number_is_in_the_spss_output(table, file):
    t, ext, _ = table(file)
    assert t["title"] and all(len(r) == len(t["head"]) for r in t["rows"])
    source = [float(x) for x in re.findall(r'<cell[^>]* number="([^"]+)"', (REAL / f"{ext[1:]}_{file}.xml").read_text(encoding="utf-8"))]
    for cell in (c for r in t["rows"] for c in r[1:]):
        for x in re.findall(r"−?\d*\.?\d+", cell.replace("<.001", "")):
            d = len(x.partition(".")[2])
            assert any(abs(float(x.replace("−", "-")) - v) <= 0.5 * 10**-d + 1e-9 for v in source), (cell, file)
    assert not any(re.match(r"\d+、", c) or "您的" in c for c in [t["title"], *t["head"], *(r[0] for r in t["rows"])])


def test_descriptives_table(table):
    t, ext, n = table("descriptives")
    assert t["head"] == ["变量", "类别", "n", "%", "M", "SD"]
    first, second, age, score = t["rows"]
    assert first[:2] == ["性别", {".sav": "男", ".xlsx": "女"}[ext]] and second[0] == ""
    same(first[3], raw("descriptives", ext, "Frequencies", f"{n['sex']}=1", "有效百分比"), 1)
    assert int(first[2]) == raw("descriptives", ext, "Frequencies", f"{n['sex']}=1", "频率")
    same(age[4], raw("descriptives", ext, "Descriptive Statistics", n["age"], "均值"))
    same(score[5], raw("descriptives", ext, "Descriptive Statistics", "S1_score", "标准 偏差"))


def test_reliability_table(table):
    t, ext, _ = table("reliability")
    for i, row in enumerate(t["rows"]):
        assert int(row[1]) == raw("reliability", ext, "Reliability Statistics", "项数", nth=i)
        assert int(row[2]) == raw("reliability", ext, "Case Processing Summary", "有效", "个案数", nth=i)
        same(row[3], raw("reliability", ext, "Reliability Statistics", "克隆巴赫 Alpha", nth=i))


def test_correlation_tables(table):
    from statside import tools
    t, ext, n = table("correlation")
    assert t["head"] == ["变量", "M", "SD", "1", "2", "3"]
    a, b, c = t["rows"]
    same(b[1], raw("correlation", ext, "Descriptive Statistics", "S2_score", "平均值"))
    same(b[3], raw("correlation", ext, "Correlations", "S1_score", "S2_score", "皮尔逊相关性"))
    assert b[3].endswith("4***") and c[3].endswith("6**") and not c[4].endswith("*")
    assert (a[3], b[4], c[5], a[4], a[5], b[5]) == ("—", "—", "—", "", "", "")
    assert "n = 319–323" in t["note"] and "** p < .01，*** p < .001" in t["note"] and "，* p" not in t["note"]
    counts = tools.people({"table": t, "lines": []})
    assert len(counts) == 3 and "全部" not in counts and sorted(counts.values()) == [319, 322, 323]
    assert tools.people({"table": {"head": [], "rows": [], "note": "各对 n = 319–323。"}, "lines": []}) == {}
    t, ext, _ = table("correlationspearman")
    assert t["head"] == ["变量", "1", "2"] and "Spearman" in t["note"] and "n = 323" in t["note"]
    same(t["rows"][1][1], raw("correlationspearman", ext, "Correlations", "S1_score", "S2_score", "相关系数"))


def test_ttest_table(table):
    t, ext, n = table("ttest")
    assert t["head"] == ["变量", "性别", "n", "M", "SD", "t", "df", "p", "Cohen's d"]
    a, b = t["rows"]
    for i, r in enumerate((a, b), 1):
        assert int(r[2]) == raw("ttest", ext, "Group Statistics", f"{n['sex']}={i}", nth=0)
        same(r[3], raw("ttest", ext, "Group Statistics", f"{n['sex']}={i}", "平均值"))
    assert (a[6], a[7], b[5:]) == ("321", ".155", [""] * 4)
    t, _, _ = table("ttest", unequal_t_xml)
    assert t["rows"][0][6] != "321" and "焦虑总分方差不齐" in t["note"]


def test_ttest_blocks_a_fabricated_levene_p_even_with_matching_text(table):
    def corrupt(xml):
        original = 'number="0.19812249343573" text=".198"'
        assert xml.count(original) == 1
        return xml.replace(original, 'number="0.001" text=".001"')

    assert table("ttest", corrupt)[0] is None


def test_paired_table(table):
    t, ext, _ = table("paired")
    assert t["rows"][0][1:] == ["323", "28.96", "7.49", "−31.00***", "322", "<.001", "−1.73"]
    same(t["rows"][1][2], raw("paired", ext, "Paired Samples Statistics", "S2_score", "平均值"))
    assert t["note"] == "*** p < .001。"


def test_anova_table(table):
    t, ext, n = table("anova")
    assert t["head"] == ["变量", "年级", "n", "M", "SD", "F", "df", "p"] and t["note"] == ""
    assert [r[0] for r in t["rows"]] == ["焦虑总分", "", "", "", "社会支持总分", "", "", ""]
    for i, r in enumerate(t["rows"]):
        y, g = ("S1_score", "S2_score")[i // 4], f"{n['grade']}={i % 4 + 1}"
        same(r[3], raw("anova", ext, "Descriptives", y, g, "平均值"))
        same(r[4], raw("anova", ext, "Descriptives", y, g, "标准差"))
    same(t["rows"][4][5], raw("anova", ext, "ANOVA", "S2_score", "组间", "F"))
    assert t["rows"][4][6] == "3, 322"


def test_anova_table_marks_welch_and_posthoc(table):
    """Give the first dependent variable unequal variances and a significant result. Leave the second unchanged."""
    def unequal(xml):
        root = ET.fromstring(xml)
        reject_levene(root.find(".//{*}pivotTable[@subType='Test of Homogeneity of Variance']"))
        return ET.tostring(root, encoding="unicode")

    # Selecting Welch alone must still report the exact statistic from the recording.
    recorded, ext, _ = table("anova", unequal)
    same(recorded["rows"][0][5], raw("anova", ext, "Robust Tests of Equality of Means", "S1_score", "统计"))
    assert recorded["rows"][0][6:8] == ["3, 163.55", ".529"]

    source = ET.parse(REAL / f"{ext[1:]}_anova.xml").getroot()
    significant_anova(source, "S1_score", welch=True)
    t, _, _ = table("anova", lambda _: ET.tostring(source, encoding="unicode"))
    row = t["rows"][0]
    same(row[5], raw("anova", ext, "Robust Tests of Equality of Means", "S1_score", "统计", root=source))
    assert row[5:8] == ["4.53**", "3, 163.55", ".004"]
    assert row[8] == "③>①" and row[1] == "① 大一"
    assert t["rows"][4][5] == "1.28" and t["rows"][4][8] == ""
    assert "焦虑总分方差不齐，F 为 Welch F。" in t["note"] and "Games-Howell" in t["note"] and "Tukey" not in t["note"]


def test_anova_blocks_fabricated_welch_and_pairwise_significance(table):
    def corrupt(x):
        for old, new in (("0.60957679405369", "0.01"), ("0.52925596315974", "0.004")):
            assert x.count(f'number="{old}"') == 1
            x = x.replace(f'number="{old}"', f'number="{new}"')
        # Games-Howell comparison of groups 1 and 3
        head, post = x.split('subType="Multiple Comparisons"', 1)
        root = ET.fromstring(x)
        ns = "{http://www.ibm.com/software/analytics/spss/xml/oms}"
        games = next(g for t in root.iter(ns + "pivotTable") if t.get("subType") == "Multiple Comparisons"
                     for g in t.iter() if "豪厄尔" in (g.get("text") or "") and len(g))
        cells = [c for c in games.iter(ns + "category") if c.get("text") == "显著性"]
        value = cells[1][0].get("number")
        assert post.count(f'number="{value}"') == 2
        return head + 'subType="Multiple Comparisons"' + post.replace(f'number="{value}"', 'number="0.02"')
    assert table("anova", corrupt)[0] is None


def test_crosstab(table):
    t, ext, n = table("chisq")
    assert t["head"] == ["性别", "大一", "大二", "大三", "大四", "合计"]
    for i, r in enumerate(t["rows"][:2], 1):
        for j, cell in enumerate(r[1:5], 1):
            at = f"{n['sex']}={i}", f"{n['grade']}={j}"
            assert cell == f"{raw('chisq', ext, 'Crosstabulation', *at, '计数'):.0f}（{raw('chisq', ext, 'Crosstabulation', *at, nth=2):.1f}%）"
    assert t["rows"][2] == ["合计", "90", "101", "77", "58", "326"] and [r[5] for r in t["rows"][:2]] in (["151", "175"], ["175", "151"])
    assert "χ²(3, N = 326) = 1.66，p = .645，Cramér's V = .07" in t["note"]


def test_regression_table(table):
    t, ext, n = table("regression")
    assert t["head"] == ["变量", "B", "SE", "β", "t", "p", "VIF"]
    for r, key in zip(t["rows"], ("(常量)", "S2_score", n["sex"], n["age"]), strict=True):
        get = lambda what: raw("regression", ext, "Coefficients", key, what)
        same(r[1], get("B"), 3)
        same(r[2], get("标准错误"), 3)
        same(r[4], get("t"))
        if key != "(常量)":
            same(r[3], get("Beta"))
            same(r[6], get("VIF"))
    assert t["rows"][0][3] == t["rows"][0][6] == ""
    assert t["rows"][1][4].endswith("***") and t["rows"][3][4].endswith("9*") and t["rows"][2][4][-1] != "*"
    assert "因变量为焦虑总分" in t["note"] and ("男 = 1，女 = 2" in t["note"] or "女 = 1，男 = 2" in t["note"])


def test_text_groups_are_matched_by_their_text():
    """SPSS labels string groups with their original text when there are no numeric codes."""
    xml = (REAL / "sav_chisq.xml").read_text(encoding="utf-8")
    for code, name in ((1, "男"), (2, "女")):
        xml = re.sub(rf'number="{code}" text="{name}" varName="gender"|text="{name}" varName="gender" number="{code}"', f'string="{name}  " text="{name}" varName="gender"', xml)
        xml = re.sub(rf'(<category )([^>]*varName="gender"[^>]*)>', lambda m: m[1] + re.sub(rf'number="{code}(\.0)?"', f'string="{name}  "', m[2]) + ">", xml)
    assert xml.count('string="男  "') >= 1
    sex = plan.Ref("gender", "性别", "gender", False, ["女", "男"], ["女", "男"], is_string=True, column_used="gender")
    grade = plan.Ref("grade", "年级", "grade", False, [1.0, 2.0, 3.0, 4.0], ["大一", "大二", "大三", "大四"], column_used="grade")
    t = results.read(xml.encode(), [{"method": "chisq", "refs": [sex, grade], "kind": None, "commands": 1}])["steps"][0]["table"]
    assert [(r[0], r[5]) for r in t["rows"]] == [("女", "175"), ("男", "151"), ("合计", "326")]


def test_missing_table_does_not_lose_the_result(table):
    t, _, _ = table("chisq", lambda x: x.replace('subType="Crosstabulation"', 'subType="Other"'))
    assert t is None


def test_titles_keep_numbers_that_are_part_of_the_name():
    assert [results._title(x) for x in ("1、您的性别", "3. 年龄", "3.5 分制成绩", "2024 年收入", "5、")] == ["性别", "年龄", "3.5 分制成绩", "2024 年收入", "5、"]


def test_group_removed_by_the_users_filter_is_zero():
    """Actual SPSS 27 output omits the row for a group filtered out entirely."""
    from statside.plan import Ref
    major = Ref("major", "专业", "major", False, ["中文", "历史"], ["中文", "历史"], True, column_used="major")
    xml = (REAL / "filtered_descriptives.xml").read_bytes()
    line = results.read(xml, [{"method": "descriptives", "refs": [major], "kind": None, "commands": 1}])["steps"][0]["lines"]
    assert line == ["专业：中文 58 人（100.0%），历史 0 人（0.0%）"]


def test_english_output_reads_the_same():
    """Results parsed from English output on the same SPSS 27 installation must match the Chinese results character for character."""
    s, p, setup = opened(".sav")
    steps = [{"method": "descriptives", "targets": ["gender", "age", "S1"]}, {"method": "reliability", "targets": ["S1", "S2"]},
             {"method": "correlation", "targets": ["S1", "S2", "age"]}, {"method": "correlation", "targets": ["S1", "S2"], "kind": "spearman"},
             {"method": "ttest", "group": "gender", "targets": ["S1", "S2"]}]
    out = results.read((REAL / "english_1.xml").read_bytes(), plan.build(s.ds, setup, steps)["specs"])
    zh = results.read((REAL / "sav_descriptives.xml").read_bytes(), plan.build(s.ds, setup, steps[:1])["specs"])
    assert out["steps"][0]["lines"] == zh["steps"][0]["lines"]
    assert all(x["lines"] and x["table"] for x in out["steps"])
    more = [{"method": "anova", "group": "grade", "targets": ["S1", "S2"]}, {"method": "paired", "targets": ["S1", "S2"]},
            {"method": "chisq", "targets": ["gender", "grade"]}, {"method": "regression", "outcome": "S1", "predictors": ["S2", "gender", "age"]}]
    out = results.read((REAL / "english_2.xml").read_bytes(), plan.build(s.ds, setup, more)["specs"])
    assert all(x["lines"] and x["table"] for x in out["steps"])
    assert out["steps"][2]["lines"] == ["性别与年级的关联不显著，χ²(3, N = 326) = 1.66，p = .645，Cramér's V = .07。"]
