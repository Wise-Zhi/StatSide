"""SPSS 里的“AI Assistant”窗口：打开数据只读一遍，不做检验；问什么才算什么。

窗口是 SPSS 自己的语法窗口，用官方脚本接口读写。结果表格留在查看器里，人话只写在这个窗口里。
"""

from __future__ import annotations

import copy
import ctypes
import difflib
import hashlib
import json
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unicodedata
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

from . import __version__, ai, calling, chats, clean, connect, dock, find, flow, free, lang, look, naming, plan, process, results, sense, single, spss, word
from .data import DataError, load, to_sav_bytes
from .display import EDITOR_MARK, brief, pair, prompt, review_output, units
from .inside import _name
from .lang import L, live
from .memory import DEFAULT
from .server import Session, _rules

live(globals(), HINT=lambda: L("  / 命令", "  / commands"))
live(globals(), HOW=lambda: [L("输入文件名、文件夹名或路径。", "Enter a file name, a folder name or a path.")])
BOX = re.compile(r"\n> ?([^─]*)\n─{9,}[^─]*$")  # 输入框里的字
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
YES = re.compile(r"(可以|行|好|好的|同意|嗯|读|读吧|换|换吧|ok(ay)?|y|yes|yep|sure|go ahead)[的吧啊了。！!.]*", re.I)
NO = re.compile(r"(不|不用|不要|不行|不可以|不同意|别|算了|n|no|nope|no thanks|never mind)[了吧读换。！!.]*", re.I)
FIX = ("反向题不对", "the reverse items are wrong")
CORRECT = re.compile(r"(反向题)?(是)?(对|没错|没问题|正确)(的|了)?[。！]*|(that'?s |that is |they'?re |they are |all )?(correct|right)[.!]*", re.I)
STOP = re.compile(r"(停|停下|停止|别算了|别想了|stop|esc|cancel)[吧。.!！]*", re.I)
WORD = re.compile(r"报告|文档|文件|(?<![a-z])(?:word|docx|report|document|file)(?![a-z])", re.I)
AXIS = re.compile(r"(?:[^。！？!?；;\n.]|\.(?=\d))*(?:[横纵][轴坐]|[xy] ?轴|\b[xy][- ]?axis|(?:horizontal|vertical) axis)(?:[^。！？!?；;\n.]|\.(?=\d))*(?:[。！？!?；;]|\.(?!\d)|$)", re.I)
DRIFT = re.compile(r"(?:[^。！？!?；;\n.]|\.(?=\d))*(?:往[上下]|向[上下]|越.{1,12}越|上升|下降|[正负]相关|斜[的着]|slop|upward|downward|uphill|downhill|(?:positive|negative)(?:ly)? |goes? (?:up|down)|the (?:higher|more|lower)\b)(?:[^。！？!?；;\n.]|\.(?=\d))*(?:[。！？!?；;]|\.(?!\d)|$)", re.I)
CODE = "\x01"  # 聊天记录里以它开头的一行是代码
# 选项的原话：聊天记录可能是另一种语言时存的，两种都认
GO, CHANGE, TELL = ("就按这个做", "Go ahead with this plan"), ("要改一改", "Change something"), ("我来说研究背景", "Let me describe my research")
live(globals(), RESUMED=lambda: L("接着上次的聊天", "Continuing the last chat"))
# 只用各家 AI 通用的，不自创。后面是别家的叫法，也认
live(globals(), COMMANDS=lambda: {
    "/resume": (L("继续以前的聊天", "Resume an earlier chat"), ("/continue", "/history")),
    "/new": (L("新聊天", "Start a new chat"), ("/clear",)),
    "/undo": (L("退回上一步", "Go back one step"), ("/rewind",)),
    "/model": (L("切换模型或服务", "Switch model or provider"), ("/config", "/login", "/settings", "/connect", "/auth")),
    "/paper": (L("展开论文写法与完整数字", "Show full results for writing"), ("/results",)),
    "/check": (L("核对最近的输出表和选行", "Check tables and row selection"), ()),
    "/view": (L("切换终端与语法编辑器", "Switch terminal and syntax editor"), ()),
    "/help": (L("帮助", "Help"), ("/?",)),
})


class Closed(Exception):
    """用户关掉了 AI 的窗口。"""


Error = (DataError, plan.PlanError, ai.AIError, spss.SpssError)


def _test_key(step: dict) -> str:
    return json.dumps({k: v for k, v in step.items() if k != "reason"}, sort_keys=True)


_ROW = r"(?:检验行|选行|\b(?:test )?row\b)"
_ORDER = r"(?:差值方向|方向|组序|组别顺序|\b(?:direction|(?:subtraction|group) order)\b)"
_FIELD = rf"(?:{_ROW}|{_ORDER})"
_FIELDS = rf"{_FIELD}(?:\s*(?:和|与|及|、|and)\s*{_FIELD})?"
_KEEP = re.compile(
    rf"(?:沿用|保留|保持|继续用|仍用)(?:上次|之前|原来|刚才)?的?\s*{_FIELDS}"
    rf"|{_FIELDS}\s*(?:(?:保持)?不变|不改|照旧|同上|跟上次一样|和上次一样)"
    rf"|\b(?:keep|use)\s+(?:the )?(?:same |previous |last ){_FIELDS}"
    rf"|\bkeep\s+(?:the )?{_FIELDS}\s+(?:unchanged|the same)", re.I)


def _keep_contrast(q: str) -> set[str]:
    """只从这一轮明确要求沿用的字段取历史，普通的比较仍由原流程选行。"""
    kept = " ".join(m[0] for m in _KEEP.finditer(q))
    fields = {key for key, pattern in (("row", _ROW), ("order", _ORDER)) if re.search(pattern, kept, re.I)}
    if re.search(rf"(?:只|仅)(?:把|将)?{_ORDER}(?:改|换|调)|\bonly change (?:the )?{_ORDER}", q, re.I):
        fields.add("row")
    if re.search(rf"(?:只|仅)(?:把|将)?(?:{_ROW})?(?:改|换)(?:用|为|成)\s*(?:Welch|韦尔奇|(?:不假定)?等方差|合并方差|第[一二12]行)"
                 rf"|\bonly change (?:the )?{_ROW}", q, re.I):
        fields.add("order")
    return fields


def _only_test_options(q: str) -> bool:
    """没有明说因变量时，只接受单独的选行、组序指令，不能把未识别的比较当成省略。"""
    change = _KEEP.sub("", q).strip(" ，,。.!！")
    return not change or bool(re.fullmatch(
        rf"(?:(?:请|帮我)?(?:只|仅)?(?:把|将)?(?:{_FIELD})?(?:改|换|调|用|选)"
        rf"|(?:please )?(?:only )?(?:change|switch|use|set)\b)[^，,。；;？！?!\n]+", change, re.I))


def config(home: Path = DEFAULT.parent, packed: Path = Path(__file__).with_name("api.json")) -> ai.Config:
    """用户自己设了 STATSIDE_API_KEY 就用它；否则用打包时写进来的中转地址；都没有就只用本机的简单规则。"""
    e = os.environ
    if e.get("STATSIDE_API_KEY") or e.get("STATSIDE_API_URL"):
        return ai.Config(e.get("STATSIDE_API_KEY", ""), e.get("STATSIDE_API_URL") or ai.Config.base_url, e.get("STATSIDE_MODEL") or ai.Config.model)
    try:
        url = json.loads(packed.read_text(encoding="utf-8"))["url"]
    except (OSError, ValueError, KeyError):
        return ai.Config()
    me = home / "device"  # 随机编号，只用来数每天问了几次
    if not me.exists():
        home.mkdir(parents=True, exist_ok=True)
        me.write_text(secrets.token_hex(16), encoding="ascii")
    return ai.Config(me.read_text(encoding="ascii").strip(), url)


# ---------- 自动该做哪些分析 ----------

def auto_steps(profile: dict, setup: dict, ds) -> list[dict]:
    """毕业论文第四章的常规顺序：样本、信度、相关、各类人的差异。做不成的跳过，不影响别的。"""
    ctx = plan.Context(ds, setup)
    scales = [s["id"] for s in setup["scales"]]
    demo = [v["name"] for v in profile["variables"] if v["role"] == "demographic" and v["kind"] != "date"]
    refs = {n: ctx.ref(n) for n in demo}
    groups = [n for n in demo if not refs[n].continuous and 2 <= len(refs[n].levels) <= 8
              and min(ctx.valid(n).value_counts()) >= 5]  # 每组至少 5 人才比
    want = [{"method": "descriptives", "targets": [n for n in demo if refs[n].continuous or len(refs[n].levels) <= 12] + scales}]
    if scales:
        want.append({"method": "reliability", "targets": scales})
    if len(scales) > 1:
        want.append({"method": "correlation", "targets": scales})
    want += [{"method": "ttest" if len(refs[n].levels) == 2 else "anova", "group": n, "targets": scales} for n in groups if scales]
    good = []
    for s in want:
        try:
            plan.build(ds, setup, [s])
            good.append(s)
        except plan.PlanError:
            pass
    return good


# ---------- 把论文句子变成大白话 ----------

def plain(line: str) -> str:
    """只留结论，去掉数字。句子是 results.py 按固定格式写的。"""
    if lang.now == "en":
        return _plain_en(line)
    x = re.sub(r"（M = [^）]*）", "", line)
    more = re.search(r"事后比较（[^）]*）：(.*)。$", x)
    x = re.split(r"，(?:t|F|Welch F|r|rs|β|χ²)(?:\(| = )", x)[0].rstrip("。").replace("总分", "").replace("均分", "")
    m = re.fullmatch(r"(.+?)与(.+?)呈显著(正|负)相关", x)
    if m:
        return f"{m[1]}越高，{m[2]}越{'高' if m[3] == '正' else '低'}"
    x = x.replace("差异不显著", "没有明显差别").replace("差异显著", "有明显差别").replace("相关不显著", "没有明显关系")
    x = x.replace("的关联不显著", "没有明显关系").replace("的关联显著", "有明显关系")
    return x + (f"（{re.sub(r'（p[^）]*）', '', more[1])}）" if more else "")


def _plain_en(line: str) -> str:
    x = re.sub(r" \(M = [^)]*\)", "", line)
    more = re.search(r"Post hoc comparisons \([^)]*\): (.*)\.$", x)
    x = re.split(r", (?:t|F|Welch F|r|rs|β|χ²)(?:\(| = )", x)[0].rstrip(".").replace(" total score", "").replace(" mean score", "")
    for pattern, short in (
            (r"(.+) was significantly positively correlated with (.+)", r"higher \1 goes with higher \2"),
            (r"(.+) was significantly negatively correlated with (.+)", r"higher \1 goes with lower \2"),
            (r"(.+) was not significantly correlated with (.+)", r"no clear relationship between \1 and \2"),
            (r"(.+) did not differ significantly in (.+)", r"no clear difference in \2 between \1"),
            (r"(.+) differed significantly in (.+), with (.+) scoring higher", r"clear difference in \2: \3 scored higher"),
            (r"(.+) did not differ significantly", r"no clear difference between \1"),
            (r"(.+) differed significantly, with (.+) higher", r"clear difference between \1: \2 is higher"),
            (r"The effect of (.+) on (.+) was not significant", r"no clear difference in \2 by \1"),
            (r"The effect of (.+) on (.+) was significant", r"clear difference in \2 by \1"),
            (r"The association between (.+) was not significant", r"no clear relationship between \1"),
            (r"The association between (.+) was significant", r"clear relationship between \1")):
        if m := re.fullmatch(pattern, x):
            x = m.expand(short)
            break
    return x[:1].upper() + x[1:] + (" (" + re.sub(r" \(p[^)]*\)", "", more[1]) + ")" if more else "")


def shows(line: str) -> bool:
    """这一句说的是不是“显著”。"""
    return not re.search(r"不显著|\b(?:was|were) not significant|\bdid not (?:differ )?significantly", line)


def added(before: str, now: str) -> str:
    """比刚才多出来的字，在窗口哪里都算。"""
    a = 0
    while a < min(len(before), len(now)) and before[a] == now[a]:
        a += 1
    b = 0
    while b < min(len(before), len(now)) - a and before[-1 - b] == now[-1 - b]:
        b += 1
    new = now[a:len(now) - b]
    late = new.rsplit("\n", 1)[-1].lstrip() if "\n" in new else ""
    return late + new[:-len(late)] if late and now[:a].endswith(late) else new  # 打的字和后面的字开头一样时会切错位，回车应该在最后


def woven(before: str, now: str) -> str:
    """一边出字一边打，两边的字穿插在一起：挑出不是我们打的。不只是多了字，就是空的。"""
    out, i = "", 0
    for c in now:
        if i < len(before) and c == before[i]:
            i += 1
        else:
            out += c
    return out if i == len(before) else ""


def _lf(text: str | None) -> str:
    return (text or "").replace("\r\n", "\n")


def _bare(text: str) -> str:
    """去掉加载符号。"""
    return text.translate({ord(c): None for c in SPIN})


def _one(text: str) -> str:
    """并成一行。末尾留一个空格，英文正打到两个词中间。"""
    return " ".join(text.split()) + (" " if text[-1:] == " " and text.strip() and text.strip()[-1].isascii() else "")


def typed(before: str, now: str) -> str:
    """用户刚打进去的问题，按过回车才算。"""
    new = added(before, now)
    return " ".join(new.split()) if "\n" in new else ""


# ---------- 排版 ----------

def _width(c: str) -> int:
    return 2 if c not in ("●", EDITOR_MARK) and unicodedata.east_asian_width(c) in "WFA" else 1


def wrap(text: str, cols: int) -> list[str]:
    """语法窗口不会自动换行，要自己折。英文单词和数字不拆开，标点不放在行首。"""
    text = text.replace("'", "’")  # 英文撇号会让 SPSS 把后面的字全染成红色
    pad = re.match(r"\s*", text).group()
    room = max(2, cols - sum(map(_width, pad)))
    out, line, used = [], "", 0
    # 结尾标点跟前一个词一起换行，避免右侧多出半行标点。
    for w in re.findall(r"(?:" + units(text) + r"|[A-Za-z0-9.,()=<>−\-+%²']+|.)[，。、；：）！？”]*", text[len(pad):]):
        n = sum(map(_width, w))
        if used + n > room and line:
            out.append(line.rstrip())
            line, used = "", 0
        if not line and w.isspace():
            continue
        if n > room:
            # 路径或长变量名可能比整行还长。只折显示，不改记录和代码。
            for c in w:
                if used + _width(c) > room:
                    out.append(line)
                    line, used = "", 0
                line += c
                used += _width(c)
        else:
            line, used = line + w, used + n
    blank = " " * sum(map(_width, pad))
    return [(pad if i == 0 else blank) + x for i, x in enumerate([*out, line])]


def code(lines: list[str], cols: int) -> list[str]:
    """一块代码：前面空一行，SPSS 才当它是新的命令，按自己的颜色显示。选中就能复制，也能直接运行。太长的行在空格处折，SPSS 照样认。"""
    out = [L("  SPSS 语法", "  SPSS syntax"), ""]
    for x in lines:
        pad = re.match(r" *", x)[0]
        room, x = cols - 4, x.rstrip()
        while sum(map(_width, x)) > room:
            start = len(x) - len(x.lstrip())  # 从第一个字后面找空格。落在开头的空白里折不短，会一直折下去
            fits = [i for i in range(start + 1, len(x)) if x[i] == " " and not (x[:i].count("'") % 2 or x[:i].count('"') % 2)]
            at = max((i for i in fits if sum(map(_width, x[:i])) <= room), default=min(fits, default=0))
            if not at:
                break
            out.append("    " + x[:at].rstrip())
            x = pad + "    " + x[at:].lstrip()
        out.append("    " + x)
    return out


def paint(text: list[str], cols: int, lead: str = "") -> list[str]:
    out, block = [], []
    for t in [*text, ""]:
        if t.startswith(CODE):
            block.append(t[1:])
            continue
        if block:
            out += [*([""] if out and out[-1].strip() else []), *code(block, cols), *([""] if t else [])]
            block = []
        if lead and not out:
            # 先预留角色标记的宽度。续行只留空白，不重复标记。
            pad = sum(map(_width, lead))
            first, *rest = wrap(" " * pad + t, cols)
            out += [lead + first[pad:], *rest]
        else:
            out += wrap(f"  {t}" if t else "", cols)
    return out[:-1]


def reverse_hint(scale: dict, confirmed: bool) -> str:
    """尚未独立核对计分键时，不把筛查阴性或无法判断写成无反向题。"""
    if scale["reverse"]:
        return L("反向题 ", "reversed ") + " ".join(scale["reverse"])
    if confirmed:
        return L("无反向题", "none reversed")
    if scale.get("reverse_basis") == "too_few":
        return L("完整答卷不足 20 份，按问卷核对", "Fewer than 20 complete cases. Check the scoring key.")
    if scale.get("reverse_basis") == "screened":
        return L("未检出候选", "no candidates flagged")
    return L("反向题未判定，按问卷核对", "Not assessed. Check the scoring key.")


SHOWN = 40  # 窗口里只画最近这么多条，更早的还存着


