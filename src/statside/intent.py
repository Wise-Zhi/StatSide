"""Compile explicit requirements independently from the model's proposed SPSS procedure.

All supported templates have roles. A valid procedure name or N is never
sufficient proof of the requested comparison. Local parsing does not call
SPSS. The online planner must still supply a matching interpretation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import combinations

from . import ai, anova, sense
from .lang import L

# The template compiler consumes only these parameters. Reject unknown
# arguments, including aliases a provider may invent for a filter/control.
FIELDS = {
    "ttest": {"group", "targets", "row", "order"},
    "anova": {"group", "targets", "omnibus", "posthoc"},
    "paired": {"targets"},
    "correlation": {"targets", "kind"},
    "chisq": {"targets"},
    "reliability": {"targets"},
    "descriptives": {"targets"},
    "regression": {"outcome", "predictors", "controls"},
}
_COMMON = {"method", "reason", "title", "look"}
_UNSUPPORTED = re.compile(
    r"麦[克当]唐纳|麦当劳|欧米[加伽茄]|ω|克里彭多夫|双因[子素]|两因[子素]|多因素|协方差分析|交互(?:效应|作用|项)|"
    r"多重插补|分层回归|逐步回归|稳健标准误|加权(?:分析|回归|平均)|二项逻辑|偏最小二乘|单尾|单侧检验|"
    r"(?<![a-z])(?:mcdonald(?:'s)?|omega|ancova|manova|factorial|multi[- ]way|two[- ](?:way|factor)|"
    r"interaction|adjusted means?|robust standard errors?|weighted regression|multiple imputation|"
    r"part(?:ial)? correlations?|stepwise|hierarchical regression|one[- ](?:sided|tailed)|"
    r"fisher(?:['’]s)?\s*(?:exact|精确)|medians?|percentiles?)(?![a-z])|中位数|费[舍雪]尔精确|百分位数", re.I)
_NO_RUN = re.compile(
    r"(?:不要|不想|不必|不用|无需|请勿|禁止|不|(?<![分性组类])别)(?:现在|直接|马上|真的|先|再次|再|重新|重|实际)*"
    r"(?:运行|执行|做|算|计算|检验|跑|比较|分析|拟合|估计)|只(?:想|要)?(?:写|讲|演示|解释|提供|看)(?:一下)?(?:分析)?(?:步骤|方法|语法)"
    r"|(?:如何|怎么)(?:操作|使用)|(?:什么是|是什么意思|是什么|不用真实数据)"
    r"|\b(?:do not|don['’]t|never|avoid|without|no need to)\s+(?:actually |directly |re-?)*(?:do|rerun|run|execut|comput|perform|analy[sz]|calculat|compare|fit|test)\w*"
    r"|\b(?:syntax only|only (?:explain|show the steps)|how (?:do i|to) (?:run|use|perform))\b", re.I)
_SKIP_METHOD = re.compile(
    r"(?:不要用|不采用|不用|(?<![分性组类])别用|不做|无需)(?:\s*(?:普通|部分|计算))?\s*(?:pearson|spearman|相关|信度|描述|回归|方差分析|卡方|独立样本|配对)"
    r"|\b(?:avoid|skip|instead of|do not use|no)\s+(?:pearson|spearman|regression|correlation|anova|t-test|paired)\b", re.I)
_ROLE = re.compile(r"预测|回归|因变量|自变量|协变量|调[整节]|控制|predict|regress|outcome|dependent variable|adjust|control", re.I)
_REVIEW = re.compile(
    r"用了多少|有多少|多少(?:人|份|例)|人数|几人|怎么看|解释|为什么|上次|刚才|原表|显著吗|看语法|写报告|导出|复现包"
    r"|什么是|是什么意思|定义|how many|sample size|explain|what (?:does|is|are)|previous|last (?:test|analysis)|why|report|export", re.I)
_RUN = re.compile(
    r"(?:做|计算|跑|重算|检验一下|重做|重新|分析一下)|\b(?:do|(?:re-?)?run|compute|perform|recalculate|fit|repeat|calculate)\b", re.I)
_ITEM_MEAN = re.compile(
    r"(?:每题|题目?|项目|条目)(?:均分|均值|平均(?:分|值)?)|量表均分|(?:均分|均值|平均分)计分|平均题分"
    r"|\b(?:(?:average|mean) item|item (?:average|mean)) scores?\b", re.I)
_SUMMARY_STAT = re.compile(
    r"(?:均值|平均值|平均数|均数|平均分)(?!(?:之|的)?差)|标准差|"
    r"\b(?:means?|averages?|standard deviations?|sd)\b(?! (?:differences?|less|more|higher|lower)\b)", re.I)
_COMPARISON = re.compile(
    r"比较|差异|差别|对比|均值差|不同组|\b(?:compar(?:e|ing|ison)|differ(?:s|ent|ences?)?|versus|vs)\b", re.I)
_RELATION = re.compile(
    r"关系|关联|有关|相关|越.{1,12}越|\b(?:associat(?:ed|ion)|related|relationship)\b", re.I)
_BROAD = re.compile(
    r"整套|全套|全面分析|常规分析|全部分析|所有分析|都(?:看看|分析|做|跑)|帮我安排"
    r"|\b(?:everything|all analyses|standard analyses|full analysis)\b", re.I)
_PAIR_LINK = r"(?:和|与|同|跟|及|对|and|with|versus|vs\.?|[&/–—-])"
_OMITTED_PAIR = re.compile(
    r"(?:[，,；;。]|\bbut\b)\s*(?:但|也)?(?:不包括|不含|排除|不计入|不做|不算|不要算|不要计算|不计算|"
    r"(?:do not|don['’]t) (?:compute|calculate|include)|except(?: for)?|excluding|omit|not)\s*"
    r"(?:the (?:correlation )?between )?@\s*" + _PAIR_LINK + r"\s*@(?:之间)?(?:的)?(?:相关(?:系数|性)?)?[。.!！ ]*$")


def _positive_pairs(q):
    """A narrow exception for one named pair excluded from a positive request."""
    omitted = _OMITTED_PAIR.search(q)
    if omitted:
        positive = q[:omitted.start()]
        if positive.count("@") >= 2 and methods(positive) == {"correlation"}:
            return positive
    return q


def _bad():
    return L("方案与原问题的方法、变量或分组不一致，已暂停。请明确要分析的变量和分组。",
             "The procedure, variables or groups differ from the request. Check the measures and groups.")


def _unsupported():
    return L("无法核实指定的统计方法或控制条件。没有改用简化的分析，请核对方法后重新提问。",
             "I cannot verify the requested procedure or controls. No simpler procedure was substituted.")


def _roles():
    return L("请明确写出回归的因变量、预测变量和全部控制变量。本次未运行。",
             "Specify the regression outcome, all predictors and all controls. No analysis was run.")


def limitation(question: str, profile: dict, setup: dict) -> str:
    """Explain a known incompatibility even when the model only replies in prose."""
    if not question or not profile:
        return ""
    try:
        fields, masked = ai._match_request(ai._pooled_subject(question), profile, setup)
    except ai._NameIssue:
        return ""
    if issue := _method_limitation(masked):
        return issue
    if ai.adjustment_requested(masked) and re.search(r"回归|预测|regress|predict", masked):
        for f in fields:
            if f["groups"] > 2:
                title, n = f["title"], f["groups"]
                return L(f"“{title}”有 {n} 类。请先指定参照组并创建虚拟变量。这次回归已暂停，未忽略该变量。",
                         f"“{title}” has {n} categories. Choose the reference group and create indicators. Regression paused without dropping this field.")
    return ""


def _method_limitation(masked):
    if _NO_RUN.search(_positive_pairs(masked)) or _SKIP_METHOD.search(masked):
        return L("原问题要求解释、暂停或排除某项分析，已停止执行。若要计算，请单独写明要运行的方法和变量。",
                 "The request asks for guidance, a pause or a method to omit. I stopped. To run an analysis, specify the method and variables separately.")
    if re.search(r"置信区间|confidence intervals?|\bci\b", masked):
        levels = re.findall(r"(\d+(?:\.\d+)?)\s*[%％]", masked)
        if any(float(n) != 95 for n in levels) or re.search(r"信度|reliability|alpha|cronbach", masked):
            return L("无法核实这项分析要求的置信区间，已暂停。请检查置信水平和估计方法。",
                     "I cannot verify the requested confidence interval. Check the confidence level and estimator.")
    if re.search(r"麦[克当]唐纳|欧米[加伽茄]|ω|\b(?:mcdonald|omega)\b", masked):
        return L("本次要求的是 McDonald’s ω。请先确定测量模型和估计方法。当前信度模板只核验 Cronbach’s α，已暂停。",
                 "You requested McDonald’s ω. Specify the measurement model and estimator. This template verifies only Cronbach’s α, so it did not run.")
    if re.search(r"协方差分析|ancova", masked):
        return L("协方差分析需要保留协变量。当前单因素方差分析无法调整协变量，已暂停。请核对因变量、分组和协变量。",
                 "ANCOVA must include the covariates. This one-way ANOVA cannot adjust for them. Check the outcomes, factor and covariates.")
    if re.search(r"双因[子素]|两因[子素]|two[- ](?:way|factor)", masked) and re.search(r"方差分析|anova", masked):
        return L("双因素方差分析需要同时保留两个因素。请确认是否包含交互项。未改做单因素分析。",
                 "A two-way ANOVA requires both factors. Should the model include their interaction? No one-way test was run.")
    return ""


def pairing_issue(steps, setup, profile=None):
    """Two different score ranges are not interchangeable repeated measurements."""
    scales = {s["id"].casefold(): s for s in setup.get("scales", [])}
    aliases = ai._score_aliases(profile or {"variables": []}, setup)
    for step in steps:
        if step["method"] != "paired":
            continue
        scores = [scales[k] for k in ai._step_keys(step["targets"], aliases) if k in scales]
        if len(scores) != 2 or any(s.get("min") is None or s.get("max") is None for s in scores):
            continue
        def span(scale):
            n = 1 if scale.get("score") == "mean" else len(scale["items"])
            return scale["min"] * n, scale["max"] * n
        if span(scores[0]) != span(scores[1]):
            return L("两个量表的分数范围不同，直接比较总分可能误导。请提供同一指标、同一单位的两次测量，再做配对检验。",
                     "The score ranges differ. Comparing their totals can mislead. Provide two measurements of the same quantity in the same units for a paired test.")
    return ""


def _list(value):
    if isinstance(value, str):
        return [value]
    return value if isinstance(value, list) else []


def reference_issue(value):
    """Reserve the key at every JSON depth, even inside custom syntax metadata."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if "reference" in item:
                return L("参照组只能在模型核对后由用户在本地选择。尚未运行。",
                         "Only the user can choose a reference group locally after model review. Nothing ran.")
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return ""


