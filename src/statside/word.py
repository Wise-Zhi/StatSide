"""Edit only the requested paragraphs in an existing Word document. Leave all other content unchanged and protect tables containing SPSS numbers."""

from __future__ import annotations

import hashlib
import io
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass
from html import unescape
from pathlib import Path

from . import report
from .data import DataError
from .lang import L

BODY = "word/document.xml"
PARA = re.compile(r"<w:p(?: [^>]*[^/>])?>.*?</w:p>|<w:p(?: [^>]*)?/>|<w:tbl>|<w:tbl [^>]*>|</w:tbl>", re.S)
STAT = re.compile(r"\bp\s*[=<>]|[=<>]\s*[−-]?\d*\.\d")


def sha(f: Path) -> str:
    return digest(f.read_bytes())


def digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def changed() -> DataError:
    return DataError(L("Word 文件已改动或移走，没有覆盖。请重新查看后再试。",
                       "The Word file changed or moved. Nothing was overwritten. Review it and try again."))


@dataclass(frozen=True)
class Source:
    path: Path
    identity: tuple[int, int, int, int]
    sha: str


def _identity(st: os.stat_result) -> tuple[int, int, int, int]:
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def snapshot(f: Path) -> tuple[Source, bytes]:
    """Use the same bytes for validation, paragraph numbering and editing."""
    try:
        if not f.is_file() or f.resolve(strict=True) != f.absolute():
            raise changed()
        identity = _identity(f.stat())
        body = f.read_bytes()
        if _identity(f.stat()) != identity:
            raise changed()
        return Source(f, identity, digest(body)), body
    except OSError:
        raise DataError(L(f"读不了 {f.name}，没有修改文件。", f"I cannot read {f.name}. The file was not changed.")) from None


def _open(f: Path, body: bytes | None = None) -> tuple[str, dict[str, bytes], list]:
    try:
        with zipfile.ZipFile(f if body is None else io.BytesIO(body)) as z:
            files, order = {n.filename: z.read(n) for n in z.infolist()}, z.infolist()
        return files[BODY].decode("utf-8"), files, order
    except (zipfile.BadZipFile, KeyError, UnicodeError):
        raise DataError(L(f"{f.name} 不是能改的 Word 文件（要 .docx）。", f"{f.name} is not a Word file I can edit (it has to be .docx).")) from None
    except OSError:
        raise DataError(L(f"读不了 {f.name}。", f"I cannot read {f.name}.")) from None


def _text(p: str) -> str:
    p = re.sub(r"<w:del .*?</w:del>|<w:instrText.*?</w:instrText>", "", p, flags=re.S)
    return unescape("".join(m[1] if m[1] is not None else "\t" for m in re.finditer(r"<w:t(?: [^>]*)?>(.*?)</w:t>|<w:tab/>", p, re.S))).replace("\xa0", " ")


def _split(xml: str) -> list[dict]:
    """Describe each body paragraph's location, text and editability."""
    out, deep = [], 0
    for m in PARA.finditer(xml):
        x = m.group()
        if x.startswith("<w:tbl"):
            deep += 1
        elif x == "</w:tbl>":
            deep -= 1
        else:
            fixed = deep > 0 or bool(re.search(r"<w:(?:drawing|pict|object|fldSimple|fldChar|sectPr|txbxContent|ins|del)\b|<m:oMath|<mc:", x))
            style = re.search(r'<w:pStyle w:val="([^"]*)"', x)
            out.append({"at": m.span(), "xml": x, "text": _text(x), "table": deep > 0, "fixed": fixed, "style": style[1] if style else ""})
    return out


def read(f: Path, *, body: bytes | None = None) -> list[dict]:
    """Number paragraphs so the AI can refer to them by number when requesting edits."""
    return [{"n": i, "text": p["text"], **({"style": p["style"]} if p["style"] else {}), **({"fixed": True} if p["fixed"] else {})}
            for i, p in enumerate(_split(_open(f, body)[0]), 1) if p["text"].strip() and p["style"] != "Syntax" and not p["table"]]


