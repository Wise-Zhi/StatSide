"""两个视图的角色标记与显示用统计行。保留 SPSS 原始的数值精度。"""

import re

from .lang import L

# SPSS 对 * 后面的整行使用注释色。仅在聊天窗口用竖条标出提问，正文沿用原主题。
EDITOR_MARK = "▌"
_USER_LABELS = ("你  ", "You ")
EDITOR_PROMPTS = tuple(f"{mark} {label}" for mark in (EDITOR_MARK, "*") for label in _USER_LABELS)

# 两个界面按同一条规则断行。例：不能把 Cohen's d 留在行尾，数值掉到下一行。
STATISTIC = (r"(?:· {1,2})?(?:(?:t|F|Welch F|rs?|χ²)\([\d., ]+\)|Cohen['’]s d|M|SD|p|n|β|α|R²)"
             r" *[=<] *[−-]?(?:\d+(?:\.\d+)?|\.\d+)")


def units(text: str) -> str:
    """输出查看器的短表名尽量留在同一行。"""
    if text.lstrip().startswith(("原表  ", "OMS  ")):
        return r"(?:· |(?<=原表  )|(?<=OMS  ))[^·\n]+?(?= · |$)"
    return STATISTIC


def prompt(user: bool, *, editor=False) -> str:
    """一行聊天的前六个位置。语法编辑器和终端都保留文字角色标记。"""
    if user:
        return (EDITOR_MARK + " " if editor else "❯ ") + L(*_USER_LABELS)
    return "● AI  "


def review_output(run: dict) -> list[str]:
    """展示最近一批结果的现有表格、样本量和选行记录。未知语法留给用户核对。"""
    got = run["result"]
    lines = [L("核对最近一次输出", "Check the last output")]
    for step, item in zip(run["steps"], got["steps"]):
        table, sources = item.get("table"), item.get("sources", [])
        if not sources or not table:
            lines += ["", L("这一步需要在 SPSS 查看器中手动核对。", "Check this step manually in the SPSS Viewer.")]
            continue
        lines += ["", table["title"], L("  原表  ", "  OMS  ") + " · ".join(sources)]
        if step["method"] in {"ttest", "anova"} and table["head"][2:3] == ["n"]:
            groups = []
            for row in table["rows"]:
                if row[0] and groups:
                    lines.append("  " + " · ".join(groups))
                    groups = []
                if row[0]:
                    groups.append(row[0])
                groups.append(f"{row[1]} n = {row[2]}")
            if groups:
                lines.append("  " + " · ".join(groups))
        lines += ["  " + x for x in item.get("notes", [])]
        # For an explicit t row the preceding selection note already includes the
        # group order. The standalone table caption and star key belong in Word.
        explained = (step["method"] == "ttest" and step.get("row") in ("welch", "pooled")
                     and table.get("contrasts") and item.get("notes"))
        if table.get("note") and not explained:
            lines.append("  " + table["note"])
        lines += ["  " + x for x in item["lines"][:3]]
        if len(item["lines"]) > 3:
            lines.append(L("  其余结果见 /paper", "  See /paper for remaining results"))
    lines.extend([*got["settings"], *got["problems"]])
    return lines + ["", L("请按分析计划核对原表。输入“看语法”查看命令。", "Check the tables against your plan. Type “show syntax” for the commands.")]


# 限定在本程序生成的统计句。其余句子（含事后比较、宏和模型输出）保留全文。
_STAT = re.compile(r"(?:，|, )(?=(?:t|F|Welch F|rs?|χ²)\(\d|β = )")


def pair(line: str, plain) -> list[str]:
    """把一条已核对的正式结果拆成短结论和统计量，不推算或改写数值。"""
    start = _STAT.search(line)
    if (not start or "事后比较" in line or "Post hoc" in line
            or not re.search(r"\bp\s*[=<]", line[start.end():])):
        return [line]
    tail = line[start.end():].removesuffix("。").removesuffix(".")
    if "。" in tail or ". " in tail:
        return [line]
    # 保留自由度内的逗号，分开检验值、p 值和效应量。
    tail = re.sub(r"(?:，|, )(?=p\s*[=<]|Cohen|β |t = |调整后|adjusted|η|φ|Cram)", "  ·  ", tail)
    return [plain(line), "  └ " + tail]


def brief(text: str, question: str, steps: list[dict], results: list[dict]) -> str:
    """常规分析的首答过长或复述数表时，用原表结论。保留追问、详细要求和自编分析。"""
    if (not text or not results or len(steps) != len(results) or any("tables" in x for x in results)
            or re.search(r"详细|展开|为什么|如何解释|怎么解释|逐[项个]|写作|怎么写|原理|语法|代码|局限|假设检验的前提|"
                         r"\b(?:detail\w*|elaborate|explain|why|discuss|limitations|assumptions|write|code|syntax)\b", question, re.I)):
        return text
    # 约两行。即使文字短，连续复述多项小数也会造成数字重复。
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