def schema_issue(steps):
    """An ignored parameter must never turn a restriction into an unrestricted run."""
    if problem := reference_issue(steps):
        return problem
    for step in steps:
        method = step.get("method")
        if not isinstance(method, str) or method not in (*FIELDS, "syntax"):
            return _bad()
        if method == "syntax":
            continue
        if any(k not in _COMMON | FIELDS[method] and v not in (None, "", [], {}) for k, v in step.items()):
            return L("分析方案带有此方法无法执行的参数，已暂停。", "The procedure cannot apply all supplied parameters. Analysis paused.")
        if method == "regression" and "controls" in step:
            controls = step["controls"]
            if not isinstance(controls, list):
                return _bad()
            roles = [step.get("outcome"), *_list(step.get("predictors")), *controls]
            if (not all(isinstance(v, str) and v.strip() for v in roles)
                    or len({v.casefold() for v in roles}) != len(roles)):
                return _bad()
        if method == "anova":
            try:
                anova.options(step)
            except ValueError:
                return _bad()
        for k in FIELDS[method] - {"kind", "order", "row", "controls", "omnibus", "posthoc"}:
            vals = _list(step.get(k))
            if (not vals or not all(isinstance(v, str) and v.strip() for v in vals)
                    or len({v.casefold() for v in vals}) != len(vals)
                    or k in {"outcome", "group"} and len(vals) != 1):
                return _bad()
    return ""


