"""Test-only legacy responses used to exercise validation and SPSS rendering without a provider."""

import re

from statside import ai
from statside.lang import L
from statside.plan import METHODS


def replay_plan(question: str, profile: dict, setup: dict) -> dict:
    """Produce deterministic responses for historical test cases. Never included in the application."""
    def no(reply: str) -> dict:
        return {"reply": reply, "steps": []}

    from statside.scope import issue
    if problem := issue(question, profile, setup):
        return no(problem)

    if re.search(r"中介|调节|因子分析|结构方程|聚类|mediat|moderat|factor analysis|structural equation|cluster", question, re.I):
        return no(L("中介、调节、因子分析需要连接 AI · /model", "Mediation, moderation and factor analysis need an AI · /model"))
    try:
        m, q = ai._match_request(question, profile, setup)
    except ai._NameIssue as exc:
        return no(str(exc))
    scales = [s["id"] for s in setup.get("scales", [])]
    cat, con = [x for x in m if x["groups"]], [x for x in m if not x["groups"]]

    if ai._negated(q):
        return no(L("我先不做分析。请直接说想做哪一种分析、用哪些变量。",
                    "I will hold off. Which analysis and variables do you want to use?"))
    if ai._NON_TEMPLATE.search(q) or ai._ADJUSTMENT_CAUTION.search(q):
        return no(L("离线模式无法按这个方法或条件分析。请确认要用的检验和变量。",
                    "I cannot apply that method or adjustment offline. Which test and variables do you want?"))

    if re.search(r"\b[sq]\d+\b", q, re.ASCII):
        return no(L("有未识别的编号。请核对量表编号或变量名。", "I could not identify every ID. Please check the scale IDs or variable names."))
    methods = ai._method_cues(q)
    if len(methods) > 1:
        return no(L("听到了多种分析方法，请一次指定一种。", "I heard several methods. Please request one at a time."))
    requested = next(iter(methods), "")
    if requested != "spearman" and re.search(r"非参数|non[- ]?parametric", q):
        return no(L("请指定非参数检验的名称。", "Which nonparametric test do you want?"))
    if requested != "spearman" and re.search(r"秩相关|等级相关|rank[- ]correlat", q):
        return no(L("请确认是否要用 Spearman 秩相关。", "Do you want Spearman rank correlation?"))
    compare = re.search(r"比较|差别|差异|不同|compare|differ|\b(?:vs|versus)\b", q, re.ASCII)

    if requested == "regression":
        roles = ai._regression_roles(q, m)
        if not roles or roles[0]["groups"] or any(x["groups"] not in (0, 2) for x in roles[1]):
            return no(L("请说明用哪些变量预测哪个连续分数。离线线性回归的预测变量可以是连续或二分类变量。",
                        "Which continuous score should I predict, and from which variables? Offline linear regression accepts continuous or binary predictors."))
        y, xs = roles
        return {"reply": L(f"看{'、'.join(x['title'] for x in xs)}能不能预测{y['title']}，用线性回归。横断面问卷只能说“预测”，不能证明因果。", f"To see whether {', '.join(x['title'] for x in xs)} can predict {y['title']}, I use linear regression. A one-time survey can only show prediction, not cause."),
                "steps": [{"method": "regression", "outcome": y["key"], "predictors": [x["key"] for x in xs]}]}

    if requested == "paired":
        if cat or len(con) != 2 or not ai._PAIRED_T.search(q):
            return no(L("配对 t 检验需要同一批人的两个连续分数。请确认检验和两个变量名。",
                        "For a paired t test I need two continuous scores from the same people. Please confirm the test and both fields."))
        return {"reply": L("用配对样本 t 检验比较同一批人的两个分数。", "I will compare the two scores from the same people with a paired t test."),
                "steps": [{"method": "paired", "targets": [x["key"] for x in con]}]}

    # Bare "sample" and "average" are descriptive cues only outside an explicit test.
    summary = requested == "descriptives" or (not requested and not compare and re.search(r"样本|平均|均值|\b(?:sample|averages?|means?)\b", q, re.ASCII))
    targets = [x["key"] for x in m]
    if (summary or requested == "reliability") and not ai._summary_targets_known(q, len(targets)):
        return no(L("没能确认所有名称。请用数据里的变量名或量表编号。", "I could not identify every target. Please use the original field names or scale IDs."))
    if requested == "reliability":
        if any(key not in scales for key in targets):
            return no(L("信度分析需要量表。请指定量表名称或编号。", "Reliability needs a scale. Which scale name or ID should I use?"))
        targets = targets or scales
        if not targets:
            return no(L("还没有认出量表，没法做信度分析。", "I have not recognised any scale, so I cannot check reliability."))
        return {"reply": L("看同一个量表的题目是否测的是同一件事，用 Cronbach's α。", "To see whether the items of a scale measure the same thing, I use Cronbach's α."), "steps": [{"method": "reliability", "targets": targets}]}
    if summary:
        targets = targets or [v["name"] for v in profile["variables"] if v["role"] == "demographic"] + scales
        if targets:
            return {"reply": L("先看人数、比例和平均分。", "First the counts, percentages and means."), "steps": [{"method": "descriptives", "targets": targets}]}
    if not m:
        return no(L("我没听出是哪些变量。可以这样问：“男生和女生的焦虑有差别吗？”", "I could not tell which variables you mean. You can ask like this: “Do men and women differ in anxiety?”"))
    corr = requested in {"correlation", "pearson", "spearman"}
    if corr and (cat or len(con) < 2):
        return no(L("相关分析需要至少两个连续分数。请确认变量。", "Correlation needs at least two continuous scores. Which variables should I use?"))
    if requested == "chisq" and (con or len(cat) != 2):
        return no(L("卡方检验需要两个分类变量。请确认变量。", "Which two categorical variables should I use for the chi-square test?"))
    if (requested == "ttest" and (len(cat) != 1 or cat[0]["groups"] != 2 or not con)
            or requested == "anova" and (len(cat) != 1 or cat[0]["groups"] < 3 or not con)
            or cat and con and len(cat) != 1):
        return no(L("请确认分组变量、要比较的连续分数和检验方法。", "Please confirm one grouping variable, the scores to compare and the test."))
    if cat and con:
        g = cat[0]
        method = "ttest" if g["groups"] == 2 else "anova"
        return {"reply": L(f"{g['title']}有 {g['groups']} 组，比较各组的{'、'.join(x['title'] for x in con)}，用{METHODS[method]}。", f"{g['title']} has {g['groups']} groups. To compare their {', '.join(x['title'] for x in con)}: {METHODS[method]}."),
                "steps": [{"method": method, "group": g["key"], "targets": [x["key"] for x in con]}]}
    if len(cat) == 2:
        return {"reply": L("两个都是分类变量，看它们有没有关联，用卡方检验。", "Both are categories. To see whether they are related, I use a chi-square test."), "steps": [{"method": "chisq", "targets": [x["key"] for x in cat]}]}
    if len(con) >= 2:
        if compare and not corr:
            return no(L("想比较两个分数的差异，还是看它们的相关性？请指定检验方法。",
                        "Do you want to compare scores or check their correlation? Please specify the test."))
        if requested == "spearman":
            return {"reply": L("用 Spearman 秩相关看这些分数的等级是否一起变化。", "I will use Spearman correlation to see how the ranks of these scores vary together."),
                    "steps": [{"method": "correlation", "kind": "spearman", "targets": targets}]}
        return {"reply": L("都是连续分数，看它们是不是一起变化，用 Pearson 相关。", "These are all scores. To see whether they change together, I use Pearson correlation."), "steps": [{"method": "correlation", "targets": [x["key"] for x in con]}]}
    return no(L(f"只听出了“{m[0]['title']}”。你想拿它和什么比较，或看它和什么的关系？", f"I only caught “{m[0]['title']}”. What should it be compared with or related to?"))
