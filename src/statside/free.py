"""Check AI-generated SPSS syntax, then run it on a copy of the data.

Allow any analysis SPSS supports. Block only commands that access files or other programs,
fabricate data, or change SPSS settings. Running on a copy protects the user's data even
if the assistant deletes rows or modifies variables.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import process
from .lang import L

DATA, COPY = "statside_data", "statside_copy"  # Replace the DATA placeholder with the user's dataset name before execution.
PROC = "statside_files/process.sps"  # Resolve the local path before execution. For reproduction, use the file beside the archive.
STYLE = "SET CTEMPLATE='statside_files/APA_Styles.sgt'."  # Resolve the path to the built-in SPSS chart template before execution.
SEED = 20240101
LONGEST = 12000

# SPSS accepts three-letter command abbreviations. Block by prefix, then allow legitimate exceptions.
_FILES = "HOST ERASE SAVE XSAVE XEXPORT EXPORT IMPORT GET INSERT INCLUDE WRITE UPDATE DATASET CD PERMISSIONS APPLY SYSFILE".split()
_CODE = "SCRIPT EXTENSION DEFINE SPSSINC STATS".split()
_STATE = "SET PRESERVE RESTORE OMS OMSEND OMSINFO OMSLOG OUTPUT NEW FINISH UNNUMBERED NUMBERED CLEAR".split()
_OK = {"PREDICT", "STATISTICS", "RESIDUALS"}
_PAIRS = {"DATA": "LIST", "ADD": "FILES", "MATCH": "FILES", "FILE": "HANDLE", "INPUT": "PROGRAM", "PROCEDURE": "OUTPUT", "KEYED": "DATA", "RECORD": "TYPE", "REPEATING": "DATA", "BEGIN": "PROGRAM"}
_KNOWN = re.compile(r"(?:STATS\s+(?:REGRESS\s+PLOT|SUBGROUP\s+PLOTS|CANCORR|CATEGORY\s+ORDER|CLUS\s+SIL|WEIBULL\s+PLOT)|SPSSINC\s+(?:TURF|SUMMARY\s+TTEST|CREATE\s+DUMMIES|RAKE))\b", re.I)
_BLOCKS = ((r"MATRIX(?!\s*=)", r"END\s+MATRIX"), (r"BEGIN\s+GPL", r"END\s+GPL"), (r"DO\s+IF", r"END\s+IF"), (r"DO\s+REPEAT", r"END\s+REPEAT"), (r"LOOP", r"END\s+LOOP"), (r"BEGIN\s+EXPR", r"END\s+EXPR"))


# Menu membership affects the explanation, never the permission to execute.
_MENU = """FREQUENCIES DESCRIPTIVES EXAMINE CROSSTABS MEANS T-TEST ONEWAY UNIANOVA GLM MIXED GENLIN GENLINMIXED VARCOMP MANOVA CORRELATIONS PARTIAL NONPAR
REGRESSION CURVEFIT LOGISTIC NOMREG PLUM PROBIT WLS 2SLS PLS GENLOG HILOGLINEAR LOGLINEAR FACTOR RELIABILITY ALSCAL PROXSCAL PROXIMITIES CORRESPONDENCE ANACOR CATPCA CATREG OVERALS
MULTIPLE MULT QUICK CLUSTER TWOSTEP DISCRIMINANT TREE KNN NAIVEBAYES MLP RBF NPAR NPTESTS ROC SURVIVAL KM COXREG MVA SUMMARIZE REPORT LIST CTABLES OLAP RATIO POWER META WEIGHTED BAYES CODEBOOK BOOTSTRAP
GRAPH XGRAPH PPLOT TSPLOT ACF PACF CCF SPECTRA TSMODEL SEASON CSDESCRIPTIVES CSTABULATE CSGLM CSLOGISTIC CSORDINAL CSCOXREG VALIDATEDATA DETECTANOMALY
COMPUTE RECODE IF ELSE SELECT FILTER USE SPLIT SORT TEMPORARY VARIABLE VALUE MISSING FORMATS WEIGHT AGGREGATE AUTORECODE RANK STRING NUMERIC COUNT EXECUTE TITLE SUBTITLE COMMENT CREATE RMV DATE
OPTIMAL ADP DELETE VARSTOCASES CASESTOVARS FLIP RENAME ALTER DISPLAY SHOW ADD CROSS PROCESS SPSSINC STATS""".split()


class Refused(ValueError):
    """Reject unrunnable syntax and explain the problem to the assistant so it can revise it."""


def _bare(text: str) -> str:
    """Strip comments and replace quoted text with '' to isolate commands."""
    text = re.sub(r"/\*.*?(?:\*/|$)", " ", text, flags=re.M)
    out, new = [], True
    for line in text.split("\n"):
        x = line.strip()
        if new and x.startswith("*"):  # Apostrophes in comments do not delimit strings.
            line = "*." if x.endswith(".") else "*"
        new = (not x or x.endswith(".")) if new or x.endswith(".") or not x else False
        line = re.sub(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"", "''", line)
        if "'" in line.replace("''", "") or '"' in line:
            raise Refused(L("有引号没有配对，SPSS 的引号不能跨行。", "A quotation mark is not closed. In SPSS a string cannot span lines."))
        out.append(line)
    return "\n".join(out)


def commands(text: str) -> list[str]:
    """Split SPSS commands at line-ending periods or blank lines. Keep GPL chart code together as one command."""
    out, cur, gpl = [], [], False
    for line in _bare(text).split("\n"):
        x = line.strip()
        gpl = gpl or bool(re.match(r"BEGIN\s+GPL\b", x, re.I))
        if x:
            cur.append(x)
        if re.match(r"END\s+GPL\b", x, re.I):
            gpl = False
        if cur and not gpl and (not x or x.endswith(".")):
            out.append("\n".join(cur))
            cur = []
    return [*out, "\n".join(cur)] if cur else out


def _is(word: str, names: list[str]) -> bool:
    return word not in _OK and any(word == n or (len(word) >= 3 and n.startswith(word[:3]) and (n.startswith(word) or word.startswith(n))) for n in names)


def _refuse(first: str) -> str | None:
    words = re.findall(r"[A-Za-z]+", first.lstrip("+-. "))[:2]
    if not words:
        return None
    a, b = words[0].upper(), (words[1].upper() if len(words) > 1 else "")
    if _KNOWN.match(first):
        return None
    if len(a) >= 3 and any(name.startswith(a) for name in ("LIST", "REPORT", "SUMMARIZE")):
        return L("可能逐行列出答卷，不能把这些明细发给 AI。请改用汇总统计",
                 "may list individual responses. Use aggregate statistics instead")
    if _is(a, _FILES):
        return L("会读写文件或换掉数据。数据已经打开，结果会自动保存，不需要它", "reads or writes files, or replaces the data. The data is already open and results are kept for you, so it is not needed")
    if _is(a, _CODE):
        return L("会运行 SPSS 以外的代码", "runs code outside SPSS")
    if _is(a, _STATE):
        return L("会改 SPSS 的设置或输出", "changes SPSS settings or output")
    for x, y in _PAIRS.items():
        if len(a) >= 3 and x.startswith(a) and len(b) >= 3 and y.startswith(b):
            return L("会读写文件、另外造数据，或运行别的代码", "reads or writes files, makes up data, or runs other code")
    return None


def check(text: str) -> str:
    """Explain any rejection. Otherwise return normalized syntax with a final period on each command."""
    if not isinstance(text, str) or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]", text):
        raise Refused(L("语法必须是可审阅的纯文本，请去掉控制字符。", "Provide plain syntax without display control characters."))
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "  ").strip()
    if not text:
        raise Refused(L("语法是空的。", "The syntax is empty."))
    if len(text) > LONGEST:
        raise Refused(L("语法太长了，分成几步做。", "The syntax is too long. Split it into steps."))
    got = commands(text)
    for c in got:
        lines = [c.split("\n")[0]] if re.search(r"BEGIN\s+GPL", c, re.I) else c.split("\n")
        if c.startswith("*") or re.match(r"COMMENT\b", c, re.I):  # Comments can contain anything, but a missing period can cause them to swallow subsequent commands.
            continue
        for i, line in enumerate(lines):  # Check continuation lines too. SPSS can recognize a new command even after a missing period.
            why = _refuse(line)
            if why and (i == 0 or re.match(r"(?:HOST|ERASE|INSERT|INCLUDE|SCRIPT|XSAVE|BEGIN\s+PROGRAM)\b", line, re.I)):
                raise Refused(L(f"不能用 {line.split()[0].upper()}：它{why}。", f"{line.split()[0].upper()} is not allowed: it {why}."))
    bare = _bare(text)
    if macro(text):
        if not process.ready():
            raise Refused(L("PROCESS 还没有装。先用 get_process 问用户要不要下载。", "PROCESS is not installed. Use get_process to ask the user whether to download it."))
        if not re.search(r"/\s*seed\s*=\s*\d+", bare, re.I):
            raise Refused(L(f"PROCESS 要写上 /seed={SEED}，不然每次重跑的数字不一样。", f"PROCESS needs /seed={SEED}; otherwise the numbers change on every run."))
    if re.search(r"\b(?:OUT|IN|XML|MODEL|SYNTAX|PLAN|TEMPLATE|MATRIX|FROM)?FILE\s*=?\s*''|\bOUTFILE\s*=?\s*(?!\s*=?\s*\*)|/\s*WRITE\b|\b(?:OUT|IN)\s*\(\s*''|\bfile\s*\(\s*''", bare, re.I):
        raise Refused(L("不能读写文件，去掉带文件名的那一项。", "Files cannot be read or written. Remove the part that names a file."))
    if re.search(r"['\"]\s*(?:[A-Za-z]:[\\/]|\\\\|//|https?:|file:)", text, re.I):
        raise Refused(L("语法里不能有文件路径或网址。", "The syntax must not contain file paths or web addresses."))
    if re.search(r"\b(?:RV\.\w+|UNIFORM|NORMAL)\s*\(", re.sub(r"BEGIN\s+GPL.*?END\s+GPL", "", re.sub(r"^\s*/[^\n]*", "", bare, flags=re.M), flags=re.I | re.S), re.I):
        raise Refused(L("不能用随机数生成数据。", "Data must not be generated from random numbers."))
    if re.search(r"(?<![\w'])!\w", bare):
        raise Refused(L("不能用宏。", "Macros are not allowed."))
    if re.search(r"\bstatside_(?:data|copy)\b", bare, re.I):
        raise Refused(L("不用管数据集，程序会处理。", "Leave datasets alone; the program handles them."))
    for a, b in _BLOCKS:
        n, m = (sum(bool(re.match(x + r"\b", c.lstrip("+-. "), re.I)) for c in got) for x in (a, b))
        if a.startswith("BEGIN"):
            n, m = (len(re.findall(rf"^\s*{x}\b", bare, re.I | re.M)) for x in (a, b))
        if n != m:
            raise Refused(L(f"{a.split('(')[0].replace(chr(92) + 's+', ' ')} 和它的结尾没有配对。", f"{a.split('(')[0].replace(chr(92) + 's+', ' ')} is not matched by its closing command."))
    return text if text.endswith(".") else text + "."


def macro(text: str) -> bool:
    return any(re.match(r"PROCESS\s+\w+\s*=", c, re.I) for c in commands(text))


def own(text: str) -> bool:
    """Check for custom code such as chart code, matrices, or loops. Treat uncertain cases as custom code."""
    for c in commands(text):
        w = re.match(r"[+\-. ]*(\d?[A-Za-z][\w-]*)\s*([A-Za-z]*)", c)
        if c.startswith("*") or not w:
            continue
        a, b = w[1].upper(), w[2].upper()
        if a in {"DO", "END"} and b == "IF":
            continue
        if not any(a == n or len(a) >= 3 and n.startswith(a) for n in _MENU):
            return True
    return False


_PREPARE = "COMPUTE RECODE AUTORECODE IF COUNT VECTOR LOOP DO END BREAK SELECT FILTER USE SPLIT WEIGHT TEMPORARY EXECUTE STRING NUMERIC LEAVE VARIABLE VALUE MISSING FORMATS PRINT SORT AGGREGATE MATCH ADD RENAME DELETE".split()


def only_prepares(text: str) -> bool:
    """Detect steps that only prepare data. They produce no analysis output, and computed variables do not carry over to the next step."""
    words = [m[1].upper() for c in commands(text) if not c.startswith("*") and (m := re.match(r"[+\-. ]*([A-Za-z][\w-]*)", c))]
    return bool(words) and all(any(w == n or len(w) >= 3 and n.startswith(w) for n in _PREPARE) for w in words)


ALONE = lambda: L("每一步都在新的数据副本上单独跑，算出来的变量带不到下一步：把 COMPUTE、RECODE、LOOP 和用到它们的分析写在同一步的 syntax 里。", "Each step runs on its own fresh copy of the data, so new variables do not carry over: put COMPUTE, RECODE or LOOP in the same step as the analysis that uses them.")


def asks_first(steps: list[dict]) -> list[dict]:
    """Every submitted syntax block needs review, including menu commands."""
    return [s for s in steps if s.get("method") == "syntax"]


def effects(text: str) -> list[str]:
    """Highlight common changes on the working copy without trusting the tool title."""
    words = {m[1].upper() for c in commands(text) if (m := re.match(r"[+\-. ]*([A-Za-z]+)", c))}
    actions = (
        ("SELECT FILTER USE SAMPLE", L("筛选样本", "case selection")),
        ("SPLIT", L("拆分分组", "split groups")),
        ("WEIGHT", L("加权设置", "case weights")),
        ("RECODE AUTORECODE", L("变量重编码", "recoding")),
        ("COMPUTE COUNT IF RANK", L("计算变量", "calculated variables")),
        ("AGGREGATE SORT DELETE VARSTOCASES CASESTOVARS", L("整理行或列", "changes to rows or columns")),
    )
    return [label for names, label in actions if any(_is(word, names.split()) for word in words)]


def axes(text: str, names: dict[str, list[str]]) -> None:
    """Check each axis label against the variable actually plotted. names maps variables to labels. Swapped labels can silently misrepresent the chart."""
    for g in re.findall(r"BEGIN\s+GPL(.*?)END\s+GPL", text, re.I | re.S):
        real = lambda v: max((n for n in names if n.upper() in v.upper()), key=len, default="")
        cols = {a: real(v) for a, v in re.findall(r"DATA\s*:\s*(\w+)\s*=\s*col\s*\(.*?name\s*\(\s*[\"']([^\"']+)[\"']", g, re.I)}
        at = re.search(r"position\s*\((?:\s*[\w.]+\s*\()*\s*([A-Za-z]\w*)\s*(?:\*\s*([A-Za-z]\w*))?", g, re.I)
        if not at:
            continue
        for n, label in re.findall(r"axis\s*\(\s*dim\s*\(\s*(\d)\s*\).*?label\s*\(\s*[\"']([^\"']*)[\"']", g, re.I):
            var = cols.get(at[int(n)] or "") if int(n) in (1, 2) else ""
            says = lambda v: any(x and x.lower() in label.lower() for x in names.get(v, []))
            if var and not says(var) and any(says(v) for v in cols.values() if v and v != var):
                raise Refused(L(f"第 {n} 条轴画的是 {var}（{names[var][0]}），你写的名字却是“{label}”，写反了。改对再来。", f"Axis {n} shows {var} ({names[var][0]}), but you labelled it “{label}”. The labels are swapped; fix them."))


def draws(text: str) -> bool:
    return bool(re.search(r"^\s*(?:GRAPH|GGRAPH|XGRAPH|PPLOT|TSPLOT|CURVEFIT)\b|/\s*(?:PLOT|HISTOGRAM|BARCHART|SCATTERPLOT)\b", _bare(text), re.I | re.M))


def wrap(text: str, keep: str = "", scores: tuple = (), color: bool = False) -> str:
    """Run on a copy, then restore the original dataset and SPSS settings. Fix the random seed for reproducibility.

    Use the built-in SPSS APA template by default for publication charts. For integer score columns
    in scores, omit redundant .00 suffixes on axes. This affects presentation only, leaving data unchanged.
    """
    chart = draws(text)
    return "\n".join([f"DATASET COPY {COPY} WINDOW=HIDDEN.", f"DATASET ACTIVATE {COPY}.", "PRESERVE.", f"SET RNG=MT MTINDEX={SEED}.", *([f"SELECT IF ({keep} = 1)."] if keep else []), *([f"INSERT FILE='{PROC}'."] if macro(text) else []),
                      *([STYLE] if chart and not color else []), *([f"FORMATS {' '.join(scores)} (F8.0)."] if scores and re.search(r"^\s*(?:GRAPH|GGRAPH)\b", _bare(text), re.I | re.M) else []),
                      text, "RESTORE.", f"DATASET ACTIVATE {DATA}.", f"DATASET CLOSE {COPY}."])


def _apa() -> Path | None:
    from . import spss
    where = spss.home() or next(iter(spss.installed()), None)
    return next((f for f in (where / "Looks/APA_Styles.sgt", where / "template/APA_Styles.sgt") if f.is_file()), None) if where else None


def named(text: str, name: str) -> str:
    """Substitute the actual dataset name and file paths on this computer."""
    text = re.sub(rf"(?<=DATASET ACTIVATE ){DATA}(?=\.)", lambda _: name, text)
    q = lambda f: f.as_posix().replace("'", "''")
    if STYLE in text:
        look = _apa()
        text = text.replace(STYLE, f"SET CTEMPLATE='{q(look)}'.") if look else unstyled(text)
    return text.replace(f"INSERT FILE='{PROC}'.", f"INSERT FILE='{q(process.ready() or Path(PROC))}'.")


def unstyled(text: str) -> str:
    """Avoid hard-coding the template path in the reproduction package because SPSS installation paths vary."""
    return text.replace(STYLE + "\n", "")


def uses(text: str, name: str) -> bool:
    return bool(re.search(rf"(?<![\w.@#$]){re.escape(name)}(?![\w@#$])", _bare(text), re.I))