def overlaps(steps, profile, setup):
    """Match statistical operations, ignoring generated titles and score aliases.

    Confirmed subgroup batches are validated separately against the user's
    exact selections. A normal tool is never allowed to supply a selection.
    """
    if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
        return False
    aliases = ai._score_aliases(profile, setup)
    keys = lambda v: frozenset(ai._step_keys(v, aliases))
    seen = set()
    for step in steps:
        m = step.get("method")
        if not isinstance(m, str) or m not in FIELDS or "selection" in step:
            continue
        targets = keys(step.get("targets"))
        if len(targets) != len(_list(step.get("targets"))):
            return True
        if m == "correlation":
            if step.get("kind") not in (None, "", "pearson", "spearman"):
                continue
            checks = [(m, step.get("kind") or "pearson", pair) for pair in combinations(sorted(targets), 2)]
        elif m == "regression":
            checks = [(m, keys(step.get("outcome")), keys(step.get("predictors")))]
        elif m in {"paired", "chisq"}:
            checks = [(m, targets)]
        else:
            checks = [(m, keys(step.get("group")), x) for x in targets]
        if seen.intersection(checks):
            return True
        seen.update(checks)
    return False


def methods(masked: str) -> set[str]:
    cues = ai._method_cues(masked)
    if {"pearson", "spearman"} & cues:
        cues = (cues - {"pearson", "spearman"}) | {"correlation"}
    # "effect of grade on anxiety" often describes the aim of an ANOVA.
    if len(cues) > 1 and "regression" in cues and not re.search(r"预测|回归|regress|predict", masked):
        cues.discard("regression")
    if "anova" in cues and not re.search(r"t\s*检验|\bt[- ]?tests?\b|独立样本", masked):
        cues.discard("ttest")
    if "chisq" in cues and "correlation" in cues and not re.search(r"相关系数|相关分析|correlat", masked):
        cues.discard("correlation")
    if re.search(r"内部一致性|cronbach|internal consistency", masked):
        cues.add("reliability")
    # A mean of observed scores is a summary. Item averaging is a scoring
    # rule, and comparing group means is still a contrast.
    summary = _ITEM_MEAN.sub("", masked)
    if (re.search(r"频数统计|描述性统计|\bdescriptives?\b", masked)
            or _SUMMARY_STAT.search(summary) and not _COMPARISON.search(summary)
            and (not cues or cues == {"reliability"} or re.search(
                r"(?:另|再|并|然后|\b(?:also|then)\b)\s*(?:计算|算|求|calculate|compute).{0,28}(?:均值|平均值|标准差|mean|average)",
                summary))):
        cues.add("descriptives")
    return cues


