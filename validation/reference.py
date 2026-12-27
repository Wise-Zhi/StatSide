"""Recompute results from item numbers and scoring instructions. Each put specifies the expected Chinese OMS coordinates. Calculations do not read XML."""

from itertools import combinations

import numpy as np
import pandas as pd
from scipy import stats

from fixtures import FIELDS, ITEMS, require


def scores(d):
    first = d.loc[:, "Q1":"Q10"].to_numpy(float, copy=True)
    first[:, [2, 6]] = 6 - first[:, [2, 6]]  # Reverse-score Q3 and Q7.
    return first, d.loc[:, "Q11":"Q22"].to_numpy(float)


def alpha(x):
    cov = np.cov(x, rowvar=False, ddof=1)
    k = len(cov)
    return k / (k - 1) * (1 - np.trace(cov) / cov.sum())


def reliability(put, ext, arrays):
    for s, raw in enumerate(arrays, 1):
        x = raw[np.isfinite(raw).all(axis=1)]  # Use the same complete cases for item deletion analysis.
        n, k = x.shape
        y = x.sum(axis=1)
        put("Case Processing Summary", "个案", {"有效|个案数": n, "排除|个案数": len(raw) - n}, s)
        put("Reliability Statistics", "", {"项数": k, "克隆巴赫 Alpha": alpha(x)}, s)
        put("Scale Statistics", "", {
            "平均值": y.mean(), "方差": y.var(ddof=1), "标准 偏差": y.std(ddof=1),
        }, s)
        for i, v in enumerate(x.T):
            key = ITEMS[ext][i if s == 1 else i + 10]
            if s == 1 and i in (2, 6):
                key += "_R"
            rest = y - v
            put("Item Statistics", key, {"平均值": v.mean(), "标准 偏差": v.std(ddof=1), "个案数": n}, s)
            put("Item Total Statistics", key, {
                "删除项后的标度平均值": rest.mean(), "删除项后的标度方差": rest.var(ddof=1),
                "修正后的项与总计相关性": np.corrcoef(v, rest)[0, 1],
                "删除项后的克隆巴赫 Alpha": alpha(np.delete(x, i, axis=1)),
            }, s)


def anova(put, ext, totals, grade):
    factor = FIELDS[ext][1]
    for s, y in enumerate(totals, 1):
        key = f"S{s}_score"
        groups = [y[(grade == i) & np.isfinite(y)] for i in range(1, 5)]
        n = np.array([len(g) for g in groups])
        k, N = len(groups), int(n.sum())
        together = np.concatenate(groups)
        for j, g in enumerate([together, *groups]):
            label = f"{factor}|{factor}={j}" if j else "总计"
            put("Descriptives", f"{key}|{label}", {
                "N": len(g), "平均值": g.mean(), "标准差": g.std(ddof=1),
                "标准误差": stats.sem(g), "最小值": g.min(), "最大值": g.max(),
            })
        levene, p = stats.levene(*groups, center="mean")
        put("Test of Homogeneity of Variance", key + "|基于平均值", {
            "莱文统计": levene, "自由度 1": k - 1, "自由度 2": N - k, "显著性": p,
        })
        f, p = stats.f_oneway(*groups)
        within = sum(((g - g.mean()) ** 2).sum() for g in groups)
        total = ((together - together.mean()) ** 2).sum()
        between = total - within
        put("ANOVA", key + "|组间", {
            "平方和": between, "自由度": k - 1, "均方": between / (k - 1), "F": f, "显著性": p,
        })
        put("ANOVA", key + "|组内", {"平方和": within, "自由度": N - k, "均方": within / (N - k)})
        put("ANOVA", key + "|总计", {"平方和": total, "自由度": N - 1})

        f, p = stats.f_oneway(*groups, equal_var=False)
        w = n / np.array([g.var(ddof=1) for g in groups])
        df = (k**2 - 1) / (3 * np.sum((1 - w / w.sum()) ** 2 / (n - 1)))
        put("Robust Tests of Equality of Means", key + "|韦尔奇", {
            "统计": f, "自由度 1": k - 1, "自由度 2": df, "显著性": p,
        })
        for label, equal in [("图基 HSD", True), ("盖姆斯-豪厄尔", False)]:
            post = stats.tukey_hsd(*groups, equal_var=equal)
            for i, j in combinations(range(k), 2):  # Check only the I < J direction for each pair.
                path = f"{key}|{label}|{factor}={i + 1}|{factor}={j + 1}"
                put("Multiple Comparisons", path, {
                    "平均值差值 (I-J)": post.statistic[i, j], "显著性": post.pvalue[i, j],
                })


