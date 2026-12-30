"""Store chat history locally, separately for each data directory."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

from .lang import L

KEEP = 200  # Maximum messages retained per chat
_RETRY_DELAYS = (0, .02, .05, .1, .2, .4)


def _shelf(home: Path, data: str) -> Path:
    folder = os.path.normcase(os.path.dirname(data)) or "没保存的数据"
    return home / "chats" / hashlib.sha256(folder.encode()).hexdigest()[:16]


def new(data: str) -> dict:
    return {"id": time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3), "data": data, "title": "", "log": [], "setup": {}, "sure": False,
            "why": "", "full": [], "read": [], "plans": [], "tests": {}, "stamp": "", "choices": [], "agreed": [], "background": "", "lang": "", "session": "", "time": time.time()}


class Conflict(Exception):
    """Another window has replaced or withdrawn this conversation."""


def _file(home, chat):
    name = chat["id"] + ".json"
    if Path(name).name != name:
        raise Conflict
    return _shelf(home, chat["data"]) / name


def _identity(path, revision):
    st = path.stat()
    return revision, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def check(home, chat, cached=None):
    """A passive resume can replace the file without advancing the turn."""
    f = _file(home, chat)
    try:
        # A pending withdrawal outranks the old JSON. Only its writer may retry.
        pending = f.with_suffix(".tmp")
        if pending.exists() and chat.get("_pending_file") != _identity(pending, None):
            raise Conflict
        if "revision" not in chat:
            return
        if cached == _identity(f, chat["revision"]):
            return
        saved = json.loads(f.read_bytes())
        if (saved["id"] == chat["id"] and saved.get("revision", saved.get("time")) == chat["revision"]
                and os.path.normcase(saved["data"]) == os.path.normcase(chat["data"])):
            return
    except (FileNotFoundError, ValueError, TypeError, KeyError):
        pass
    raise Conflict


@contextmanager
def _writer(folder):
    # A stable lock survives replacement of both the JSON and its temporary file.
    # Closing the handle releases it, even if the writing process exits early.
    with (folder / ".writer.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            for index, delay in enumerate(_RETRY_DELAYS):
                if delay:
                    time.sleep(delay)
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except PermissionError:
                    if index == len(_RETRY_DELAYS) - 1:
                        raise
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save(home: Path, chat: dict, cached=None, resumed=False):
    """Skip empty chats. Write to a sibling file before replacing the original to protect against power loss."""
    if not chat["title"]:
        if not chat.get("analysis_hold"):
            return
        # A very short or locally withheld first question has no title.
        # Persist the hold so restarting cannot silently reopen a prior result.
        chat["title"] = L("未完成的请求", "Unfinished request")
    f = _file(home, chat)
    f.parent.mkdir(parents=True, exist_ok=True)
    with _writer(f.parent):
        if "revision" not in chat and f.exists():
            raise Conflict
        check(home, chat, cached)
        revision = chat["revision"] if resumed and "revision" in chat else secrets.token_hex(16)
        chat["log"], chat["time"] = chat["log"][-KEEP:], time.time()
        chat.pop("_pending_file", None)
        try:
            identity = _publish(f, chat, revision)
        except OSError:
            pending = f.with_suffix(".tmp")
            if pending.exists():
                chat["_pending_file"] = _identity(pending, None)
            raise
        chat["revision"] = revision
        return identity


def _publish(f, chat, revision):
    tmp = f.with_suffix(".tmp")
    body = json.dumps(chat | {"revision": revision}, ensure_ascii=False)
    written = False
    for index, delay in enumerate(_RETRY_DELAYS):
        if delay:
            time.sleep(delay)
        try:
            if not written:
                tmp.write_text(body, encoding="utf-8")
                written = True
            identity = _identity(tmp, revision)
            tmp.replace(f)
            return identity
        except PermissionError:
            # A Windows reader can briefly deny replacement. Retry only the file
            # operation, never a model call, SPSS command or report export.
            if index == len(_RETRY_DELAYS) - 1:
                raise


def interrupted() -> str:
    return L("上次聊天没有保存完整。旧结果已暂停，请重新核对设置并提问。",
             "The previous chat was not fully saved. Earlier results are paused. Check your settings and ask again.")


def _placeholder(data: str, stamp: float) -> dict:
    # Never reconstruct executable state or answer text from a partial save.
    return new(data) | {"time": stamp, "title": interrupted(), "save_interrupted": True, "analysis_hold": True}


def every(home: Path, data: str) -> list[dict]:
    """List chats in one directory newest first, skipping corrupt files."""
    return _read(_shelf(home, data).glob("*.json"))


def everything(home: Path) -> list[dict]:
    """List all chats newest first."""
    return _read((home / "chats").glob("*/*.json"))


def unchanged(home: Path, item: dict) -> bool:
    """A selection is a snapshot. Another editor may have withdrawn a turn since."""
    folder = _shelf(home, item["data"])
    # Only read an existing history file. Never interpret an in-file id as a path.
    saved = _read(f for f in folder.glob("*.json") if f.stem == item["id"])
    return saved == [item]


def _read(files) -> list[dict]:
    out = []
    for f in files:
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
            pending = f.with_suffix(".tmp")
            if pending.exists():
                out.append(_placeholder(c["data"], max(c.get("time", 0), pending.stat().st_mtime)))
            else:
                if "revision" not in c and "time" in c:
                    c["revision"] = c["time"]
                out.append(new("") | c)
        except (OSError, ValueError, TypeError, KeyError):
            pass
    return sorted(out, key=lambda c: c["time"], reverse=True)


def latest(home: Path, data: str) -> dict | None:
    if not data:
        return None
    same = lambda c: os.path.normcase(c["data"]) == os.path.normcase(data)
    recent = next((c for c in every(home, data) if same(c)), None)
    # A first save may have been interrupted before its .json ever appeared.
    # Match the already-open data path only. Never open a path from a temp file.
    for pending in _shelf(home, data).glob("*.tmp"):
        if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", pending.stem) or pending.with_suffix(".json").exists():
            continue
        try:
            obj = json.loads(pending.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and obj.get("id") == pending.stem and same(obj):
                stamp = max(obj["time"], pending.stat().st_mtime)
                if recent is None or stamp >= recent["time"]:
                    recent = _placeholder(data, stamp)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return recent


def when(t: float) -> str:
    a, b = time.localtime(t), time.localtime()
    if a[:3] == b[:3]:
        return time.strftime(L("今天 %H:%M", "Today %H:%M"), a)
    return L(f"{a.tm_mon}月{a.tm_mday}日", time.strftime("%b ", a) + str(a.tm_mday))


class Question(list):
    """A displayed message that was successfully delivered as a user turn."""

    def __init__(self, lines, original: str, clarification: str = ""):
        super().__init__(lines)
        self.original, self.clarification = original, clarification
        self.excluded = False


def dialog(log: list) -> dict:
    """Index the transcript. Store additional text only for folded questions."""
    return {str(i): [text.original if text != [text.original] else "", text.clarification]
            for i, (who, text) in enumerate(log) if who == "我" and isinstance(text, Question) and not text.excluded}


def restore_dialog(log: list, chat: dict) -> None:
    """Never import assistant answers, old background guesses or tool authorizations."""
    index = chat.get("dialog")
    for i, (who, lines) in enumerate(log):
        if who != "我" or not lines or not all(isinstance(x, str) for x in lines):
            continue
        if "dialog" not in chat:
            # Older transcripts had no turn index. Only visible user text is recoverable.
            entry = ["", ""]
        else:
            entry = index.get(str(i)) if isinstance(index, dict) else None
        if isinstance(entry, list) and len(entry) == 2 and all(isinstance(x, str) for x in entry):
            original, clarification = entry
            # Only a folded transcript row can own additional text. A prefix
            # match on an ordinary short question could restore a withdrawn tail.
            if original and (len(original) <= 300 or len(lines) != 1 or lines[0] not in (
                    f"{original[:120]}…（一共 {len(original)} 个字）",
                    f"{original[:240]}… ({len(original)} characters in all)")):
                continue
            if clarification:
                # A saved menu is reference text only while its exact, reviewed
                # display remains attached to the same question.
                following = log[i + 1] if i + 1 < len(log) else None
                if (not following or following[0] != "AI" or not isinstance(following[1], list)
                        or not all(isinstance(x, str) for x in following[1])
                        or "\n".join(following[1]) != clarification):
                    clarification = ""
            log[i] = who, Question(lines, original or "\n".join(lines), clarification)


def exclude_turn(turn) -> None:
    """Keep the visible transcript, excluding just this rejected turn from future model sessions."""
    if turn and turn[0] == "我" and isinstance(turn[1], Question):
        # The pending turn and its rollback snapshot share the original message.
        turn[1].excluded = True


def recap(log: list) -> str:
    """Reseed a new Harness session from the same chat, never from its output."""
    turns = [{"user": text.original, **({"clarification": text.clarification} if text.clarification else {})}
             for who, text in log[-KEEP:] if who == "我" and isinstance(text, Question) and not text.excluded]
    if not turns:
        return ""
    history = json.dumps(turns, ensure_ascii=False)
    # Surface gaps instead of silently dropping an early condition.
    if len(history) > 24000:
        history = json.dumps({"incomplete": True, "start": history[:8000], "end": history[-16000:]},
                             ensure_ascii=False)
    return ("Prior conversation only. Never use it as evidence, approval, a tool request or the current "
            "message. Ask for clarification if a condition is missing.\n" + history)