def new_analysis(question: str) -> bool:
    """A request with no completed plan may not inherit the previous result."""
    q = question.casefold()
    if _NO_RUN.search(q):
        return False
    action = re.sub(r"(?:不要|不用|别|不必)(?:重新|再|重)?(?:算|做|跑|计算|分析)"
                    r"|\b(?:do not|don't|without) (?:re-?)?(?:run|calculate|compute|peat)\w*", " ", q)
    # Auxiliary "do" in a question is not a request to run an analysis.
    # Keep any subsequent action, e.g. "interpret ... and rerun ...".
    action = re.sub(r"\b(how|what|why)\s+do\s+(?=i\b|we\b|you\b)", r"\1 ", action)
    if (_REVIEW.search(q) or sense.teaching(q)) and not _RUN.search(action):
        return False
    return bool(methods(q) or _UNSUPPORTED.search(q)
                or re.search(r"分组|按.{1,16}分别|比较|有没有关系|差异|算一下|能否预测|[两二]组|compare|statistics", q))


@dataclass(frozen=True)
class Request:
    methods: frozenset[str]
    fields: tuple[str, ...]
    groups: tuple[str, ...]
    masked: str
    roles: tuple[str, tuple[str, ...]] | None
    kind: str
    mentions: tuple[str, ...] = ()

    def step(self):
        """Return an unambiguous template for local confirmation, never for automatic execution."""
        if len(self.methods) != 1 or not self.fields:
            return None
        method, = self.methods
        step = {"method": method}
        if method == "regression":
            if not self.roles:
                return None
            return dict(step, outcome=self.roles[0], predictors=list(self.roles[1]))
        targets = list(self.fields)
        if method in {"ttest", "anova"}:
            if len(self.groups) != 1:
                return None
            step["group"] = self.groups[0]
            targets.remove(self.groups[0])
        if not targets or method in {"paired", "chisq", "correlation"} and len(targets) != 2:
            return None
        if method == "correlation":
            step["kind"] = self.kind or "pearson"
        return dict(step, targets=targets)


def _mask_controls(q):
    """Preserve positions so explicit controls stay distinct from focal predictors."""
    phrases = r"@(?:\s*(?:[,，、和与及+&]|and)\s*@)*"
    mask = re.sub(rf"(?:(?:在|同时|并且|并)?(?:控制|调整)(?:了)?|(?:adjust(?:ed|ing)?|controll?ing|control(?:led)?)\s+for)"
                  rf"\s*{phrases}(?:后|以后|之后)?"
                  rf"|(?:(?:^|(?<=[,，;；。]))\s*|(?:以|把|将)){phrases}\s*(?:作为|为)(?:协变量|控制变量)"
                  rf"|(?:(?:^|(?<=[,，;；。]))\s*|with\s+){phrases}\s+as\s+(?:an?\s+)?(?:controls?|covariates?)\b",
                  lambda m: " " * len(m[0]), q, flags=re.I)
    return mask


def controls(request):
    if request.masked.count("@") != len(request.fields):
        return []
    mask = _mask_controls(request.masked)
    return [key for key, m in zip(request.fields, re.finditer("@", request.masked)) if mask[m.start()] != "@"]


def reference_request(question, profile, setup):
    """Resolve the original regression roles without weakening ordinary proposal checks."""
    if not question or len(question) > 500 or setup.get("clean") or ai.CHEATING.search(question):
        return None
    request = read(question, profile, setup)
    step = request.step()
    if (not step or step["method"] != "regression" or not ai.adjustment_requested(request.masked)
            or _method_limitation(request.masked) or schema_issue([step])
            or ai._request_checks(question, [step], profile, setup)
            or _guards(request, [step], profile, setup)):
        return None
    adjusted = controls(request)
    factors = [v for v in profile["variables"] if v["name"] in request.groups and len(v.get("levels", [])) > 2]
    if (not adjusted or not set(adjusted) < set(step["predictors"])
            or len(factors) != 1 or factors[0]["name"] not in adjusted):
        return None
    return (step | {"mode": "all", "field": "", "levels": [], "controls": adjusted,
                    "predictors": [x for x in step["predictors"] if x not in adjusted]}, factors[0])


