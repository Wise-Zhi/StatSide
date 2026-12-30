"""Display-only section headings for the SPSS syntax navigator.

A section belongs to one actual question object. Repeating identical words,
truncating the view, or undoing a turn cannot move it to a different request.
"""
from __future__ import annotations

import re

from . import chats
from .lang import L


class Section(list):
    """The transcript, terminal, exports and model still see the original list of strings."""

    def __init__(self, lines, titles):
        super().__init__(lines)
        self.titles = tuple(titles)


TITLE_LIMIT = 48


def reference(value):
    return type(value) is str and bool(re.fullmatch(r"SS-[A-F0-9]{8}", value))


def title(value) -> str:
    """Accept the model's complete single-line heading or discard it, without rewriting it."""
    if type(value) is not str or not 0 < len(value) <= TITLE_LIMIT:
        return ""
    text = value.strip(" ")
    if not text or not text[0].isalpha() or "--" in text:
        return ""
    # Permit prose punctuation and identifiers such as Q3 or Q12_R. Do not
    # admit standalone figures, line breaks, bidi controls or syntax delimiters.
    for i, char in enumerate(text):
        if char.isalpha() or char in " _-–−·、，,()（）：":
            continue
        previous = text[i - 1]
        if char in "'’" and previous.isalpha():
            continue
        if char.isascii() and char.isdigit() and previous.isascii() and (previous.isalnum() or previous == "_"):
            continue
        return ""
    return text


def mark(log, question, session, previous, topic=""):
    """Attach one complete AI heading to the question that committed the output."""
    if question is None or session.analysis_hold:
        return
    refs = []
    for key, record in session.done.items():
        if record is previous.get(key):
            continue
        try:
            if session.review_issue(record) or not reference(record.get("record_ref")):
                return
            refs.append(record["record_ref"])
        except (KeyError, TypeError, AttributeError, IndexError, ValueError):
            return
    if not refs:
        return
    labels = (summary,) if (summary := title(topic)) else tuple(refs)
    for at in range(len(log) - 2, -1, -1):
        if log[at] is question and question[0] == "我":
            attach(log, at, labels)
            return


def attach(log, index, labels):
    data = log[index][1]
    if isinstance(data, chats.Question):
        # Keep undo snapshots and the turn transcript free of side effects.
        data = chats.Question(data, data.original, data.clarification)
        data.titles = tuple(labels)
        log[index] = ("我", data)
    else:
        log[index] = ("我", Section(data, labels))


def saved(log):
    """A parallel display index, not assistant memory or executable input."""
    return {str(i): list(text.titles) for i, (who, text) in enumerate(log)
            if who == "我" and getattr(text, "titles", ())}


def restore(chat):
    index = chat.get("outline")
    log = [(who, list(lines)) for who, lines in chat["log"]]
    chats.restore_dialog(log, chat)
    for at, (who, _) in enumerate(log):
        labels = index.get(str(at)) if isinstance(index, dict) else None
        if (who == "我" and isinstance(labels, list) and 0 < len(labels) <= 100
                and all(reference(x) or title(x) for x in labels)):
            attach(log, at, labels)
    return log


def heading(text):
    return " · ".join(getattr(text, "titles", ()))


def paragraph(rows):
    """Keep visual breathing room without starting a new SPSS command.

    An empty line creates a new navigator entry. A nonbreaking space looks
    blank but remains within the current section. Never apply this to code.
    """
    body = []
    for row in rows:
        if not row.strip():
            if body and body[-1] != SPACE:
                body.append(SPACE)
            continue
        body.append(row + SPACE if row.endswith(".") else row)
    if body and body[-1] == SPACE:
        body.pop()
    return body


SPACE = "\u00a0"
