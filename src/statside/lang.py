"""Choose Chinese or English. Keep translations together in calls such as L("Chinese", "English").

Start with the Windows display language, then reuse the last conversation language. Detect language locally.
Accept input in either language regardless of the current reply language.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

HOME = Path(os.environ.get("STATSIDE_HOME") or Path.home() / ".statside")
_texts: list[tuple] = []


def _windows_ui() -> int:
    import ctypes
    return ctypes.windll.kernel32.GetUserDefaultUILanguage()


def system_language() -> str:
    """Read the system UI language directly without inferring it from the keyboard layout, data, or decimal separator."""
    try:
        return "zh" if (_windows_ui() & 0x3ff) == 0x04 else "en"
    except (AttributeError, OSError):
        return "en"


def _last(home: Path = HOME) -> str:
    try:
        saved = (home / "language").read_text(encoding="ascii").strip()
        if saved in {"zh", "en"}:
            return saved
    except (OSError, UnicodeError):
        pass
    return system_language()


now = os.environ.get("STATSIDE_LANG", "").lower()
if now not in {"zh", "en"}:
    now = _last()


def L(zh, en):
    return zh if now == "zh" else en


def live(space: dict, **make) -> None:
    """Recompute module-level strings when the language changes. Use live(globals(), name=lambda: L(...))."""
    for name, f in make.items():
        space[name] = f()
        _texts.append((space, name, f))


def use(new: str) -> bool:
    global now
    if new == now or new not in {"zh", "en"}:
        return False
    now = new
    for space, name, f in _texts:
        old, value = space[name], f()
        if isinstance(old, dict):  # Update in place because other modules may already hold references.
            old.clear()
            old.update(value)
        elif isinstance(old, list):
            old[:] = value
        else:
            space[name] = value
    return True


COMMON = re.compile(r"\b(?:does|do|did|is|are|was|were|what|which|how|why|the|an?|by|between|and|of|in|to|with|my|me|please|can|you|show|run|write|there)\b", re.I)
ALONE = {"correct", "details", "detail", "rerun", "hello", "hi", "remove", "keep", "none"}
_ASK_EN = re.compile(r"^(?:please\s+)?(?:does|do|did|is|are|was|were|what|which|how|why|can|could|would|"
                     r"show|find|list|read|open|run|explain|write|create|compare|report|check|test|give|"
                     r"describe|help|calculate|compute|analy[sz]e|summari[sz]e|use|generate|make|tell|export)\b", re.I)
_SYNTAX = re.compile(
    r"^(?:STATSIDE|DATASET|DATA LIST|GET|SAVE|T-TEST|FREQUENCIES|DESCRIPTIVES|EXAMINE|CROSSTABS|"
    r"CORRELATIONS|NONPAR CORR|REGRESSION|LOGISTIC REGRESSION|GLM|UNIANOVA|ONEWAY|RELIABILITY|"
    r"FACTOR|COMPUTE|EXECUTE|RECODE|VALUE LABELS|VARIABLE LABELS|MISSING VALUES|STRING|FORMATS|"
    r"SELECT IF|SPLIT FILE|WEIGHT|FILTER|SORT CASES|DO IF|END IF|IF|OMS|OMSEND|BEGIN PROGRAM|"
    r"END PROGRAM|TITLE|SET|SHOW|DISPLAY|OUTPUT|PROCESS|NPAR TESTS|MIXED|MATCH FILES|DEFINE)\b", re.I)


def preference(text: str) -> str:
    """Handle standalone language requests locally. Route requests that include statistical questions through the usual workflow."""
    x = text.strip().lower().strip(" 。.!！")
    zh = re.fullmatch(r"(?:请|请你)?(?:改用|切换到|换成|使用|用)?(中文|汉语|英语|英文)(?:回答|回复|交流|显示|作答|对话)?", x)
    if zh:
        return "en" if zh[1] in {"英语", "英文"} else "zh"
    en = re.fullmatch(r"(?:please\s+)?(?:(?:reply in|respond in|answer in|switch to|use)\s+)?(english|chinese)(?:,?\s+please)?", x)
    return ({"chinese": "zh", "english": "en"}[en[1]] if en else "")


def guess(text: str) -> str:
    """Detect the message language. Return an empty string for ambiguous input such as "Q3 Q7" or "yes". Default to English for fixed text in other languages."""
    x = text.strip()
    if not x or x.startswith(("/", "／", "、")):
        return ""
    if (_SYNTAX.match(x) and (x.endswith(".") or "=" in x or "\n" in x)) or x.startswith(("* ", "/*", "```")):
        return ""
    requested = preference(x)
    if requested:
        return requested
    x = re.sub(r"""https?://\S+|@\S+|[A-Za-z]:[\\/].*|\\\\\S+|\S+\.(?:sav|zsav|xlsx?|csv|docx?|sps|spv|txt|pdf)\b""", " ", x, flags=re.I)
    x = re.sub(r"\b\w*[_0-9]\w*\b", " ", x).strip()
    if re.search(r"(?:请|改|使)?用英文(?:写|回答|回复|解释|输出|生成|报告)|\b(?:answer|reply|respond|write|report)\s+in English\b", x, re.I):
        return "en"
    if re.search(r"(?:请|改|使)?用中文(?:写|回答|回复|解释|输出|生成|报告)|\b(?:answer|reply|respond|write|report)\s+in Chinese\b", x, re.I):
        return "zh"
    if re.search("[\u3040-\u30ff\uac00-\ud7af]", x):  # Japanese and Korean
        return "en"
    if re.search("[\u4e00-\u9fff]", x):
        if re.search(r"[吗呢么？]|请|帮我|我想|能否|有没有|比较|之间|是否|怎么|如何|分析一下", x):
            return "zh"
        return "en" if _ASK_EN.match(x) or (re.match("[a-z]", x, re.I) and len(set(COMMON.findall(x.lower()))) >= 2) else "zh"
    if x.strip(" .!?").lower() in ALONE or re.search(r"[¿¡]", x):
        return "en"
    words = re.findall(r"[A-Za-z]{2,}", x)
    if len(words) < 2:
        return ""
    # Variable names or statistics alone do not reliably indicate the conversation language.
    return "en" if _ASK_EN.match(x) or "?" in x or len({w.lower() for w in COMMON.findall(x)}) >= 2 else ""


def remember(home: Path) -> None:
    try:
        home.mkdir(parents=True, exist_ok=True)
        (home / "language").write_text(now, encoding="ascii")
    except OSError:
        pass
