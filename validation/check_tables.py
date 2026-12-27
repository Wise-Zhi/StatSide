"""Rebuild Chinese table bodies using only this run's independent calculations and fixed display rules. Do not call product formatting functions."""

from itertools import zip_longest


def fmt(x, digits=2, bare=False):
    text = f"{abs(x):.{digits}f}"
    if bare and text.startswith("0."):
        text = text[1:]
    return ("−" if x < 0 and float(text) else "") + text


def stars(p):
    return "*" * sum(p < c for c in (.05, .01, .001))


def pcell(p):
    return "<.001" if p < .001 else fmt(p, 3, True)


def expected_rows(ext, values):
    def row(method, table, prefix="", occurrence=1):
        cells = values[f"{ext}_{method}"]
        return lambda field: cells[table, occurrence, prefix + field]

    sex, grade, age = ("gender", "grade", "age") if ext == "sav" else ("Q1", "Q2", "Q3")
    reliability, anova, paired, regression, chisq = [], [], [], [], []
    pair = "配对 1|焦虑总分 - 社会支持总分|"
    test = row("paired", "Paired Samples Test", pair)
    effect = row("paired", "Paired Samples Effect Sizes", pair + "Cohen d|")
    for s, label in enumerate(["焦虑", "社会支持"], 1):
        rel = row("reliability", "Reliability Statistics", occurrence=s)
        case = row("reliability", "Case Processing Summary", "个案|有效|", s)
        reliability.append([label, fmt(rel("项数"), 0), fmt(case("个案数"), 0),
                            fmt(rel("克隆巴赫 Alpha"), 2, True)])

        score = f"S{s}_score|"
        an = row("anova", "ANOVA", score)
        p = an("组间|显著性")
        df = f'{an("组间|自由度"):.0f}, {an("组内|自由度"):.0f}'
        for j, year in enumerate(["大一", "大二", "大三", "大四"], 1):
            group = row("anova", "Descriptives", f"{score}{grade}|{grade}={j}|")
            tail = [fmt(an("组间|F")) + stars(p), df, pcell(p)] if j == 1 else [""] * 3
            anova.append([label + "总分" if j == 1 else "", year, fmt(group("N"), 0),
                          fmt(group("平均值")), fmt(group("标准差")), *tail])

        desc = row("paired", "Paired Samples Statistics", "配对 1|" + score)
        p = test("显著性 （双尾）")
        tail = [fmt(test("t")) + stars(p), fmt(test("自由度"), 0), pcell(p), fmt(effect("点估算"))]
        paired.append([label + "总分", fmt(desc("N"), 0), fmt(desc("平均值")), fmt(desc("标准差")),
                       *(tail if s == 1 else [""] * 4)])

    terms = [("(常量)", "（常量）"), ("S2_score", "社会支持总分"), (sex, "性别"), (age, "年龄")]
    for j, (key, label) in enumerate(terms):
        coef = row("regression", "Coefficients", f"1=1|{key}|")
        p = coef("显著性")
        regression.append([label, fmt(coef("未标准化系数|B"), 3), fmt(coef("未标准化系数|标准错误"), 3),
                           fmt(coef("标准化系数|Beta"), 2, True) if j else "", fmt(coef("t")) + stars(p),
                           pcell(p), fmt(coef("共线性统计|VIF")) if j else ""])

    names = ["男", "女"] if ext == "sav" else ["女", "男"]
    pct = "占 性别 的百分比" if ext == "sav" else "占 1、您的性别 的百分比"
    for i, name in enumerate(names, 1):
        ct = row("chisq", "Crosstabulation", f"{sex}|{sex}={i}|")
        cells = [name]
        for j in range(1, 5):
            suffix = f"|{grade}|{grade}={j}"
            cells.append(fmt(ct("计数" + suffix), 0) + "（" + fmt(ct(pct + suffix), 1) + "%）")
        chisq.append([*cells, fmt(ct("计数|总计"), 0)])
    total = row("chisq", "Crosstabulation", "总计|计数|")
    margins = [fmt(total(f"{grade}|{grade}={j}"), 0) for j in range(1, 5)]
    chisq.append(["合计", *margins, fmt(total("总计"), 0)])
    return dict(reliability=reliability, anova=anova, paired=paired, regression=regression, chisq=chisq)


def check(values, rendered):
    checks = []
    for ext in ("sav", "xlsx"):
        for method, expected in expected_rows(ext, values).items():
            name = f"{ext}_{method}"
            got = (rendered[name]["table"] or {}).get("rows", [])
            for i, (left, right) in enumerate(zip_longest(expected, got), 1):
                checks.append(dict(table=name, row=i, expected=left, got=right, passed=left == right))
    return checks
