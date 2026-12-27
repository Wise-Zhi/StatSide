"""Determine what to display immediately and what to type character by character. desk.Window handles the window itself."""

from __future__ import annotations

import re

from .display import EDITOR_PROMPTS

RATE = 60.0   # Adjust this value alone to change the typing rate in characters per second.
SOFT = 8.0    # Approximate seconds per reply at most. Longer replies speed up as they appear.
STEP = 1 / 30  # Interval between batches
ROW = 6.0     # Show choices and code one line at a time, charging this many characters of typing time per line.
DOWN, END = 0x28, 0x23
OPTION = re.compile(r"\s+(?:\d{1,2}|/\w+|@\d)\s{2,}\S")


def due(seconds: float, total: float) -> float:
    """Return the target character position after the given elapsed time."""
    if total <= RATE * SOFT:
        return RATE * seconds
    if seconds >= SOFT:
        return total
    return RATE * seconds + (total / SOFT - RATE) * seconds * seconds / SOFT


def turn(lines: list[str]) -> int:
    """Find the latest question, accepting legacy asterisk labels. Ordinary SPSS comments do not start a new turn."""
    return max((i for i, x in enumerate(lines) if x.startswith(EDITOR_PROMPTS)), default=-1)


def fresh(old: list[str], new: list[str], start: int, stop: int) -> dict[int, str]:
    """Map lines in new between start and stop that are incomplete or absent in the window to their visible prefixes as {line number: existing prefix}."""
    a, b = turn(old), turn(new)
    have = old[a + 1:] if a >= 0 and b >= 0 and old[a] == new[b] or a < 0 and b < 0 else []
    seen, out = set(have), {}
    for i in range(start, stop):
        if not new[i].strip() or new[i] in seen:
            continue
        kept = "" if out else max((x for x in seen if x.strip() and new[i].startswith(x)), key=len, default="")  # Resume the partially typed line.
        out[i] = kept
    return {} if any(ord(c) > 0xFFFF for i in out for c in new[i]) else out  # An emoji cannot be sent in one operation.


def events(lines: list[str], new: dict[int, str], whole: set[str]) -> list[tuple[str | int, float]]:
    """Return text and keystrokes with their time costs. Start with the caret at the end of the existing prefix on the first affected line."""
    out: list[tuple[str | int, float]] = []
    for i in range(min(new), max(new) + 1):
        if i > min(new):
            out.append((DOWN, 1.0))
        if i in new:
            rest = lines[i][len(new[i]):]
            if new[i] and i > min(new):
                out.append((END, 0.0))
            out += [(rest, ROW)] if lines[i] in whole or OPTION.match(lines[i]) else [(c, 1.0) for c in rest]
    return out


def after(lines: list[str], first: int, done: list[tuple[str | int, float]]) -> list[str]:
    """Return the expected window contents after sending these events."""
    out, at = list(lines), first
    for x, _ in done:
        if x == DOWN:
            at += 1
        elif isinstance(x, str):
            out[at] += x
    return out
