"""Find local data files by path, folder name, or filename. With no criteria, list recent files.

Check only names and modification times. Never open files or access the network.
"""

from __future__ import annotations

import ctypes
import os
import queue
import re
import subprocess
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .lang import L, live

EXT = {".sav", ".zsav", ".xlsx", ".csv"}
SKIP = {"windows", "program files", "program files (x86)", "programdata", "appdata", "node_modules", "__pycache__",
        "site-packages", "venv", "$recycle.bin", "system volume information"}
CHAT = {"wechat files": "微信", "xwechat_files": "微信", "tencent files": "QQ", "wxwork": "企业微信"}
DRIVE = re.compile(r"(?<![A-Za-z])[A-Za-z]\s*[:：]\s*[\\/、￥]|\\\\[^\\\s]|%\w+%[\\/]|~[\\/]")
# Trailing prose after a name, such as a request to analyze data in the named folder.
TALK = re.compile(r"[\s，。,.!！?？;；、”’\"')）]*(?:$|(?:这个|那个)?(?:里|下|中|内|的|这|那|文件夹|目录|文件|数据|帮|请|麻烦|分析|打开|看|跑|算|有|吗|吧|谢谢)[^\\/]*$|(?<=[\s,.;])(?:and|please|files?|folder|then|for|to|is|has|in|can|could|analy[sz]e|help|thanks)\b[^\\/]*$)")


def norm(s: str) -> str:
    """Normalize names for comparison by ignoring case, character width, spaces, and invisible characters copied with Windows paths."""
    s = unicodedata.normalize("NFKC", s).casefold()
    return "".join(c for c in s if not c.isspace() and unicodedata.category(c) != "Cf")


def usable(name: str) -> bool:
    return Path(name).suffix.lower() in EXT and not name.startswith(("~$", "."))


# ---------- Path supplied ----------

@dataclass
class Found:
    files: list[Path] = field(default_factory=list)
    folder: Path | None = None  # Last folder reached
    missing: str = ""           # Portion of the path missing from folder
    other: Path | None = None   # The file exists but is not a data file.
    done: bool = True           # False if the search timed out before completion.


def _step(folder: Path, part: str, last: bool) -> list[Path]:
    """Look for an entry named part in the folder. Try an exact match before relaxing the criteria."""
    try:
        names = os.listdir(folder)
    except OSError:  # Directory listing may be denied even when a known name is accessible.
        return [folder / part] if (folder / part).exists() else []
    want = norm(part)
    same = [n for n in names if n == part] or [n for n in names if norm(n) == want]
    if same or not last:
        return [folder / n for n in same[:1]]
    stem = [n for n in names if usable(n) and norm(Path(n).stem) == want]  # The user omitted .xlsx.
    if stem:
        return [folder / n for n in stem]
    # If prose follows the name, take the longest matching name.
    text = "".join(c for c in unicodedata.normalize("NFKC", part).casefold() if unicodedata.category(c) != "Cf")
    best: dict[int, list[Path]] = {}
    for n in names:
        for x in {n, Path(n).stem} if usable(n) else {n}:
            m = re.match(r"\s*".join(map(re.escape, norm(x))), text)
            if m and m.end() and TALK.match(text[m.end():]):
                best.setdefault(len(norm(x)), []).append(folder / n)
    return best[max(best)] if best else []


def has_path(text: str) -> bool:
    return bool(DRIVE.search(text) or re.search(r"file:///", text, re.I))


def by_path(text: str) -> Found:
    """Accept quoted paths, paths embedded in prose, drive prefixes typed with a Chinese input method, and omitted extensions."""
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    if re.search(r"file:///", text, re.I):
        from urllib.parse import unquote
        text = unquote(re.split(r"file:///", text, flags=re.I)[1])
    m = DRIVE.search(text)
    raw = text[m.start():] if m else text
    before = text[m.start() - 1] if m and m.start() else ""
    if before in "\"“'‘「《" and before:  # If the path is quoted, use only the text inside the quotes.
        raw = re.split("[\"”'’」》“‘]", raw)[0]
    raw = os.path.expandvars(os.path.expanduser(raw.strip()))
    tries = [raw]
    if re.search(r"[、￥]", raw):  # A Chinese input method may produce an enumeration comma for the backslash key.
        tries.append(re.sub(r"[、￥]", r"\\", raw))
    best = Found()
    for x in tries:
        got = _walk(x)
        if got.files or got.other or (got.folder and not got.missing):
            return got
        if len(got.folder.parts if got.folder else ()) >= len(best.folder.parts if best.folder else ()):
            best = got
    return best


