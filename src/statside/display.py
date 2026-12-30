"""Role markers and statistical summaries for both views. Preserve the original SPSS numeric precision."""

import re

from . import plan, sample_audit
from .lang import L

# The bar also identifies questions when SPSS syntax coloring is disabled.
EDITOR_MARK = "▌"
_USER_LABELS = ("你  ", "You ")
EDITOR_PROMPTS = tuple(f"{mark} {label}" for mark in (EDITOR_MARK, "*", "* " + EDITOR_MARK, "  /* " + EDITOR_MARK, "/*")
                       for label in _USER_LABELS)

# Use the same wrapping rules in both views. Keep labels such as Cohen's d on the same line as their values.
STATISTIC = (r"(?:· {1,2})?(?:(?:t|F|Welch F|rs?|χ²)\([\d., ]+\)|Cohen['’]s d|M|SD|p|n|β|α|R²)"
             r" *[=<] *[−-]?(?:\d+(?:\.\d+)?|\.\d+)")


def units(text: str) -> str:
    """Keep short Output Viewer table names on one line when possible."""
    if text.lstrip().startswith(("原表  ", "OMS  ")):
        return r"(?:· |(?<=原表  )|(?<=OMS  ))[^·\n]+?(?= · |$)"
    return STATISTIC


def prompt(user: bool, *, editor=False, notice=False) -> str:
    """Keep the question, assistant and service notices distinct in both views."""
    if notice:
        return "● StatSide  "
    if user:
        return (EDITOR_MARK + " " if editor else "❯ ") + L(*_USER_LABELS)
    return "● AI  "


def review_output(run: dict, *, selected=False) -> list[str]:
    """Show available tables, sample sizes, and case selection records for the latest batch. Leave unfamiliar syntax for the user to verify."""
    got = run["result"]
    lines = [L("核对所选输出", "Check selected output") if selected else L("核对最近一次输出", "Check the last output")]
    if run.get("record_ref"):
        lines.append(L("记录  ", "Record  ") + run["record_ref"])
    if (origin := run.get("plan_request")) and origin != run.get("question"):
        lines.append(L("方案原问题  ", "Plan request  ") + " ".join(origin.split()))
        lines.append(L("实际选择项  ", "Selected item  ") + " ".join(run["question"].split()))
    elif question := run.get("request") or run.get("question"):
        lines.append(L("原问题  ", "Request  ") + " ".join(question.split()))
    if run.get("updated"):
        lines.append(L("本次原表与上一次不同。请核对数据和设置。", "The table changed since the previous run. Check the data and settings."))
    for step, item in zip(run["steps"], got["steps"]):
        table, sources = item.get("table"), item.get("sources", [])
        if not sources or not table:
            lines += ["", L("这一步需要在 SPSS 查看器中手动核对。", "Check this step manually in the SPSS Viewer.")]
            continue
        scope = item.get("sample_audit", {}).get("scope")
        prefix = scope + " · " if scope else ""
        lines += ["", table["title"].removeprefix(prefix), L("  原表  ", "  OMS  ") + " · ".join(sources)]
        if step["method"] == "correlation":
            method = "Spearman" if step.get("kind") == "spearman" else "Pearson"
            used = scope or L("未分组", "not grouped")
            if (step.get("selection") or {}).get("mode") == "adjust":
                lines.append(L(f"  实际执行  Pearson {used}", f"  Executed  Pearson {used}"))
            else:
                lines.append(L(f"  实际执行  {method} 相关 · {used}", f"  Executed  {method} correlation · {used}"))
        elif step["method"] in plan.METHODS:
            method = plan.METHODS[step["method"]]
            if step["method"] == "regression":
                xs = step["predictors"]
                predictors = xs if isinstance(xs, str) else L("、", ", ").join(xs)
                outcome = step["outcome"]
                method += L(f" · 因变量 {outcome} · 预测变量 {predictors}",
                            f" · outcome {outcome} · predictors {predictors}")
                if step.get("controls"):
                    method += L(" · 控制变量 ", " · controls ") + L("、", ", ").join(step["controls"])
            elif step["method"] == "reliability":
                method += " · Cronbach’s α"
            elif step["method"] in {"ttest", "anova"}:
                method += L(" · 分组变量 ", " · grouping variable ") + str(step["group"])
            lines.append(L("  实际执行  ", "  Executed  ") + method + (" · " + scope if scope else ""))
        if facts := sample_audit.summary(item, detailed=True):
            lines.extend(("  " + facts.removeprefix(prefix)).splitlines())
        if step["method"] in {"ttest", "anova"} and table["head"][2:3] == ["n"]:
            groups = []
            counts = item.get("sample_audit", {}).get("counts", [])
            multi = sum(bool(row[0]) for row in table["rows"]) > 1
            for index, row in enumerate(table["rows"]):
                if row[0] and groups:
                    lines.append("  " + " · ".join(groups))
                    groups = []
                if row[0] and multi:
                    groups.append(row[0])
                expected = ""
                if len(counts) == len(table["rows"]):
                    n = counts[index]["expected"]
                    expected = L(f"（预计 {n}）", f" (expected {n})")
                groups.append(f"{row[1]} n = {row[2]}{expected}")
            if groups:
                lines.append("  " + " · ".join(groups))
        if item.get("notes"):
            lines.append("")
            lines.extend("  " + x for x in item["notes"])
        # For an explicit t row the preceding selection note already includes the
        # group order. The standalone table caption and star key belong in Word.
        explained = (step["method"] == "ttest" and step.get("row") in ("welch", "pooled")
                     and table.get("contrasts") and item.get("notes"))
        if table.get("note") and not explained:
            lines.append("  " + table["note"])
        # A model summary followed by three predictors already uses four
        # lines. Truncation hid the final coefficient from /check.
        if item["lines"]:
            lines.append("")
            lines.extend("  " + x.removeprefix(prefix) for x in item["lines"])
    lines.extend([*got["settings"], *got["problems"]])
    return lines + ["", L("依据分析时的记录。人数相同也可能是不同的人。", "Based on saved output. Equal counts do not establish case identity."),
                    L("请按分析计划核对原表。输入“看语法”查看命令。", "Check the tables against your plan. Type “show syntax” for the commands.")]