def _filled(p: str, text: str) -> str:
    """Replace paragraph text while retaining paragraph formatting and the first run's formatting."""
    head = re.match(r"(<w:p(?: [^>]*)?>)(<w:pPr>.*?</w:pPr>|<w:pPr/>)?", p, re.S)
    look = re.search(r"<w:r(?: [^>]*)?>\s*<w:rPr>(.*?)</w:rPr>", p[head.end():], re.S)
    ours = not look or not re.search(r"<w:(?:b|sz|color|u|highlight|rStyle)\b", look[1])
    body = report.runs(text) if ours else report.run(report.flat(text), re.sub(r"<w:(?:i|vertAlign)\b[^>]*/>", "", look[1]))
    if not ours:  # Both run() and the original supply font settings. Keep only one copy.
        body = re.sub(r"(<w:rPr>)<w:rFonts[^>]*/>(?=<w:rFonts)", r"\1", body)
    return head[1] + (head[2] or "") + body + "</w:p>"


def edit(f: Path, changes: list[dict], numbers: set[float], backup: Path) -> list[tuple[str, str]]:
    """Return (before, after) pairs for changed text. Apply no changes if any edit fails."""
    body, seen = prepare(f, changes, numbers)
    save(f, body, backup)
    return seen


def prepare(f: Path, changes: list[dict], numbers: set[float], *, body: bytes | None = None) -> tuple[bytes, list[tuple[str, str]]]:
    """Preview the exact content to save after user approval without writing to disk."""
    from .agent import NUMBER
    xml, files, order = _open(f, body)
    parts, todo, seen = _split(xml), [], []
    known = numbers | {float(x) for p in parts for x in NUMBER.findall(p["text"].replace("−", "-"))}
    for c in changes:
        n = c.get("n") or c.get("after")
        if not isinstance(n, int) or not 1 <= n <= len(parts):
            raise DataError(L(f"没有第 {n} 段，先用 read_word 看编号。", f"There is no paragraph {n}. Use read_word to see the numbers."))
        p, new = parts[n - 1], report.flat(c.get("text") or "")
        if p["fixed"] and not c.get("after"):
            raise DataError(L(f"第 {n} 段是表格、图或带特殊格式的内容，不能改。", f"Paragraph {n} is part of a table, a picture or special formatting and cannot be changed."))
        if c.get("after") and p["table"]:
            raise DataError(L("不能往表格里加段落，换一个位置。", "A paragraph cannot be added inside a table. Pick another place."))
        if not new and not c.get("delete"):
            raise DataError(L("没有写新的内容。要删掉一段，用 delete。", "No new text was given. To remove a paragraph, use delete."))
        strange = {float(x) for x in NUMBER.findall(new.replace("−", "-"))} - known
        if {x for x in strange if not (x == int(x) and x <= 10)}:
            raise DataError(L(f"数字 {'、'.join(f'{x:g}' for x in sorted(strange))} 不是 SPSS 算的，文件里和用户的话里也没有，不能写进去。", f"The number(s) {', '.join(f'{x:g}' for x in sorted(strange))} did not come from SPSS, the file or the user, so they cannot be written."))
        if not c.get("after") and new and STAT.search(p["text"]):
            no = lambda x: bool(re.search(r"不显著|没有显著|未达到?显著|\bnot (?:statistically )?significant|\bdid not (?:differ )?significantly|non-?significant", x, re.I))
            if no(p["text"]) != no(new) and re.search(r"显著|significant", new, re.I):
                raise DataError(L("这样改会把显著和不显著说反，不能改。", "This change would reverse whether the result is significant, so it is not allowed."))
        if c.get("after"):
            todo.append((p["at"][1], p["at"][1], _filled(p["xml"] if not p["fixed"] and not p["xml"].endswith("/>") else "<w:p></w:p>", new)))
            seen.append(("", new))
        elif c.get("delete"):
            todo.append((*p["at"], ""))
            seen.append((p["text"], ""))
        else:
            todo.append((*p["at"], _filled(p["xml"], new)))
            seen.append((p["text"], new))
    if len({t[:2] for t in todo if t[0] != t[1]}) < sum(t[0] != t[1] for t in todo):
        raise DataError(L("同一段改了两次，合成一次。", "The same paragraph is changed twice. Combine the changes."))
    for a, b, new in sorted(todo, key=lambda t: t[:2], reverse=True):
        xml = xml[:a] + new + xml[b:]
    files[BODY], buf = xml.encode("utf-8"), io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i in order:
            z.writestr(i.filename, files[i.filename])
    return buf.getvalue(), seen


