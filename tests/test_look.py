"""Test only in a temporary registry location and leave actual SPSS preferences untouched."""

import uuid
import winreg as w

import pytest

from statside import look

NAV, LINES = "syntax_display_nav_pane", "syntax_display_line_nums"


@pytest.fixture
def root():
    path = rf"Software\statside-test-{uuid.uuid4().hex}"
    for v in ("27.0", "27.0 1234"):  # The latter is the running instance. Leave it untouched.
        w.CreateKey(w.HKEY_CURRENT_USER, rf"{path}\{v}")
    yield path

    def wipe(p):
        with w.OpenKey(w.HKEY_CURRENT_USER, p) as k:
            subs = [w.EnumKey(k, i) for i in range(w.QueryInfoKey(k)[0])]
        for s in subs:
            wipe(rf"{p}\{s}")
        w.DeleteKey(w.HKEY_CURRENT_USER, p)
    wipe(path)


def values(root, v="27.0"):
    try:
        with w.OpenKey(w.HKEY_CURRENT_USER, root + rf"\{v}" + look.NODE) as k:
            return {n: x for n, x, _ in (w.EnumValue(k, i) for i in range(w.QueryInfoKey(k)[1]))}
    except OSError:
        return {}


def test_tidy_then_undo(root):
    look.tidy(root)
    assert look.is_tidy(root) and all(values(root)[n] == x for n, x in look.WANT.items()) and not values(root, "27.0 1234")
    look.tidy(root)
    look.undo(root)
    assert values(root) == {} and not look.is_tidy(root)


def test_keeps_what_the_user_chose(root):
    with w.CreateKey(w.HKEY_CURRENT_USER, root + r"\27.0" + look.NODE) as k:
        w.SetValueEx(k, NAV, 0, w.REG_SZ, "true")
        w.SetValueEx(k, LINES, 0, w.REG_SZ, "false")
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
    with w.CreateKey(w.HKEY_CURRENT_USER, root + r"\27.0" + look.NODE) as k:
        w.SetValueEx(k, "syntax_comments_color", 0, w.REG_SZ, old)
        w.SetValueEx(k, "syntax_quote_color", 0, w.REG_SZ, "5279")
        w.SetValueEx(k, "syntax_keyword_color", 0, w.REG_SZ, str(0xB45309))
        w.SetValueEx(k, look.MARK, 0, w.REG_SZ, "syntax_comments_color,syntax_quote_color")
    look.tidy(root)
    assert values(root)["syntax_comments_color"] == look.WANT["syntax_comments_color"] != old
    assert values(root)["syntax_quote_color"] == "5279"
    assert values(root)["syntax_keyword_color"] == str(0xB45309)
    look.undo(root)
    assert values(root) == {"syntax_quote_color": "5279", "syntax_keyword_color": str(0xB45309)}


def test_undo_recognises_original_palette(root):
    with w.CreateKey(w.HKEY_CURRENT_USER, root + r"\27.0" + look.NODE) as k:
        w.SetValueEx(k, "syntax_comments_color", 0, w.REG_SZ, str(0x1A56B8))
        w.SetValueEx(k, look.MARK, 0, w.REG_SZ, "syntax_comments_color")
    look.undo(root)
    assert values(root) == {}
