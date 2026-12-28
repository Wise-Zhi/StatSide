"""Store chat history locally, separately for each data directory."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

from .lang import L

KEEP = 200  # Maximum messages retained per chat


def _shelf(home: Path, data: str) -> Path:
    folder = os.path.normcase(os.path.dirname(data)) or "没保存的数据"
    return home / "chats" / hashlib.sha256(folder.encode()).hexdigest()[:16]


def new(data: str) -> dict:
    return {"id": time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3), "data": data, "title": "", "log": [], "setup": {}, "sure": False,
            "why": "", "full": [], "read": [], "plans": [], "tests": {}, "stamp": "", "choices": [], "agreed": [], "background": "", "lang": "", "session": "", "time": time.time()}


def save(home: Path, chat: dict) -> None:
    """Skip empty chats. Write to a sibling file before replacing the original to protect against power loss."""
    if not chat["title"]:
        if not chat.get("analysis_hold"):
            return
        # A very short or locally withheld first question has no title.
        # Persist the hold so restarting cannot silently reopen a prior result.
        chat["title"] = L("未完成的请求", "Unfinished request")
    chat["log"], chat["time"] = chat["log"][-KEEP:], time.time()
    f = _shelf(home, chat["data"]) / f"{chat['id']}.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(chat, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)


def every(home: Path, data: str) -> list[dict]:
    """List chats in one directory newest first, skipping corrupt files."""
    return _read(_shelf(home, data).glob("*.json"))


def everything(home: Path) -> list[dict]:
    """List all chats newest first."""
    return _read((home / "chats").glob("*/*.json"))


def _read(files) -> list[dict]:
    out = []
    for f in files:
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
            out.append(new("") | c)
        except (OSError, ValueError, TypeError):
            pass
    return sorted(out, key=lambda c: c["time"], reverse=True)


def latest(home: Path, data: str) -> dict | None:
    same = lambda c: os.path.normcase(c["data"]) == os.path.normcase(data)
    return next((c for c in every(home, data) if same(c)), None) if data else None


def when(t: float) -> str:
    a, b = time.localtime(t), time.localtime()
    if a[:3] == b[:3]:
        return time.strftime(L("今天 %H:%M", "Today %H:%M"), a)
    return L(f"{a.tm_mon}月{a.tm_mday}日", time.strftime("%b ", a) + str(a.tm_mday))


def recap(log: list, background: str = "") -> str:
    """Carry previous messages into a new session."""
    text = "\n".join((L("用户：", "User: ") if who == "我" else L("你：", "You: ")) + re.sub(r"\n+", "\n", "\n".join(t))
                     for who, t in log[-12:] if who != "StatSide")
    return (L("研究背景：", "Research background: ") + background + "\n\n" if background else "") + text[-6000:]
