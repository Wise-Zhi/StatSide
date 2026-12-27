"""Hide line numbers, the navigation pane and similar controls in the SPSS syntax window for a chat layout.

This clears several checkboxes under Edit > Options > Syntax Editor in user preferences only. Program files are untouched.
Write before starting SPSS because it reads these settings only at startup. Preserve existing user settings. undo() removes only our changes.
"""

from __future__ import annotations

import re
import winreg as w

ROOT = r"Software\JavaSoft\Prefs\com\ibm\/S/P/S/S\/Statistics"  # Java uses slashes to mark uppercase letters.
NODE = r"\ui\options\syntax_editor"
WANT = {n: "false" for n in ("syntax_display_nav_pane", "syntax_auto_open_err_pane", "syntax_display_line_nums", "syntax_display_command_spans",
                             "display_validation_color_coding", "auto_display_autocomplete")}
# Only for users who opt into global styling. Chat questions and replies work independently of these comment preferences.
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
    """Call only when the user explicitly runs --style-editor."""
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