def _regression(q, fields):
    roles = ai._regression_roles(q, fields)
    if roles:
        return roles[0]["key"], tuple(f["key"] for f in roles[1])
    if q.count("@") != len(fields) or len(fields) < 2:
        return None
    mask = _mask_controls(q)
    if mask == q:
        return None
    core = [v for v, m in zip(fields, re.finditer("@", q)) if mask[m.start()] == "@"]
    mask = re.sub(r"\s*[,，]\s*[,，]\s*", "，", mask.strip(",，.。！？? "))
    # Model size includes the controls even though the directional clause
    # can now have just one predictor.
    if re.search(r"一元|单元|简单|\bsimple\b", q):
        return None
    if len(fields) > 2:
        mask = re.sub(r"多元|\bmultiple\b", "", mask)
    roles = ai._regression_roles(mask, core)
    if not roles:
        return None
    outcome = roles[0]["key"]
    return outcome, tuple(f["key"] for f in fields if f["key"] != outcome)


def read(question: str, profile: dict, setup: dict) -> Request:
    mentions = []
    fields, q = ai._match_request(ai._pooled_subject(question), profile, setup, item_names=True, mentions=mentions)
    cues = methods(q)
    groups = tuple(x["key"] for x in fields if x["groups"])
    if not cues and len(groups) == 1 and len(fields) > 1 and _COMPARISON.search(q):
        size = next(f["groups"] for f in fields if f["groups"])
        cues.add("ttest" if size == 2 else "anova")
    if not cues and len(fields) >= 2 and not groups and _RELATION.search(q):
        cues.add("correlation")
    if not cues and len(groups) == len(fields) == 2 and (_RELATION.search(q) or "分布" in q):
        cues.add("chisq")
    kind = ("spearman" if re.search(r"spearman|斯[皮庇]尔曼|秩相关|等级相关|rank correlation", q) else
            "pearson" if re.search(r"pearson|皮尔[逊森]", q) else "")
    roles = _regression(q, fields) if "regression" in cues else None
    return Request(frozenset(cues), tuple(x["key"] for x in fields), groups, q, roles, kind, tuple(mentions))


def _scoring(request, setup):
    """Do not translate an item mean to a total or vice versa."""
    q = request.masked
    mean = bool(_ITEM_MEAN.search(q))
    total = bool(re.search(r"总分|\b(?:total|summed) scores?\b", q))
    if not (mean or total):
        return ""
    for scale in setup.get("scales", []):
        if scale["id"] in request.fields and (mean == total or mean != (scale.get("score") == "mean")):
            return L("问题要求的总分或题均分与当前计分规则不一致，已暂停。请先确认量表的计分方式。",
                     "The requested total or item mean differs from the scoring settings. Confirm how to score this scale first.")
    return ""


def _simple_regression(request, steps, profile, setup):
    """A single, exact user-directed ENTER regression may use the syntax review route.

    Match the actual command to the user's direction. The syntax compiler will
    separately check the declared roles against that command before approval.
    """
    if (len(steps) != 1 or request.methods != {"regression"}
            or ai.adjustment_requested(request.masked)):
        return False
    command = steps[0].get("syntax")
    if not isinstance(command, str):
        return False
    match = re.fullmatch(r"\s*REGRESSION\s+/DEPENDENT\s+(\w+)\s+/METHOD\s*=\s*ENTER\s+"
                         r"(\w+(?:\s+\w+)*)\s*\.\s*", command, re.I)
    if not match:
        return False
    aliases = ai._score_aliases(profile, setup)
    if request.roles:
        y, xs = request.roles
    else:
        # A short predictor name is acceptable in manual syntax review only
        # if it is an unambiguous scale suffix and the outcome is explicit.
        short = re.fullmatch(r"([\u4e00-\u9fff]{2,12}?)(?:能不能|能否|是否能)预测@[吗?？。]*", request.masked)
        if not short or len(request.fields) != 1:
            return False
        y, = request.fields
        xs = [s["id"] for s in setup.get("scales", []) if s["name"].endswith(short[1])]
        if len(xs) != 1 or any(v["label"].endswith(short[1]) for v in profile["variables"] if v["role"] != "item"):
            return False
    xcols = match[2].split()
    return (ai._step_keys(match[1], aliases) == {y.casefold()} and len(xcols) == len(xs)
            and ai._step_keys(xcols, aliases) == {x.casefold() for x in xs})


