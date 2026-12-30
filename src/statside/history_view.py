"""Local history navigation. This view never becomes a message or a Harness prompt."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re

from . import chats, desk_commands, scope_review
from .lang import L

PAGE = 8
LOOKUP = re.compile(r"[/／、]\s*(?:resume|continue|history)(?:\s+(.+))?", re.I)
SWITCH = re.compile(r"/switch|切换到 .+ 并继续|Switch to .+ and continue", re.I)
# These replies authorize only the prompt that was visible when typing began.
# _navigate_history still checks the actual label against the selected chat.
FRESH_REPLY = re.compile("|".join((SWITCH.pattern, desk_commands.CONFIRM_SCORE.pattern, desk_commands.CLEAN_CONFIRM.pattern,
                                   desk_commands.UNDO_WORD.pattern,
                                   scope_review.CONFIRM.pattern, "/retry")), re.I)


def multiline_reply(text: str) -> bool:
    """Check before trimming or folding a paste into a single line."""
    return ("\n" in text or "\r" in text) and (
        bool(FRESH_REPLY.fullmatch(" ".join(text.split())))
        or any(FRESH_REPLY.fullmatch(line.strip()) for line in text.splitlines()))


@dataclass(frozen=True)
class RetryTarget:
    """Retain the selected identity, never a callable or an approval."""
    path: str
    chat_id: str
    stamp: str

    def resolve(self, home, active: str) -> dict:
        if same_source(self.path, active):
            for chat in chats.every(home, active):
                if (chat["id"] == self.chat_id and same_source(chat["data"], active)
                        and chat.get("stamp") == self.stamp and not chat.get("save_interrupted")):
                    return chat
        # A missing or changed selection must not fall through to chats.latest.
        # begin() will treat this unstamped record as a new, unverified chat.
        return chats.new(active)


def path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)) if path else ""


def same_source(a: str, b: str) -> bool:
    return bool(a and b and path_key(a) == path_key(b))


def matches(info: dict, expected: dict) -> bool:
    """Empty paths are valid within a live SPSS instance, never as a saved identity."""
    return (bool(info) and info.get("name") == expected.get("name")
            and "path" in info and "path" in expected
            and path_key(info["path"]) == path_key(expected["path"]))


def plain(text: str) -> str:
    # The preview is rendered into an editable SPSS syntax document. Do not let
    # pasted commands, block-comment delimiters or new prompts escape a line.
    return " ".join(str(text).replace("\x01", "").split()).replace("*/", "* /").replace("/*", "/ *")


def label(path: str, name: str = "") -> str:
    if not path:
        return (name + " · " if name else "") + L("未保存", "Unsaved")
    p = Path(path)
    return plain(f"{p.parent.name}/{p.name}" if p.parent.name else p.name)


def entries(home, exclude, active, query):
    words = query.casefold().split()
    def match(c):
        if c["id"] == exclude:
            return False
        return not words or all(word in json.dumps([c["title"],c["data"],c["log"]], ensure_ascii=False).casefold()
                                for word in words)
    return sorted((c for c in chats.everything(home) if match(c)),
                  key=lambda c: not same_source(c["data"], active))


def message(what):
    return plain(" ".join(str(x) for x in what)) if isinstance(what, (tuple, list)) else plain(what)


@dataclass
class History:
    source: tuple
    active: str
    active_name: str
    query: str
    items: list[dict]
    page: int = 0
    selected: dict | None = None
    notice: str = ""

    @property
    def rows(self):
        return self.items[self.page * PAGE:(self.page + 1) * PAGE]

    @property
    def more(self):
        return len(self.items) > (self.page + 1) * PAGE

    def unavailable(self, item):
        file = item["data"]
        if item.get("save_interrupted"):
            return chats.interrupted()
        if not file:
            return L("未保存的数据无法核对来源", "The source was not saved")
        current = same_source(file, self.active)
        if not current and not Path(file).is_file():
            return L("文件不见了", "File missing")
        if not item.get("stamp"):
            return L("旧记录缺少数据指纹", "This chat has no data fingerprint")
        if current and item["stamp"] != self.source[2]:
            return L("数据已变化", "The data has changed")
        return ""

    def action(self):
        if not self.selected or self.unavailable(self.selected):
            return ""
        target = label(self.selected["data"])
        return L(f"切换到 {target} 并继续", f"Switch to {target} and continue")

    def status(self):
        active = label(self.active, self.active_name) if self.active or self.active_name else L("无活动数据", "No active data")
        rows = [L(f"只读预览  ·  当前 {active}", f"Read-only preview  ·  Active {active}")]
        if self.notice:
            rows.append(self.notice)
        if self.selected:
            if reason := self.unavailable(self.selected):
                rows.append(reason)
            elif action := self.action():
                rows.append(f"/switch  {action}")
            rows.append(L("/history  目录    0  返回原聊天", "/history  List    0  Back to chat"))
        else:
            rows.append(L("输入编号查看或续聊    0  返回原聊天", "Enter a number to view or resume    0  Back to chat"))
        return ["  " + plain(row) for row in rows]

    def lines(self):
        """Use one SPSS comment heading per entry as a native navigation target."""
        if self.selected:
            c = self.selected
            out = ["* " + plain(c["title"]) + ".", "  /* " + label(c["data"], c.get("dataset_name", "")) + " */", ""]
            for who, text in c["log"]:
                role = L("你", "You") if who == "我" else plain(who)
                out.extend("  /* " + role + "  " + plain(line) + " */" for line in text if plain(line))
            return out + [""]
        header = "/resume" + (" " + plain(self.query) if self.query else "")
        if self.page:
            header = "9  " + L("更早的", "Earlier chats")
        out = ["/* " + L("你  ", "You ") + header + " */", ""]
        if not self.items:
            out.append("  /* " + (L(f"没有提到“{plain(self.query)}”的聊天。", f"No chat mentions “{plain(self.query)}”.")
                                  if self.query else L("还没有别的聊天。", "There are no other chats yet.")) + " */")
        for i, c in enumerate(self.rows, 1):
            location = label(c["data"], c.get("dataset_name", ""))
            count = sum(who == "我" and not re.match(r"(打开|Open) |/", message(body)) for who, body in c["log"] if body)
            why = self.unavailable(c)
            mode = why or (L("本数据 · 续聊", "Active · resume") if same_source(c["data"], self.active)
                           else L("只读预览", "Read-only preview"))
            last = next((message(body) for who, body in reversed(c["log"]) if who == "AI" and body), "")
            excerpt = last[:76] + ("…" if len(last) > 76 else "")
            out += [f"* {i}  {plain(c['title'])}.",
                    f"  /* {chats.when(c['time'])}  {location}" + L(f"，{count} 句", f", {count} messages") + f"  ·  {plain(mode)} */"]
            if excerpt:
                out.append("  /* " + excerpt + " */")
            out.append("")
        if self.more:
            out.append(L("* 9  更早的.", "* 9  Earlier chats."))
        return out