def _walk(raw: str) -> Found:
    raw = raw.replace("/", "\\")
    if raw.startswith("\\\\"):
        parts = [p for p in raw.split("\\") if p.strip()]
        here, parts = Path("\\\\" + "\\".join(parts[:2]) + "\\"), parts[2:]
    else:
        m = re.match(r"([A-Za-z])\s*[:：]\s*\\?", raw)
        if not m:
            return Found(missing=raw)
        here, parts = Path(m[1].upper() + ":\\"), [p for p in raw[m.end():].split("\\") if p.strip()]
    if not here.exists():
        return Found(missing=str(here))
    for i, p in enumerate(parts):
        got = _step(here, p.strip(), i == len(parts) - 1)
        if not got:
            return Found(folder=here, missing=p.strip())
        files = [x for x in got if x.is_file()]
        if files:
            data = [x for x in files if usable(x.name)]
            return Found(files=data, folder=here) if data else Found(folder=here, other=files[0])
        here = got[0]
    return Found(files=inside(here), folder=here)


def inside(folder: Path, depth: int = 3) -> list[Path]:
    """List data files newest first. Search deeper only if the outer level has no matches."""
    level = [str(folder)]
    for _ in range(depth + 1):
        files, deeper = [], []
        for d in level[:2000]:
            a, b = _list(d)
            files += a
            deeper += b
        if files:
            return newest(files)
        level = deeper
    return []


def _list(folder: str) -> tuple[list[Path], list[str]]:
    files, dirs = [], []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.is_dir(follow_symlinks=False):
                    if e.name.lower() not in SKIP and e.name[0] not in ".$" and not e.is_junction():
                        dirs.append(e.path)
                elif usable(e.name):
                    files.append(Path(e.path))
    except OSError:
        pass
    return files, dirs


def _age(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0


def newest(files) -> list[Path]:
    """List newest first. Include both .xlsx and .sav files with the same stem so the user can choose."""
    return sorted(set(files), key=_age, reverse=True)


# ---------- Common locations ----------

def _known(guid: str, fallback: str) -> Path:
    """Ask Windows for Desktop and Downloads locations because they may have moved to another drive or OneDrive."""
    p = ctypes.c_wchar_p()
    b = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(b), 0, None, ctypes.byref(p)) == 0 and p.value:
        return Path(p.value)
    return Path.home() / fallback


# Use Chinese names internally and localize them for display.
live(globals(), SAY=lambda: {"桌面": L("桌面", "Desktop"), "下载": L("下载", "Downloads"), "文档": L("文档", "Documents"),
       "微信": L("微信", "WeChat"), "企业微信": L("企业微信", "WeCom")})


