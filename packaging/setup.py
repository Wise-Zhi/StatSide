"""Double-click to install without prompts or administrator privileges. The installer does not launch the app.
Run STATSIDE. in SPSS when needed.

Install files only in the application folder and Start menu. Uninstall via Windows Settings > Apps.
Leave all SPSS files untouched.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import winreg
import zipfile
from pathlib import Path

from statside.install_layout import MENU, replaceable

NAME, EXE = "AI Assistant for SPSS", "statside.exe"
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\statside"
ZH = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0xFF == 4
L = lambda zh, en: zh if ZH else en


def shortcut(at: Path, exe: Path) -> None:
    q = lambda x: "'" + str(x).replace("'", "''") + "'"
    subprocess.run(["powershell", "-NoProfile", "-Command", f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(at)});$s.TargetPath={q(exe)};$s.WorkingDirectory={q(exe.parent)};$s.Description={q(NAME)};$s.Save()"],
                   creationflags=0x08000000, check=False)


def folder(name: str) -> Path:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
        return Path(os.path.expandvars(winreg.QueryValueEx(k, name)[0]))


def on_path(home: Path) -> None:
    """Enable the statside terminal command by appending one PATH entry. Preserve the existing text exactly."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
        try:
            old, kind = winreg.QueryValueEx(k, "Path")
        except FileNotFoundError:
            old, kind = "", winreg.REG_EXPAND_SZ
        if str(home).lower() not in [x.strip().rstrip("\\").lower() for x in old.split(";")]:
            winreg.SetValueEx(k, "Path", 0, kind, f"{old.rstrip(';')};{home}".lstrip(";"))
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 2000, None)


def running(home: Path) -> None:
    """Check the target instance before upgrading to avoid interrupting analysis or file saves."""
    path = str(home / EXE).replace("'", "''")
    check = f"if (Get-Process statside -ErrorAction SilentlyContinue | Where-Object Path -eq '{path}') {{ exit 1 }}; exit 0"
    if subprocess.run(["powershell", "-NoProfile", "-Command", check], creationflags=0x08000000).returncode:
        raise OSError(L("请先关闭 AI 助手，再安装新版。", "Close the AI assistant before updating."))


def check_payload(z: zipfile.ZipFile) -> None:
    """Check the distribution layout and the exact SPSS commands before extraction."""
    required = {EXE, *("menu/" + name for name in MENU)}
    invalid = L("安装包中的启动文件不正确。", "The installer contains invalid startup files.")
    for item in z.infolist():
        path = item.filename
        if path in required:
            required.remove(path)
            if path == EXE:
                if not item.file_size:
                    raise OSError(invalid)
            elif item.file_size > 128 or z.read(item).strip() != MENU[path.split("/")[1]]:
                raise OSError(invalid)
            continue
        # The onedir builder puts all other files under _internal. Reject Windows aliases,
        # repeated menu entries and retired launchers even if nested in runtime data.
        parts = path.casefold().split("/")
        if (not path.startswith("_internal/") or "\\" in path or ":" in path
                or any(not part or part.endswith((".", " ")) for part in parts)
                or parts[-1].endswith(".spe") or parts[-1].split(".")[0] in {"open_statside", "statside_ask"}
                or "/statside/static/" in path.casefold() or path.casefold().endswith("/statside/app.py")):
            raise OSError(invalid)
    if required:
        raise OSError(L("安装包缺少程序或 SPSS 菜单。", "The installer is missing its application or SPSS menu."))


def unpack(payload: Path, home: Path, extract_only: bool) -> None:
    """Extract to a temporary directory on the same volume. Remove the old version from this upgrade only after the rename succeeds."""
    if home.is_symlink() or home.is_junction():
        raise OSError(L("不能安装到链接目录。", "The installation folder must not be a link."))
    if home.exists() and any(home.iterdir()):
        if extract_only:
            raise OSError(L("目标文件夹已有其他文件。", "The destination is not empty."))
        if not replaceable(home):
            raise OSError(L("安装目录里有其他文件，请先移出。", "Move unrelated files out of the installation folder first."))
        running(home)
    home.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".statside-setup-", dir=home.parent))
    new, old = stage / "new", stage / "previous"
    try:
        with zipfile.ZipFile(payload) as z:
            check_payload(z)
            z.extractall(new)
        if home.exists():
            home.rename(old)
        try:
            new.rename(home)
        except OSError:
            if old.exists():
                old.rename(home)
            raise
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
    except zipfile.BadZipFile as e:
        raise OSError(L("安装包损坏。", "The installer is damaged.")) from e
    finally:
        if not old.exists():  # If rollback also fails, keep previous for manual recovery.
            shutil.rmtree(stage, ignore_errors=True)


def install(home: Path, quiet: bool, spss: bool = False) -> None:
    payload = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "app.zip"
    unpack(payload, home, quiet)
    if quiet:
        return
    shortcut(folder("Programs") / f"{NAME}.lnk", home / EXE)
    on_path(home)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as k:
        for n, v in (("DisplayName", NAME), ("DisplayIcon", str(home / EXE)), ("InstallLocation", str(home)), ("Publisher", "statside"), ("UninstallString", f'"{home / EXE}" --uninstall')):
            winreg.SetValueEx(k, n, 0, winreg.REG_SZ, v)
        for n in ("NoModify", "NoRepair"):
            winreg.SetValueEx(k, n, 0, winreg.REG_DWORD, 1)
    ready = subprocess.run([str(home / EXE), "--ready"], cwd=home, creationflags=0x08000000).returncode == 0
    if spss:  # When installing from SPSS, let the calling window display messages.
        sys.exit(0 if ready else 3)
    # Skip launch and launch prompts. Users start the assistant from SPSS when needed.
    ctypes.windll.user32.MessageBoxW(None, L("已安装 StatSide。\n\n打开 SPSS，在语法窗口运行 STATSIDE.\n然后输入 1 留在语法编辑器，或输入 2 打开独立终端，按回车确认。", "StatSide installed.\n\nOpen SPSS and run STATSIDE. in a syntax window.\nEnter 1 for the Syntax Editor or 2 for a separate terminal. Press Enter.")
                                     + ("" if ready else L("\n\nSPSS 正开着的话，请重开一次。", "\n\nIf SPSS is open, restart it first.")), NAME, 0x40)


def main() -> None:
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--to" and args[1].strip() and not args[1].startswith("--"):
        to = args[1]
    elif args in ([], ["--from-spss"]):
        to = ""
    else:
        raise SystemExit(2)
    try:
        install(Path(to) if to else Path(os.environ["LOCALAPPDATA"]) / "Programs" / "statside", bool(to), "--from-spss" in sys.argv)
    except OSError as e:
        if to:
            raise
        if "--from-spss" in sys.argv:
            sys.exit(1)
        ctypes.windll.user32.MessageBoxW(None, L("没装成：", "Could not install: ") + str(e), NAME, 0x10)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
