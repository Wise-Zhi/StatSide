"""Keyboard navigation for the one currently displayed syntax-editor menu.

The editor can also contain numbered output, pasted text and old conversations.
Only rows handed to us by the active prompt have an action. No text is interpreted.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from .lang import L


RUN_QUESTION = ("尚未运行。请确认范围和方法。", "Not run yet. Confirm scope and method.")
SCORE_QUESTION = ("计分方式、题目范围和反向题对吗？",
                  "Are the scoring rules, items, bounds and reverse keys correct?")


class Option(str):
    """A display row with an ephemeral choice number. JSON history drops the type."""

    def __new__(cls, number: int, label: str):
        obj = super().__new__(cls, f"  {number}  {label}")
        obj.number, obj.label = number, label
        return obj

    def __getnewargs__(self):
        return self.number, self.label


@dataclass(frozen=True)
class Menu:
    owner: object
    row: object
    labels: tuple[str, ...]
    values: tuple[str, ...]
    custom: bool
    numbered: bool = True

    def same(self, other) -> bool:
        return bool(isinstance(other, Menu) and self.owner is other.owner and self.row is other.row
                    and self.values == other.values and self.labels == other.labels and self.custom == other.custom)

    def move(self, pos, by):
        if not by:
            return -1
        n = len(self.values) + int(self.custom)
        return ((pos if pos >= 0 else -1 if by > 0 else 0) + by) % n

    def paint(self, lines, pos):
        """Paint a separate chooser only for explicitly supplied controls."""
        output = []
        first = True
        for line in lines:
            if isinstance(line, Option):
                if first:
                    first = False
                    question = output.pop() if output and output[-1] in (*SCORE_QUESTION, *RUN_QUESTION) else ""
                    if question:
                        output.extend([heading(), question, ""])
                    else:
                        if output and output[-1]:
                            output.append("")
                        output.extend([heading(), ""])
                label = line[2:] if self.numbered else line.label
                line = choice_row(label, line.number - 1 == pos)
            output.append(line)
        if self.custom:
            output.append(choice_row(L("其他要求…", "Something else…"), pos == len(self.values)))
        return output


def heading():
    return L("──  请选择  ────────────", "──  Choose one  ─────────")


def choice_row(label, chosen):
    return ("  ▶  " if chosen else "  ○  ") + label


# Keep a real prompt before the hint. SPSS starts a new navigator entry
# after a whitespace-only line and otherwise lists the keyboard instructions.
PROMPT = "> "
_NEUTRAL = ("  按 ↑ 或 ↓ 开始选择，也可直接输入", "  Press ↑ or ↓ to choose, or type a reply")
_SELECTED = ("  ↑↓ 切换    Enter 确认或发送输入的文字    Esc 取消选择",
             "  ↑↓ Move    Enter Choose or send typed text    Esc Clear")
_DRAFT = ("  Enter 发送输入的文字", "  Enter Send typed text")
# A language change must not make an already rendered input line disappear.
_SUFFIX = "(?:" + "|".join(map(re.escape, (*_NEUTRAL, *_SELECTED, *_DRAFT))) + ")"
_FIELD = re.compile("^" + re.escape(PROMPT) + r"([^\n]*)(?=\n{1,2}" + _SUFFIX + r"\n+\Z)", re.M)


def field(text):
    return _FIELD.search(text)


def current(desk):
    """The terminal owns its own focus. Saved menus never re-arm on /resume."""
    if desk.term or desk.menu or desk._failed_key or desk._cleaning or desk._clean_delivery:
        return None
    if desk.archive:
        # Only controls belonging to the current history page. Never revive
        # a button from the text of a stored conversation.
        return desk.archive.keyboard()
    if desk.choosing:
        return Menu(desk, None, (), ("1", "2"), False)
    if not desk.log:
        return None
    row = desk.log[-1]
    if desk.guide:
        if desk.guide.step == desk.guide.key_typed:
            return None
        actions = desk.guide.rows
    elif desk._prompt_visible():
        if desk._scope_offer is not None:
            return Menu(desk._scope_offer, row, tuple(row[1]), (L("确认范围", "confirm scope"),), True, numbered=False)
        actions = desk.choices or desk.offer
    else:
        return None
    labels = tuple(line for line in row[1] if isinstance(line, Option))
    if not actions or tuple(x.number for x in labels) != tuple(range(1, len(actions) + 1)):
        return None
    return Menu(actions, row, labels, tuple(str(x.number) for x in labels), not desk.guide,
                numbered=bool(desk.guide or desk.offer or len(labels) > 5))


def past_prompt(lines):
    """Fold expired controls in the editor, preserving the original transcript.

    Match only our own complete UI strings on StatSide rows. A saved transcript
    contains plain strings with no live Option objects or execution privileges.
    """
    from . import tool_review

    if len(lines) > 1 and lines[-1] in tool_review.SCOPE_HINT:
        return lines[:-1]
    for i, line in enumerate(lines):
        if i and line in SCORE_QUESTION and i + 1 < len(lines):
            controls = lines[i + 1:]
            if all(s.startswith(f"  {n}  ") for n, s in enumerate(controls, 1)):
                return lines[:i]
    return lines


def fit(text, width, measure):
    """Truncate a status label only, never an option or an instruction."""
    text = " ".join(text.split())
    if sum(map(measure, text)) <= width:
        return text
    left = width - measure("…")
    for at, c in enumerate(text):
        left -= measure(c)
        if left < 0:
            return text[:at].rstrip() + "…"
    return text


def hint(index=-1, *, drafting=False):
    return L(*(_DRAFT if drafting else _NEUTRAL if index < 0 else _SELECTED))