def places() -> dict[str, Path]:
    return {"桌面": _known("B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "Desktop"),
            "下载": _known("374DE290-123F-4565-9164-39C4925E467B", "Downloads"),
            "文档": _known("FDD39AD0-238F-46AF-ADB4-6C85480369C7", "Documents")}


def _chats(documents: Path) -> list[Path]:
    """Locate folders where WeChat and QQ store received files."""
    out = []
    for pattern in ("WeChat Files/*/FileStorage/File", "xwechat_files/*/msg/file", "WXWork/*/Cache/File", "Tencent Files/*/FileRecv"):
        try:
            out += [p for p in documents.glob(pattern) if p.is_dir()]
        except OSError:
            pass
    return out


def nearby(at: dict[str, Path], depth: int = 3, limit: float = 6) -> list[Path]:
    """Search three levels below Desktop, Downloads, and Documents, plus files received via WeChat and QQ."""
    end, files = time.monotonic() + limit, []
    chats = _chats(at["文档"]) if "文档" in at else []
    for root in [*at.values(), *chats]:
        level = [str(root)]
        for _ in range(depth + 1):
            deeper = []
            for d in level:
                if time.monotonic() > end:
                    return files
                a, b = _list(d)
                files += a
                deeper += [x for x in b if os.path.basename(x).lower() not in CHAT]
            level = deeper
    return files


def recent(n: int = 6) -> list[Path]:
    return newest(nearby(places()))[:n]


def where(p: Path) -> str:
    """Describe the file location in terms the user will recognize."""
    for part in p.parts:
        if part.lower() in CHAT:
            return SAY.get(CHAT[part.lower()], CHAT[part.lower()])
    for name, root in places().items():
        if p.parent == root:
            return SAY[name]
        if root in p.parents:
            return f"{SAY[name]}\\{p.parent.name}"
    return str(p.parent) if len(p.parent.parts) < 3 else f"{p.drive}\\…\\{p.parent.name}"


def when(p: Path) -> str:
    t = _age(p)
    days = (time.mktime(time.localtime()[:3] + (0,) * 5 + (-1,)) - t) / 86400
    return L("今天", "today") if days <= 0 else L("昨天", "yesterday") if days <= 1 else L(f"{int(days) + 1} 天前", f"{int(days) + 1} days ago") if days < 30 else time.strftime("%Y-%m-%d", time.localtime(t))


# ---------- Name supplied ----------

INDEX = """[Console]::OutputEncoding=[Text.Encoding]::UTF8
$c=New-Object System.Data.OleDb.OleDbConnection "Provider=Search.CollatorDSO;Extended Properties='Application=Windows'"
$c.Open();$m=$c.CreateCommand()
$m.CommandText="SELECT System.ItemPathDisplay FROM SystemIndex WHERE scope='file:' AND (System.FileExtension='.sav' OR System.FileExtension='.zsav' OR System.FileExtension='.xlsx' OR System.FileExtension='.csv')"
$r=$m.ExecuteReader();while($r.Read()){$r.GetValue(0)}"""


def indexed(timeout: float = 12) -> list[Path]:
    """Query the Windows search index in about a second. Return no matches if indexing is disabled or the item is unindexed."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", INDEX], capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError):
        return []
    out = [Path(x) for x in r.stdout.decode("utf-8", "ignore").splitlines() if x.strip()]
    return [p for p in out if usable(p.name) and not any(x.lower() in SKIP or x[0] in ".$" for x in p.parts[1:-1])]


def drives() -> list[str]:
    """List local disks and USB drives. Skip fixed FAT32 drives because cloud mounts can appear this way and take too long to scan."""
    k, out = ctypes.windll.kernel32, []
    for c in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        kind, fs, name = k.GetDriveTypeW(f"{c}:\\"), ctypes.create_unicode_buffer(32), ctypes.create_unicode_buffer(99)
        if kind in (2, 3) and k.GetVolumeInformationW(f"{c}:\\", name, 99, None, None, None, fs, 32):
            if kind == 2 or fs.value in {"NTFS", "ReFS", "exFAT"}:
                out.append(f"{c}:\\")
    return out


def whole(roots: list[str], name: str = "", limit: float = 40, threads: int = 6) -> tuple[list[Path], list[Path], bool]:
    """Scan drives breadth first. Return data files, folders matching name exactly, and whether the scan finished."""
    folders: list[Path] = []
    todo, files, end = queue.PriorityQueue(), [], time.monotonic() + limit
    for r in roots:
        todo.put((0, r))

    def go():
        while time.monotonic() < end:
            deep, d = todo.get()
            if not d:
                return
            a, b = _list(d)
            files.extend(a)
            for x in b:
                if name and norm(os.path.basename(x)) == name:
                    folders.append(Path(x))
                todo.put((deep + 1, x))
            todo.task_done()

    team = [threading.Thread(target=go, daemon=True) for _ in range(threads)]
    for t in team:
        t.start()
    while todo.unfinished_tasks and time.monotonic() < end:
        time.sleep(0.05)
    done = not todo.unfinished_tasks
    for _ in team:
        todo.put((10 ** 9, ""))
    for t in team:
        t.join(2)
    return files, folders, done


WORDS = re.compile(r"帮我|请|麻烦|打开|导入|找一下|找到|找|换成|换|我的|数据是|数据在|在|放在|文件夹|目录|里面|里|下面|文件|这个|那个|叫做|叫|名字|名为|的|分析|一下|数据集|数据|[，。,!！?？;；\s“”\"'‘’《》「」\\/]+")
PLACE = re.compile(r"(?:我的)?(桌面|下载|文档|微信|QQ|qq)(?:上|里)?|([A-Za-z])\s*盘(?:上|里)?")
HEAD = re.compile(r"^(?:(?:帮我|请|麻烦|你|再)*(?:打开|导入|找一下|找到|找找|找|换成|换|分析|用|搜索|搜)(?:一下)?|(?:我的)?(?:数据|文件|问卷)?(?:放)?在|(?:文件夹|文件)(?:名字?)?(?:叫做?|是))\s*")
TAIL = re.compile(r"(?:(?:这个|那个)?(?:文件夹|目录)(?:里面|里|下面|中)?|里面|里|下面)?(?:的(?:那个|这个)?(?:文件|数据|问卷)|(?<=里)的|(?<=面)的|(?<=夹)的)?(?:吧|吗|呢|谢谢)?[。！？.!?\s]*$")


# English examples include "my data is in the Thesis folder" and "open survey.xlsx on my desktop".
EN_PLACE = re.compile(r"\b(?:on|in|from)\s+(?:my\s+|the\s+)?(desktop|downloads?|documents?|wechat|qq)\b(?:\s+folder)?|\b(?:on\s+)?(?:the\s+)?([A-Z])\s*:?\s+drive\b", re.I)
EN_HEAD = re.compile(r"^(?:please|can you|could you|help me|open|import|load|find|search for|look for|switch to|analy[sz]e|the|my|files?|folder|directory|dataset|data(?=\s+(?:is|are|in|from|file))|is|are|named|called|in|from)\s+", re.I)
EN_TAIL = re.compile(r"(?:\s+(?:folder|directory|file|dataset|please|for me|thanks))+[.!?\s]*$", re.I)
EN_WORDS = re.compile(r"\b(?:please|can|could|you|help|me|open|import|load|find|search|look|for|switch|to|the|my|data|dataset|files?|folder|directory|in|on|from|named|called|is|are|it|at|analy[sz]e|and|of|an?|this|that)\b", re.I)
EN_AT = {"desktop": "桌面", "download": "下载", "downloads": "下载", "document": "文档", "documents": "文档", "wechat": "微信", "qq": "QQ"}


def words(text: str) -> tuple[str, list[str], list[str]]:
    """Extract the full name, name fragments, and locations mentioned in the request."""
    spots = [a or f"{b.upper()}:\\" for a, b in PLACE.findall(text)]
    spots += [EN_AT.get(a.lower()) or f"{b.upper()}:\\" for a, b in EN_PLACE.findall(text)]
    rest = EN_PLACE.sub(" ", PLACE.sub(" ", text)) if spots else text
    full = rest.strip().strip("“”\"'‘’《》「」")
    for _ in range(3):
        full = HEAD.sub("", full).strip()
    for _ in range(8):
        full = EN_HEAD.sub("", full).strip()
    full = re.sub(r"^的", "", TAIL.sub("", EN_TAIL.sub("", full), count=1).strip().strip("“”\"'‘’《》「」"))
    bits = [norm(x) for x in WORDS.split(EN_WORDS.sub(" ", rest)) if x.strip()]
    return norm(full), [b for b in bits if b], spots


def rank(files, full: str, bits: list[str], spots: list[str], at: dict[str, Path]) -> list[Path]:
    """Rank matches by name similarity. Include all data files inside matching folders."""
    got: dict[int, list[Path]] = {}
    for f in files:
        if spots and not all(_in(f, s, at) for s in spots):
            continue
        parts = [norm(x) for x in f.parts[1:-1]]
        own = [norm(f.name), norm(f.stem)]
        if not full and not bits:
            level = 0 if spots else None
        elif full in own or full in parts:
            level = 0
        elif full and any(full in x for x in [own[0], *parts]):
            level = 1
        elif bits and all(any(b in x for x in [own[0], *parts]) for b in bits):
            level = 2
        else:
            level = None
        if level is not None:
            got.setdefault(level, []).append(f)
    return newest(got[min(got)]) if got else []


def _in(f: Path, spot: str, at: dict[str, Path]) -> bool:
    if spot in ("微信", "QQ", "qq"):
        return any(CHAT.get(p.lower(), "").upper() == spot.upper() for p in f.parts)
    if spot.endswith(":\\"):
        return f.drive.upper() == spot[:2]
    return at[spot] in f.parents


def by_name(text: str, wide: bool = False) -> Found:
    """Try common locations and the Windows index before scanning drives. If wide is set, the user rejected earlier matches, so scan drives directly."""
    full, bits, spots = words(text)
    if not full and not spots:
        return Found()
    at = places()
    if not wide:
        hit = rank([*nearby(at), *indexed()], full, bits, spots, at)
        hit = [f for f in hit if f.exists()]  # The index may still list deleted files.
        if hit or not full:
            return Found(files=hit)
    files, folders, done = whole(drives(), full)
    hit = rank(files, full, bits, spots, at)
    return Found(files=hit, folder=folders[0] if folders and not hit else None, done=done)
