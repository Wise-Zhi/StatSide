"""升级与卸载共用的安装目录检查。此模块只依赖标准库。"""
from pathlib import Path

MENU = {"StatSide.sps": b"STATSIDE.", "Editor.sps": b"STATSIDE EDITOR.", "Terminal.sps": b"STATSIDE TERMINAL."}


def replaceable(home: Path) -> bool:
    """遇到额外文件、已编辑的菜单脚本或重定向目录，留给用户先备份。"""
    try:
        if home.is_symlink() or home.is_junction():
            return False
        if not (home / "statside.exe").is_file() or not (home / "_internal").is_dir():
            return False
        for item in home.iterdir():
            if item.is_symlink() or item.is_junction():
                return False
            if item.name in {"statside.exe", "_internal"}:
                continue
            if item.name != "menu" or not item.is_dir():
                return False
            for script in item.iterdir():
                if (script.name not in MENU or not script.is_file() or script.is_symlink()
                        or script.stat().st_size > 128 or script.read_bytes().strip() != MENU[script.name]):
                    return False
        return True
    except OSError:
        return False