class Desk:
    """只管内容，不碰 SPSS；bridge 是能执行 state / write / snapshot / run 的函数。"""

    def __init__(self, bridge, store: Path | None = DEFAULT, cfg: ai.Config | None = None, window=None, brain=None):
        self.home = store.parent if store else DEFAULT.parent
        self.brain = brain                  # 给出 Agent 的函数；没有就用简单模式
        self.chat = chats.new("")
        self.jump: dict | None = None       # 数据打开以后要接着的聊天
        self.pending: tuple | None = None   # 等用户点头的事
        self.told = ""                      # 上次告诉 AI 的数据情况
        self.why = ""                       # 反向题是照什么设的
        self.back: list[tuple] = []         # 撤回用
        self.half = ""
        self.guide = None                   # 正带着用户一步步填东西
        self.glance = ""                    # 上一眼看到的窗口
        self.next = ""                      # 忙的时候已经按回车发出来的话，忙完接着答
        self.busy = ""                      # 忙的时候那行字
        self.saying: list[str] = []         # AI 正在写的，写完一句放一句
        self.listening = None               # 正在回答的 AI
        self.early: list[str] = []          # SPSS 已经算出来、AI 还在写说明时先给看的
        self.menu: list[str] = []           # 打了 / 或 @ 以后列在输入框下面的
        self.entered = False                # 正在重画时按了回车
        self.beat = lambda: None            # 报平安，免得被当成卡死了
        self.spot, self.late = (), False    # 输入框在哪，光标要不要补放
        self.choices: list[str] = []        # 列出来让用户打数字选的，选了等于打了那句话
        self.live: list[str] = []           # 用户说这句话之前正列着的选项
        self.agreed: list[dict] = []        # AI 列的方案，等用户同意
        self.names: list[str] = []          # @1 @2 指的文件
        self.turning = threading.Lock()
        self.spun = False
        self.owed: tuple | None = None      # 位置空好了、字还没打出来的
        self.behind = False                 # AI 又写了几句，还没放进窗口
        self.pouring = False                # 有没有一条线程在慢慢出字
        self.hurry = False                  # 别的步骤等着用窗口，出字先停一下
        self.halt = False                   # 按了 Esc，但现在没有 AI 可停
        self.drawn, self.width = 56, 0      # 上次按多宽排的版；上一眼看到多宽
        self.missed = self.was_front = False
        self.bridge, self.window = bridge, window or Window()
        self.terminal = terminal
        self.term = None           # 在自己的终端里聊；没有就在语法窗口里聊
        self.choosing = False      # 首屏只选交互界面，不进入聊天或载入数据
        self.fixing = False        # 刚问了哪些是反向题，下一句就是题号
        self.suggest = naming.suggest
        self.first = isinstance(brain, Brain) and not connect.known(self.home)  # 第一次用，先带着走一遍
        # 对话窗由 Brain 选择服务，跳过 AI 时不再让旧版接口从环境变量取 Key。
        self.s = Session(cfg or (ai.Config() if isinstance(brain, Brain) else config()), store, self._run)
        self.log: list[tuple[str, list[str]]] = []
        self.key = self.seen = None
        self.data: dict = {}
        self.setup: dict = {}
        self.history: list[dict] = []
        self._last_test: tuple | None = None  # 用户最近的比较；导出时补跑旧步骤不能覆盖它
        self.full: list[str] = []  # 做过的分析，带数字
        self.stamp = ""            # 数据的指纹
        self.sure = False
        self.shown = ""
        self.raw: str | None = None  # 上次看到的窗口原文，写之前拿来核对有没有变
        self.cols, self.gone = 56, 0
        self.offer: list = []        # 列出来等用户选的，每个是要做的事
        self.looked = ""             # 上次找的名字
        self.asking = False          # 这句话之前是不是正问着
        self.asked: list = []        # 刚问的“要不要”，第一个是要，最后一个是不要

    def start(self, view: str) -> None:
        """只在新会话调用。未指定界面时先在 SPSS 的语法窗口里选择。"""
        if view == "choose":
            self.choosing = True
        elif view == "terminal":
            self.enter()
        elif view != "editor":
            raise ValueError(view)

    def choose_view(self, value: str) -> None:
        value = value.strip().lower().rstrip(".。")
        if value in {"1", "１", "语法", "编辑器", "语法编辑器", "editor", "syntax editor"}:
            view = "editor"
        elif value in {"2", "２", "终端", "独立终端", "terminal"}:
            view = "terminal"
        else:
            if requested := lang.preference(value):
                self.speak(requested)
            return self.draw()  # 不回显、不写进历史，也不当成对话传给模型
        self.start(view)
        self.choosing = False
        self.shown, self.raw, self.next, self.owed = "", None, "", None

    # ---------- 和 SPSS 来往 ----------

    def _run(self, syntax: str, link: dict) -> bytes:
        with tempfile.TemporaryDirectory(prefix="statside-", ignore_cleanup_errors=True) as d:
            f = Path(d) / "result.xml"
            out = self.bridge(op="run", file=f.as_posix(), syntax=syntax, quiet=True, **link)
            if out.get("gone") or out.get("changed"):
                raise spss.DataChanged(L("数据刚刚变了，我重新读一遍。", "The data just changed. I am reading it again."))
            link.update({k: out[k] for k in ("cases", "variables") if k in out})
            if not out.get("done"):
                raise spss.SpssError(L("SPSS 没有交回结果，请看看有没有对话框没关。", "SPSS did not return a result. Is a dialog box still open?"))
            return f.read_bytes()

    def _open(self, info: dict, keep: bool = False) -> None:
        with tempfile.TemporaryDirectory(prefix="statside-", ignore_cleanup_errors=True) as d:
            f = Path(d) / "data.sav"
            out = self.bridge(op="snapshot", file=f.as_posix(), name=info["name"])
            if not out.get("done"):
                raise spss.SpssError(L("没能读到数据，请看看 SPSS 里有没有对话框没关。", "I could not read the data. Is a dialog box still open in SPSS?"))
            content = f.read_bytes()
        title = (Path(info["path"]).stem or info["name"]) + ".sav"
        p = self.s.open(title, content, {k: out[k] for k in ("path", "name", "cases", "variables")})
        self._last_test = None
        ds = self.s.ds  # 我们自己加的得分列已经去掉了，不算数据变了
        self.stamp = hashlib.sha256((ds.frame.to_csv(index=False) + repr(ds.variables)).encode("utf-8", "replace")).hexdigest()[:16]
        self.data = info
        if not keep:
            use = p["saved"] or {"scales": p["scales"], "missing": p["missing_codes"], "clean": []}
            self.setup = {k: use[k] for k in ("scales", "missing", "clean")}
            self.history = []
            self.sure = bool(p["saved"])  # 反向题有没有人看过

    def _lay(self, busy: str) -> tuple[list[str], int, int, set[str]]:
        """窗口里的话，不含最底下的输入框：（每一行，用户最后那句之后从哪行开始，到哪行为止，哪些行是代码）。"""
        if self.choosing:
            return ["* StatSide.", "", L("  1  语法编辑器", "  1  Syntax Editor"),
                    L("  2  独立终端", "  2  Terminal"), ""], 0, 0, set()
        lines, start, whole = [], 0, set()
        for who, text in [*self.log[-SHOWN:], *([("AI", [*self.saying, *([""] if self.saying and self.early else []), *self.early])] if busy and (self.saying or self.early) else [])]:
            content = text or [""]
            if content[0].startswith(CODE):
                content = ["", *content]
            body = paint(content, self.cols, prompt(who == "我", editor=True))
            lines += [*body, ""]
            if who == "我":
                start = len(lines)
            elif any(t.startswith(CODE) for t in text):
                whole |= {x for t in text if t.startswith(CODE) for x in code([t[1:]], self.cols)[2:]}
        stop = len(lines)
        if busy and self.half.strip():  # 趁忙打的字也要看得见
            lines += [*wrap(f"> {' '.join(self.half.split())}", self.cols), ""]
        return lines, start, stop, whole

    def _tail(self, busy: str) -> str:
        """忙的时候最底下那一行。"""
        return L(f" {busy}… (esc 中断)", f" {busy}… (esc to interrupt)")

    def draw(self, typing: str = "", busy: str = "") -> None:
        """像终端：旧的在上，新的在下，两条线夹着输入框。提问用竖条，回答用圆点。
        AI 新说的话先空着，再一个字一个字打进去；打不了就一次写好。"""
        if self.term:
            now = [*self.saying, *([""] if self.saying and self.early else []), *self.early] if busy else []
            self.term.sensitive = bool(self.guide and self.guide.step == self.guide.key_typed)
            self.busy = busy or self.busy
            if self.term.alive():  # 用户关掉了的话，下一眼就退出
                self.term.show([*self.log[-SHOWN:], *([("AI", now)] if now else [])], busy=busy, status=" ".join(self.status()).strip().replace("  |  ", " · "), typing=typing or None)
            return
        lines, start, stop, whole = self._lay(busy)
        self.entered = False
        new = {} if self.choosing else self._new(lines, start, stop, typing)
        blank = [new.get(i, x) for i, x in enumerate(lines)] if new else lines
        typing, clean = self._put(blank, typing, busy)
        self.owed = None
        if new and clean:
            self.owed = (lines, new, whole, typing, busy)
            if not busy or not self.pouring:  # 忙的时候由转圈那条线程慢慢打，别让 SPSS 等
                typing = self._pour()
        elif new:
            typing, _ = self._put(lines, typing, busy)
        if self.owed is None:
            self._place(busy)
        if self.entered and not busy and typing.strip():  # 重画的时候打好按了回车
            self.next = typing.strip()

    def _place(self, busy: str) -> None:
        """光标放回输入框，窗口也就跟着滚到底。窗口在后面时 SPSS 不理按键，等它到前面再放一次。"""
        n = self.shown.count("\n") + 1
        self.was_front = self.window.front()
        self.late = not self.was_front
        self.missed = (self.window.home(n) if busy else self.window.box(*self.spot)) is False
        if not self.was_front:
            getattr(self.window, "sink", lambda n: None)(n)

    def _new(self, lines: list[str], start: int, stop: int, typing: str) -> dict[int, str]:
        """哪几行要一个字一个字打。"""
        ready = getattr(self.window, "ready", None)
        if not ready or typing and self.window.typing() or not self.shown.strip() and len(self.log) > 1 or self.shown and self.drawn != self.cols:
            return {}
        new = flow.fresh(self.shown.split("\n"), lines, start, stop)
        return new if new and ready() else {}

    def _put(self, lines: list[str], typing: str, busy: str) -> tuple[str, bool]:
        """整个写一遍。返回（输入框里的字，写完时窗口是不是正好就是写的那样）。"""
        old, self.busy = self._tail(self.busy), busy or self.busy
        getattr(self.window, "rest", lambda: None)()  # 刚送的按键先让它走完，不然会和写窗口撞上
        for go in range(30):
            if busy:
                foot = [self._tail(busy), ""]  # 末尾留空行，否则一改最后一行 SPSS 就自己补换行，会被当成按了回车
            else:
                rule = "─" * int(self.cols * 0.72)
                below = self.menu or self.status() or [HINT]
                foot = [rule, f"> {typing}", rule, *below, ""]
            out = self.bridge(op="write", text="\n".join([*lines, *foot]), was=self.raw if go < 29 else None)
            was, self.raw = self.raw, out.get("text", "")
            now, sent = _lf(self.raw), "\n".join([*lines, *foot])
            if out.get("moved"):
                late = _bare(added(_lf(was), now)).replace(_bare(old), "", 1)  # 写之前那一瞬间打的字
            elif now != sent and now.endswith(sent) and sent.strip():  # 刚写完光标在最前面，那一瞬间打的字落在了那里
                late = now[:-len(sent)]
            else:
                break
            if busy:
                self.half += late
            else:
                self.entered = self.entered or "\n" in late
                typing = _one(typing + late)
        sent, back = "\n".join([*lines, *foot]), _lf(self.raw)
        self.shown = sent if not back.strip() or back.count("\n") > sent.count("\n") or added(sent, back) else back  # 刚写完就有人打字或按了回车，要算用户打的
        self.drawn = self.cols
        self.spot = () if busy else (len(lines) + len(foot), len(below))
        return typing, self.shown == sent == back and not self.entered

    def _pour(self, stop=lambda: False) -> str:
        """把空着的那几行一个字一个字打出来。返回输入框里的字。用户一打字，剩下的就一次写完，他打的字放进输入框。"""
        lines, new, whole, typing, busy = self.owed
        self.owed = None
        todo, first, before = flow.events(lines, new, whole), min(new), self.shown.split("\n")
        n, why = self.window.pour(len(before), len(before) - 1 - first, todo, stop, not busy, self.beat)
        want = "\n".join(flow.after(before, first, todo[:n]))
        late = self._settle(want, why == "hands" or self.window.unsure, busy) if n or why == "hands" else None
        if late == "" and why in {"done", "stop"}:
            return typing
        if busy:
            with self._free() as ok:
                if not ok:  # SPSS 正算着，等它算完再补上剩下的
                    self.behind = True
                    return typing
        if busy:
            self.half += late or ""
        elif late:
            self.entered = self.entered or "\n" in late
            typing = _one(typing + late)
        if busy and late:
            lines = self._lay(busy)[0]
        typing, _ = self._put(lines, typing, busy)
        return typing

    def _settle(self, want: str, hands: bool, busy: str) -> str | None:
        """等送的字都进去了再看一眼。返回用户趁机打的字；窗口不是该有的样子、又不是用户打的，就是 None。"""
        with self._free(not busy) as free_now:
            if not free_now:  # SPSS 正算着，看不了，下次写之前会核对
                self.raw, self.shown = want.replace("\n", "\r\n") if "\r\n" in (self.raw or "") else want, want
                return ""
            end = time.monotonic() + 1
            while True:
                text = self.bridge(op="state").get("text")
                now = _lf(text)
                if now == want or time.monotonic() > end:
                    break
                time.sleep(0.03)
        self.raw, self.shown = text, want
        if now == want or text is None:
            return ""
        new = added(want, now)
        if len(now) == len(want) + len(new) and (hands or re.sub(r"[\s)\]}'\"’”]", "", new)):
            return new
        return (woven(want, now) or self.late_words(want, now)) if hands else None

    @contextmanager
    def _free(self, wait: bool = False):
        """SPSS 正算着的时候不去读写窗口：False 就是现在不行。"""
        one = getattr(self.bridge, "one", None)
        ok = one.acquire(blocking=wait) if one else True
        try:
            yield ok
        finally:
            if one and ok:
                one.release()

    def say(self, *text: str, who: str = "AI") -> None:
        self.log.append((who, list(text)))
        del self.log[:-chats.KEEP]

    def pick(self, title: str, options: list) -> list[str]:
        """列选项。每个是一句话，或者（显示的字，等于打了什么）。"""
        two = [x if isinstance(x, tuple) else (x, x) for x in options]
        self.choices, self.offer = [b for _, b in two], []
        return [title, *(f"  {i}  {a}" for i, (a, _) in enumerate(two, 1))]

    def work(self, note: str, f, ask: str) -> None:
        """先说在做什么，符号一直转，做完换成结果。用户趁这时打的字留着。"""
        self.say(ask if len(ask) <= 300 else L(f"{ask[:120]}…（一共 {len(ask)} 个字）", f"{ask[:240]}… ({len(ask)} characters in all)"), who="我")
        self.half, self.spun, self.menu, self.early = "", False, [], []
        self.saying, self.behind, self.halt, self.hurry = [], False, False, False
        self.draw(busy=note)
        done = threading.Event()
        self.pouring = bool(getattr(self.window, "ready", None)) and not self.term
        spin = threading.Thread(target=self._spin, args=(done,), daemon=True)
        esc = threading.Thread(target=self._watch, args=(done,), daemon=True)
        if self.pouring:
            self.window.escaped()  # 开工以前按的不算
        if self.pouring or self.term:
            esc.start()
        spin.start()
        try:
            f()
        except Error as e:
            self.say(str(e))
        except ConnectionError:  # SPSS 关了
            raise
        except Exception as e:  # 没料到的错也不能让窗口死掉
            self.oops(e)
        finally:
            done.set()
            spin.join()
            self.pouring = False
        self._catch()
        late = " ".join(self.half.split())
        if STOP.fullmatch(late):  # 刚好已经写完了，没什么可停的
            self.half = late = ""
        if "\n" in self.half and late and not any(x.fullmatch(late) for x in (YES, NO, CORRECT, re.compile(r"[1-9@／/].?"))):
            self.next, late = late, ""  # 数字和“可以”不替他发：选项可能已经换了
        self.draw(late)
        self.keep()

    def oops(self, e: Exception) -> None:
        """记到本机的文件里，方便以后查。"""
        try:
            f = self.home / "errors.txt"
            old = f.read_text(encoding="utf-8")[-20000:] if f.exists() else ""
            self.home.mkdir(parents=True, exist_ok=True)
            f.write_text(old + time.strftime("\n%Y-%m-%d %H:%M:%S\n") + "".join(traceback.format_exception(e)), encoding="utf-8")
        except (OSError, UnicodeError):
            pass
        self.say(L("出了点问题，这一步没做成。再试一次；还是不行就关掉 SPSS 重新打开。", "Something went wrong and this step was not done. Try again; if it keeps happening, restart SPSS."))

    def _catch(self) -> None:
        """忙的时候用户打的字先收着。终端自己会排队。"""
        if self.term:
            return
        end = time.monotonic() + (0.4 if getattr(self.window, "fresh", lambda: False)() else 0)  # 刚送的字可能还在路上
        while True:
            self.raw = self.bridge(op="state").get("text")
            now = _lf(self.raw)
            if _bare(now) == _bare(self.shown) or time.monotonic() >= end:
                break
            time.sleep(0.03)
        self.half += self.late_words(self.shown, now)
        self.shown = now or self.shown

    def late_words(self, before: str, now: str) -> str:
        """忙的时候多出来的字，去掉加载符号和“正在算…”。用户点到别处时符号可能落在别的行上，所以两边都先去掉再比。"""
        a, b = _bare(before), _bare(now)
        new = added(a, b)
        if len(b) != len(a) + len(new):  # 不止一处变了，一行一行比
            x, y, new = a.split("\n"), b.split("\n"), ""
            for kind, i, j, k, m in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
                if kind == "replace":
                    new += "".join(added(p, q) for p, q in zip(x[i:j], y[k:m]) if len(q) > len(p))
                    k += j - i
                if kind in {"replace", "insert"} and m > k:
                    new += "\n" + "\n".join(y[k:m])
        for x in (self._tail(self.busy), f" {self.busy}…"):
            new = new.replace(_bare(x), "", 1)
        return new

    def stage(self, note: str, early: list[str] | None = None) -> None:
        """忙到哪一步了。early 是已经算出来、可以先看的。"""
        if self.halt and not self.listening:
            from . import agent
            raise agent.Stopped(L("停下了。", "Stopped."))
        self.early = early or self.early
        self.hurry = True
        with self.turning:
            self.hurry = False
            self._catch()
            self.draw(busy=note)
            self.spun = self.behind = False

    def status(self) -> list[str]:
        """最底下一行：用的哪个 AI、开着哪份数据、做过几项检验。"""
        if self.choosing:
            return ["  1 / 2  +  Enter"]
        if not isinstance(self.brain, Brain) or self.guide:
            return []
        h, n = connect.house(self.home), sum(self.chat["tests"].values())
        parts = [f"{connect.name(h.who)} · {h.model}" if h else L("未连接 AI · /model", "No AI connected · /model")]
        if self.key and self.data and self.s.profile:
            parts.append(L(f"{self.s.profile['rows']} 份", f"{self.s.profile['rows']} responses"))
        if self.full:
            parts.append(L("/paper 写法", "/paper results"))
        elif n:
            parts.append(L(f"检验 {n} 项", f"{n} test{'' if n == 1 else 's'}"))
        parts += [self.file.name or self.data["name"]] if len(parts) > 1 and self.data else []
        line = "  " + "  |  ".join(parts)
        if not self.term and sum(map(_width, line)) > self.cols:  # 终端按实际像素裁剪
            while sum(map(_width, line)) > self.cols - 2:
                line = line[:-1]
            line += "…"
        return [line]

    def hearing(self, said: str) -> None:
        """AI 每写完一句，核对过就先放出来。没写完的那句不放，免得数字还没核对就被看见。"""
        from . import agent
        done = "".join(agent._parts(said)[:-1])
        if not self.listening:
            return
        lines = self.vet(done, self.listening.box)[0]
        if lines == self.saying:
            return
        self.saying, self.behind = lines, True
        if self.term:
            with self.turning:
                if self.listening:
                    self.draw(busy=self.busy)
            return
        if self.pouring:  # 那条线程会按节奏放出来
            return
        with self.turning, self._free() as ok:
            if ok and self.listening:
                self._show()

    def _show(self) -> None:
        """忙的时候把新的几句放进窗口。"""
        self.behind = False
        self.window.touched = self.window.unsure = False
        self._catch()
        self.draw(busy=self.busy)
        self.spun = False

    def vet(self, said: str, box) -> tuple[list[str], bool, bool]:
        """AI 的话先核对：SPSS 没给过的数字、和结果说反的句子都删掉。返回（剩下的，有没有说反，有没有乱写数字）。"""
        from . import agent
        both = agent.split_code(said)
        if any(c for c, _ in both):  # 话照样核对，代码原样放
            out, wrong, cut = [], False, False
            for c, x in both:
                if c and agent.is_syntax(x):
                    out += [CODE + y.rstrip() for y in x.strip("\n").split("\n")]
                    continue
                a, b, d = self.vet(re.sub(r"```\w*", "", x), box)
                out, wrong, cut = out + a, wrong or b, cut or d
            return out, wrong, cut
        got, wrong = box.results, False
        current = [y for x in got if "tables" not in x for y in x["sentences"]]
        if current or (not got and not self.chat.get("tables")):
            said = agent.qualify(said, current or self.full)
        heads = {self.s.profile["rows"], *(n for x in got for k in ("people", "not_answered") for n in x[k].values())}
        heads |= {int(n) for x in got for n in x["groups"]}
        if not got and (latest := self._recent_result()):
            # 纯追问没有新工具返回。只从当前数据、当前计分的最近原表取数，不从用户的问句猜人数。
            from . import tools
            for step in latest["result"]["steps"]:
                heads.update(tools.people(step).values())
                heads.update(tools.groups(step))
        said, cut = agent.honest(re.sub(r"[*#`]+", "", said), " ".join([*box.facts, " ".join(map(str, heads)), *(y for _, t in self.log[-SHOWN:] for y in t)]), heads, loose=bool(self.chat.get("tables")))
        if not self.chat.get("tables"):  # AI 写的分析没有现成的句子，不知道哪项显著，比不了
            said, wrong = agent.agrees(said, {shows(x) for x in self.full if re.search(r"\bp\s*[=<]", x)})
        # 谁高谁低、正相关负相关说反了的也删
        parts = agent._parts(said)
        known = sense.order([*self.full, *(y for x in got for y in x["sentences"])]) | {tuple(p) for x in got for p in x.get("higher_lower", [])}
        kept = sense.signs(sense.directions(parts, known), [*self.full, *(y for x in got for y in x["sentences"])])
        if len(kept) < len(parts):
            said, wrong = "".join(kept), True
        # 删掉无法核对的数字后，剩下的长段落仍要整理。核对提示在 think 中单独显示。
        if current and not wrong:
            said = brief(said, box.q, box.steps, got)
        return [x.strip() for x in said.splitlines() if x.strip()], wrong, cut

    def _stop_asked(self) -> bool:
        """用户在 AI 想的时候打了“停”。SPSS 正算着就先不看，免得加载符号卡住。"""
        with self._free() as ok:
            return ok and self._stop_typed()

    def _stop_typed(self) -> bool:
        if "\n" in self.half and STOP.fullmatch(self.half.strip()):  # 正出字的时候打的，已经收进来了
            self.half = ""
            return True
        now = _lf(self.bridge(op="state").get("text"))
        late = self.late_words(self.shown, now)
        if "\n" not in late or not STOP.fullmatch(late.strip()):
            return False
        self.shown = now  # 这个字不留到后面
        return True

    def _interrupt(self) -> None:
        """叫停。AI 马上停；已经交给 SPSS 的那一步只能等它算完，后面的不再做。"""
        me, self.listening = self.listening, None
        if me:
            self.halt = False
            me.stop()
        else:
            self.halt = True

    def _escaped(self) -> bool:
        """按了 Esc。关掉终端也算，别让 AI 白跑。"""
        return self.term.stopped() or not self.term.alive() if self.term else self.window.escaped()

    def _watch(self, done: threading.Event) -> None:
        """只看有没有按 Esc，而且只在 SPSS 的窗口在最前面时算数。"""
        while not done.wait(0.05):
            if self._escaped() or self.halt and self.listening:
                self._interrupt()

    def _spin(self, done: threading.Event) -> None:
        i = 0
        while not done.is_set():
            self.beat()
            with self.turning:
                if self.term:  # 转圈、出字、排队都由终端自己管
                    pass
                elif self.owed:
                    self._pour(lambda: self.hurry or done.is_set())
                    self.owed = None
                    self._place(self.busy)
                    self.spun = False
                elif self.behind or i % 5 == 4 or getattr(self.window, "touched", False) or getattr(self.window, "unsure", False):
                    with self._free() as ok:
                        if ok:
                            self._look()
                if not self.term and not self.owed:
                    self.spun = self.window.spin(SPIN[i % len(SPIN)], self.spun) is not False or self.spun
                if not self.term and self.listening and i % 4 == 3 and self._stop_asked():
                    self._interrupt()
            i += 1
            done.wait(0.2 if not self.behind else 0.02)

    def _look(self) -> None:
        """忙的时候隔一会儿看一眼窗口：空了、符号落错行了、用户打过字、有新的几句，都重新写好。"""
        if self.behind:
            return self._show()
        st = self.bridge(op="state")
        text, cols = st.get("text"), st.get("cols") or self.cols
        if text is None or getattr(self.window, "typing", lambda: False)():
            return
        steady, self.width = cols == self.width, cols
        now, busy = _lf(text), _bare(self._tail(self.busy))
        signs = [x for x in now.split("\n") if x != _bare(x) and x not in self.shown]
        lost = len(signs) > 1 or any(x[1:] != busy for x in signs)
        if lost or _bare(now) != _bare(self.shown) or steady and cols != self.drawn:
            self.cols = cols
            self._show()
        elif getattr(self.window, "touched", False):
            self.window.touched = False
            self._place(self.busy)
            self.spun = bool(signs)
        self.window.unsure = False

    def keep(self) -> None:
        """把聊天存下来。存不了也不耽误用。"""
        if self.key:
            self.chat |= {"data": self.data.get("path") or "", "log": [list(x) for x in self.log], "setup": self.setup, "sure": self.sure, "why": self.why, "full": self.full,
                          "choices": self.choices, "agreed": self.agreed, "lang": lang.now}
            try:
                chats.save(self.home, self.chat)
            except OSError:
                pass

    # ---------- 隔一会儿看一眼 ----------

    def tick(self) -> None:
        self.beat()
        if self.next:
            q, self.next = self.next, ""
            return self.hear(q)
        file = None if self.guide or self.choosing else handed(self.home)
        if file:
            return self.work(L("稍等", "One moment"), lambda: self.load(file), L(f"打开 {file.name}", f"Open {file.name}"))
        if self.term and not self.term.alive():  # 关掉终端就是不用了
            raise Closed
        term = wanted(self.home)
        if self.choosing and term is not None:
            return self.choose_view("2" if term else "1")
        if term is not None and term != bool(self.term):
            return self.switch(term)
        if term and self.term:  # 又打了一次 STATSIDE TERMINAL.
            self.tidy()
            self.term.front()
        state_args = {"data": False} if self.choosing else ({"chat": False} if self.term else {})
        st = self.bridge(op="state", **state_args)
        self.raw = st.get("text")
        self.cols = st.get("cols") or self.cols
        if self.first and not self.log and not self.choosing:
            from .welcome import Guide
            self.first, self.guide = False, Guide(self, first=True)
            self.guide.start()
            return self.draw()
        d = {} if self.choosing else (st.get("data") or {})
        key = (d["path"], d["name"]) if d.get("variables") and d.get("cases") else None
        if key != self.key and not self.guide:
            if key != self.seen:  # 连着两次一样才动手，免得赶上文件正在打开
                self.seen = key
                return
            self.key = key
            self.asked, self.offer, self.choices, self.agreed, self.pending = [], [], [], [], None
            if not key:
                self.data, self.setup = {}, {}
            if key:
                self.log, self.back, self.pending, self.why = [], [], None, ""
                self.work(L("正在读数据", "Reading the data"), lambda: self.begin(d), L(f"打开 {origin(d['path']).name or d['name']}", f"Open {origin(d['path']).name or d['name']}"))
            return
        if self.term:
            return self.listen()
        text = st.get("text")
        if text is None and self.shown:  # 用户把窗口关了，就是不用了。想用时在 SPSS 里再叫
            self.gone += 1
            if self.gone > 1:
                raise Closed
            return
        self.gone = 0
        if text is None or not self.shown:  # 上次没正常关，旧窗口还开着：里面是以前写的，不是用户刚打的
            if not self.log and not self.choosing:
                self.greet()
            self.draw()
            return
        text = text.replace("\r\n", "\n")
        here = self.window.front()
        if self.was_front and not here:  # 刚写完窗口就被查看器盖住了，按键可能没送到
            self.missed = True
        self.was_front = False
        if self.late and here or self.missed:
            self.late = self.late and not here
            self.missed = self.window.box(*self.spot) is False
        steady, self.width = st.get("cols") == self.width, st.get("cols")
        if steady and self.cols != self.drawn and not self.menu and "\n" not in added(self.shown, text) and not self.astray(text) and not getattr(self.window, "typing", lambda: False)():
            return self.draw(self.box(text))  # 用户把窗口拉宽拉窄了，按新的宽度重排
        if self.guide and self.guide.step == self.guide.key_typed and connect.looks_like_key(self.box(text)) and self.paused(text):
            return self.hear(self.box(text))  # 粘贴了 Key，不用等他按回车
        whole = self.gather(text)
        if whole is not None:
            return self.hear(whole) if whole else None
        q, box, new = typed(self.shown, text), self.box(text), added(self.shown, text).lstrip()
        if self.menu:
            if q and box:  # 菜单开着时，框里原来就有 / 或 @
                self.hear(box)
            elif not box:  # 删掉了，或者只按了回车
                self.menu = []
                self.draw()
        elif "\n" in added(self.shown, text) and box and not self.astray(text):  # 框里可能原来就留着半句，整句一起算
            self.hear(box)
        elif not self.choosing and new.strip() and new.strip() in "/／、@＠":  # 光标不在输入框里也认
            if not self.paused(text):
                return
            new = new.strip()
            self.menu = self.options(new)
            self.draw("@" if new in "@＠" else "/")
        elif q:
            self.hear(self.box(self.shown) + q)  # 线被打断时框认不出来，框里原来的半句别丢
        elif self.astray(text) and self.paused(text):  # 打到输入框外面，或者把线弄断了：收进框里，画面复原
            out = self.outside(text)
            late = (new if out is None else out).replace("─", "").replace(HINT.strip(), "")
            self.draw(_one(f"{box or self.box(self.shown)}{late}"))

    def listen(self) -> None:
        """终端里发来的话。"""
        if not self.log:
            self.greet()
            return self.draw()
        if self.guide and self.guide.step == self.guide.key_typed and connect.looks_like_key(self.term.typed().strip()):
            q = self.term.typed().strip()  # 粘贴了 Key，不用等他按回车
            self.term.show(self.log[-SHOWN:], typing="")
            return self.hear(q)
        q = self.term.take()
        if q and q.strip():
            self.hear(q.strip())

    def switch(self, term: bool, carry: bool = True) -> None:
        """终端和语法编辑器换着用，聊天是同一份。没发出去的半句也带过去。"""
        self.next, self.menu = "", []
        if term:
            half = self.box(_lf(self.bridge(op="state").get("text"))) if carry else ""
            self.enter()
            self.shown = ""
        else:
            half = self.term.typed() if carry else ""
            self.leave()
            self.raw, self.gone, self.cols, self.owed = None, 0, 56, None
        if not self.log:
            self.greet()
        self.draw(half)
        if not term:
            getattr(self.window, "rise", lambda: None)()

    def enter(self) -> None:
        """打开自己的终端，关掉聊天用的语法窗口。开在上次的位置，不动用户别的窗口。"""
        self.term = self.terminal()
        try:
            size = int((self.home / "font-size").read_text(encoding="ascii"))
            if 11 <= size <= 28:
                self.term.size = size
        except (OSError, ValueError):
            pass
        self.term.on_menu(self.complete)
        self.label()
        try:
            x, y, w, h = map(int, (self.home / "window").read_text(encoding="ascii").split())
            self.term.open((x, y, w, h))
        except (OSError, ValueError):
            self.term.open()
        self.cols = 400  # 换行由终端自己管
        self.tidy()

    def label(self) -> None:
        self.term.on_switch(lambda: ask_for(self.home, False), L("语法编辑器", "Syntax Editor"))

    def leave(self) -> None:
        """关掉终端，记住它在哪、多大。"""
        old, self.term = self.term, None
        if old:
            old.close()
            try:
                (self.home / "window").write_text(" ".join(map(str, old.rect() or ())), encoding="ascii")
                if hasattr(old, "size"):
                    (self.home / "font-size").write_text(str(old.size), encoding="ascii")
            except OSError:
                pass

    def tidy(self) -> None:
        if not isinstance(self.bridge, Inside):  # 那几版 SPSS 的连接就是从那个窗口里跑起来的，不能关
            self.bridge(op="clear")

    def complete(self, typed: str) -> list[tuple[str, str]]:
        """打了 / 或 @ 时列的东西：（填进去的字，说明）。"""
        if typed.startswith("/"):
            return [(k, v[0]) for k, v in COMMANDS.items() if k.startswith(typed.split()[0].lower())] if " " not in typed else []
        if not self.data.get("path"):
            return []
        some = [p.name for kind in agent_near(self.folder())[::-1] for p in kind]
        return [("@" + n, "") for n in some if typed[1:].lower() in n.lower()][:9]

    def gather(self, text: str) -> str | None:
        """窗口刚重画时光标还没放好，那一瞬间打的字会落在框外，拼回去。没有这种情况就是 None，还没按回车是空的。"""
        stray = self.outside(text)
        if stray is None:
            return None
        had, has = self.box(self.shown), self.box(text)
        if stray and had and has == had and not self.menu:  # 前半句已经收进框里，后半句又打在外面
            return had + stray if text.count("\n") > self.shown.count("\n") else None
        if not stray or len(stray) > 20 or has == had or not has.startswith(had):
            return None
        return had + stray + has[len(had):] if text.count("\n") > self.shown.count("\n") else ""

    def outside(self, text: str) -> str | None:
        """打在输入框外面的字。认不出框在哪（线被打断了）就是 None。"""
        a, b = (BOX.search("\n" + x) for x in (self.shown, text))
        if not a or not b:
            return None
        parts = lambda m, x: (("\n" + x)[:m.start(1)], ("\n" + x)[m.end(1):])
        return "".join("".join(added(x, y).split("\n")) for x, y in zip(parts(a, self.shown), parts(b, text))).lstrip()

    def paused(self, text: str) -> bool:
        """连着两眼都一样，才是停下来了。还在打字时重画窗口会丢字。"""
        same, self.glance = text == self.glance, text
        return same

    def astray(self, text: str) -> bool:
        """输入框以外的地方被动过。"""
        a, b = (BOX.search("\n" + x) for x in (self.shown, text))
        rest = lambda m, x: re.sub(r"\s+", "", ("\n" + x)[:m.start(1)] + ("\n" + x)[m.end(1):])
        return not a or not b or rest(a, self.shown) != rest(b, text)

    def box(self, text: str) -> str:
        """输入框里现在的字。"""
        m = BOX.search("\n" + text)
        return _one(m[1]) if m else ""

    def options(self, sign: str) -> list[str]:
        if sign not in "@＠":
            return [f"  {k:<10}{v[0]}" for k, v in COMMANDS.items()]
        self.names = []
        if self.data.get("path"):
            from . import agent
            self.names = [p.name for kind in agent.near(self.folder())[::-1] for p in kind][:9]
        if not self.names:
            return [L("  还没有能选的文件，先打开数据", "  No files to pick yet. Open some data first")]
        cut = lambda n: n if sum(map(_width, n)) <= 40 else n[:14] + "…" + n[-8:]
        return [*(f"  @{i}  {cut(n)}" for i, n in enumerate(self.names, 1)), L("  例：@1 有哪些反向题", "  e.g. @1 which items are reversed")]

    def begin(self, d: dict) -> None:
        """数据打开了：聊过就接着聊，没聊过就开个新的。"""
        self._open(d)
        jump, self.jump = self.jump, None
        old = jump if jump and os.path.normcase(jump["data"]) == os.path.normcase(d["path"]) else chats.latest(self.home, d["path"])
        if not old or not self._restore(old):
            self.chat = chats.new(d["path"]) | {"stamp": self.stamp}
            self.full = []
            self._name_scales()
            return self.say(*self.overview())
        if self.chat["plans"] and self.chat["stamp"] not in {"", self.stamp}:
            return self.say(RESUMED + L("。但数据和上次不一样了，前面的结果不能用了。", ". But the data has changed since then, so the earlier results no longer hold."), self._contrast_warning() or L("“重新算”可按现在的数据重做。", "“rerun” redoes them with the current data."))
        self.say(RESUMED + ("" if self.sure else L("。反向题还没确认", ". Reverse-scored items not confirmed")))

    def _restore(self, old: dict) -> bool:
        try:
            plan.Context(self.s.ds, old["setup"])
        except (*Error, KeyError, TypeError):  # 数据改过，旧的设置对不上了
            return False
        self.chat, self.setup, self.sure, self.why, self.full = old, old["setup"], old["sure"], old["why"], old["full"]
        self.s.done.clear()
        self._last_test = None
        if not self._contrast_warning():
            self._restore_contrasts()
        log = [(who, list(text)) for who, text in old["log"]]
        while len(log) >= 2 and log[-1][1][0].startswith(("接着上次的聊天", "Continuing the last chat")):  # 只是打开看了一眼的，不越攒越多
            del log[-2:]
        self.log = log + self.log
        self.back, self.pending, self.choices, self.agreed = [], None, old["choices"], old["agreed"]
        self.speak(old["lang"])
        return True

    def _contrast_warning(self) -> str:
        """数据变过时，即便组码还在，所代表的组也可能互换。"""
        if self.chat["stamp"] in {"", self.stamp}:
            return ""
        for q, steps in self.chat["plans"]:
            if not any(s.get("method") == "ttest" for s in steps):
                continue
            try:
                resolved = plan.retain_contrast(self.s.ds, self.setup, steps, q)
                if not any("order" in s for s in resolved):
                    continue
            except plan.PlanError:
                pass
            return L("数据变了，无法确认原来的组码和方向。请用 /new 开新聊天，按当前组名写明哪组减哪组和检验行。",
                     "The data changed. I cannot verify the original group codes. Please use /new and specify the row and subtraction order using current group labels.")
        return ""

    def _restore_contrasts(self) -> None:
        """旧聊天只在问题里写了选行和组序。补齐后再与已运行的步骤比较，不提交检验。"""
        plans, counts, latest = [], self.chat["tests"], []
        keys = {}
        for q, steps in self.chat["plans"]:
            try:
                resolved = plan.retain_contrast(self.s.ds, self.setup, steps, q)
            except plan.PlanError:  # 保留暂时无法重算的步骤，交给 redo 处理
                resolved, latest = steps, []
            else:
                latest = resolved
            for old, new in zip(steps, resolved):
                if old.get("method") == "ttest" and (key := _test_key(old)) in counts:
                    keys.setdefault(key, set()).add(_test_key(new))
            if [q, resolved] not in plans:
                plans.append([q, resolved])
        # 旧版可能把默认检验和指定选行的检验算在同一个键下。
        for key, replacements in keys.items():
            count = counts.pop(key)
            for new_key in replacements:
                counts.setdefault(new_key, count)
        self.chat["plans"] = plans
        self._remember_test(latest if self.stamp and self.stamp == self.chat["stamp"] else [])

    def speak(self, new: str) -> None:
        """只换交流语言和临时量表名。已完成的检验从本会话输出换写，不重新提交。"""
        if not lang.use(new):
            return
        lang.remember(self.home)
        if self.term:
            self.label()
        for x in self.nameless():
            x["name"] = L("量表", "Scale ") + re.search(r"\d+", x["name"])[0]
        if not self.key or not self.s.done:
            return
        before = self._result_blocks()
        if not self.s.reword(self.setup):
            return  # 不能可靠换写时保留原文
        after = self._result_blocks()
        # 只换能精确对上的统计段，聊天原文、用户变量名和历史回放保持原样。
        end = len(self.full)
        for key, old in reversed(before.items()):
            new_block = after.get(key)
            if not new_block:
                continue
            for i in range(end - len(old), -1, -1):
                if self.full[i:i + len(old)] == old:
                    self.full[i:i + len(old)] = new_block
                    end = i
                    break

    def _result_blocks(self) -> dict[tuple, list[str]]:
        return {(run_id, i): [title, *(f"  {line}" for line in item["lines"] or [item["verdict"]]), ""]
                for run_id, run in self.s.done.items()
                for i, (title, item) in enumerate(zip(run["titles"], run["result"]["steps"]))}

    def hear(self, q: str) -> None:
        q = q.strip()
        if self.choosing:
            return self.choose_view(q)
        if self.command(q) == self.toggle_view:
            return self.toggle_view()
        if self.guide:
            if not self.command(q):
                return self.guide.hear(q)
            self.guide = None
        elif connect.contains_key(q):  # 别当成问题发出去
            from .welcome import Guide
            self.guide = Guide(self)
            return self.work(L("稍等", "One moment"), lambda: self.guide.got_key(q), "[API Key]")
        if requested := lang.preference(q):
            self.speak(requested)
            return self.work(L("稍等", "One moment"), lambda: self.say(L("好，接下来用中文。", "I’ll reply in English.")), q)
        self.speak(lang.guess(q))
        at = re.match(r"[@＠]\s*([1-9])(?!\d)\s*", q)
        if at and not self.names:  # 打得快，菜单还没弹出来
            self.options("@")
        if at and int(at[1]) <= len(self.names):  # @1 换成真的文件名
            name, rest = self.names[int(at[1]) - 1], q[at.end():]
            if not rest and Path(name).suffix.lower() not in find.EXT:
                rest = L("读一下，核对量表名字和反向题", "Read this and check the scale names and reverse-scored items")
            q = f"@{name} {rest}".strip()
        n = re.fullmatch(r"\s*([1-9])\s*[.。、]?\s*", q)
        if n and self.choices and not self.offer:
            if int(n[1]) > len(self.choices):
                return self.work(L("稍等", "One moment"), lambda: self.say(L(f"只有 1 到 {len(self.choices)}，再选一次。", f"Pick a number from 1 to {len(self.choices)}.")), q)
            q = self.choices[int(n[1]) - 1]
        cmd = self.command(q)
        if cmd:
            if self.asked:
                self.asked, self.offer = [], []  # 旧预览的同意不能留给下一条命令
            return self.work(L("稍等", "One moment"), cmd, q)
        self.back = [*self.back, (list(self.log), copy.deepcopy(self.setup), self.sure, self.why, self.choices, self.agreed, self.pending)][-10:]
        self.live, self.choices = self.choices, []
        job = self.wants_file(q)
        if self.asked and not job:
            job = self.asked[0] if YES.fullmatch(q) or re.fullmatch(r"要|是的?|写吧?|下载吧?|同意，?下载|agree( and download)?|download( it)?", q, re.I) else self.asked[-1] if NO.fullmatch(q) else None
        self.asking = bool(self.asked)
        self.asked, self.offer = [], [] if self.asked else self.offer  # 说了别的就当没问过
        if self.key and not job and not self.chat["title"] and len(q) > 3:
            self.chat["title"] = q[:24]
        self.work(L("正在找", "Searching") if job else L("正在想", "Thinking") if self.brain else L("正在算", "Calculating"), job or (lambda: self.answer(q)), q)

    # ---------- 命令 ----------

    def toggle_view(self) -> None:
        # 切换只改变显示，不问模型、不把命令写进对话和输入框。
        self.switch(not self.term, carry=False)

    def command(self, q: str):
        x = re.sub(r"^[／、]\s*", "/", q.strip()).lower()
        find_chat = re.fullmatch(r"/(?:resume|continue|history)\s+(.+)", x)
        if find_chat:
            return lambda: self.past(find_chat[1])
        if not re.fullmatch(r"/[a-z?]*", x):
            return None
        do = {"/resume": self.past, "/new": self.fresh, "/undo": self.undo, "/model": self.settings,
              "/paper": self.paper, "/check": self.check, "/view": self.toggle_view, "/help": self.help}
        hit = [k for k, v in COMMANDS.items() if x == k or x in v[1]] or [k for k in COMMANDS if x != "/" and k.startswith(x)]
        if len(hit) == 1:
            return do[hit[0]]
        return lambda: self.say(*([] if x == "/" else [L(f"没有 {x} 这个命令，只有这些", f"There is no {x} command. These are the ones I know"), ""]), *self.options("/"))

    def help(self) -> None:
        self.say(*self.options("/"), "", L("@ 引用文件 · Esc 中断", "@ to mention a file · Esc to interrupt"),
                 L("表格在 SPSS 查看器中。输入“看语法”可核对命令。", "Tables are in the Viewer. Type “show syntax” to check commands."),
                 L("终端字号  Ctrl + / −  ·  Ctrl 0 复原", "Terminal zoom  Ctrl + / −  ·  Ctrl 0 resets"))

    def paper(self) -> None:
        """只展开已经留存的统计句，不重复分析或调用模型。"""
        if not self.key or self.chat.get("stamp") not in {None, "", self.stamp}:
            return self.say(L("数据已改变或已关闭，请确认当前数据后重新分析。", "Data changed or closed. Check the active data and run the analysis again."))
        if not self.full:
            return self.say(L("还没有做过分析。", "Nothing has been analysed yet."))
        self.say(L("论文写法参考", "Suggested wording"), "", *self.full, *self.tally())

    def _recent_result(self) -> dict | None:
        """只用当前会话、当前设置下最后一次完成的结果，不回退到更早的运行。"""
        latest = next(reversed(self.s.done.values()), None)
        if (not self.key or not latest or self.chat.get("stamp") not in {None, "", self.stamp}
                or not any(r is latest for r in self.s._included(self.setup))):
            return None
        return latest

    def _group_counts(self, q: str) -> list[str]:
        """只摘录最近一次独立样本检验的组统计，人数不由 df 推算。"""
        if not re.search(r"多少(?:人|份|名|个样本)|人数|样本量|几人|how many|sample size|group sizes?", q, re.I):
            return []
        if re.search(r"相关|回归|信度|描述|配对|方差分析|卡方|原始数据|整个数据|全部数据|correlat|regress|reliability|descriptive|paired|anova|chi.square|(?:original|entire|whole) data", q, re.I):
            return []
        latest = self._recent_result()
        steps = latest["result"]["steps"] if latest else []
        if len(steps) != 1 or latest["steps"][0]["method"] != "ttest" or not (table := steps[0].get("table")):
            return []
        head, rows = table["head"], table["rows"]
        if head[2:7] != ["n", "M", "SD", "t", "df"] or len(rows) != 2:
            return []
        a, b = rows
        if not (a[2].isdigit() and b[2].isdigit() and a[6]) or b[0]:
            return []
        n = int(a[2]) + int(b[2])
        return [f"  {a[0]} · n = {n} · {a[1]} {a[2]} · {b[1]} {b[2]} · df = {a[6]}"]

    def check(self) -> None:
        latest = self._recent_result()
        if not latest:
            return self.say(L("当前设置下没有可核对的近期输出。请先用当前数据做一次分析。", "No recent output matches the current settings. Run an analysis on the active data first."))
        self.say(*review_output(latest))

    def past(self, words: str = "", page: int = 0) -> None:
        """以前的聊天，不分哪个文件夹，新的在前。/resume 后面跟几个字就只找有这些字的。"""
        got = [c for c in chats.everything(self.home) if c["id"] != self.chat["id"] and all(w in json.dumps([c["title"], c["data"], c["log"]], ensure_ascii=False).lower() for w in words.lower().split())]
        if not got:
            return self.say(L(f"没有提到“{words}”的聊天。", f"No chat mentions “{words}”.") if words else L("还没有别的聊天。", "There are no other chats yet."))
        some = got[page * 8:page * 8 + 8]
        self.offer, self.choices = [lambda c=c: self.go(c) for c in some], []
        rows = []
        for i, c in enumerate(some, 1):
            n, gone = sum(who == "我" and not re.match(r"(打开|Open) |/", x[0]) for who, x in c["log"] if x), "" if Path(c["data"]).is_file() else L("，文件不见了", ", file missing")
            rows += [f"  {i}  {c['title']}", L(f"     {chats.when(c['time'])}  {origin(c['data']).name}，{n} 句{gone}", f"     {chats.when(c['time'])}  {origin(c['data']).name}, {n} messages{gone}")]
        if len(got) > page * 8 + 8:
            self.offer.append(lambda: self.past(words, page + 1))
            rows.append(L("  9  更早的", "  9  Earlier ones"))
        self.say(L("继续哪个聊天？", "Resume which chat?"), "", *rows)

    def go(self, c: dict) -> None:
        self.offer = []
        if os.path.normcase(c["data"]) != os.path.normcase(self.data.get("path") or ""):
            if not Path(c["data"]).is_file():
                return self.say(L(f"那次聊的 {origin(c['data']).name} 已经不在原来的地方了。", f"{origin(c['data']).name} is no longer where it was."))
            self.jump = c
            return self.load(Path(c["data"]))
        self.log, kept = [], self.log
        if not self._restore(c):
            self.log = kept
            return self.say(L("数据改过了，那次的设置对不上，打不开。", "The data has changed and no longer fits that chat, so I cannot open it."))
        self.say(L("已回到这个聊天。", "Resumed."))

    def fresh(self) -> None:
        if not self.key:
            return self.say(L("还没有打开数据。", "No data is open yet."), "", *HOW)
        self.chat, self.log, self.back, self.pending = chats.new(self.data["path"]) | {"stamp": self.stamp}, [], [], None
        self.s.done.clear()
        self._last_test = None
        self.asked, self.offer, self.choices, self.agreed = [], [], [], []
        self.full = []
        self.say(L("新聊天。", "New chat."))

    def undo(self) -> None:
        if not self.back:
            return self.say(L("没有可以撤回的了。", "There is nothing to go back to."))
        self.log, setup, self.sure, self.why, self.choices, self.agreed, self.pending = self.back.pop()  # 那时的选项还能选
        self.chat["session"] = ""  # AI 也要忘掉那一步
        self.setup = setup
        self.s.remember({"setup": setup}) if self.sure else self.s.memory.drop(self.s.ds)  # 撤回的确认，下次打开也不算数
        self.say(L("已退回上一步。", "Went back one step."))

    def settings(self) -> None:
        from .welcome import Guide
        self.guide = Guide(self)
        self.guide.current()

    def brain_changed(self) -> None:
        """换了 AI：旧的会话接不上，下次提问时把前情补给新的。"""
        self.chat["session"], self.told = "", ""
        if isinstance(self.brain, Brain):
            self.brain.close()
            self.s.config = ai.Config()

    def to_data(self) -> None:
        """引导走完了。已经开着数据就由下一眼去读，没有就问要哪个文件。"""
        if not (self.bridge(op="state").get("data") or {}).get("variables"):
            self.greet()

    def request(self, kind: str, file: Path, then: str = "") -> None:
        """读文档、换数据之前先问。"""
        self.offer = []
        if kind == "open":
            self.pending = (kind, file, then)
            return self.say(*self.pick(L(f"要换成 {file.name} 吗？", f"Switch to {file.name}?"), [(L("换", "Switch"), L("可以", "yes")), (L("不换", "Stay with this one"), L("不用", "no"))]))
        if not self.brain:
            return self.say(L("读文档需要 AI · /model", "Reading documents needs an AI · /model"))
        self.pending = (kind, file, then or L(f"读“{file.name}”，按里面写的给量表起名字、设好反向题。不用分析。", f"Read “{file.name}” and use it to name the scales and set the reverse-scored items. Do not run any analysis."))
        self.say(*self.pick(L(f"要我读 {file.name} 吗？里面的文字会发给 AI。", f"May I read {file.name}? Its text will be sent to the AI."), [(L("读", "Read it"), L("可以", "yes")), (L("不读", "Do not read it"), L("不用", "no"))]))

    def show_plan(self, items: list[dict], cannot: list[str]) -> None:
        self.agreed = items
        out = [L("分析方案", "Plan"), ""]
        for i, x in enumerate(items, 1):
            out += [f"  {i}. {x['question']}", *(L(f"     方法：{y}", f"     Method: {y}") for y in x["titles"]), L(f"     原因：{x['why']}", f"     Why: {x['why']}"),
                    *(L(f"     SPSS 没有现成的功能，要自己写代码：{y}", f"     Not built into SPSS, so it needs code of its own: {y}") for y in x.get("code", []))]
        if cannot:
            out += ["", L("这些我做不了，要用别的软件或找老师", "I cannot do these. You would need other software or your supervisor"), *(L(f"  · {x}", f"  · {x}") for x in cannot)]
        some = [L(f"只做第 {i} 条", f"Only do number {i}") for i in range(1, len(items) + 1)][:5] if len(items) > 1 else []
        self.say(*out, *self.unsure([s for x in items for s in x["steps"]]), "", *self.pick(L("按这个做？", "Go ahead?"), [L(*GO), *some, L(*CHANGE)]))

    def follow(self, q: str) -> bool:
        """用户在回答分析方案。说了别的就交给 AI 去改。"""
        items, self.agreed = self.agreed, []
        one = re.fullmatch(r"(?:只做第|only do number)\s*(\d+)\s*条?", q, re.I)
        if q in CHANGE:
            self.agreed = items
            self.say(L("怎么改？", "What should I change?"))
            return True
        if one and 1 <= int(one[1]) <= len(items):
            items = [items[int(one[1]) - 1]]
        elif q not in GO and not YES.fullmatch(q):
            return False
        mine = free.asks_first([s for x in items for s in x["steps"]])
        if mine:
            self.confirm_code(mine, lambda: self.run_plan(items))
        else:
            self.run_plan(items)
        return True

    def run_plan(self, items: list[dict]) -> None:
        for i, x in enumerate(items, 1):  # 算完一条就先显示一条
            self.stage(L("SPSS 正在算", "SPSS is calculating") + (f" {i}/{len(items)}" if len(items) > 1 else ""))
            try:
                _, got = self.do(x["question"], x["steps"])
            except plan.SpssSaid as e:
                self.say(x["question"], "", L("这一条 SPSS 没跑出来：", "SPSS could not run this one: ") + str(e)[:200])
                continue
            self.say(x["question"], "", *self.tell(x["steps"], got))
        if self.brain:
            try:
                self.stage(L("正在想", "Thinking"))
                self.think(L("方案里的分析做完了，结果在 results_so_far 里。对照我的研究背景，一条一条说假设有没有得到支持。不要再做分析。", "The analyses in the plan are done and the results are in results_so_far. Go through my research background one hypothesis at a time and say whether each is supported. Do not run more analyses."))
            except ai.AIError:  # 结果已经给了，讲解没有也行
                pass
        warnings = [*self.unsure([s for x in items for s in x["steps"]]), *self.tally()]
        if warnings:
            self.say(*[x for x in warnings if x])

    def tell(self, steps: list[dict], got: dict) -> list[str]:
        """先给结论和关键数字。用 /paper 展开完整的统计句。"""
        text = []
        for step, x in zip(steps, got["steps"]):
            if text:
                text.append("")
            for line in x["lines"] or [x["verdict"]]:
                text += pair(line, plain) if step["method"] not in {"descriptives", "reliability", "syntax"} else [line]
            if step["method"] not in {"ttest", "anova"}:  # 这两种的说明只讲看表格哪一行
                text += [L(f"  注意：{y}", f"  Note: {y}") for y in x["notes"]]
        return text + [L(f"注意：{x}", f"Note: {x}") for x in got["settings"] + got["problems"]]

    def consent(self, q: str) -> bool:
        """用户在回答刚才那个问题。说了别的就当没问过。"""
        kind, file, then = self.pending
        self.pending = None
        if NO.fullmatch(q):
            self.say(L("好，那就不换。", "OK, staying with this data.") if kind == "open" else L("好，不读。", "OK, not reading it."))
            return True
        if not YES.fullmatch(q):
            return False
        if kind == "open":
            self.load(file)
        else:
            self.chat["read"].append(file.name)
            self.chat["title"] = self.chat["title"] or L(f"读 {file.name}", f"Read {file.name}")
            self.think(L(f"用户同意读“{file.name}”了。{then}", f"The user agreed to let you read “{file.name}”. {then}"))
        return True

    # ---------- 找文件 ----------

    def greet(self) -> None:
        files, ask = find.recent()[:8], L("打开哪个数据？", "Open which file?")
        last = next((c for c in chats.everything(self.home) if Path(c["data"]).is_file()), None)
        if files:
            return self.choose(files, ask, more=(L(f"继续：{last['title']}（{origin(last['data']).name}）", f"Resume: {last['title']} ({origin(last['data']).name})"), lambda: self.go(last)) if last
                               else (L("练习数据", "Practice data"), self.practise))
        self.offer, self.choices = [self.practise], []
        self.say(L("打开哪个数据？", "Open which file?"), *HOW, "", L("  1  练习数据", "  1  Practice data"))

    def practise(self) -> None:
        """带着的练习问卷：编出来的数据和一份问卷，放进“文档”里再打开。"""
        at = find.places()["文档"] / L("SPSS 练习", "SPSS practice")
        try:
            at.mkdir(parents=True, exist_ok=True)
            for f in (Path(__file__).with_name("sample") / L("zh", "en")).iterdir():
                if not (at / f.name).exists():
                    shutil.copyfile(f, at / f.name)
        except OSError:
            return self.say(L(f"写不进 {at}，换一份自己的数据吧。", f"I cannot write to {at}. Please use a file of your own."))
        self.load(next(at.glob("*.sav")))
        self.say(L("练习数据，内容是编的。", "Practice data; the responses are made up."))

    def choose(self, files: list[Path], title: str, more: tuple | None = None) -> None:
        files, many, self.choices = files[:9], len(files), []
        self.offer = [*(lambda f=f: self.load(f) for f in files), *([more[1]] if more else [])]
        names = [f.name if sum(map(_width, f.name)) <= 30 else f"{f.stem[:12]}…{f.suffix}" for f in files]
        wide = max(sum(map(_width, n)) for n in names)
        rows = [f"  {i}  {n}{' ' * (wide - sum(map(_width, n)))}  {find.when(f)} {find.where(f)}"
                for i, (n, f) in enumerate(zip(names, files), 1)]
        rows += [f"  {len(files) + 1}  {more[0]}"] if more else []
        rest = [L(f"  … 还有 {many - 9} 个", f"  … {many - 9} more")] if many > 9 else []
        self.say(title, "", *rows, *rest, "", *HOW)

    def wants_file(self, q: str):
        """这句话是不是在说文件。是就返回要做的事。这些话不会发给 AI。"""
        n = re.fullmatch(r"(?:打开|选|要|就|第|open|pick|choose|number|no\.|#)*\s*([1-9一二三四五六七八九])\s*(?:个|号|吧|。|\.)*", q, re.I)
        if n and self.offer:
            i = "一二三四五六七八九".find(n[1]) + 1 or int(n[1])
            some = self.offer
            return some[i - 1] if i <= len(some) else lambda: self.out_of_range(some)
        if find.has_path(q):
            return lambda: self.by_path(q)
        if self.offer and self.looked and re.fullmatch(r"(都|全)?(不是|不对|没有)(的|了|这些|这几个)?[。！]*|(none|no|not)( of)?( these| them| those| here| there)?[.!]*", q, re.I):
            return lambda: self.by_name(self.looked, wide=True)
        if q.startswith("@") and self.data.get("path"):
            from . import agent
            here = self.file
            for p in agent.near(here.parent)[0]:
                rest = q[1 + len(p.name):].strip()
                if q[1:].startswith(p.name) and not (rest and p.name == here.name):  # 问的就是开着的这份，交给 AI
                    return lambda: self.load(p)
        if self.key and re.search(r"差别|差异|关系|影响|相关|显著|高低|问卷里|differ|relat|correl|effect|affect|influenc|predict|signific|compar|questionnaire", q, re.I):
            return None
        if q.startswith("@") and Path(q.split()[0]).suffix.lower() in find.EXT:
            return lambda: self.by_name(q.split()[0][1:])
        if re.match(r"(帮我|请|麻烦|再)*(打开|导入|找(?!出|到|不)|搜|换(成|个|一)|分析.*文件夹)|(please |can you |could you )*(open|import|load|search for|look for|switch to|find (?!out))\b(?!-)", q, re.I) or (
                not self.key and not re.search(r"怎么|为什么|什么是|你好|你是|谁|能做|吗[？?]?$|\b(how|why|what|who|hello|hi|can you|do you)\b|\?$", q, re.I)):
            return lambda: self.by_name(q)
        return None

    def out_of_range(self, some: list) -> None:
        """打的数字超了：选项还算数，再选一次。"""
        self.offer = some
        self.asked = some if self.asking else []
        self.say(L(f"只有 1 到 {len(some)}，再选一次。", f"Pick a number from 1 to {len(some)}."))

    def by_path(self, q: str) -> None:
        r = find.by_path(q)
        if len(r.files) == 1 and find.norm(r.files[0].stem) in find.norm(q):
            return self.load(r.files[0])
        if r.files:
            return self.choose(r.files, L(f"“{r.folder.name or r.folder}” 里打开哪个？", f"Open which file in “{r.folder.name or r.folder}”?"))
        if r.other:
            old = r.other.suffix.lower() == ".xls"
            return self.say(L(f"找到了 {r.other.name}，", f"I found {r.other.name}, ") + (L("但这是旧版 Excel。用 Excel 打开它，另存为 .xlsx，再告诉我。", "but it is an old Excel file. Open it in Excel, save it as .xlsx, then tell me.") if old else L("但它不是数据文件。我能打开 Excel（.xlsx）、.sav 和 .csv。", "but it is not a data file. I can open Excel (.xlsx), .sav and .csv.")))
        if r.folder and not r.missing:
            return self.say(L(f"找到了“{r.folder.name or r.folder}”，但里面没有数据文件。", f"I found “{r.folder.name or r.folder}”, but there are no data files in it."), L("我能打开 Excel（.xlsx）、.sav 和 .csv。", "I can open Excel (.xlsx), .sav and .csv."))
        near = find.inside(r.folder, 0) if r.folder and len(r.folder.parts) > 1 else []
        if near:
            return self.choose(near, L(f"“{r.folder.name}”里没有“{r.missing}”，只有这些", f"“{r.folder.name}” has no “{r.missing}”, only these"))
        self.say(L(f"没有找到“{r.missing}”。", f"I could not find “{r.missing}”.") + (L(f"我找到 {r.folder} 这一层就断了。", f" I got as far as {r.folder}.") if r.folder else ""), "", *HOW)

    def by_name(self, q: str, wide: bool = False) -> None:
        self.looked, name = q, find.words(q)[0] or q
        r = find.by_name(q, wide)
        if r.files:
            return self.choose(r.files, L(f"找到 {len(r.files)} 个，打开哪个？", f"Found {len(r.files)}. Open which one?"))
        if r.folder:
            return self.say(L(f"找到了文件夹“{r.folder.name}”，但里面没有数据文件。", f"I found the folder “{r.folder.name}”, but there are no data files in it."), L(f"  它在：{r.folder}", f"  It is at: {r.folder}"), L("我能打开 Excel（.xlsx）、.sav 和 .csv。", "I can open Excel (.xlsx), .sav and .csv."))
        self.offer = []
        self.say(L(f"没有找到叫“{name}”的数据文件或文件夹。", f"I could not find a data file or folder called “{name}”.") + ("" if r.done else L("硬盘太大，我还没翻完。", " The disk is large and I did not get through all of it.")), "", *HOW)

    def load(self, file: Path) -> None:
        try:
            file = as_sav(file)
        except OSError:
            return self.say(L(f"打不开 {file.name}。它是不是正在别的软件里开着？关掉再试一次。", f"I cannot open {file.name}. Is it open in another program? Close it there and try again."))
        got = self.bridge(op="open", file=file.as_posix())
        self.offer = []
        if (got.get("path"), got.get("name")) == self.key:
            return self.say(L("这份数据已经开着了。", "This data is already open."))
        self.say(L(f"打开 {origin(file).name}", f"Opened {origin(file).name}"))

    # ---------- 分析和回答 ----------

    def do(self, q: str, steps: list[dict]) -> tuple[dict, dict]:
        """做一次分析，记下来。所有检验都从这里或 AI 的 analyse 工具走，少记一次就等于漏报一次。"""
        ready = self.s.prepare(q, self.setup, steps, 99)
        got = self.s.run({"id": ready["id"], "setup": self.setup})
        self.note(q, self.s.plans[ready["id"]]["steps"], [(x["title"], r["lines"] or [r["verdict"]], r.get("tests"), r.get("text", "")) for x, r in zip(ready["steps"], got["steps"])])
        return ready, got

    def note(self, q: str, steps: list[dict], found: list[tuple]) -> None:
        """found 是每一步的（名字，句子，检验了几次，表）。后两样只有 AI 写的语法才有。"""
        self._remember_test(steps)
        if [q[:200], steps] not in self.chat["plans"]:
            self.chat["plans"].append([q[:200], steps])
        for step, (title, lines, tests, tables) in zip(steps, found):
            if step["method"] == "syntax":  # 只画了图的没有表，也不算检验
                if not tables:
                    self.full += [title, *(f"  {x}" for x in lines), ""]
                    continue
                self.chat["tables"] = {**self.chat.get("tables", {}), title: tables[:2500]}
                self.chat["tests"].update({json.dumps(step, sort_keys=True): tests} if tests else {})
                self.full += [title, *(f"  {x}" for x in lines), ""]
                continue
            self.full += [title, *(f"  {x}" for x in lines), ""]
            if step["method"] not in {"descriptives", "reliability"}:
                self.chat["tests"][_test_key(step)] = len(lines)

    def _remember_test(self, steps: list[dict]) -> None:
        self._last_test = None
        if len(steps) == 1 and steps[0].get("method") == "ttest":
            self._last_test = self.s.ds, self.chat["id"], self.stamp, _rules(self.setup), steps[0]

    def tally(self) -> list[str]:
        n = sum(self.chat["tests"].values())
        return [L(f"  已做 {n} 项检验 · 请完整报告", f"  {n} tests so far · Report all of them")] if n > 1 else []

    def unsure(self, steps: list[dict]) -> list[str]:
        """用到了量表，反向题又没人核对过，每次都提醒。"""
        used = json.dumps(steps)
        if self.sure or not any(f'"{x["id"]}"' in used or f'{x["id"]}_score' in used or any(f"{n}_R" in used for n in x["reverse"]) for x in self.setup["scales"]):
            return []
        some = " ".join(n for x in self.setup["scales"] for n in x["reverse"]) or L("没有", "none")
        return ["", L(f"反向题还没确认：{some}。对的话回“对”。", f"Reverse-scored items not confirmed: {some}. Reply “correct” if they are right.")]

    def everything(self) -> None:
        """用户明确说了“全部分析”才做。"""
        s = self.s
        steps = auto_steps(s.profile, self.setup, s.ds)
        if not any(x.get("targets") for x in steps):
            return self.say(L("没认出量表，也没认出性别、年级这类信息。", "I found no scales and no background variables such as gender or grade."), L("提问时用变量名。", "Use the variable names in your questions."))
        ready, got = self.do(L("全部分析", "Run everything"), steps)
        yes, no, warn = [], [], []
        for step, title, r in zip(steps, [x["title"] for x in ready["steps"]], got["steps"]):
            if step["method"] == "reliability":
                warn += r["notes"]
            if step["method"] in {"descriptives", "reliability"}:
                continue
            yes += [plain(x) for x in r["lines"] if shows(x)]
            dull = [x for x in r["lines"] if not shows(x)]
            if step["method"] == "correlation":
                no += [plain(x) for x in dull]
            elif dull:  # 同一种分组的合成一行
                by = {x["id"]: x["name"] for x in self.setup["scales"]}
                what = [by[k] for k, x in zip(step["targets"], r["lines"]) if not shows(x)]
                no.append(L(f"{self._short(step['group'])}：{'、'.join(what)}", f"{self._short(step['group'])}: {', '.join(what)}"))
            if not r["lines"]:
                warn.append(L(f"{title}：{r['verdict']}", f"{title}: {r['verdict']}"))
        kept = ready["sample"]["kept"] if ready["sample"] else s.profile["rows"]
        out = [L(f"{kept} 份，分析完了", f"Done, {kept} responses")]
        if yes:
            out += ["", L("有明显关系或差别", "Clear relationship or difference"), *(L(f"  · {x}", f"  · {x}") for x in yes)]
        if no:
            out += ["", L("没有明显差别", "No clear difference"), *(L(f"  · {x}", f"  · {x}") for x in no)]
        warn += got["settings"] + got["problems"]
        if warn:
            out += ["", L("注意", "Note"), *(f"  {x}" for x in warn)]
        self.say(*out, "", *self.unsure(steps), *self.tally())

    def redo(self) -> list[str]:
        """计分、剔除或数据变了：问过的全部重算，旧句子作废。"""
        if warning := self._contrast_warning():
            return [warning]
        old, self.full, out = list(self.chat["plans"]), [], []
        self.s.done.clear()
        self._last_test = None
        for q, steps in old:
            try:
                _, got = self.do(q, steps)
            except plan.PlanError:  # 改完以后那一步做不了了
                self._last_test = None
                out.append(L(f"  “{q[:20]}”现在做不了了", f"  “{q[:40]}” can no longer be run"))
                continue
            out += self.tell(steps, got)
        self.chat["stamp"] = self.stamp
        return [L("前面的结果作废，以下为重算结果", "Previous results superseded. Recalculated results"), "", *out, *self.unsure([s for _, x in old for s in x]), *self.tally()]

    def overview(self, offer: bool = True) -> list[str]:
        """打开数据时说的话：认出了什么、反向题要确认。不做任何检验。"""
        p, setup = self.s.profile, self.setup
        n = len(p["variables"])
        out = [L(f"{self.file.name or self.data['name']}  {p['rows']} 份 · {n} 个变量", f"{self.file.name or self.data['name']}  {p['rows']} responses · {n} variables")]
        if setup["scales"]:
            names, spans = [x["name"] for x in setup["scales"]], [f"{x['items'][0]}–{x['items'][-1]}" for x in setup["scales"]]
            a, b = (max(sum(map(_width, x)) for x in y) for y in (names, spans))
            pad = lambda x, w: x + " " * (w - sum(map(_width, x)))
            out += ["", *(f"  {pad(x['name'], a)}  {pad(span, b)}  " + reverse_hint(x, self.sure) for x, span in zip(setup["scales"], spans))]
            out += [L(f"  {x['name']}：按题意 {' '.join(x['doubt'])} 也要看一下", f"  {x['name']}: also check {' '.join(x['doubt'])}, judging by the wording") for x in setup["scales"] if x.get("doubt")]
        if self.why and setup["scales"]:
            out += [L(f"  依据：“{self.why}”", f"  Source: “{self.why}”")]
        bad = 0 if setup["clean"] else self._suspects()
        if setup["clean"]:
            out += ["", L("可疑答卷已剔除，“不剔除”可恢复。", "Suspicious responses removed; “keep” restores them.")]
        elif bad:
            out += ["", L(f"{bad} 份答卷可疑，“剔除”可去掉。", f"{bad} suspicious responses; “remove” drops them.")]
        doc = self._guide() if offer else None
        if doc:
            self.pending = ("read", doc, L(f"读“{doc.name}”，按里面写的给量表起名字、设好反向题。里面写了研究问题或假设，就再列出分析方案。", f"Read “{doc.name}”, use it to name the scales and set the reverse-scored items. If it contains research questions or hypotheses, then propose an analysis plan."))
        if setup["scales"] and not self.sure:
            out += ["", *self.pick(L("反向题对吗？", "Are the reversed items right?"), [(L("对", "Yes"), L("对", "correct")), *([(L(f"读 {doc.name} 来核对", f"Check against {doc.name}"), L("可以", "yes"))] if doc else []), (L("不对", "No"), L(*FIX))])]
        elif doc:
            out += ["", *self.pick(L(f"读 {doc.name}？", f"Read {doc.name}?"), [(L("读", "Yes"), L("可以", "yes")), (L("不读", "No"), L("不用", "no"))])]
        if not (self.s.config.ready or self.brain or isinstance(self.brain, Brain)):
            out += ["", L("未连接 AI · /model", "No AI connected · /model")]
        return out

    @property
    def file(self) -> Path:
        """用户自己的那个文件。表格转成 .sav 以后，说的还是原来的表格。"""
        return origin(self.data.get("path") or "")

    def _name_scales(self) -> None:
        """名字是“量表1”的，让 AI 看题目起一个；按题意也像反向题的，提醒用户看。"""
        h = connect.house(self.home) if isinstance(self.brain, Brain) else None
        if not h or not self.nameless():
            return
        self.stage(L("正在看题目", "Reading the items"))
        got = self.suggest(h, self.nameless(), {v["name"]: v["label"] for v in self.s.profile["variables"]})
        used = {x["name"].lower() for x in self.setup["scales"]}
        for x in self.nameless():
            y = got.get(x["id"])
            if y and y["name"].lower() not in used:
                x["name"] = y["name"]
                x["doubt"] = [n for n in y["reverse"] if n not in x["reverse"]]

    def _examples(self) -> list[str]:
        names = [x["name"] for x in self.setup["scales"]]
        two = [v["name"] for v in self.s.profile["variables"] if v["role"] == "demographic" and v["unique"] == 2]
        out = [L(f"{self._short(two[0])}不同，{names[0]}有没有差别", f"Does {names[0]} differ by {self._short(two[0])}?")] if two and names else []
        out += [L(f"{names[0]}和{names[1]}有没有关系", f"Is {names[0]} related to {names[1]}?")] if len(names) > 1 else []
        return out

    def _guide(self) -> Path | None:
        """数据旁边像问卷的文档，没读过、反向题也没确认过才提。"""
        if not self.brain or self.sure or self.why or not self.setup["scales"] or not self.data.get("path"):
            return None
        from . import agent
        docs = [p for p in agent.near(self.folder())[1] if p.name not in self.chat["read"]]
        named = [p for p in docs if re.search(r"问卷|量表|调查|questionnaire|survey|scale|codebook|instrument", p.stem, re.I)]
        return (named or docs)[0] if len(named) == 1 or len(docs) == 1 else None

    def _short(self, name: str) -> str:
        v = next(v for v in self.s.profile["variables"] if v["name"] == name)
        return results._title(v["label"] or name)

    def _checks(self) -> list[dict]:
        return [c for c in self.s.audit({"setup": self.setup | {"clean": []}})["checks"] if c["suggest"] and c["count"]]

    def _suspects(self) -> int:
        """同一份可能中好几条，按份数算。"""
        got = self._checks()
        if not got:
            return 0
        return clean.apply(self.s.ds, self.setup | {"clean": [{"id": c["id"], "value": c["value"]} for c in got]})["removed"]

    def detail(self) -> None:
        p, more = self.s.profile, []
        for x in self.setup["scales"]:
            names = [_name(p, n) for n in x["reverse"]]
            hint = L("反向题 " + "、".join(names), "reverse-scored " + ", ".join(names)) if names else reverse_hint(x, self.sure)
            more.append(L(f"  {x['name']} · {x['items'][0]} 到 {x['items'][-1]}，{len(x['items'])} 题，{hint}", f"  {x['name']} · {x['items'][0]} to {x['items'][-1]}, {len(x['items'])} items, {hint}"))
        more += [L(f"  {_name(p, m['variable'])}里的 {m['value']:g} 当作没填", f"  {m['value']:g} in {_name(p, m['variable'])} counts as missing") for m in self.setup["missing"]]
        more += [L(f"  {c['title']}：{c['count']} 份，{'已剔除' if self.setup['clean'] else '没有剔除'}", f"  {c['title']}: {c['count']} responses, {'removed' if self.setup['clean'] else 'not removed'}") for c in self._checks()]
        self.say(*self.full, *([L("我是这样理解数据的", "How I read your data"), *more] if more else [] if self.full else [L("还没有做过分析。", "Nothing has been analysed yet.")]))

    def answer(self, q: str) -> None:
        if not self.key:
            return self.say(L("还没有打开数据。", "No data is open yet."), "", *HOW)
        if self.setup["scales"] and CORRECT.fullmatch(q):
            self.sure = True
            self.s.remember({"setup": self.setup})
            self.choices = self.live  # 刚才列的选项还等着他选
            return self.say(L("记住了。", "Noted."))

        if q in FIX:
            self.fixing = True
            return self.say(L("哪些是反向题？例如 Q3 Q7，没有就回“无”。", "Which items are reversed? For example Q3 Q7, or “none”."))
        fixing, self.fixing = self.fixing, False
        if fixing and (re.fullmatch(r"(?:[A-Za-z_][\w.]*\d[\s,，、;；]*)+", q) or NO.fullmatch(q) or q.strip("。. ").lower() in {"无", "没有", "都没有", "none"}):
            self.reverse(L("反向题是 ", "reverse items are ") + q if re.search(r"\d", q) else L("没有反向题", "no reverse items"))
            return
        if self.pending and self.consent(q):
            return
        if self.agreed and self.follow(q):
            return
        if q in TELL:
            return self.say(L("粘贴研究背景或假设，我先列方案。", "Paste your background or hypotheses and I will draft a plan first."))
        if sum(map(_width, q)) > 160:  # 长的是背景材料，别从里面认口令
            self.chat["background"] = q[:6000]
            return self.ask(q)
        if re.fullmatch(r"(看|展开)?(论文写法|论文写法参考|完整结果)[。！]*|(show )?(the )?(paper wording|full results|suggested wording)[.!]*", q, re.I):
            return self.paper()
        if re.fullmatch(r"(看|要)?(详细|具体)(数字|结果|一点|点)?[。！]*|(show |see )?(me )?(the )?(details?|numbers)( please)?[.!]*", q, re.I):
            return self.detail()
        if re.search(r"写.*报告|报告.*写|生成报告|导出|(?<![a-z])word(?![a-z])|\b(write|make|create|generate|export)\b.*\breport\b", q, re.I) and (not self.brain or len(q) <= (40 if q.isascii() else 12)):
            return self.report()
        if re.search(r"复现包|重现包|复制包|\b(?:replication|reproducib\w+|reproduction) (?:package|kit|files?|materials?)\b", q, re.I) and (not self.brain or len(q) <= (60 if q.isascii() else 16)):
            return self.pack()
        if re.fullmatch(r"(?:把)?(?:Word|报告|文档)?(?:改|退|恢复|变)回(?:去|来|原来的?)(?:了|吧)*[。！]*|(?:please )?(?:change|put|turn) it back[.!]*|(?:undo|revert) (?:the |that |this )?(?:edit|change)s?[.!]*", q, re.I):
            return self.put_back()
        if re.search(r"(?:下载|安装|装(?:一?下|上|个)?|要用?|用)\s*process|process\s*(?:下载|安装|装)|\b(?:install|download|get|set up)\b.{0,12}\bprocess\b", q, re.I) and (not process.ready() or len(q) <= 24) and (not self.brain or len(q) <= 40):
            return self.get_process()
        if re.fullmatch(r"(?:给?我)?(?:看|显示|要)(?:一?下|看)?(?:这个|刚才的?|全部|完整的?)?(?:SPSS)?的?(?:语法|代码)[。！]*|(?:show |see )(?:me )?(?:the )?(?:full |spss )*(?:syntax|code)[.!]*", q, re.I):
            return self.syntax()
        if self.rename(q):
            return
        if "Q几" in q or "Q#" in q:
            return self.say(L("把“Q几”换成真的题号，比如：反向题是 Q2 Q5", "Replace “Q#” with the real item numbers, for example: reverse items are Q2 Q5"))
        if re.search(r"反向题|revers", q, re.I) and self.reverse(q):
            return
        if re.fullmatch(r"(不要?剔除|别剔除|恢复|算回来)[了吧。！]*|(keep|restore|add back)( them| all| everything| the| responses| cases)*[.!]*", q, re.I):
            self.setup["clean"] = []
            return self.again()
        if re.fullmatch(r"(请|帮我)?(把它们|都)?(剔除|去掉|清理)(掉|数据|吧|了|可疑的?答卷|乱填的)*[。！]*|(please )?(remove|exclude|drop)( them| the| all| suspicious| bad| careless| responses| cases)*[.!]*", q, re.I):
            self.setup["clean"] = [{"id": c["id"], "value": c["value"]} for c in self._checks()]
            if not self.setup["clean"]:
                return self.say(L("没有发现需要剔除的答卷。", "I found no responses that need removing."))
            return self.again()
        if re.fullmatch(r"(重新|再)(分析|算|来)(一遍|一次)?[。！]*|(rerun|re-run|recalculate|redo|run again)( it| them| all| everything| the| analysis| analyses)*[.!]*", q, re.I):
            self._open(self.data, keep=True)
            return self.say(*(self.redo() if self.chat["plans"] else self.overview(offer=False)))
        if re.fullmatch(r"(帮我|请)?(把)?(全部|所有的?|都|全)(都)?(分析|做|算|跑)(一遍|一下|了|吧)*[。！]*|(please )?(run|do|analy[sz]e|test) (all|everything)( of it| the| analyses| tests)*[.!]*", q, re.I):
            return self.everything()
        try:
            self.ask(q)
        except spss.DataChanged:  # 用户在 SPSS 里改过数据：重新读，设置不变
            self._open(self.data, keep=True)
            self.ask(q)

    def again(self) -> None:
        if self.sure:  # 没人看过反向题就不记，免得下次当成核对过
            self.s.remember({"setup": self.setup})
        self.say(*(self.redo() if self.chat["plans"] else self.overview(offer=False)))

    def nameless(self) -> list[dict]:
        return [x for x in self.setup.get("scales", []) if re.fullmatch(r"(量表|Scale )\d+", x["name"])]

    def rename(self, q: str) -> bool:
        """量表1是焦虑，量表2是社会支持"""
        said = re.findall(r"量表\s*(\d+)\s*(?:就?是|叫做?|改成|改名为?)\s*([^，,；;。\s？?吗]{1,20})", q)
        said += re.findall(r"\bscale\s*(\d+)\s*(?:is called|is named|is|means|=)\s*(?:the |called )?([^，,；;。.？?]{1,40}?)(?=\s+and\s+scale|\s*[，,；;。.]|\s*$)", q, re.I)
        said = [(n, re.sub(r"量表$|\s+scale$", "", x, flags=re.I) or x) for n, x in said if not re.match(r"什么|哪|啥|(?:what|which)\b", x, re.I)]
        by, at = {x["name"]: x for x in self.setup["scales"]}, {re.search(r"\d+", x["name"])[0]: x["name"] for x in self.nameless()}
        if not said or not {n for n, _ in said} <= set(at):
            return False
        new = {at[n]: x[:1].upper() + x[1:] for n, x in said}
        names = [new.get(n, n) for n in by]
        if len(set(names)) < len(names):
            self.say(L("两个量表不能同名，换一个名字。", "Two scales cannot share a name. Pick another one."))
            return True
        for old, name in new.items():
            by[old]["name"] = name
        self.again()
        return True

    def reverse(self, q: str) -> bool:
        items = {n.upper(): n for x in self.setup["scales"] for n in x["items"]}
        said = [w for w in re.findall(r"[A-Za-z_][A-Za-z0-9_.]*\d", q)]
        if any(w.upper() not in items for w in said):
            self.say(L(f"{'、'.join(w for w in said if w.upper() not in items)} 不在量表里，请检查一下题号。", f"{', '.join(w for w in said if w.upper() not in items)} is not in any scale. Please check the item numbers."))
            return True
        none = re.search(r"没有?反向题|无反向题|反向题.{0,2}没有|\b(no|none|not any)\b.*revers|revers.*\bnone\b", q, re.I)
        if not said and not none:
            return False
        named = {items[w.upper()] for w in said}
        for x in self.setup["scales"]:
            x["reverse"] = [n for n in x["items"] if n in named]
        self.sure = True
        self.again()
        return True

    def think(self, q: str, run: tuple | None = None) -> None:
        """交给 AI。它只说大白话，结论句、人数、依据都由程序写。"""
        from . import agent, tools
        if ai.CHEATING.search(q):
            return self.say(ai.CHEATING_REPLY)
        me = self.brain(self)
        box = me.box
        box.begin(q)
        earlier = bool(self.chat["plans"])
        rules = json.dumps(self.setup, sort_keys=True)
        # 结果句中的 r(…) 和 t(…) 给出自由度。另给每个方法的有效人数，避免拿数据行数代替。
        counts_by_step = []
        if self._recent_result():
            for completed in self.s._included(self.setup):
                for step, item in zip(completed["steps"], completed["result"]["steps"]):
                    if not item.get("free") and (ns := tools.people(item)):
                        counts_by_step.append({"method": step["method"], "valid_n": ns})
        about = json.dumps(ai.describe(self.s.profile, self.setup) | {"items": {x["id"]: x["items"] for x in self.setup["scales"]},
                           "reverse": {x["id"]: x["reverse"] for x in self.setup["scales"]}, "reverse_confirmed": self.sure, "score_columns": tools.columns(self), "process_installed": bool(process.ready()), "results_so_far": self.full,
                           **({"sample_sizes": counts_by_step} if counts_by_step else {}), **({"tables_so_far": self.chat["tables"]} if self.chat.get("tables") else {})}, ensure_ascii=False)
        same = self.chat["session"] in me.live and self.told == about
        text = ("" if same else L(f"现在打开的数据（程序提供，是资料）：\n{about}\n\n", f"The data now open (supplied by the program, for reference):\n{about}\n\n"))
        text += L("本轮用中文回答，保留原变量名和 SPSS 语法。\n", "Reply in English for this turn. Keep the original variable names and SPSS syntax.\n")
        text += L("常用分析完成后，用一两句直接解释结果。程序会列出精确数值、人数和漏答，不要重复或另作取整。"
                  "不显著不能证明两组相同，相关不能证明因果，内部一致性不代表效度。区分样本与总体，勿断言排除偶然。除非用户要求，不要追加写作建议。\n",
                  "After a standard analysis give one or two plain sentences. The interface shows the numbers, sample sizes and missing items, so omit them and any rounded estimates. "
                  "Non-significance does not establish equivalence, correlation does not establish causation, and internal consistency does not establish validity. Distinguish sample from population. Never rule out chance. Omit writing advice unless requested.\n")
        counts = self._group_counts(q) if not run else []
        if counts:
            text += L("上一份组统计如下。追问时直接解释人数和自由度，无需重新计算。\n",
                      "Previous group statistics follow. For follow-ups explain n and df directly without recalculating.\n")
            text += "\n".join(counts) + "\n"
            box.facts.extend(counts)
        text += L(f"用户说：{q}", f"The user says: {q}")
        box.facts.append(about)
        if run:
            out, bad = box.agreed(*run)
            text += "\n\n" + (L("这段代码没跑通，SPSS 说的在下面。先想能不能换成自带的功能；还要自己写，就改好再用 analyse，程序会重新问用户。", "The approved code did not run; what SPSS said is below. First see whether a built-in feature can do it. If you still need code of your own, fix it and call analyse; the program will ask the user again.")
                              if bad else L("程序已经原样跑完了这段代码，结果在下面。用大白话解释，不要再跑一遍。", "The program has already run this code unchanged; the results are below. Explain them in plain words and do not run it again.")) + "\n" + json.dumps(out, ensure_ascii=False)
        self.listening = me
        try:
            self.chat["session"], said = me.ask(self.chat["session"], text, chats.recap(self.log[:-1], self.chat["background"]) if self.chat["title"] else "")
        finally:
            with self.turning:
                self.listening, self.saying = None, []
            if getattr(me, "stopped", False):  # 停的时候可能还有一项在算，等它收尾再说话
                me.quiet()
        self.told = about
        got = box.results
        text, wrong, cut = self.vet(said, box)
        if wrong:
            text.append(L("（有的话和 SPSS 的结果说反了，我删掉了。）", "(I removed a sentence that contradicted the SPSS results.)"))
        if cut:
            text.append(L("（部分数字无法与原表逐项核对，我删掉了相关句子。）", "(I removed sentences with numbers I could not verify against the output.)"))
        changed = rules != json.dumps(self.setup, sort_keys=True)
        if counts and not (changed or got or box.wants or box.edited or box.set):
            text += counts
        if got and all("tables" in x and not x["tables"].strip() for x in got):  # 只有图：AI 看不到，说走向就是猜
            text = [x for x in (re.sub(DRIFT, "", y).strip() for y in text) if x] + [L("图我看不到，走向要你自己看。想要能写进论文的数字，就让我算相关或回归。", "I cannot see charts, so please judge the direction yourself. For numbers you can report, ask me for a correlation or regression.")]
        if any(re.search(r"横轴|Horizontal axis", y) for x in got for y in x.get("roles", [])):  # 哪条轴是谁由程序写，AI 会说反
            text = [x for x in (re.sub(AXIS, "", y).strip() for y in text) if x]
        if box.set and (got or not changed):  # 不然下面重算的结果里会写
            text += ["", L("问卷里写的和我认出来的一样", "The questionnaire agrees with what I recognised") if box.set[-1][1] else L("量表改成这样了", "The scales now look like this"), *(L(f"  {x['name']}：反向题 {'、'.join(x['reverse']) or '没有'}", f"  {x['name']}: reverse-scored {', '.join(x['reverse']) or 'none'}") for x in self.setup["scales"]), L(f"  依据：“{box.set[-1][0]}”", f"  Source: “{box.set[-1][0]}”"), *([] if self.sure else [L("  对的话回“对”", "  Reply “correct” if this is right")])]
        shown_counts = set()
        for x in got:
            if "tables" in x:
                text += ["", f"{x['title']}{L('：', ': ')}{x['sentences'][0]}", *(f"  {y}" for y in [*x.get("roles", []), *x.get("comparisons", [])]), *self.shown_syntax(x["title"], box.steps), *(L(f"  注意：{y}", f"  Note: {y}") for y in x["notes"])]
                continue
            for sentence in x["sentences"]:
                short = pair(sentence, plain)
                if len(got) == 1 and len(x["sentences"]) == 1 and text and not wrong and not cut and not box.set and len(short) == 2 and not x.get("contrasts"):
                    text.append(short[1])
                else:
                    text += short
            text += [f"  {y}" for y in x.get("roles", [])]
            # 信度和描述统计会分别用量表名、得分名指同一个量表。仅合并人数和漏答均相同的说明。
            names = tuple((re.sub(r"(?:总分|均分| total score| mean score)$", "", name), n) for name, n in x["people"].items())
            key = (names, tuple(sorted(x["not_answered"].items())))
            if key not in shown_counts:
                text += self._heads(x)
                shown_counts.add(key)
        if got:
            text += [*([] if changed and earlier else self.unsure([s for s in box.steps])), *self.tally()]
        for f, changes in box.edited:
            self.chat["edited"] = str(f)
            cut = lambda x: x if len(x) <= 60 else x[:60] + "…"
            text += ["", L(f"改好了：{f.name}", f"Changed: {f.name}"), *(L(f"  {'删掉' if not b else '加上' if not a else '改成'}：{cut(b or a)}", f"  {'Removed' if not b else 'Added' if not a else 'Now reads'}: {cut(b or a)}") for a, b in changes[:6]),
                     *([L(f"  还有 {len(changes) - 6} 处", f"  and {len(changes) - 6} more")] if len(changes) > 6 else []), L("  “改回去”可撤销", "  “change it back” undoes this")]
        if box.wants and box.wants[0] in {"word", "edit", "pack", "process", "code", "ask"} and not got and not box.edited:
            text = []  # 程序自己会问，AI 不用再说一遍
        if text or not box.wants:
            self.say(*(text or [L("做好了。", "Done.")]))
        if changed and (earlier or not got):  # 计分变了，问过的都要重算
            self.stage(L("正在重新算", "Recalculating"))
            self.say(*(self.redo() if earlier else self.overview(offer=False)))
        if box.wants and box.wants[0] == "ask":
            self.say(*self.pick(box.wants[1], box.wants[2]))
        elif box.wants and box.wants[0] == "plan":
            self.show_plan(*box.wants[1:])
        elif box.wants and box.wants[0] == "code":
            self.ask_to_code(*box.wants[1:])
        elif box.wants and box.wants[0] == "word":
            self.report(box.wants[1])
        elif box.wants and box.wants[0] == "edit":
            self.confirm_edit(*box.wants[1:])
        elif box.wants and box.wants[0] == "pack":
            self.pack()
        elif box.wants and box.wants[0] == "process":
            self.get_process(q)
        elif box.wants:
            self.request(*box.wants, L(f"接着做用户刚才要的：{q}", f"Now go on with what the user asked: {q}"))

    def shown_syntax(self, title: str, steps: list[dict]) -> list[str]:
        """AI 写的语法给用户看一眼。太长的只说怎么看全部。"""
        got = next((x["syntax"] for x in steps if x["method"] == plan.FREE and plan._flat(x.get("title") or "")[:80] == title), "").strip().split("\n")
        if len(got) > 16:
            return [L(f"  语法 {len(got)} 行 · “看语法”可展开", f"  {len(got)} lines of syntax · “show the syntax” to expand")]
        return [CODE + y.rstrip() for y in got] if got != [""] else []

    def syntax(self) -> None:
        """最近一次分析的完整语法，从计分开始，能直接拿去跑。"""
        if not self.chat["plans"]:
            return self.say(L("还没有做过分析。", "Nothing has been analysed yet."))
        q, steps = self.chat["plans"][-1]
        text = plan.build(self.s.ds, self.setup, steps, q, 99)["syntax"]
        name = self.data.get("name") or ""
        self.say(L("上一次分析的完整语法", "The full syntax of the last analysis"), *(CODE + x for x in (free.named(text, name) if name else text).strip().split("\n")))

    def _heads(self, x: dict) -> list[str]:
        """少了几个人、为什么，由程序说。"""
        rows, short = self.s.profile["rows"], {n for n in x["people"].values() if n < self.s.profile["rows"]}
        if not short:
            return []
        lost = L("，", ", ").join(L(f"{k} 有 {n} 人没答", f"{n} did not answer {k}") for k, n in list(x["not_answered"].items())[:6])
        return [L(f"  一共 {rows} 份，", f"  {rows} responses in all; ") + L("，", ", ").join(L(f"{k}用了 {n} 份", f"{n} used for {k}") if k not in {"全部", "all"} else L(f"用了 {n} 份", f"{n} used") for k, n in x["people"].items()) + (L(f"。{lost}", f". {lost}") if lost else "")]

    def _continued_test(self, q: str, keep: set[str]) -> dict | None:
        """只接当前数据和计分下最近的一次独立样本比较，不从旧问题猜变量。"""
        if not self._last_test:
            return None
        ds, chat_id, stamp, rules, previous = self._last_test
        if (ds is not self.s.ds or chat_id != self.chat["id"] or stamp != self.stamp or rules != _rules(self.setup)
                or os.path.normcase(self.chat["data"]) != os.path.normcase(self.data.get("path") or "")):
            return None
        if not keep.issubset(previous) or "row" in keep and previous["row"] == "auto":
            return None
        if re.search(r"(?:别|不再?|不要|不用|无需|勿)\s*(?:沿用|保持|保留|继续用|仍用|重算|重做|运行|分析|比较)"
                     r"|忽略|只解释|为什么|另外|配对|相关|回归|方差分析|卡方|信度|描述"
                     r"|\b(?:(?:not|never|don't) (?:keep|use|run|rerun)|ignore|explain|paired|correlat\w*|regress\w*|anova)\b", q, re.I):
            return None

        # 同时提及其他分组时，简单模式只取第一个，这里需要逐个核对。
        names = ai._mentions(q, self.s.profile, self.setup)
        groups = [x["key"] for x in names if x["groups"]]
        targets = [x["key"] for x in names if not x["groups"]]
        group = previous["group"]
        scores = previous["targets"]
        if groups and groups != ([group] if isinstance(group, str) else group):
            return None
        if targets:
            if (not groups or set(targets) != set([scores] if isinstance(scores, str) else scores)
                    or not any(s["method"] == "ttest" for s in ai.ask_offline(q, self.s.profile, self.setup)["steps"])):
                return None
        elif not _only_test_options(q):
            return None

        # resolve 会补默认组序或 auto，因此先核对本轮要改变的那一项确实有指定，
        # 再仅带入要求保留的字段，让计划校验原话与历史是否冲突。
        base = {"method": "ttest", "group": group, "targets": scores}
        asked, = plan.retain_contrast(self.s.ds, self.setup, [base], q)
        if "row" not in keep and asked.get("row") not in {"welch", "pooled"}:
            return None
        if "order" not in keep and asked.get("row") != "auto":
            return None
        carry = base | {k: previous[k] for k in keep}
        step, = plan.retain_contrast(self.s.ds, self.setup, [carry], q)
        return step

    def ask(self, q: str) -> None:
        if (keep := _keep_contrast(q)) and not ai.CHEATING.search(q):
            try:
                step = self._continued_test(q, keep)
            except (ai._NameIssue, plan.PlanError):
                step = None
            if step is None:
                return self.say(L("请确认要比较的分组和变量、用 Welch 还是等方差行，以及哪一组减哪一组。",
                                  "Please specify the group variable, outcome, Welch or pooled row, and which group to subtract from which."))
            _, got = self.do(q, [step])
            text = [*self.tell([step], got), *self.unsure([step]), *self.tally()]
            self.say(*text)
            self.history += [{"role": "user", "content": q}, {"role": "assistant", "content": got["steps"][0]["verdict"]}]
            return
        d, off = {"question": q, "setup": self.setup, "history": self.history}, ""
        trouble = ""
        if self.brain:
            from . import agent
            try:
                return self.think(q)
            except agent.Stopped as e:
                return self.say(str(e), *([L("已经算出来的在查看器里，也记进了检验的次数。", "What was already calculated is in the Output Viewer and counts towards the number of tests.")] if self.early else []))
            except ai.AIError as e:
                trouble = str(e).rstrip("。.")
        try:
            if trouble:
                raise ai.AIError(trouble)
            r = self.s.ask(d)
        except ai.AIError as e:  # 没网或额度用完也要能用
            online, self.s.config = self.s.config, ai.Config()
            try:
                r = self.s.ask(d)
            finally:
                self.s.config = online
            off = L(f"（{str(e).rstrip('。')}，这次用的是简单模式，只听得懂常见问法。）", f"({str(e).rstrip('。.')}. This answer used the simple mode, which only understands common questions.)")
        text = [r["reply"]]
        nameless = self.nameless()
        if not r["steps"] and nameless and not re.search("显著|signific", q, re.I):  # 没听懂多半是因为量表还没有名字
            text += ["", L("这份文件里没写每个量表叫什么，我对不上名字。", "This file does not say what each scale is called, so I cannot match the names."), L(f"告诉我名字就行，例如“{nameless[0]['name']}是焦虑”。", f"Tell me the names, for example “{nameless[0]['name']} is anxiety”.")]
        if r["steps"]:
            steps = self.s.plans[r["id"]]["steps"]
            _, got = self.do(q, steps)
            text = [*self.tell(steps, got), *self.unsure(steps), *self.tally()]
        self.say(*text, *([off] if off else []))
        self.history += [{"role": "user", "content": q}, {"role": "assistant", "content": r["reply"]}]

    # ---------- Word 和复现包：会多出文件，先问一声 ----------

    def ways(self, title: str, options: list[tuple], more: list[str] = ()) -> None:
        """问用户怎么办。每个选项是（显示的字，要做的事）；“可以”等于第一个，“不用”等于最后一个。"""
        def once(f):
            def go():
                self.offer, self.asked = [], []
                f()
            return go
        self.choices, self.looked, self.offer = [], "", [once(f) for _, f in options]
        self.asked = self.offer
        self.say(title, *more, *(f"  {i}  {a}" for i, (a, _) in enumerate(options, 1)))

    def no(self) -> None:
        self.say(L("好，不做。", "OK, cancelled."))

    def folder(self) -> Path:
        return self.file.parent if self.data.get("path") else Path.home() / "Documents"

    def mine(self) -> Path | None:
        """这次聊天写过的、还在的那份报告。"""
        f = Path(self.chat.get("report", {}).get("path") or "/")
        return f if f.is_file() else None

    def something(self) -> None:
        if not self.chat["plans"]:
            raise DataError(L("还没有做过分析，没有东西可写。先问一个问题，比如：", "Nothing has been analysed yet, so there is nothing to write. Ask a question first, for example: ") + [*self._examples(), L("样本的基本情况", "Describe the sample")][0])

    def report(self, asked: bool = True) -> None:
        """asked：用户亲口要的。已经有一份的话，问是更新还是另存，免得越攒越多。"""
        self.something()
        old, by = self.mine(), self.chat.get("report", {}).get("sha")
        if old:
            changed = word.sha(old) != by
            opts = [(L("更新这一份", "Update it") + (L("（改过的地方会没有）", " (your edits will be lost)") if changed else ""), lambda: self.write(old)), (L("另存一份新的", "Save a new one"), self.write)]
            return self.ways(L(f"已经有一份 {old.name} 了", f"{old.name} already exists") + (L("，写好以后又改过。怎么办？", " and has been edited since. What next?") if changed else L("。怎么办？", ". What next?")), [*(opts[::-1] if changed else opts), (L("不用写了", "Do nothing"), self.no)])
        if not asked:
            return self.ways(L("在数据旁边生成 Word 报告？", "Create a Word report next to your data?"), [(L("生成", "Yes"), self.write), (L("不用", "No"), self.no)])
        self.write()

    def write(self, target: Path | None = None) -> None:
        """写成 Word，放在数据旁边。接着上次聊的，先把上次问过的分析补上。"""
        self.stage(L("正在写 Word", "Writing the Word file"))
        self.something()
        self.catch_up()
        name, body = self.s.report({"setup": self.setup})
        folder, k, new = self.folder(), 2, target
        if not new:
            new = folder / name
            while new.exists():  # 不盖掉别的文件
                new, k = folder / f"{Path(name).stem}{k}.docx", k + 1
        if target:
            word.save(new, body, self.home / "word")
        else:
            try:
                new.write_bytes(body)
            except OSError:
                raise DataError(L(f"写不进 {folder}，请把数据放到自己的文件夹里再试。", f"I cannot write to {folder}. Move the data into a folder of your own and try again.")) from None
        self.chat["report"] = {"path": str(new), "sha": word.sha(new)}
        self.say(L(f"报告{'更新' if target else '写'}好了：{new.name}", f"The report is {'updated' if target else 'ready'}: {new.name}"), L(f"和数据放在一起：{new.parent}", f"It is next to your data: {new.parent}"),
                 *([L("想改哪里，直接告诉我，比如：把标题改成……", "To change something in it, just tell me, for example: change the title to …")] if self.brain else []))

    def confirm_edit(self, f: Path, before: str, body: bytes, changes: list[tuple[str, str]]) -> None:
        """阅读文档不代表可以改写。只有点头后才保存预览的版本。"""
        def apply():
            if (f.parent != self.folder().resolve() or f.resolve() != f
                    or not f.is_file() or word.sha(f) != before):
                return self.say(L("文件已改动或移走，没有覆盖。请重新预览。",
                                  "The file changed or moved. Nothing was overwritten. Preview it again."))
            word.save(f, body, self.home / "word")
            self.chat["edited"] = str(f)
            if f == self.mine():
                self.chat["report"]["sha"] = word.sha(f)
            self.say(L(f"改好了：{f.name}。说“改回去”可撤销。", f"Changed {f.name}. Say “change it back” to undo."))

        preview = []
        for old, new in changes:
            if old:
                preview.append(L("原文　", "Before  ") + " ".join(old.splitlines()))
            if new:
                preview.append(L("改为　", "After   ") + " ".join(new.splitlines()))
        self.ways(L(f"确认修改 {f.name} 吗？", f"Apply these edits to {f.name}?"),
                  [(L("保存修改", "Save changes"), apply), (L("取消", "Cancel"), self.no)], preview)

    def put_back(self) -> None:
        """Word 退回上次改之前。"""
        f = Path(self.chat.get("edited") or (self.mine() or "/"))
        if not f.is_file() or not word.restore(f, self.home / "word"):
            return self.say(L("没有可以改回去的 Word。", "There is no Word file to change back."))
        if f == self.mine():
            self.chat["report"]["sha"] = word.sha(f)
        self.say(L(f"{f.name} 改回去了。", f"{f.name} is back to how it was."))

    def catch_up(self) -> None:
        """接着上次聊的：把以前问过、这次还没跑过的补上，报告和复现包才是全的。"""
        if warning := self._contrast_warning():
            raise plan.PlanError(warning)
        done = [[r["question"][:200], r["steps"]] for r in self.s._included(self.setup)]
        for q, steps in self.chat["plans"]:
            if [q, steps] not in done:
                try:
                    self.s.run({"id": self.s.prepare(q, self.setup, steps, 99)["id"], "setup": self.setup})
                except plan.PlanError:  # 量表改过，那一步做不了了
                    pass

    def pack(self) -> None:
        self.something()
        self.ways(L("在数据旁边生成复现包（zip）？", "Create a replication package (zip) next to your data?"), [
            (L("数据、语法和结果", "Data, syntax and results"), self.zip), (L("再加 Word 报告", "Plus the Word report"), lambda: self.zip(True)), (L("不用", "No"), self.no)])

    def zip(self, report: bool = False) -> None:
        from . import package
        self.stage(L("正在做复现包，会在 SPSS 里重跑一遍核对", "Making the replication package and rerunning it in SPSS to check"))
        self.catch_up()
        h = connect.house(self.home) if self.brain else None
        got = package.make(self.s, self.setup, self.folder(), h.model if h else "", report)
        self.say(L(f"复现包做好了：{got.file.name}", f"The replication package is ready: {got.file.name}"), L(f"和数据放在一起：{got.file.parent}", f"It is next to your data: {got.file.parent}"),
                 L("里面有数据、SPSS 语法、结果和说明。别人在 SPSS 里跑一下就能得到同样的结果。", "It has the data, the SPSS syntax, the results and a readme. Anyone can run it in SPSS and get the same results."), "", *got.said)

    def ask_to_code(self, question: str, steps: list[dict], mine: list[dict]) -> None:
        self.confirm_code(mine, lambda: self.code(question, steps))

    def confirm_code(self, mine: list[dict], run) -> None:
        """SPSS 没有现成的功能，AI 想自己写代码：说清楚为什么、写了什么，同意了才跑。"""
        code = [y for s in mine for y in ["", *(CODE + z.rstrip() for z in s["syntax"].strip().split("\n"))]]
        self.ways(L("要运行 AI 自己写的代码吗？SPSS 没有现成的功能。", "Run code written by the AI? SPSS has no built-in feature for this."),
                  [(L("运行", "Yes"), run), (L("不用", "No"), lambda: self.say(L("好，不运行。", "OK, not running it.")))],
                  [L("为什么：", "Why: ") + s["reason"].strip()[:300] for s in mine] + code + [""])

    def code(self, question: str, steps: list[dict]) -> None:
        self.think(L(f"同意用这段代码：{question}", f"I agree to this code: {question}"), (question, steps))

    # ---------- PROCESS：用到才装 ----------

    def get_process(self, then: str = "") -> None:
        if process.ready():
            return self.say(L(f"PROCESS {process.version()} 已经装好了，直接说你要做什么分析。", f"PROCESS {process.version()} is already installed. Just say what you want to analyse."))
        if spss.home() and (0,) < spss.version(spss.home())[:1] < (26,):
            return self.say(L("新版 PROCESS 要 SPSS 26 以上，你的版本旧了，装上也用不了。", "The current PROCESS needs SPSS 26 or later, so it would not work with your version."))
        self.ways(L("要下载 PROCESS 吗？它是 Andrew Hayes 做的免费宏，用来做中介和调节，SPSS 自己不带。从他的官网 afhayes.com 下载，大约 4 MB，只装在这台电脑上。按作者的规定，不能商用，也不能转发给别人。",
                    "Download PROCESS? It is a free macro by Andrew Hayes for mediation and moderation; SPSS does not include it. It comes from his site, afhayes.com, is about 4 MB and is installed on this computer only. The author does not allow commercial use or passing it on."),
                  [(L("同意，下载", "Agree and download"), lambda: self.load_process(then)), (L("不用", "No"), self.no)])

    def load_process(self, then: str) -> None:
        note, last = L("正在下载 PROCESS", "Downloading PROCESS"), [-25]

        def told(p: int) -> None:
            if p >= last[0] + 25:
                last[0] = p
                self.stage(f"{note} {p}%")
        self.stage(note)
        process.fetch(told)
        self.say(L(f"PROCESS {process.version()} 装好了。", f"PROCESS {process.version()} is installed."), *([] if then else [L("现在可以说你要做什么分析，比如：社会支持是不是中介", "Now say what you want to analyse, for example: is social support a mediator?")]))
        if then and self.brain:
            self.stage(L("正在想", "Thinking"))
            self.think(L(f"PROCESS 装好了。接着做用户刚才要的：{then}", f"PROCESS is installed now. Go on with what the user asked: {then}"))


