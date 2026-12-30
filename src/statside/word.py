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


def protected() -> DataError:
    return DataError(L("不能改写报告的结果、样本、方法或语法，以免把结论说反。请核对记录后重新生成报告。",
                       "Report results, samples, methods and syntax are protected. Check the records and regenerate the report."))


def _spacing(text: str) -> str:
    """Only horizontal spacing around comparison operators is interchangeable."""
    return re.sub(r" *([=<>]) *", r"\1", text)


def _report_layout(files: dict[str, bytes]) -> bool:
    """Keep renderer restrictions on copies. Style IDs never confer provenance or access."""
    styles = files.get("word/styles.xml", b"")
    return all(b'w:styleId="' + sid + b'"' in styles for sid in (b"ThreeLine", b"ReminderItem", b"Syntax"))


def _regions(path: Path, body: bytes):
    """Project only the renderer's editable slots out of an otherwise exact DOCX.

    Plain result paragraphs have no explicit paragraph style. Author insertions
    use an explicit Normal style so they never inherit a title or syntax style.
    Preserve all surrounding markup, table cells, ordering and multiplicity.
    """
    xml, files, order = _open(path, body)
    parts = _split(xml)
    if len(order) != len(files) or not parts or parts[0]["style"] != "Title":
        raise protected()
    fragments, notes, end, anchor = [], [], 0, None
    for index, p in enumerate(parts):
        first, last = p["at"]
        fragments.append(xml[end:first])
        style, text, raw = p["style"], p["text"], p["xml"]
        if not index or style == "Normal":
            # Accept only renderer-created text runs, never fields, hidden runs,
            # table cells or arbitrary XML disguised as editable paragraphs.
            if p["fixed"] or not text or raw != report.para(text, style):
                raise protected()
            if not index:
                fragments.append(report.para("", "Title"))
                anchor = 1
            else:
                if anchor is None:
                    raise protected()
                notes.append((anchor, text))
        else:
            # The exact original XML is required for every non-text region.
            # Re-render only plain paragraphs that round-trip without loss.
            if not style and not p["fixed"] and raw == report.para(text):
                raw = report.para(_spacing(text))
            fragments.append(raw)
            anchor = None if p["fixed"] or style == "Syntax" else index + 1 - len(notes)
        end = last
    fragments.append(xml[end:])
    files[BODY] = "".join(fragments).encode("utf-8")
    return files, parts[0]["text"], notes


def check_report(path: Path, verified: bytes, current: bytes, proposed: bytes) -> dict:
    """Check both versions against the same selected records, not just the edit list.

    Return only the editable fields needing independent review.
    """
    expected, title, _ = _regions(path, verified)
    previous, old_title, old_notes = _regions(path, current)
    candidate, new_title, new_notes = _regions(path, proposed)
    if previous != expected or candidate != expected:
        raise protected()
    # A number's presence elsewhere in the document never licenses its reuse
    # in the title or an inserted paragraph. Keep existing file-name digits.
    if (re.findall(r"\d+", title) != re.findall(r"\d+", new_title)
            or any(c.isdigit() for _, note in new_notes for c in note)):
        raise protected()
    edits = {}
    if old_title != new_title:
        edits["title"] = {"before": old_title, "after": new_title}
    if old_notes != new_notes:
        edits["author_notes"] = {"before": old_notes, "after": new_notes}
    return edits


def read(f: Path, *, body: bytes | None = None, generated: bool = False) -> list[dict]:
    """Number paragraphs so the AI can refer to them by number when requesting edits."""
    xml, files, _ = _open(f, body)
    generated = generated or _report_layout(files)
    out = []
    for i, p in enumerate(_split(xml), 1):
        if not p["text"].strip() or p["style"] == "Syntax" or p["table"]:
            continue
        item = {"n": i, "text": p["text"]}
        if p["style"]:
            item["style"] = p["style"]
        if p["fixed"] or generated and p["style"] not in {"Title", "Normal", ""}:
            item["fixed"] = True
        elif generated and not p["style"]:
            item["spacing_only"] = True
        out.append(item)
    return out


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


def prepare(f: Path, changes: list[dict], numbers: set[float], *, body: bytes | None = None,
            generated: bool = False) -> tuple[bytes, list[tuple[str, str]]]:
    """Preview the exact content to save after user approval without writing to disk."""
    from .agent import NUMBER
    xml, files, order = _open(f, body)
    generated = generated or _report_layout(files)
    parts, todo, seen = _split(xml), [], []
    known = numbers | {float(x) for p in parts for x in NUMBER.findall(p["text"].replace("−", "-"))}
    invalid = DataError(L("请指定一段要替换、删除或在其后插入文字的段落。", "Choose one paragraph to replace, delete or insert after."))
    if type(changes) is not list or not 1 <= len(changes) <= 40:
        raise invalid
    for c in changes:
        if (type(c) is not dict or set(c) - {"n", "after", "text", "delete"}
                or ("n" in c) == ("after" in c) or type(c.get("delete", False)) is not bool
                or type(c.get("text", "")) is not str or c.get("delete") and ("after" in c or "text" in c)):
            raise invalid
        n = c["n"] if "n" in c else c["after"]
        if type(n) is not int or not 1 <= n <= len(parts):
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
        if generated:
            if p["style"] == "Syntax" or c.get("after") and p["fixed"]:
                raise protected()
            if "n" in c and p["style"] != "Normal":
                if n == 1 and p["style"] == "Title":
                    if not new:
                        raise protected()
                elif p["style"] or not new or _spacing(new) != _spacing(p["text"]):
                    raise protected()
        if c.get("after"):
            paragraph = report.para(new, "Normal") if generated else _filled(
                p["xml"] if not p["fixed"] and not p["xml"].endswith("/>") else "<w:p></w:p>", new)
            todo.append((p["at"][1], p["at"][1], paragraph))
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


def _save_checked(f: Path, body: bytes, backup: Path, expected: Source, guard=None) -> None:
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
        if guard:
            guard()
        # Validate and write through one handle. A path-based replace could
        # overwrite another save between the last check and the rename.
        with open(f, "r+b", buffering=0, opener=_exclusive) as file:
            st = os.fstat(file.fileno())
            if st.st_nlink != 1 or _identity(st) != expected.identity or file.read() != original:
                raise changed()
            try:
                _rewrite(file, body)
                if guard:
                    guard()  # A cancellation during the write restores the previous bytes.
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


def save(f: Path, body: bytes, backup: Path, *, expected: Source | None = None, guard=None) -> None:
    """Back up the original first. Preserve the previous undo state if writing fails, including when the file is in use."""
    try:
        if expected is not None:
            return _save_checked(f, body, backup, expected, guard)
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
