"""Only explicit, single-use approvals belong here. Plain messages go to the Harness."""

import re


CONFIRM_SCORE = re.compile(r"确认计分|confirm scoring", re.I)
CLEAN = re.compile(r"[/／、]clean(?:[ \t\r\n]+(.+))?", re.I | re.S)
APPLY_CLEAN = re.compile(r"[/／、]clean apply", re.I)
OPEN_CLEAN = re.compile(r"[/／、]clean open", re.I)
CLEAN_CONFIRM = re.compile("|".join((APPLY_CLEAN.pattern, OPEN_CLEAN.pattern)), re.I)
UNDO_WORD = re.compile(r"[/／、]undo word", re.I)
YES = re.compile(r"可以|同意|yes", re.I)
NO = re.compile(r"不用|不读|不换|拒绝|取消|no|cancel", re.I)
CORRECT = re.compile(r"对|correct", re.I)
GO = ("就按这个做", "Go ahead with this plan")
ONLY = re.compile(r"(?:只做第|only do number)\s*(\d+)\s*条?", re.I)
NUMBER = re.compile(r"([1-9]|10)[ \t]*[.。、]?")
MENTION = re.compile(r"[@＠][ \t]*([1-9])(?=$|[ \t])[ \t]*")
REFERENCE = re.compile(r"(?:参照组|reference group) (.+)", re.I)


def reference_level(text, levels):
    """A label has to match a displayed value verbatim, including case and spaces."""
    match = REFERENCE.fullmatch(text)
    return match[1] if match and match[1] in levels else None


def approval(text):
    """Exact replies shared by the terminal and editor, never guesses about intent."""
    return text in GO or any(pattern.fullmatch(text) for pattern in (YES, CORRECT, ONLY, NUMBER))