class Brain:
    """要用的时候才把 AI 叫起来；设置改了就换一个。"""

    def __init__(self, home: Path):
        self.home, self.live = home, None

    def __bool__(self) -> bool:
        return connect.house(self.home) is not None

    def __call__(self, d: Desk):
        from . import agent
        h = connect.house(self.home)
        if self.live and (self.live.house != h or self.live.stopped or self.live.h.client._proc is None):
            self.close()
        if not self.live:
            d.stage(L("正在连接", "Connecting"))
            try:
                self.live = agent.Agent(agent.Box(d), self.home, h)
            except ImportError:
                raise ai.AIError(L("AI 组件没有装好", "The AI component is not installed")) from None
        return self.live

    def close(self) -> None:
        if self.live:
            self.live.close()
            self.live = None


# ---------- 连接 SPSS ----------

class Window:
    """只给我们自己的“AI Assistant”窗口发按键，不抢焦点，也不会落到别的窗口。

    只有它在最前面时才送按键。最前面是 SPSS 的别的窗口时，送给它的按键会落到那个窗口里，数据可能被改掉；
    最前面是别的程序时它不理按键。假装“你被点到了”它会收，但有时会真的跳到最前面，抢走用户的焦点。
    """
    mouse = (0, 0)
    TITLE = re.compile(r"^\*?AI Assistant\.sps - IBM SPSS")
    BORROW = False      # 最前面是 SPSS 的别的窗口时，借一下焦点把光标放进输入框再还回去。真机上试过没问题才能打开
    WAKE = ((6, 1, 0), (7, 0, 0))
    SETTLE = 0.1        # 叫醒以后等多久才收按键
    lines = 1           # 忙的时候窗口一共几行
    touched = False     # 用户在这个窗口里点过或打过字
    unsure = False
    sent = 0.0          # 上次送按键是什么时候
    last = 0            # 上次看到的用户输入是什么时候

    def _find(self) -> int:
        targets = dock.find_windows(self.TITLE)
        return targets[0] if len(targets) == 1 else 0

    def _post(self, *events: tuple[int, int, int], to: int = 0) -> None:
        h = to or self._find()
        if h:
            for e in events:
                POST(h, *e)
            self.sent = time.monotonic()

    def _key(self, vk: int) -> list[tuple[int, int, int]]:
        lp = 1 | ctypes.windll.user32.MapVirtualKeyW(vk, 0) << 16
        if vk != 8:
            lp |= 1 << 24
        return [(0x100, vk, lp), *([(0x102, 8, lp)] if vk == 8 else []), (0x101, vk, lp | 3 << 30)]

    def _last(self, lines: int) -> list[tuple[int, int, int]]:
        """SPSS 每次写完都把光标放回开头，所以要翻到最后一行。"""
        return self._key(0x22) * (lines // 8 + 2)

    def front(self) -> bool:
        h = self._find()
        return bool(h and dock.user32.GetForegroundWindow() == h)

    # ---- 现在能不能送按键

    def _where(self) -> str:
        """最前面是谁：ours 我们的窗口，spss SPSS 的别的窗口，box SPSS 开着对话框，away 别的程序，none 我们的窗口不在或缩小了。"""
        h, top = self._find(), dock.user32.GetForegroundWindow()
        if not h or dock.user32.IsIconic(h):
            return "none"
        if top == h:
            return "ours"
        if dialogs(owner(h)):
            return "box"
        return "spss" if top and owner(top) == owner(h) else "away"

    def ready(self) -> bool:
        """能不能一个字一个字地打。"""
        return self._where() == "ours"

    def rest(self) -> None:
        """刚送的按键走完了再写窗口。"""
        left = self.sent + 0.12 - time.monotonic()
        if left > 0:
            time.sleep(left)

    def fresh(self) -> bool:
        return time.monotonic() - self.sent < 1

    def _send(self, keys: list[tuple[int, int, int]]) -> bool:
        """送一串按键。False 是没送成，过会儿再试。"""
        if self._where() == "ours":
            self._post(*keys)
            return True
        if not self.BORROW or self._where() != "spss" or self._idle() < 1500:
            return False
        h, top, then = self._find(), dock.user32.GetForegroundWindow(), self._last_input()
        self._post(*self.WAKE, to=h)
        time.sleep(self.SETTLE)
        fine = self._last_input() == then  # 等的时候用户动了就算了
        if fine:
            self._post(*keys, to=h)
            time.sleep(0.05)
        if dock.user32.GetForegroundWindow() in {top, h}:  # 用户自己换了窗口就别再换回去
            self._post(*self.WAKE, to=top)
        return fine

    def sink(self, lines: int) -> None:
        """窗口在后面时滚到底。用的是滚轮：不抢焦点、不动光标，落到哪里都改不了数据。"""
        h = self._find()
        if not h or dock.user32.IsIconic(h):
            return
        r = dock.outer_rect(h)
        at = (r.top + r.bottom) // 2 << 16 & 0xFFFF0000 | (r.left + r.right) // 2 & 0xFFFF
        for _ in range(lines // 200 + 2):
            POST(h, 0x20A, (-120 * 100 & 0xFFFF) << 16, at)

    def rise(self) -> None:
        """用户自己要换到这个窗口，把它放到前面。"""
        h = self._find()
        if h:
            dock.user32.SetForegroundWindow(h)

    # ---- 光标

    def box(self, lines: int, below: int = 1) -> bool:
        """光标放进输入框的末尾。下面还有一条线、below 行说明和一个空行。"""
        return self._send([*self._last(lines), *(self._key(0x26) * (below + 2)), *self._key(0x23)])

    def _busy_line(self, lines: int) -> list[tuple[int, int, int]]:
        return [*self._last(lines), *self._key(0x26), *self._key(0x24)]

    def home(self, lines: int) -> bool:
        """光标放在“正在算”那行开头，加载符号在那里转。"""
        self.lines = lines
        return self._send(self._busy_line(lines))

    def spin(self, sign: str, again: bool) -> bool:
        """只动这一行最前面那个符号，再回到行尾：用户趁忙打的字都接在行尾，不会被擦掉。
        每次都从最底下重新数过去，用户点到哪里都不会写错行。返回符号写上了没有。"""
        self._watch()
        if self.touched or self.unsure or self.typing() or not self.ready():
            return False
        self._post(*self._busy_line(self.lines), *(self._key(0x2E) if again else []), (IME_CHAR, ord(sign), 1), *self._key(0x23))
        return True

    def pour(self, lines: int, up: int, todo: list[tuple[str | int, float]], stop, esc: bool, beat) -> tuple[int, str]:
        """从倒数第 up 行（最后一行是 0）的末尾开始，把 todo 一个一个送进去。返回送了几个，以及为什么停：
        done 送完了，stop 有别的事，hands 用户动手了，lost 窗口现在不收按键。"""
        if not self.ready():
            return 0, "lost"
        self._post(*self._last(lines), *(self._key(0x26) * up), *self._key(0x23))
        self._watch()
        self.touched = self.unsure = False
        if esc:
            self.escaped()
        total, begun, n, used, why = sum(c for _, c in todo), time.monotonic(), 0, 0.0, "done"
        while n < len(todo):
            time.sleep(flow.STEP)
            beat()
            now = time.monotonic() - begun
            self._watch(quiet=now < 0.25)  # 刚才那个回车键抬起来，不算又动手
            if stop():
                why = "stop"
            elif self.touched or esc and self.escaped():
                why = "hands"
            elif not self.ready():
                why = "lost"
            if why != "done":
                break
            goal, batch = flow.due(now, total), []
            while n < len(todo) and used < goal:
                x, c = todo[n]
                batch += self._key(x) if isinstance(x, int) else [(IME_CHAR, ord(ch), 1) for ch in x]
                used, n = used + c, n + 1
            if batch:
                self._post(*batch)
        return n, why

    # ---- 用户在做什么。只看有没有按，不看按了什么；唯一认得的键是 Esc

    def _last_input(self) -> int:
        class Last(ctypes.Structure):
            _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]
        last = Last(8)
        ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last))
        return last.time

    def _mouse(self) -> tuple[int, int]:
        at = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(at))
        return at.x, at.y

    def _down(self, key: int) -> int:
        """只用来问鼠标左键和 Esc。"""
        return dock.user32.GetAsyncKeyState(key)

    def _idle(self) -> int:
        return (ctypes.windll.kernel32.GetTickCount() - self._last_input()) & 0xFFFFFFFF

    def _watch(self, quiet: bool = False) -> None:
        """用户在我们的窗口里点了或打了字，就记下来。鼠标动了的话分不清有没有同时打字，记成 unsure，要看过窗口才知道。"""
        at, now = self._mouse(), self._last_input()
        moved, self.spot = at != getattr(self, "spot", at), at
        new, self.last = now != self.last, now
        if not self.front():
            return
        if self._down(1) & 0x8001 or new and not moved and not quiet:
            self.touched = True
        elif new:
            self.unsure = True

    def escaped(self) -> bool:
        """上次问过以后，用户有没有在 SPSS 里按过 Esc。关对话框的那一下不算。"""
        state = self._down(0x1B)
        held, self.held = bool(state & 0x8000), getattr(self, "held", False)
        hit = bool(state & 1) or held and not self.held
        self.held = held
        return hit and self._where() in {"ours", "spss"}

    def typing(self) -> bool:
        """用户刚按过键（可能正在用输入法拼字），先别动光标。只看有没有按，不看按了什么。"""
        at = self._mouse()
        moved, self.mouse = at != self.mouse, at
        return self._idle() < 1500 and not moved and self.front()


