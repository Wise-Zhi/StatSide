"""Guard against swapped dependent and independent variables, reversed group comparisons, and incorrect correlation signs.

Read the executed syntax and SPSS tables directly, independently of the AI's account.
"""

from __future__ import annotations

import re

from .lang import L

_NAME = r"[^\W\d][\w.@#$]*"


def teaching(question: str) -> bool:
    """Label explicit requests for interpretation. This never authorizes a procedure."""
    return bool(re.search(
        r"解释|解读|(?:怎么|如何)理解|什么意思|意味着|为什么(?:要)?(?:用|选|取|是)"
        r"|\b(?:explain|interpret|interpretation|what does|what do|why (?:use|choose|was|is|did))\b",
        question, re.I))


def has_estimate(part: str) -> bool:
    """A familiar number can still belong to a different variable or test."""
    return bool(re.search(r"(?<![a-zA-Z_])\d|[零一二两三四五六七八九十百千]+(?:名|人|份|位|个学生)", part))


def _names(text: str) -> list[str]:
    text = re.sub(r"\([^)]*\)", " ", text)
    return [x.rstrip(".") for x in re.findall(_NAME, text) if x.upper() not in {"BY", "WITH", "TO", "ALL", "ENTER", "STEPWISE", "FORWARD", "BACKWARD", "REMOVE", "TEST", "FSTEP", "BSTEP", "LR", "WALD", "COND"}]


def _split(text: str) -> tuple[list[str], list[str]]:
    """y BY grouping_variables WITH covariates."""
    head = re.split(r"\b(?:BY|WITH)\b", text, flags=re.I)
    return _names(head[0]), [n for x in head[1:] for n in _names(x)]


def roles(commands: list[str]) -> list[tuple[list[str], list[str]]]:
    """Identify dependent and independent variables in each command, counting grouping variables as independent. Skip commands with unclear roles."""
    out = []
    for c in commands:
        c = " ".join(re.sub(r"'(?:[^']|'')*'|\"[^\"]*\"", " ", c).split())
        part = lambda key: [x.strip() for x in re.findall(rf"/\s*{key}\s*(?:\([^)]*\))?\s*=?\s*([^/]*)", c, re.I)]
        word = c.split()[0].upper().rstrip(".") if c else ""
        rest = re.sub(r"^\S+\s*", "", c.split("/")[0])
        got: list[tuple[list[str], list[str]]] = []
        if word.startswith("REG"):
            y = [n for x in part(r"DEP\w*") for n in _names(x)]
            got = [(y, [n for x in part(r"METHOD") for n in _names(x)])]
        elif word.startswith("LOGI"):
            y, x = _split(re.sub(r"^REG\w*\s*(?:VAR\w*\s*=?)?", "", rest, flags=re.I))
            got = [(y, x + [n for z in part(r"METHOD") for n in _names(z)])]
        elif word.startswith(("UNIA", "ONEW", "NOMR", "PLUM", "GENLIN", "MIXED")):
            got = [_split(rest)]
        elif word.startswith(("MEAN", "EXAM")):
            got = [_split(re.sub(r"^(?:TABLES|VAR\w*)\s*=", "", rest, flags=re.I))]
        elif word == "T-TEST" and re.search(r"GROUPS\s*=", c, re.I):
            got = [([n for x in part(r"VAR\w*") for n in _names(x)], _names(re.search(r"GROUPS\s*=\s*([^/]*)", c, re.I)[1]))]
        elif word.startswith("NPAR"):
            got = [_split(x) for x in part(r"(?:K-W|M-W|MEDIAN|J-T|K-S|MANN-WHITNEY|KRUSKAL-WALLIS)") if re.search(r"\bBY\b", x, re.I)]
        elif word.startswith("CURV"):
            got = [_split(x) for x in part(r"VAR\w*")]
        elif word == "GRAPH":
            got = [(ys, xs) for xs, ys in _axes(c)]
        elif word == "PROCESS":
            one = lambda k: _names(" ".join(re.findall(rf"(?:^|[\s/]){k}\s*=\s*([^/]*)", c, re.I)))
            got = [(one("y"), [*one("x"), *one("m"), *one("w")])]
        out += [(y, list(dict.fromkeys(x))) for y, x in got if y and x]
    return list(dict.fromkeys((tuple(y), tuple(x)) for y, x in out))