def _replace(f: Path, body: bytes) -> None:
    """Finish writing in the same directory before renaming so a partial write cannot truncate the original."""
    tmp = tempfile.NamedTemporaryFile(dir=f.parent, prefix=".statside-", delete=False)
    path = Path(tmp.name)
    try:
        with tmp:
            tmp.write(body)
        path.replace(f)
    finally:
        path.unlink(missing_ok=True)


def _exclusive(path: str, flags: int) -> int:
    """Open an existing document without truncating it or sharing it with writers."""
    if os.name != "nt":
        import fcntl
        fd = os.open(path, flags)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            os.close(fd)
            raise

    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    # GENERIC_READ | GENERIC_WRITE, no sharing (including rename), OPEN_EXISTING.
    handle = create(path, 0xC0000000, 0, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise


def _rewrite(file, body: bytes) -> None:
    file.seek(0)
    if file.write(body) != len(body):
        raise OSError("Incomplete document write")
    file.truncate()
    file.flush()
    os.fsync(file.fileno())


def _save_checked(f: Path, body: bytes, backup: Path, expected: Source) -> None:
    current, original = snapshot(f)
    if current != expected:
        raise changed()
    backup.mkdir(parents=True, exist_ok=True)
    old = kept(f, backup)
    # Keep the previous undo file intact until the document has been written.
    tmp = tempfile.NamedTemporaryFile(dir=backup, prefix="recovery-", suffix=".docx", delete=False)
    recovery = Path(tmp.name)
    keep = False
    try:
        with tmp:
            tmp.write(original)
            tmp.flush()
            os.fsync(tmp.fileno())
        # Validate and write through one handle. A path-based replace could
        # overwrite another save between the last check and the rename.
        with open(f, "r+b", buffering=0, opener=_exclusive) as file:
            st = os.fstat(file.fileno())
            if st.st_nlink != 1 or _identity(st) != expected.identity or file.read() != original:
                raise changed()
            try:
                _rewrite(file, body)
                recovery.replace(old)
            except BaseException:
                # Ctrl+C may arrive between the write and the backup rename.
                # Retain the recovery copy even if restoration is interrupted.
                keep = True
                try:
                    _rewrite(file, original)
                except OSError:
                    raise DataError(L(f"写入失败，未能自动恢复 Word 文件。原文备份保存在 {recovery}。",
                                      f"The Word file could not be saved or restored automatically. The original is backed up at {recovery}.")) from None
                keep = False
                raise
    finally:
        if not keep:
            recovery.unlink(missing_ok=True)


def save(f: Path, body: bytes, backup: Path, *, expected: Source | None = None) -> None:
    """Back up the original first. Preserve the previous undo state if writing fails, including when the file is in use."""
    try:
        if expected is not None:
            return _save_checked(f, body, backup, expected)
        if not f.exists():
            return _replace(f, body)
        backup.mkdir(parents=True, exist_ok=True)
        old = kept(f, backup)
        previous = old.read_bytes() if old.exists() else None
        _replace(old, f.read_bytes())
        try:
            _replace(f, body)
        except OSError:
            if previous is None:
                old.unlink(missing_ok=True)
            else:
                _replace(old, previous)
            raise
    except OSError:
        raise DataError(L(f"{f.name} 改不了，多半是在 Word 里开着。关掉它再说一次。", f"I cannot change {f.name}. It is probably open in Word. Close it and ask again.")) from None


def kept(f: Path, backup: Path) -> Path:
    return backup / (hashlib.sha256(str(f.resolve()).lower().encode()).hexdigest()[:16] + ".docx")


def restore(f: Path, backup: Path) -> bool:
    """Restore the previous version. Undo again to restore the edits."""
    old = kept(f, backup)
    if not old.exists():
        return False
    body = old.read_bytes()
    save(f, body, backup)
    return True