def owner(hwnd: int) -> int:
    """这个窗口是哪个进程的。"""
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def dialogs(pid: int) -> list[int]:
    """SPSS 现在开着哪些对话框。"""
    out, name = [], ctypes.create_unicode_buffer(32)

    @dock.ENUM
    def see(h, _):
        if dock.user32.IsWindowVisible(h) and owner(h) == pid:
            ctypes.windll.user32.GetClassNameW(wintypes.HWND(h), name, 32)
            if name.value == "SunAwtDialog":
                out.append(h)
        return True
    dock.user32.EnumWindows(see, 0)
    return out


IME_CHAR = 0x286  # Java 界面只收输入法送来的字符
POST = ctypes.WinDLL("user32").PostMessageW
POST.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]


class Bridge:
    """用 SPSS 自带的 Python 开一个常驻进程，一行请求一行回复。"""

    one = threading.RLock()  # 流式输出、工具和加载符号在不同线程里，一次只许一个跟 SPSS 说话
    wait: float | None = None  # 最多等几秒，None 是一直等

    def __init__(self, home: Path, sheet: Path):
        self.dir = tempfile.TemporaryDirectory(prefix="statside-", ignore_cleanup_errors=True)
        shutil.copyfile(spss.WORKER, Path(self.dir.name) / "worker.py")
        bat = spss.launcher(home)
        if not bat:
            raise spss.Manual(no_python(home))
        before = spss._processes()
        self.p = subprocess.Popen(f'cmd.exe /d /s /c ""{bat}" worker.py --managed serve "{sheet}" {"tidy" if look.is_tidy() else "full"}"', cwd=self.dir.name, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        self.answers: queue.Queue = queue.Queue()
        threading.Thread(target=self._listen, daemon=True).start()
        self.wait = 60  # 第一次连不上要说出来，不能让窗口看着像活的
        try:
            self(op="state", data=False)
        except ConnectionError:
            self.close()
            raise spss.Manual(L("连不上 SPSS。请把数据存好，把 SPSS 的窗口全部关掉，再重新打开。", "I cannot connect to SPSS. Save your data, close every SPSS window, then open it again.")) from None
        self.wait = None
        try:
            spss._guard_connection(home, before, Path(self.dir.name))
        except spss.Manual:
            self.close()
            raise

    def _listen(self) -> None:
        for line in self.p.stdout:
            if line.startswith(b"@@"):
                self.answers.put(json.loads(line[2:]))
        self.answers.put(None)

    def __call__(self, **req) -> dict:
        with self.one:
            return self._ask(req)

    def _ask(self, req: dict) -> dict:
        try:
            self.p.stdin.write((json.dumps(req) + "\n").encode("ascii"))
            self.p.stdin.flush()
            begun = time.monotonic()
            while True:
                try:
                    out = self.answers.get(timeout=5)
                    break
                except queue.Empty:  # 用户开着对话框，或者 SPSS 在忙，都要等；只有 SPSS 真的没了才算断
                    if self.p.poll() is not None or not spss.home() or (self.wait and time.monotonic() - begun > self.wait):
                        out = None
                        break
        except OSError:
            out = None
        if out is None:
            raise ConnectionError(L("SPSS 断开了", "SPSS was closed"))
        if "error" in out:
            raise spss.SpssError(L(f"SPSS 没有完成操作（{out['error'][:200]}）。", f"SPSS did not finish the operation ({out['error'][:200]})."))
        return out

    def close(self) -> None:
        try:
            self.p.stdin.close()
            self.p.wait(10)
        except (OSError, subprocess.TimeoutExpired):
            spss._stop_launcher(self.p)
        finally:
            self.dir.cleanup()


class Inside(Bridge):
    """SPSS 29 到 31.0.1 用的：由 SPSS 里的一行语法把 worker 叫起来，它反过来连我们。要用户按一次运行。"""

    def __init__(self, home: Path, sheet: Path):
        if not spss.launcher(home):
            raise spss.Manual(no_python(home))
        box = sheet.parent / "inside"
        box.mkdir(parents=True, exist_ok=True)
        for f in ("spss_worker.py", "inside.py"):
            shutil.copyfile(spss.WORKER.with_name(f), box / f.replace("spss_worker", "worker"))
        self.srv, token = socket.create_server(("127.0.0.1", 0)), secrets.token_urlsafe(24)
        (box / "call.json").write_text(json.dumps({"port": self.srv.getsockname()[1], "token": token, "path": str(sheet), "look": "tidy" if look.is_tidy() else "full"}), encoding="ascii")
        sheet.write_text(L("* 这一版 SPSS 每次要你开个头：先按 Ctrl+A，再按 Ctrl+R，AI 助手就来了.\n", "* This version of SPSS needs you to start me: press Ctrl+A, then Ctrl+R.\n")
                         + f"SCRIPT '{str(box / 'inside.py').replace(chr(39), chr(39) * 2)}'.\n", encoding="utf-8-sig")
        os.startfile(sheet)
        self.answers = queue.Queue()
        self.srv.settimeout(2)
        while True:
            try:
                s, _ = self.srv.accept()
            except TimeoutError:
                if not spss.home():
                    raise ConnectionError(L("SPSS 断开了", "SPSS was closed")) from None
                continue
            s.settimeout(5)
            f = s.makefile("rwb")
            try:
                if secrets.compare_digest(f.readline(200).strip(), token.encode()):
                    break
            except OSError:
                pass
            s.close()
        s.settimeout(None)
        self.sock, self.p = s, _Line(f)
        threading.Thread(target=self._listen, daemon=True).start()
        self(op="state", data=False)

    def _listen(self) -> None:
        try:
            super()._listen()
        except OSError:
            self.answers.put(None)

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        for x in (self.sock, self.srv):
            try:
                x.close()
            except OSError:
                pass


class _Line:
    """让一条网络连接看起来像一个进程，上面的收发就不用写两遍。"""

    def __init__(self, f):
        self.stdin = self.stdout = f

    def poll(self):
        return None


def connect_to(home: Path, sheet: Path) -> Bridge:
    if spss.shut_out(home):
        return Inside(home, sheet)
    try:
        return Bridge(home, sheet)
    except spss.Manual:
        if home not in spss._manual:  # 不是“另开一个看不见的”那种毛病
            raise
        return Inside(home, sheet)


def no_python(home: Path) -> str:
    v = spss.version(home)
    if v and v < (24,):
        return L(f"这是 SPSS {v[0]}，太旧了。AI 助手要 24 以上的版本。", f"This is SPSS {v[0]}, which is too old. The AI assistant needs version 24 or later.")
    return L("这个 SPSS 里没有 Python 组件，AI 助手连不上它。\n\n重新运行 SPSS 的安装程序，装上 Essentials for Python（一般默认就装）。精简版、绿色版常把它删掉，要换成完整的安装包。",
             "This SPSS has no Python component, so the AI assistant cannot connect.\n\nRun the SPSS installer again and include Essentials for Python (it is normally installed by default).")


def find_spss() -> Path | None:
    """用户先打开 SPSS。助手只连接已经打开的会话。"""
    return spss.home()


def terminal():
    from .term import Terminal
    return Terminal(title=TERMINAL)


TERMINAL = "AI Assistant"


def agent_near(folder: Path):
    from . import agent
    return agent.near(folder)


def ask_for(home: Path, term: bool) -> None:
    """只有明确指定界面的命令才切换已打开的会话。"""
    home.mkdir(parents=True, exist_ok=True)
    (home / "view").write_text("terminal" if term else "editor", encoding="ascii")


def wanted(home: Path) -> bool | None:
    note = home / "view"
    try:
        said = note.read_text(encoding="ascii")
        note.unlink()
    except OSError:
        return None
    return said == "terminal"


def hand_over(home: Path, file: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "open").write_text(str(file.resolve()), encoding="utf-8")


def handed(home: Path) -> Path | None:
    """又双击了一个数据文件时留的话。一分钟以前的不算。"""
    note = home / "open"
    try:
        fresh, file = time.time() - note.stat().st_mtime < 60, Path(note.read_text(encoding="utf-8"))
        note.unlink()
    except OSError:
        return None
    return file if fresh and file.is_file() else None


def as_sav(file: Path) -> Path:
    """SPSS 双击打不开的表格先转成 .sav，放在程序自己的文件夹里，不往用户的文件夹塞东西。"""
    if file.suffix.lower() in {".sav", ".zsav"}:
        return file
    file = file.resolve()
    raw = file.read_bytes()
    at = DEFAULT.parent / "data" / hashlib.sha256(os.path.normcase(str(file)).encode() + raw).hexdigest()[:16]
    target = at / f"{file.stem}.sav"
    if not target.exists():
        body = to_sav_bytes(load(file.name, raw))
        at.mkdir(parents=True, exist_ok=True)
        (at / "from.txt").write_text(str(file), encoding="utf-8")
        target.write_bytes(body)
    return target


def origin(path) -> Path:
    """由表格转成的，返回原来那个表格；别的就是它自己。"""
    p = Path(path)
    if p.parent.parent == DEFAULT.parent / "data":
        try:
            return Path((p.parent / "from.txt").read_text(encoding="utf-8"))
        except OSError:
            pass
    return p


def tell(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, "AI Assistant", 0x40)


def remove_later(folder: Path, tries: int = 30) -> subprocess.Popen:
    """每秒删一次，删掉为止：程序还没退完时删不掉。"""
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"  # 写全路径，免得找到别的同名程序
    return subprocess.Popen(f'"{system / "cmd.exe"}" /d /s /c "for /l %i in (1,1,{tries}) do @if exist "{folder}" ("{system / "PING.EXE"}" -n 2 127.0.0.1 >nul & rmdir /s /q "{folder}")"',
                            cwd=folder.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)


def clear_history(home: Path) -> None:
    """只清理会话、密钥和助手状态。保留数据、Word 备份和本机宏。"""
    for name in ("chats", "ai", "inside", "ai.json", "ai.json.tmp", "language", "open", "errors.txt",
                 "alive", "window", "font-size", "view", "remembered.json", "AI Assistant.sps"):
        f = home / name
        if f.is_symlink() or f.is_junction():
            continue
        if f.is_dir():
            shutil.rmtree(f)
        else:
            f.unlink(missing_ok=True)


def uninstall() -> None:
    """从“设置 > 应用”里点卸载会到这里。聊天和 Key 要不要一起删，问一句。"""
    import winreg
    from .find import places
    from .install_layout import replaceable
    if dock.find_windows(re.compile(rf"{Window.TITLE.pattern}|^{TERMINAL}$")):
        return tell(L("AI 窗口还开着。先把它关掉，再卸载一次。", "The AI window is still open. Close it, then uninstall again."))
    exe = Path(sys.executable)
    here = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "statside"
    if not getattr(sys, "frozen", False) or exe != here / "statside.exe":
        return tell(L("请从 Windows 已安装的应用中卸载。", "Use Installed apps in Windows to uninstall."))
    if not replaceable(here):
        return tell(L("安装目录含其他文件或已改变。请先检查并备份。", "The installation directory has changed. Check it and back up your files first."))
    look.undo()
    calling.remove()
    if DEFAULT.parent.exists() and ctypes.windll.user32.MessageBoxW(None, L("也删除聊天、Key 和设置吗？数据副本、Word 备份和宏会保留在 .statside 里。", "Also clear chats, keys and settings? Data copies, Word backups and macros will remain in .statside."), "AI Assistant", 0x124) == 6:
        try:
            clear_history(DEFAULT.parent)
        except OSError:
            tell(L(f"有文件仍被占用，请检查 {DEFAULT.parent}。", f"Some files are still in use. Please check {DEFAULT.parent}."))
    menu = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
    for d in (places()["桌面"], menu):
        (d / "AI Assistant for SPSS.lnk").unlink(missing_ok=True)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\statside")
    except OSError:
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
            old, kind = winreg.QueryValueEx(k, "Path")
            rest = [x for x in old.split(";") if x.lower() != str(here).lower()]
            if len(rest) < len(old.split(";")):
                winreg.SetValueEx(k, "Path", 0, kind, ";".join(rest))
    except OSError:
        pass
    tell(L("已经卸载。SPSS 的显示设置也还原了。", "Uninstalled. The SPSS display settings are back to how they were."))
    remove_later(here)  # 等本进程退出后再移除已核对的安装目录。


def main() -> None:
    if sys.argv[1:] == ["--self-test"]:
        from .diagnostics import check
        try:
            check()
        except Exception:
            if sys.stderr is not None:
                raise
            raise SystemExit(1) from None
        if sys.stdout is not None:
            print(f"StatSide {__version__} offline self-test passed")
        return
    if sys.argv[1:] == ["--version"]:
        return print(__version__)
    if sys.argv[1:] in (["--register"], ["--unregister"]):
        remove = sys.argv[1] == "--unregister"
        try:
            calling.source_command(remove=remove)
        except OSError as exc:
            raise SystemExit(str(exc)) from None
        return print(L("已撤销此环境的命令注册。", "This environment's command was unregistered.") if remove
                     else L("下次打开 SPSS 即可运行 STATSIDE.", "Run STATSIDE. next time you open SPSS."))
    if sys.argv[1:] == ["--uninstall"]:
        return uninstall()
    if sys.argv[1:] == ["--ready"]:  # 刚装好：告诉 SPSS 有这个命令了，不打开自己
        return sys.exit(0 if calling.tell_spss() else 3)
    if sys.argv[1:] == ["--style-editor"]:
        if spss.home():
            return tell(L("请先保存工作并关闭 SPSS，再设置语法编辑器。", "Save your work and close SPSS before changing editor settings."))
        if not look.tidy():
            return tell(L("没有找到 SPSS 的偏好设置。请先启动一次 SPSS。", "No SPSS preferences found. Start SPSS once first."))
        return tell(L("已为当前用户设置语法编辑器，保留了已有的自定义项。用 statside --undo 可撤销。", "Set editor preferences, preserving your custom settings. Use statside --undo to restore."))
    if sys.argv[1:] == ["--undo"]:  # 不用了：把 SPSS 的显示设置还原
        look.undo()
        return tell(L("已撤销助手设置的显示选项。重启 SPSS 后生效。", "Restored the editor settings managed by StatSide. Restart SPSS for changes to take effect."))
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.SetDllDirectoryW(None)  # 打包后的 exe 会把自己的库路径传给 SPSS，先清掉
    if getattr(sys, "frozen", False):
        calling.put()
    args = sys.argv[1:]
    view = args[0][2:] if args and args[0] in ("--choose", "--editor", "--terminal") else "choose"
    if args and args[0] == "--" + view:
        args = args[1:]
    home = find_spss()
    if not home:
        return tell(L("请先打开 SPSS，在语法窗口运行 STATSIDE.", "Open SPSS first and run STATSIDE. in a syntax window."))
    try:
        file = as_sav(Path(args[0])) if args else None
    except (DataError, OSError) as e:
        return tell(str(e))
    only = single.Only(DEFAULT.parent)
    running = not only.take(wait=0)
    if file:
        hand_over(DEFAULT.parent, file)
    if running:  # 已经开着一个助手，它会接手
        there = lambda: dock.find_windows(re.compile(rf"{Window.TITLE.pattern}|^{TERMINAL}$"))[:1]
        if not args and view != "choose":
            ask_for(DEFAULT.parent, view == "terminal")
        for h in [] if file else there():
            ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(h))
        if not only.turn(there):
            if not only.well():
                return tell(L("已有助手暂未响应。请先检查原窗口，关闭助手后再试。",
                              "StatSide is not responding yet. Check the existing window and close the assistant before trying again."))
            return
    wanted(DEFAULT.parent)  # 新会话只采用本次命令，忽略上次退出时未送达的切换请求
    only.beat()
    desk, bridge, brain = None, None, Brain(DEFAULT.parent)
    try:
        if spss.home() != home:
            return tell(L("SPSS 会话已改变。请在目标窗口重新运行 STATSIDE.", "SPSS session changed. Run STATSIDE. again in the intended session."))
        DEFAULT.parent.mkdir(parents=True, exist_ok=True)
        bridge = connect_to(home, DEFAULT.parent / "AI Assistant.sps")
        desk, bad = Desk(bridge, brain=brain), 0
        desk.beat = only.beat
        desk.start(view)
        while True:
            try:
                desk.tick()
                bad = 0
            except Closed:
                return
            except spss.SpssError:
                if not spss.home():
                    return
            except ConnectionError:
                raise
            except Exception as e:
                bad += 1
                desk.oops(e)
                if bad > 5:
                    return tell(L(f"出了点问题，助手先关了。记录在 {DEFAULT.parent / 'errors.txt'}", f"Something went wrong and the assistant has closed. Details are in {DEFAULT.parent / 'errors.txt'}"))
            time.sleep(0.25 if desk.key == desk.seen else 0.5)  # 数据刚换，多等一下再动
    except spss.Manual as e:
        tell(str(e))
    except ConnectionError:
        pass  # 用户关了 SPSS，跟着退出
    finally:
        brain.close()
        if desk:
            desk.leave()
        if bridge:
            bridge.close()
        only.leave()


if __name__ == "__main__":
    main()