def say_roles(y: list[str], x: list[str]) -> str:
    return L(f"因变量（结果）：{'、'.join(y)}；自变量（用来解释它的）：{'、'.join(x)}", f"Outcome (dependent): {', '.join(y)}; predictors (independent): {', '.join(x)}")


def _axes(c: str) -> list[tuple[list[str], list[str]]]:
    """Return (x, y) for GRAPH. In SPSS scatterplots, A WITH B puts A on the x-axis, the reverse of CURVEFIT. The AI has swapped these in practice."""
    out = []
    for kind, body in re.findall(r"/\s*(SCATTERPLOT|BAR|LINE|AREA|ERRORBAR)\w*\s*(?:\([^)]*\))?\s*=\s*([^/]*)", c, re.I):
        if kind.upper().startswith("SCATTER"):
            if m := re.match(rf"\s*({_NAME})\s+WITH\s+({_NAME})", body, re.I):
                out.append(([m[1].rstrip(".")], [m[2].rstrip(".")]))
        elif m := re.match(rf"\s*((?:(?:\w+\s*\(\s*)?{_NAME}\s*\)?\s*,?\s*)+?)\s*\bBY\s+({_NAME})", body, re.I):
            ys = re.findall(rf"\(\s*({_NAME})", m[1]) or [n for n in _names(m[1]) if n.upper() not in {"COUNT", "PCT", "CUFREQ", "CUPCT"}]
            if ys:
                out.append(([m[2].rstrip(".")], ys))
    return out


def drawn(code: str, commands: list[str]) -> list[tuple[list[str], list[str]]]:
    """Read each chart's (x, y) variables from the executed syntax. Omit charts whose axes cannot be identified."""
    out = []
    for c in commands:
        c = " ".join(c.split())
        if re.match(r"GRAPH\b", c, re.I):
            out += _axes(c)
        elif re.match(r"CURV", c, re.I) and not re.search(r"/\s*PLOT\s*=?\s*NONE", c, re.I):
            out += [(x, y) for y, x in roles([c])]
    for g in re.findall(r"BEGIN\s+GPL(.*?)END\s+GPL", code, re.I | re.S):
        cols = dict(re.findall(r"DATA\s*:\s*(\w+)\s*=\s*col\s*\(.*?name\s*\(\s*[\"']([^\"']+)[\"']", g, re.I))
        at = re.search(r"position\s*\(\s*(\w+)\s*\*\s*(\w+)\s*\)", g, re.I)
        if at and at[1] in cols and at[2] in cols and not re.search(r"transpose|polar", g, re.I):
            out.append(([cols[at[1]]], [cols[at[2]]]))
    return list(dict.fromkeys((tuple(x), tuple(y)) for x, y in out))


def say_axes(x: list[str], y: list[str]) -> str:
    return L(f"横轴：{'、'.join(x)}；纵轴：{'、'.join(y)}", f"Horizontal axis: {', '.join(x)}; vertical axis: {', '.join(y)}")


# ---------- Group ordering ----------

def _num(x: str) -> float | None:
    try:
        return float(re.sub(r"[^\d.\-−]", "", x).replace("−", "-"))
    except ValueError:
        return None


def pairs(tables: list[dict]) -> list[tuple[str, str, str, float, float | None, str]]:
    """Read post hoc comparisons as (outcome and method, higher group, lower group, difference, p, original p text). Use only the sign of the difference to determine direction."""
    out = []
    for t in tables:
        if not re.search(r"多重比较|成对比较|两两比较|Multiple Comparisons|Pairwise Comparisons", t["title"], re.I):
            continue
        d = next((i for i, h in enumerate(t["head"]) if re.search(r"差值|Difference", h, re.I) and not re.search(r"限|Bound", h, re.I)), None)
        p = next((i for i, h in enumerate(t["head"]) if re.search(r"^(?:调整后?的?)?(?:显著性|Sig\.?|Adj\. Sig\.?)", h, re.I)), None)
        for r in t["rows"]:
            path = re.split(r"，|, ", r[0])
            diff = _num(r[d]) if d is not None else None
            if len(path) < 2 or not diff or diff < 0:  # Each pair appears with both signs. Keep the positive difference, where the first group is higher.
                continue
            out.append(("，".join(path[:-2]), path[-2], path[-1], diff, _num(r[p]) if p is not None else None, r[p] if p is not None else ""))
    return out


