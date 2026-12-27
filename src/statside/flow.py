"""逐字出字：算出先写什么、后面一个一个打什么。不碰窗口，窗口那半在 desk.Window。"""

from __future__ import annotations

import re

from .display import EDITOR_PROMPTS

RATE = 60.0   # 每秒出几个字。嫌快嫌慢只改这一个数
SOFT = 8.0    # 一次回答大约最多打几秒，更长的越打越快
STEP = 1 / 30  # 多久打一小批
ROW = 6.0     # 选项和代码整行出，一行顶这么多个字的时间
DOWN, END = 0x28, 0x23
OPTION = re.compile(r"\s+(?:\d{1,2}|/\w+|@\d)\s{2,}\S")


def due(seconds: float, total: float) -> float:
    """开始这么久以后，该打到第几个字。"""
    if total <= RATE * SOFT:
        return RATE * seconds
    if seconds >= SOFT:
        return total
    return RATE * seconds + (total / SOFT - RATE) * seconds * seconds / SOFT


def turn(lines: list[str]) -> int:
    """找到最新一条提问，兼容旧版星号标签。普通 SPSS 注释不算新一轮。"""
    return max((i for i, x in enumerate(lines) if x.startswith(EDITOR_PROMPTS)), default=-1)


def fresh(old: list[str], new: list[str], start: int, stop: int) -> dict[int, str]:
    """new 的 start 到 stop 行里，哪些是窗口里还没有的：{行号: 这一行已经有的前半截}。"""
    a, b = turn(old), turn(new)
    have = old[a + 1:] if a >= 0 and b >= 0 and old[a] == new[b] or a < 0 and b < 0 else []
    seen, out = set(have), {}
    for i in range(start, stop):
        if not new[i].strip() or new[i] in seen:
            continue
        kept = "" if out else max((x for x in seen if x.strip() and new[i].startswith(x)), key=len, default="")  # 上次打到一半的接着打
        out[i] = kept
    return {} if any(ord(c) > 0xFFFF for i in out for c in new[i]) else out  # 表情符号一次送不进去


def events(lines: list[str], new: dict[int, str], whole: set[str]) -> list[tuple[str | int, float]]:
    """要送的字和按键，后面是各占多少时间。光标先放在第一行新字的末尾。"""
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
    """送了这些以后窗口该是什么样。"""
    out, at = list(lines), first
    for x, _ in done:
        if x == DOWN:
            at += 1
        elif isinstance(x, str):
            out[at] += x
    return out