# Match only statistical sentences generated here. Preserve all other text, including post hoc comparisons, macros, and model output.
_STAT = re.compile(r"(?:，|, )(?=(?:t|F|Welch F|rs?|χ²)\(\d|β = )")


def pair(line: str, plain) -> list[str]:
    """Split a verified result statement into a brief conclusion and statistics without deriving or rewriting values."""
    start = _STAT.search(line)
    if (not start or "事后比较" in line or "Post hoc" in line
            or not re.search(r"\bp\s*[=<]", line[start.end():])):
        return [line]
    tail = line[start.end():].removesuffix("。").removesuffix(".")
    if "。" in tail or ". " in tail:
        return [line]
    # Preserve commas within degrees of freedom while separating test statistics, p-values, and effect sizes.
    tail = re.sub(r"(?:，|, )(?=p\s*[=<]|Cohen|β |t = |调整后|adjusted|η|φ|Cram)", "  ·  ", tail)
    return [plain(line), "  └ " + tail]


def result_guide(steps: list[dict], results: list[dict], *, question="") -> list[str]:
    """Keep first-screen warnings distinct from optional explanations."""
    methods = {step.get("method") for step in steps}
    lines = [line for result in results for line in result["sentences"]]
    if "reliability" in methods:
        return [L("不能仅凭 α 判断量表效度。", "Alpha alone cannot establish validity.")]
    if methods == {"correlation"}:
        return [L("相关无法确定因果关系。", "Correlation alone cannot establish causation.")]
    if methods == {"regression"}:
        return [note for result in results for note in result.get("notes", [])
                if re.search(r"\bVIF\b|因果|causation", note)]
    if methods == {"chisq"}:
        return [note for result in results for note in result.get("notes", [])]
    size = re.search(r"差(?:距|异|别)(?:大不大|有多大)|效应量|\beffect size\b|how (?:large|big)", question, re.I)
    if (methods == {"ttest"} and len(lines) == 1
            and re.search(r"差异不显著|did not differ significantly", lines[0])):
        note = L("差异不显著，不能证明两组相同。", "A non-significant difference does not establish equivalence.")
        if size and "Cohen's d" in lines[0]:
            note += L("d 是样本均值差除以合并标准差。", " Here d is the sample mean difference divided by the pooled standard deviation.")
        return [note]
    return []


def brief(text: str, question: str, steps: list[dict], results: list[dict]) -> str:
    """Use the original table conclusion when an initial routine analysis reply is too long or repeats the table. Preserve follow-ups, requests for detail, and custom analyses."""
    if (not text or not results or len(steps) != len(results) or any("tables" in x for x in results)
            or re.search(r"详细|展开|为什么|如何解释|怎么解释|逐[项个]|写作|怎么写|原理|语法|代码|局限|假设检验的前提|"
                         r"\b(?:detail\w*|elaborate|explain|why|discuss|limitations|assumptions|write|code|syntax)\b", question, re.I)):
        return text
    # About two lines. Even short replies can repeat figures by listing several decimal values in succession.
    if (len(text) + len(re.findall(r"[\u3000-\u9fff\uff00-\uffef]", text)) <= 144
            and len(re.findall(r"\.\d+", text)) < 2 and not re.search(r"直接写进论文|ready for publication", text, re.I)):
        return text
    methods = {s.get("method") for s in steps}
    lines = [s for x in results for s in x["sentences"]]
    if methods <= {"reliability", "descriptives"} and any("Cronbach" in s for s in lines):
        return L("α 反映题目之间的一致性，不能单独证明量表的效度。",
                 "Alpha measures internal consistency. It cannot establish validity on its own.")
    if len(lines) != 1:
        return text
    line = lines[0]
    if methods == {"correlation"} and (m := re.search(r"(?:，|, )rs?\(\d", line)):
        return line[:m.start()] + L("。相关无法确定因果关系。", ". Correlation alone cannot establish causation.")
    if (methods == {"ttest"} and (m := re.search(r"(?:，|, )t\(\d", line))
            and re.search(r"差异不显著|did not differ significantly", line)):
        short = re.sub(r"（M = [^）]*）| \(M = [^)]*\)", "", line[:m.start()])
        short += L("，不能证明两组相同。", ". This does not establish equivalence.")
        if "Cohen's d" in line:
            short += L("d 表示本次样本的均值差除以合并标准差。", "Here d is the sample mean difference divided by the pooled standard deviation.")
        return short
    return text
