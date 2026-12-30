"""Local history navigation. This view never becomes a message or a Harness prompt."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from . import chats, desk_commands, editor_menu, editor_outline, scope_review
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


def file_version(path: str) -> tuple | None:
    """Detect a replaced or newly appearing preview target before asking SPSS to open it."""
    try:
        info = Path(path).stat()
    except (OSError, ValueError):
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def content_id(path: str, version: tuple | None) -> bytes | None:
    """Read only the explicitly selected target, never every SAV in the list."""
    if version is None or file_version(path) != version:
        return None
    try:
        with Path(path).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").digest()
    except OSError:
        return None
    return digest if file_version(path) == version else None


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


def display_title(chat):
    """Use the first surviving model heading, without inventing a summary or changing memory."""
    index = chat.get("outline")
    if isinstance(index, dict):
        for i, (who, _) in enumerate(chat["log"]):
            titles = index.get(str(i))
            if who == "我" and isinstance(titles, list) and len(titles) == 1:
                if not editor_outline.reference(titles[0]) and (topic := editor_outline.title(titles[0])):
                    return topic
    return plain(chat["title"])


def entries(home, exclude, active, query):
    words = query.casefold().split()
    def match(c):
        if c["id"] == exclude:
            return False
        return not words or all(word in json.dumps([display_title(c),c["title"],c["data"],c["log"]], ensure_ascii=False).casefold()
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
    _target: tuple | None = None
    _digest: bytes | None = None

    def preview(self, item: dict, notice: str = ""):
        self.selected, self.notice = item, notice
        self._target = self._digest = None
        if not same_source(item["data"], self.active) and not self.unavailable(item, check_preview=False):
            self._target = file_version(item["data"])
            self._digest = content_id(item["data"], self._target)

    def target_unchanged(self):
        return bool(self.action() and self._digest is not None
                    and self._digest == content_id(self.selected["data"], self._target))

    @property
    def rows(self):
        return self.items[self.page * PAGE:(self.page + 1) * PAGE]

    @property
    def more(self):
        return len(self.items) > (self.page + 1) * PAGE

    def unavailable(self, item, *, check_preview=True):
        file = item["data"]
        if item.get("save_interrupted"):
            return chats.interrupted()
        if not file:
            return L("未保存的数据无法核对来源", "The source was not saved")
        current = same_source(file, self.active)
        if not current:
            version = file_version(file)
            if version is None:
                return L("文件不见了", "File missing")
            if check_preview and item is self.selected and (self._target != version or self._digest is None):
                return L("预览后文件有变化，请重新打开历史目录。", "File changed since preview. Reopen the history list.")
        if not item.get("stamp"):
            return L("旧记录缺少数据指纹", "This chat has no data fingerprint")
        if current and item["stamp"] != self.source[2]:
            return L("数据已变化", "The data has changed")
        return ""

    def action(self):
        # A failed live check on the current data must never offer to reopen the file.
        if not self.selected or same_source(self.selected["data"], self.active) or self.unavailable(self.selected):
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

    def keyboard(self):
        """Bind displayed history controls to this page and no other."""
        keys, labels = [], []
        if self.selected:
            if self._digest is not None:
                target = label(self.selected["data"])
                keys.append("/switch")
                labels.append(L(f"切换到 {target} 并继续", f"Switch to {target} and continue") + "  /switch")
            keys.append("/history")
            labels.append(L("回到目录", "History list") + "  /history")
        else:
            for i, c in enumerate(self.rows, 1):
                keys.append(str(i))
                labels.append(f"{i}  {display_title(c)}")
            if self.more:
                keys.append("9")
                labels.append(L("9  更早的聊天", "9  Earlier chats"))
        keys.append("0")
        labels.append(L("0  返回原聊天", "0  Back to chat"))
        return editor_menu.Menu(self, self.selected or self.items, tuple(labels), tuple(keys), False)

    def lines(self, split=None, menu=None, choice=-1):
        """Keep the prompts and wrapped content within their own navigator section."""
        space = editor_outline.SPACE if split else ""
        def option(i):
            return editor_menu.choice_row(menu.labels[i], choice == i)

        if self.selected:
            c = self.selected
            name = display_title(c)
            if split:
                # A bare * would also gray out the controls below the history.
                # Use the same safe heading as the live editor. Keep legacy
                # titles that contain syntax delimiters inside a comment.
                out = [editor_outline.title(name) or L("历史聊天", "Chat history")]
                if name != out[0]:
                    out.append("  /* " + name + " */")
            else:
                out = ["* " + name + "."]
            out += ["  /* " + label(c["data"], c.get("dataset_name", "")) + " */", space]
            for who, text in c["log"]:
                role = L("你", "You") if who == "我" else plain(who)
                if not split:
                    out.extend("  /* " + role + "  " + plain(line) + " */" for line in text if plain(line))
                    continue
                first = True
                for line in text:
                    if not (body := plain(line)):
                        continue
                    for part in split((role + "  " if first else "") + body):
                        out.append("  /* " + plain(part) + " */")
                        first = False
                if not first:
                    out.append(space)
            if menu:
                active = label(self.active, self.active_name) if self.active or self.active_name else L("无活动数据", "No active data")
                out.append("  " + L(f"只读预览  ·  当前 {active}", f"Read-only preview  ·  Active {active}"))
                if self.notice:
                    out.append("  " + plain(self.notice))
                if reason := self.unavailable(c):
                    out.append("  " + plain(reason))
                out.append(space)
                out.extend(option(i) for i in range(len(menu.values)))
                out.append(space)
            return out + ([] if split else [""])
        header = "/resume" + (" " + plain(self.query) if self.query else "")
        if self.page:
            header = "9  " + L("更早的", "Earlier chats")
        if split:
            out = [L("历史聊天", "Chat history")]
            if self.notice:
                out.append("  " + plain(self.notice))
            if self.query:
                out.append("  /* " + plain(self.query) + " */")
            out.append("" if self.items else space)
        else:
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
            out += [option(i - 1) if menu else f"* {i}  {display_title(c)}.",
                    f"  /* {chats.when(c['time'])}  {location}" + L(f"，{count} 句", f", {count} messages") + f"  ·  {plain(mode)} */"]
            if excerpt:
                out.append("  /* " + excerpt + " */")
            out.append("" if not split or i < len(self.rows) else space)
        if menu:
            out.extend(option(i) for i in range(len(self.rows), len(menu.values)))
            out.append(space)
        elif self.more:
            out.append(L("* 9  更早的.", "* 9  Earlier chats."))
        return out