def _mixed_issue(question, request, steps, profile, setup):
    """Check target assignment per procedure, not just the union of field names."""
    if len(request.methods) < 2:
        return ""
    pause = L("无法逐项核实每种方法对应的变量。请分开提问，每次写明一种方法和相应变量。",
              "I cannot match each procedure to its variables. Ask for one procedure and its variables at a time.")
    by_method = {}
    # Preserve "between X and Y" and variable lists inside complete clauses.
    # Split on weaker conjunctions only if whole clauses cannot separate the tasks.
    clauses = [read(x, profile, setup) for x in re.split(r"[。；;]|\.(?=\s|$)", question) if x.strip()]
    if (len(clauses) == len(request.methods)
            and all(len(c.methods) == 1 and c.fields for c in clauses)
            and set().union(*(c.methods for c in clauses)) == request.methods):
        for clause in clauses:
            proposed = [s for s in steps if s["method"] in clause.methods]
            if not proposed or _guards(clause, proposed, profile, setup):
                return pause
        return ""
    parts = re.split(r"[。；;，,]|再做|再算|然后|以及|和|并且|\band\b|\bthen\b", question, flags=re.I)
    pending = []
    for part in parts:
        if not part.strip():
            continue
        pending.append(part)
        piece = read("，".join(pending), profile, setup)
        if len(piece.methods) != 1 or not piece.fields:
            continue
        method, = piece.methods
        if method in by_method:
            return pause
        by_method[method] = piece
        pending.clear()
    if set(by_method) != set(request.methods) or any(read(part, profile, setup).fields for part in pending):
        if request.methods <= {"descriptives", "reliability"}:
            # A shared target list applies to each of these summaries.
            aliases = ai._score_aliases(profile, setup)
            shared = list(request.fields)
            if not shared and re.search(r"(?:两|二|全部|所有)(?:个|张)?量表|\b(?:both|all) scales\b", request.masked):
                shared = [s["id"] for s in setup.get("scales", [])]
                if re.search(r"[两二]|\bboth\b", request.masked) and len(shared) != 2:
                    return pause
            if not shared:
                return pause
            for method in request.methods:
                targets = set().union(*(ai._step_keys(s.get("targets"), aliases)
                                        for s in steps if s.get("method") == method))
                if targets != ai._step_keys(shared, aliases):
                    return pause
            return ""
        return pause
    for method, piece in by_method.items():
        proposed = [s for s in steps if s["method"] == method]
        if not proposed or _guards(piece, proposed, profile, setup):
            return pause
    return ""


def _unresolved_issue(request, steps, aliases):
    """Allow general planning and short titles, never guess a specific procedure."""
    q = request.masked
    # A background may discuss several hypotheses, including unsupported
    # ones. The proposal checks each actionable question separately.
    if re.search(r"研究背景|\bbackground\b", q) and re.search(r"假设|\bhypothes[ie]s\b", q):
        return ""
    keys = lambda values: ai._step_keys(values, aliases)
    fields = keys(list(request.fields))
    used = set().union(*(keys(step.get(k)) for step in steps for k in ("targets", "group", "outcome", "predictors")))
    if not fields <= used:
        return _bad()
    if re.fullmatch(r"[\s@。.?!！？]+", q) and len(request.mentions) == 1:
        return _unsupported()
    if _BROAD.search(q):
        return ""
    if (re.search(r"检验(?!行)|估计|计算|拟合|偏度|峰度|显著性|分组|按.{1,12}(?:比较|对比)|"
                  r"\b(?:tests?(?! row)|estimate|calculate|compute|fit|skewness|kurtosis)\b", q)
            or fields and (_RUN.search(q) or re.search(r"求|算|统计|分析|analy[sz]", q))):
        return _unsupported()
    if fields:
        # A brief comparison title can omit the factor or give just the
        # direction of an already named contrast. It cannot change the outcome.
        if _COMPARISON.search(q) or request.groups:
            if not all(s["method"] in {"ttest", "anova"} for s in steps):
                return _bad()
            factors = set().union(*(keys(s["group"]) for s in steps))
            if request.groups and factors != keys(list(request.groups)):
                return _bad()
            if fields == factors and not re.search(r"减|方向|相减|检验行|\b(?:minus|direction|test row)\b", q):
                return _bad()
            if fields != factors and fields - factors != used - factors:
                return _bad()
        elif not re.search(r"\b(?:lowers?|raises?)\b", q):
            return _unsupported()
    return ""