def say_pairs(got: list[tuple]) -> list[str]:
    """Generate readable conclusions programmatically without AI."""
    out = []
    for kind in dict.fromkeys(x[0] for x in got):
        mine = [x for x in got if x[0] == kind]
        hit = [x for x in mine if x[4] is not None and x[4] < 0.05]
        said = L("；", "; ").join(L(f"{a}高于{b}（差 {d:.2f}，p {'< .001' if p < .001 else '= ' + s.lstrip('0')}）", f"{a} higher than {b} (difference {d:.2f}, p {'< .001' if p < .001 else '= ' + s.lstrip('0')})") for _, a, b, d, p, s in hit)
        out.append(L(f"两两比较{f'（{kind}）' if kind else ''}：{said or '没有哪两组差异显著'}", f"Pairwise comparisons{f' ({kind})' if kind else ''}: {said or 'no two groups differ significantly'}"))
    return out


def order(lines: list[str]) -> set[tuple[str, str]]:
    """Extract group means from program-generated sentences to obtain (higher group, lower group) pairs."""
    out = set()
    for x in lines:
        got = [(n.strip(), _num(m)) for n, m in re.findall(r"([^\s（(；;，,：:。]+)\s*[（(]M = ([\d.−-]+)", re.sub(r"(?<=[）)])[与和]|(?<=[）)]) and ", "；", x))]
        out |= {(a, b) for a, m in got for b, n in got if m is not None and n is not None and m > n}
    return out


_NOT = re.compile(r"没有|并不|不是|不会|不能|未|如果|是否|吗|？|\?|\b(?:not|if|whether|no)\b|n['’]t\b", re.I)


def _reversed(part: str, hi: str, lo: str) -> bool:
    h, l = re.escape(hi), re.escape(lo)
    if re.search(r"[A-Za-z]", hi + lo):
        gap = r"[^.;。；]"
        return bool(re.search(rf"\b{l}\b{gap}{{0,40}}\b(?:higher|greater|more|larger|above|better|exceeded)\b{gap}{{0,40}}\b{h}\b|\b{h}\b{gap}{{0,40}}\b(?:lower|less|fewer|smaller|below|worse)\b{gap}{{0,40}}\b{l}\b", part, re.I))
    up, down = "高大多强", "低小少弱"
    return any(re.search(rf"{a}[^，。；,;]{{0,8}}?(?:比|较){b_gap}{b}[^，。；,;]{{0,12}}?[{w}]|{a}[^，。；,;]{{0,10}}?[{w}]于{b_gap}{b}", part)
               for a, b, w, b_gap in ((l, h, up, ".{0,4}?"), (h, l, down, ".{0,4}?")))


def directions(parts: list[str], known: set[tuple[str, str]]) -> list[str]:
    """Remove sentences that reverse group rankings. Skip ambiguous pairs ranked differently across variables."""
    sure = {(a, b) for a, b in known if (b, a) not in known}
    return [x for x in parts if _NOT.search(x) or not any(_reversed(x, a, b) for a, b in sure)]


def signs(parts: list[str], lines: list[str]) -> list[str]:
    """When all correlations and regression coefficients have the same sign, remove sentences that report the opposite sign."""
    got = {x[0] in "−-" for y in lines for x in re.findall(r"(?:\br\([^)]*\)|\br|ρ|\brs\([^)]*\)|β) = ([−-]?\.?\d)", y)}
    if len(got) != 1:
        return parts
    pos = r"正相关|正向(?:的)?(?:关系|预测)|越[高多大强][^。；]{0,14}越[高多大强]|越[低少小弱][^。；]{0,14}越[低少小弱]|\bpositive(?:ly)?\b"
    neg = r"负相关|负向(?:的)?(?:关系|预测)|越[高多大强][^。；]{0,14}越[低少小弱]|越[低少小弱][^。；]{0,14}越[高多大强]|\bnegative(?:ly)?\b"
    bad, good = (pos, neg) if True in got else (neg, pos)
    return [x for x in parts if _NOT.search(x) or not re.search(bad, x, re.I) or re.search(good, x, re.I)]