def chisq(put, ext, d):
    sex, grade, _ = FIELDS[ext]
    pct = "占 性别 的百分比" if ext == "sav" else "占 1、您的性别 的百分比"
    obs = pd.crosstab(d.gender, d.grade).to_numpy()
    x2, p, df, expected = stats.chi2_contingency(obs, correction=False)
    N = int(obs.sum())
    for i, row in enumerate(obs, 1):
        key = f"{sex}|{sex}={i}"
        for j, count in enumerate(row, 1):
            fields = {"计数": int(count), "期望计数": expected[i - 1, j - 1], pct: 100 * count / row.sum()}
            for label, value in fields.items():
                put("Crosstabulation", f"{key}|{label}|{grade}", {f"{grade}={j}": value})
        put("Crosstabulation", key + "|计数", {"总计": int(row.sum())})
    margins = {f"{grade}|{grade}={i}": int(v) for i, v in enumerate(obs.sum(0), 1)}
    put("Crosstabulation", "总计|计数", {**margins, "总计": N})
    put("Chi Square Tests", "A|皮尔逊卡方", {"值": x2, "自由度": df, "渐进显著性（双侧）": p})
    put("Chi Square Tests", "有效个案数", {"值": N})
    put("Symmetric Measures", "名义到名义|克莱姆 V", {"值": np.sqrt(x2 / (N * (min(obs.shape) - 1)))})


def regression(put, ext, d, a, b):
    gender, _, age = FIELDS[ext]
    z = np.column_stack([a, b, d.gender, d.age.mask(d.age == 999)])
    z = z[np.isfinite(z).all(axis=1)]  # Preserve the original row order for Durbin-Watson.
    y, X = z[:, 0], np.column_stack([np.ones(len(z)), z[:, 1:]])
    n, k = X.shape
    df = n - k
    q, r = np.linalg.qr(X, mode="reduced")
    coef = np.linalg.solve(r, q.T @ y)
    residual = y - X @ coef
    ss, total = residual @ residual, ((y - y.mean()) ** 2).sum()
    mse, r2 = ss / df, 1 - ss / total
    f = (total - ss) / (k - 1) / mse
    put("Model Summary", "1=1", {
        "R": np.sqrt(r2), "R 方": r2, "调整后 R 方": 1 - (1 - r2) * (n - 1) / df,
        "标准估算的错误": np.sqrt(mse), "德宾-沃森": np.sum(np.diff(residual) ** 2) / ss,
    })
    put("ANOVA", "1=1|回归", {
        "平方和": total - ss, "自由度": k - 1, "均方": (total - ss) / (k - 1),
        "F": f, "显著性": stats.f.sf(f, k - 1, df),
    })
    put("ANOVA", "1=1|残差", {"平方和": ss, "自由度": df, "均方": mse})
    put("ANOVA", "1=1|总计", {"平方和": total, "自由度": n - 1})
    put("Residuals Statistics", "残差", {"个案数": n})

    se = np.sqrt(mse * np.sum(np.linalg.inv(r) ** 2, axis=1))
    vif = np.diag(np.linalg.inv(np.corrcoef(X[:, 1:].T)))
    for j, name in enumerate(("(常量)", "S2_score", gender, age)):
        t = coef[j] / se[j]
        lo, hi = stats.t.interval(.95, df, loc=coef[j], scale=se[j])
        row = {
            "未标准化系数|B": coef[j], "未标准化系数|标准错误": se[j],
            "t": t, "显著性": 2 * stats.t.sf(abs(t), df),
            "B 的 95.0% 置信区间|下限": lo, "B 的 95.0% 置信区间|上限": hi,
        }
        if j:
            row.update({
                "标准化系数|Beta": coef[j] * X[:, j].std() / y.std(),
                "共线性统计|VIF": vif[j - 1], "共线性统计|容差": 1 / vif[j - 1],
            })
        put("Coefficients", f"1=1|{name}", row)


def paired(put, a, b):
    keep = np.isfinite(a) & np.isfinite(b)
    a, b = a[keep], b[keep]
    delta = a - b
    key = "配对 1|焦虑总分 - 社会支持总分"
    for j, y in enumerate((a, b), 1):
        put("Paired Samples Statistics", f"配对 1|S{j}_score", {
            "N": len(y), "平均值": y.mean(), "标准差": y.std(ddof=1),
        })
    t, p = stats.ttest_rel(a, b)
    put("Paired Samples Test", key, {
        "配对差值|平均值": delta.mean(), "配对差值|标准差": delta.std(ddof=1),
        "t": t, "自由度": len(delta) - 1, "显著性 （双尾）": p,
    })
    put("Paired Samples Effect Sizes", key + "|Cohen d", {"点估算": delta.mean() / delta.std(ddof=1)})


def calculate(ext, d):
    """Collect independently computed values by method. Keep integers as integers for exact comparison."""
    arrays = scores(d)
    totals = [x.sum(axis=1) for x in arrays]  # If any item is missing, the total score is missing too.
    values = {}

    def put(table, prefix, fields, occurrence=1):
        for field, value in fields.items():
            path = "|".join(filter(None, (prefix, field)))
            key = table, occurrence, path
            require(key not in cells, f"重复的预期坐标 {key}")
            cells[key] = value

    for method, calc, args in [
        ("reliability", reliability, (ext, arrays)),
        ("anova", anova, (ext, totals, d.grade.to_numpy())),
        ("chisq", chisq, (ext, d)),
        ("regression", regression, (ext, d, *totals)),
        ("paired", paired, totals),
    ]:
        cells = {}
        calc(put, *args)
        values[method] = cells
    return values