def _unmatched_fields(request):
    """Detect a named operand left over after the dictionary was matched."""
    q, fields, wanted = request.masked, request.fields, request.methods
    if wanted <= {"descriptives", "reliability"}:
        if not fields or re.search(r"@.{0,10}(?:和|及|与|、|\band\b)|(?:和|与|及|、|\band\b).{0,10}@", q):
            q = re.sub(r"只针对|进行|计算|只|对|仅|分别|针对|并|各自|[两二](?:份|张|套|个)(?=量表)", "", q)
            return not ai._summary_targets_known(q, len(fields))
        return False
    if not fields:
        # Method-only captions are common. A specified but unidentified
        # operand, predictor, or outcome cannot be treated as one.
        return bool(re.search(r"和|与|跟|、|预测|因变量|自变量|按|比较|"
                              r"\b(?:and|between|with|of|predict\w*|outcome|by|across)\b", q))
    if wanted & {"ttest", "anova"}:
        if re.search(r"(?:按|依据|根据)(?!\s*(?:不同|各)?\s*@)[^@，。；]{1,16}(?:比较|对比|分组)", q):
            return True
        if not request.groups and re.search(r"按|依据|分组|各组|不同|组间|\b(?:by|across|between|grouped|groups)\b", q):
            return True
        q = re.sub(r"量表|得分|总分|\b(?:total )?scores?\b", "", q)
        # Both named group levels are masked, so an unmatched item in a
        # conjunction cannot be either of those levels.
        if re.search(r"@\s*(?:和|与|及|、|\band\b)\s*[a-z0-9_\u4e00-\u9fff]", q):
            return True
        if set(fields) == set(request.groups) and _COMPARISON.search(q):
            return True
    return False


def _requested_pairs(request):
    """Preserve endpoints before deduplication. Return no pairs when ambiguous."""
    q = _positive_pairs(request.masked)
    names = [key.lower() for key in request.mentions]
    excluded = set()
    if q != request.masked:
        excluded.add(tuple(sorted(names[-2:])))
        names = names[:-2]
    if len(names) < 2 or re.search(r"不包括|不含|排除|不算|除外|\b(?:except|excluding|omit|but not)\b", q):
        return set()
    # Strip score qualifiers only from the text between recognized variables.
    q = re.sub(r"量表|总分|得分|\b(?:(?:total|mean|average) )?scores?\b", "", q)
    chunks = q.split("@")
    gaps = [gap.strip() for gap in chunks[1:-1]]
    join = r"(?:和|与|跟|及|、|\band\b|\bwith\b)"
    if (any(re.search(rf"{join}\s*\w+.*{join}", gap) and not re.search(r"相关|correlat", gap) for gap in gaps)
            or re.match(rf"\s*{join}\s*\w", chunks[-1])
            or re.search(rf"\w\s*{join}\s*$", chunks[0])):
        return set()
    # Explicit clauses such as A with B and C with B, or A–B, C–D.
    if (len(names) > 2 and len(names) % 2 == 0
            and all(re.fullmatch(_PAIR_LINK, gap) for gap in gaps[::2])
            and all(re.search(r"相关|correlat|[、,，;；。]|以及|between|and|和|及", gap)
                    and gap not in gaps[::2] for gap in gaps[1::2])):
        pairs = zip(names[::2], names[1::2])
    elif len(set(names)) != len(names):
        return set()
    else:
        # A single marked divider makes one side the shared endpoint.
        # An ordinary list or an explicit matrix calls for all combinations.
        dividers = [i for i, gap in enumerate(gaps, 1) if re.search(r"\bwith\b|分别|各自|逐一", gap)]
        if not dividers and "分别" in q:
            dividers = [i for i, gap in enumerate(gaps, 1) if re.fullmatch(r"与|和|跟|同", gap)]
        if dividers and not re.search(r"矩阵|两两|彼此|\b(?:matrix|pairwise|among)\b", q):
            if len(dividers) != 1 or dividers[0] not in (1, len(names) - 1):
                return set()
            shared = names.pop(0 if dividers[0] == 1 else -1)
            pairs = ((shared, name) for name in names)
        else:
            pairs = combinations(names, 2)
    return {tuple(sorted(pair)) for pair in pairs} - excluded


def correlation_matches(request, steps, aliases):
    """Compare every requested edge to what the templates actually emit."""
    expected = _requested_pairs(request)
    actual = set()
    for step in steps:
        targets = ai._step_keys(step.get("targets"), aliases)
        if step.get("method") != "correlation" or len(targets) < 2:
            return False
        actual.update(combinations(sorted(targets), 2))
    return bool(expected) and expected == actual


