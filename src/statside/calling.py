"""Register STATSIDE with SPSS. The AI appears only when the user runs the command in the syntax editor.

Use the official SPSS extension command mechanism and each user's extensions folder. Leave program files untouched.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import spss
from .lang import L

NAMES = ("STATSIDE.xml", "STATSIDE.py")


def shelves(root: Path | None = None) -> list[Path]:
    """Each SPSS version has its own folder. SPSS creates the parent folder on first launch."""
    root = root or Path(os.environ["LOCALAPPDATA"]) / "IBM/SPSS/Statistics"
    try:
        return [d / "extensions" for d in root.iterdir() if d.is_dir()]
    except OSError:
        return []


def put(exe: Path | None = None, root: Path | None = None, *, discover: bool = False) -> list[Path]:
    """Install on each startup to cover newly installed SPSS versions. Leave identical files untouched."""
    exe, out = exe or Path(sys.executable), []
    folders = shelves(root)
    if discover:
        # A newly installed SPSS version may lack only its per-user directory if it has never started.
        base = root or Path(os.environ["LOCALAPPDATA"]) / "IBM/SPSS/Statistics"
        for home in spss.installed():
            version = spss.version(home)
            if version and version[0] >= 24:
                folders.append(base / str(version[0]) / "extensions")
    for d in dict.fromkeys(folders):
        try:
            d.mkdir(parents=True, exist_ok=True)
            for n in NAMES:
                text = spss.WORKER.with_name(n).read_text(encoding="utf-8").replace("@EXE@", str(exe))
                if not (d / n).exists() or (d / n).read_text(encoding="utf-8") != text:
                    (d / n).write_text(text, encoding="utf-8", newline="\n")
            out.append(d / NAMES[0])
        except OSError:
            pass
    return out


def source_command(*, remove: bool, root: Path | None = None) -> list[Path]:
    """Explicitly register or unregister the command for this virtual environment. Check all versions first and modify only file pairs owned by this environment."""
    exe = Path(sys.executable).with_name("statside.exe")
    if getattr(sys, "frozen", False) or not exe.is_file():
        raise FileNotFoundError(L("请在源码目录使用 uv run --locked statside。", "Run uv run --locked statside from the source folder."))
    folders = [d for d in shelves(root) if d.parent.name.split(".")[0].isdigit()]
    if not folders:
        raise FileNotFoundError(L("请先手动打开一次 SPSS，再关闭它。", "Please open SPSS once and then close it."))
    expected = {n: spss.WORKER.with_name(n).read_text(encoding="utf-8").replace("@EXE@", str(exe)).encode("utf-8")
                for n in NAMES}
    pending = []
    for d in folders:
        pair = [d / n for n in NAMES]
        present = any(p.exists() or p.is_symlink() for p in pair)
        if (d.is_symlink() or d.is_junction() or d.parent.is_symlink() or d.parent.is_junction()
                or present and not all(p.is_file() and not p.is_symlink() and p.read_bytes() == expected[p.name] for p in pair)):
            raise FileExistsError(L("有其他版本或自定义文件，未改动。", "Existing or customized extension left unchanged. ") + str(d))
        if present == remove:
            pending.extend(pair)
    created = []
    try:
        for path in pending:
            if remove:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    created.append(path)
                    stream.write(expected[path.name])
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return pending


def remove(root: Path | None = None) -> None:
    for d in shelves(root):
        for n in NAMES:
            (d / n).unlink(missing_ok=True)


def tell_spss() -> bool:
    """Installation only registers the command without connecting to the engine. Restart any open SPSS session to load it."""
    return bool(put(discover=True)) and not spss.home()
