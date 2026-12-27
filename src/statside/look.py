"""把 SPSS 语法窗口的行号、导航栏等收起来，让它像个对话窗。

等于替用户在“编辑 → 选项 → 语法编辑器”里去掉几个勾，只写用户自己的偏好，不碰程序文件。
SPSS 启动时才读，所以要在打开 SPSS 之前写。用户自己设过的不改；undo() 只撤掉我们写的。
"""

from __future__ import annotations

import re
import winreg as w

ROOT = r"Software\JavaSoft\Prefs\com\ibm\/S/P/S/S\/Statistics"  # Java 用斜杠表示大写字母
NODE = r"\ui\options\syntax_editor"
WANT = {n: "false" for n in ("syntax_display_nav_pane", "syntax_auto_open_err_pane", "syntax_display_line_nums", "syntax_display_command_spans",
                             "display_validation_color_coding", "auto_display_autocomplete")}
# 仅供主动选择全局样式的用户。聊天里的提问与回答不依赖这些注释偏好。
WANT |= {"display_syntax_color_coding": "true", "syntax_comments_is_bold": "true", "syntax_command_is_bold": "true"}
PREVIOUS = WANT | {f"syntax_{k}_color": str(v) for k, v in {"comments": 0x1A56B8, "command": 0x7A3E9D, "subcommand": 0x0F766E, "keyword": 0xB45309, "quote": 0x2E7D32, "value": 0xB45309}.items()}
WANT |= {f"syntax_{k}_color": str(v) for k, v in {"comments": 0x0457AD, "command": 0x812181, "subcommand": 0x006451, "keyword": 0x934106, "quote": 0x326125, "value": 0x934106}.items()}
MARK = "statside"
REVISION = "statside_palette"


def _nodes(root: str) -> list[str]:
    try:
        with w.OpenKey(w.HKEY_CURRENT_USER, root) as k:
            names = [w.EnumKey(k, i) for i in range(w.QueryInfoKey(k)[0])]
    except OSError:
        return []
    return [f"{root}\\{n}{NODE}" for n in names if re.fullmatch(r"\d+(\.\d+)*", n)]


def _read(k, name: str) -> str | None:
    try:
        return w.QueryValueEx(k, name)[0]
    except OSError:
        return None


def tidy(root: str = ROOT) -> bool:
    """只由用户主动运行 --style-editor 时调用。"""
    nodes = _nodes(root)
    for node in nodes:
        with w.CreateKeyEx(w.HKEY_CURRENT_USER, node, 0, w.KEY_READ | w.KEY_WRITE) as k:
            tracked = set((_read(k, MARK) or "").split(","))
            old = WANT if _read(k, REVISION) == "2" else PREVIOUS
            mine = [n for n in WANT if _read(k, n) is None or (n in tracked and _read(k, n) == old[n])]
            for n in mine:
                w.SetValueEx(k, n, 0, w.REG_SZ, WANT[n])
            if mine:
                w.SetValueEx(k, MARK, 0, w.REG_SZ, ",".join(mine))
                w.SetValueEx(k, REVISION, 0, w.REG_SZ, "2")
    return bool(nodes)


def is_tidy(root: str = ROOT) -> bool:
    for node in _nodes(root):
        try:
            with w.OpenKey(w.HKEY_CURRENT_USER, node) as k:
                if _read(k, "syntax_display_nav_pane") == "false":
                    return True
        except OSError:
            pass
    return False


def undo(root: str = ROOT) -> None:
    for node in _nodes(root):
        try:
            with w.OpenKey(w.HKEY_CURRENT_USER, node, 0, w.KEY_READ | w.KEY_WRITE) as k:
                saved = WANT if _read(k, REVISION) == "2" else PREVIOUS
                for n in (_read(k, MARK) or "").split(","):
                    if n in saved and _read(k, n) == saved[n]:
                        w.DeleteValue(k, n)
                if _read(k, MARK) is not None:
                    w.DeleteValue(k, MARK)
                if _read(k, REVISION) is not None:
                    w.DeleteValue(k, REVISION)
        except OSError:
            pass