def _guards(request, steps, profile, setup):
    methods_used = {s["method"] for s in steps}
    q, wanted = request.masked, set(request.methods)
    if _UNSUPPORTED.search(q):
        return _unsupported()
    if problem := _scoring(request, setup):
        return problem
    # Custom syntax is a separate, manually reviewed workflow. A typed
    # analysis must never fall back to unverified generated code.
    if "syntax" in methods_used:
        if _simple_regression(request, steps, profile, setup):
            return ""
        if wanted and not ai._NON_TEMPLATE.search(q) and not re.search(
                r"自定义|语法|中介|调节|交互|绘图|散点|画图|画.*图|曲线|custom|syntax|mediat|moderat|plot|chart|graph", q):
            return _bad()
        return ""
    if ai._NON_TEMPLATE.search(q) or (ai.adjustment_requested(q) and "regression" not in wanted):
        return _unsupported()
    if "paired" in methods_used and (wanted or request.fields) and (reason := pairing_issue(steps, setup, profile)):
        return reason
    aliases = ai._score_aliases(profile, setup)
    if not wanted:
        return _unresolved_issue(request, steps, aliases)
    if wanted != methods_used:
        return _bad()
    if _unmatched_fields(request):
        return L("部分指标无法与变量表对应，已暂停。请用问卷中的原名或编号逐项列出。",
                 "Some requested measures could not be matched. Use the original field names or scale IDs.")
    keys = lambda values: ai._step_keys(values, aliases)
    fields = keys(list(request.fields))
    groups = keys(list(request.groups))
    if wanted == {"correlation"} and fields:
        if not correlation_matches(request, steps, aliases):
            return L("相关变量对与问题不完全一致，已暂停。请逐对写明要计算的两个变量。",
                     "The correlation pairs could not be matched exactly. Specify both variables in each pair.")
        # An explicitly excluded pair can name a field outside the result.
        fields = set().union(*(keys(step["targets"]) for step in steps))
    actual = set()
    for step in steps:
        m = step["method"]
        targets = keys(step.get("targets"))
        current = set(targets)
        if m in {"ttest", "anova"}:
            g = keys(step.get("group"))
            if groups and not g.issubset(groups):
                return _bad()
            if targets & g:
                return _bad()
            current |= g
        elif m == "regression":
            y = keys(step["outcome"])
            xs = keys(step["predictors"])
            current = y | xs
            if request.roles:
                res, predictors = request.roles
                if y != keys(res) or xs != keys(list(predictors)):
                    return _roles()
            elif len(fields) >= 2 and _ROLE.search(q):
                return _roles()
            if ai.adjustment_requested(q) and not request.roles:
                return _roles()
        elif m == "paired" and len(request.fields) == 2:
            ordered = [s.casefold() for s in _list(step["targets"])]
            if [aliases.get(x, x) for x in ordered] != [s.casefold() for s in request.fields]:
                return _bad()
        elif m == "correlation" and request.kind and (step.get("kind") or "pearson") != request.kind:
            return _bad()
        actual |= current
    # Do not turn a partial set of recognized variables into permission to
    # add other ones. For a group contrast, a short caption may omit the group.
    if fields and fields != actual:
        if (wanted == {"ttest"} and fields == groups and re.search(r"welch|等方差|equal variance", q)
                and all(keys(step["group"]) == groups and len(keys(step["targets"])) == 1 for step in steps)):
            # Follow-up row and direction instructions can reuse the previously named measure.
            return ""
        if (len(wanted) == 1 and wanted & {"ttest", "anova"} and not groups
                and fields == set().union(*(keys(s.get("targets")) for s in steps))):
            return ""
        return _bad()
    return ""


def issue(question, steps, profile, setup):
    if error := schema_issue(steps):
        return error
    if profile and overlaps(steps, profile, setup):
        return L("方案包含重复分析，已暂停。每项指标只需提交一次。",
                 "The plan repeats an analysis. Submit each measure only once.")
    if not question or not profile:
        return ""
    try:
        request = read(question, profile, setup)
        if issue := _mixed_issue(question, request, steps, profile, setup):
            return issue
    except ai._NameIssue as error:
        return str(error) if new_analysis(question) or all(s["method"] != "syntax" for s in steps) else ""
    return _guards(request, steps, profile, setup)


def retry_method(question, profile, setup):
    """Allow one new model proposal for a fully identified standard template.

    Never submit the locally inferred plan or derive a fallback from free code.
    Only the procedure name is returned to the planner.
    """
    if not question or not profile or re.search(r"语法|自定义|代码|custom|syntax|code", question, re.I):
        return ""
    try:
        request = read(question, profile, setup)
        candidate = request.step()
        if not candidate or ai.request_issue(question, [candidate], profile, setup):
            return ""
        return candidate["method"]
    except (ai._NameIssue, KeyError, ValueError, TypeError):
        return ""
