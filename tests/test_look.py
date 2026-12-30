"""Exercise preference migration against an isolated, in-memory registry."""

from contextlib import nullcontext

import pytest

from statside import look

NAV, LINES = "syntax_display_nav_pane", "syntax_display_line_nums"


class Registry:
    HKEY_CURRENT_USER, REG_SZ, KEY_READ, KEY_WRITE = object(), 1, 2, 4

    def __init__(self):
        self.keys = {}

    def CreateKeyEx(self, hive, path, reserved, access):
        assert hive is self.HKEY_CURRENT_USER and access == self.KEY_READ | self.KEY_WRITE
        self.keys.setdefault(path, {})
        return nullcontext(path)

    def OpenKey(self, hive, path, *args):
        assert hive is self.HKEY_CURRENT_USER
        if path not in self.keys:
            raise FileNotFoundError
        return nullcontext(path)

    def children(self, key):
        return [p.rsplit("\\", 1)[1] for p in self.keys if p.rpartition("\\")[0] == key]

    def QueryInfoKey(self, key):
        return len(self.children(key)), len(self.keys[key]), 0

    def EnumKey(self, key, index):
        return self.children(key)[index]

    def QueryValueEx(self, key, name):
        if name not in self.keys[key]:
            raise FileNotFoundError
        return self.keys[key][name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        assert kind == self.REG_SZ and isinstance(value, str)
        self.keys[key][name] = value

    def DeleteValue(self, key, name):
        del self.keys[key][name]


@pytest.fixture(autouse=True)
def registry(monkeypatch):
    monkeypatch.setattr(look, "w", Registry())


@pytest.fixture
def root(registry):
    path = r"Software\statside-test"
    look.w.keys.update({path: {}, path + r"\27.0": {}, path + r"\27.0 1234": {}})
    return path


def values(root, v="27.0"):
    return look.w.keys.get(root + rf"\{v}" + look.NODE, {})


def test_tidy_then_undo(root):
    look.tidy(root)
    assert look.is_tidy(root) and all(values(root)[n] == x for n, x in look.WANT.items()) and not values(root, "27.0 1234")
    look.tidy(root)
    look.undo(root)
    assert values(root) == {} and not look.is_tidy(root)


def test_keeps_what_the_user_chose(root):
    look.w.keys[root + r"\27.0" + look.NODE] = {NAV: "true", LINES: "false"}
    look.tidy(root)
    assert values(root)[NAV] == "true" and not look.is_tidy(root)
    look.undo(root)
    assert values(root) == {NAV: "true", LINES: "false"}


def test_no_spss_no_error():
    look.tidy(r"Software\statside-none")
    look.undo(r"Software\statside-none")
    assert not look.is_tidy(r"Software\statside-none")


def test_explicit_style_migrates_only_our_own_unchanged_colours(root):
    old = str(0x1A56B8)
    look.w.keys[root + r"\27.0" + look.NODE] = {
        "syntax_comments_color": old, "syntax_quote_color": "5279",
        "syntax_keyword_color": str(0xB45309), look.MARK: "syntax_comments_color,syntax_quote_color"}
    look.tidy(root)
    assert values(root)["syntax_comments_color"] == look.WANT["syntax_comments_color"] != old
    assert values(root)["syntax_quote_color"] == "5279"
    assert values(root)["syntax_keyword_color"] == str(0xB45309)
    look.undo(root)
    assert values(root) == {"syntax_quote_color": "5279", "syntax_keyword_color": str(0xB45309)}


def test_undo_recognises_original_palette(root):
    look.w.keys[root + r"\27.0" + look.NODE] = {
        "syntax_comments_color": str(0x1A56B8), look.MARK: "syntax_comments_color"}
    look.undo(root)
    assert values(root) == {}
