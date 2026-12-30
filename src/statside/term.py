"""Custom terminal with Claude Code's look and feel in a standalone window the user can move and resize.

Handles display and input only, with no SPSS or AI logic. The UI runs on its own thread.
Other threads can call these methods at any time without blocking.

t = Terminal(); t.on_menu(f); t.open(rect)
t.show(log, busy="Thinking")  # Pass the full chat each time. The terminal detects changes.
q = t.take()                  # Get the submission on Enter, or None if none is pending.
"""

from __future__ import annotations

import ctypes
import gc
import queue
import re
import threading
import time
import unicodedata
from collections import deque
from ctypes import wintypes
from typing import NamedTuple

from . import connect, desk_commands, dock
from .display import prompt, units
from .lang import L
from .history_view import FRESH_REPLY, multiline_reply

SPEED, CAP = 60.0, 8.0          # Characters per second and approximate time limit in seconds. Longer replies speed up as they render.
CODE = "\x01"                   # Lines starting with this prefix contain SPSS syntax.
GLYPHS = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"          # Spinner frames
LONG = 800                      # Replace longer pastes with a placeholder in the input box and restore the text on send.
MOST = 8                        # Maximum input lines and menu items
KEEP = 400                      # Maximum entries to keep on screen
LATIN, CHINESE = ("Cascadia Mono", "Consolas", "Courier New"), ("Microsoft YaHei", "DengXian", "NSimSun")
START = (820, 600)              # Default window size in pixels at 100% scaling. Center it if no position is given.
SIZE = 14                       # Latin font size in pixels at 100% scaling

THEMES = {
    "dark": dict(bg="#191B1F", fg="#E6E9ED", dim="#A6AFBA", rule="#636E7C", band="#233449", said="#F4F8FF", accent="#90C5FF", pick="#BBC6FF", select="#244F75", thumb="#535E6C",
                 ask="#90C5FF", answer="#77DFC5", metric="#F6CA87", block="#23282F", command="#92C7FF", sub="#69D8C0", key="#F2C583", text="#B5D89F", note="#AAB3BF"),
    "light": dict(bg="#FFFFFF", fg="#21262C", dim="#536171", rule="#87929F", band="#E4EFFB", said="#12233A", accent="#0957A8", pick="#4639A7", select="#ACD1F7", thumb="#9EACB8",
                  ask="#064B97", answer="#006451", metric="#874808", block="#F2F5F8", command="#732789", sub="#006653", key="#914508", text="#2F692F", note="#546272"),
}

u32, imm = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("imm32")
u32.GetFocus.restype = wintypes.HWND
u32.SetForegroundWindow.argtypes = [wintypes.HWND]
u32.MonitorFromRect.argtypes, u32.MonitorFromRect.restype = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD], wintypes.HMONITOR
imm.ImmGetContext.argtypes, imm.ImmGetContext.restype = [wintypes.HWND], ctypes.c_void_p
imm.ImmReleaseContext.argtypes = [wintypes.HWND, ctypes.c_void_p]
imm.ImmGetCompositionStringW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
imm.ImmSetCompositionFontW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]


class Gone(RuntimeError):
    """The window no longer exists."""


# ---------- Line wrapping and coloring (independent of the UI for testing) ----------

def wide(c: str) -> bool:
    return unicodedata.east_asian_width(c) in "WF"


def chinese(text: str) -> list[bool]:
    """Determine which characters use the Chinese font. Quotes and ellipses follow adjacent text."""
    out = [wide(c) for c in text]
    for i, c in enumerate(text):
        if c in "“”‘’…—·":
            out[i] = any(0 <= j < len(text) and wide(text[j]) for j in (i - 1, i + 1))
    return out


NO_START = set("，。、；：？！）】》”’…,.;:?!)]}%")  # Cannot start a line
NO_END = set("（【《“‘([{")                            # Cannot end a line


def sizes(text: str, width) -> list[int]:
    """Measure each character. Quotes widen with adjacent text, so measuring them alone underestimates their width."""
    han = width("中")
    return [width("中" + c) - han if zh and not wide(c) else width(c) for c, zh in zip(text, chinese(text))]


def fold(text: str, room: int, first: int, rest: int, width) -> list[str]:
    """Wrap by pixel width. Break Chinese between characters and English at spaces. Keep punctuation off the start of a line. first and rest are the widths already taken on the first and subsequent lines."""
    size = sizes(text, width)
    lines, line, used = [], [], first  # line holds (character, width) pairs.
    text_of = lambda some: "".join(x for x, _ in some)
    for m in re.finditer(units(text) + r"|\s+|[^\s\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]+|.", text):
        word, w = m[0], sum(size[m.start():m.end()])
        if used + w <= room:
            line.append((word, w))
            used += w
            continue
        if word.isspace():  # Drop trailing spaces instead of carrying them to the next line.
            if line:
                lines.append(text_of(line))
                line, used = [], rest
            continue
        carry: list[tuple[str, int]] = []
        while len(line) > 1 and len(carry) < 3 and not line[-1][0].isspace() and ((carry or [(word, w)])[0][0][0] in NO_START or line[-1][0][-1] in NO_END):
            carry.insert(0, line.pop())
        if text_of(line).strip():
            lines.append(text_of(line).rstrip())
            line, used = carry, rest + sum(n for _, n in carry)
        if used + w <= room:
            line.append((word, w))
            used += w
            continue
        for c, n in zip(word, size[m.start():m.end()]):  # Force a break in URLs and paths longer than a full line.
            if used + n > room and line:
                lines.append(text_of(line))
                line, used = [], rest
            line.append((c, n))
            used += n
    return [*lines, text_of(line)]


COMMAND = re.compile(r"\s*([A-Z][A-Z-]*(?![\w.])(?:\s+(?!(?:BY|TO|WITH|ALL|INTO|AND|OR)\b)[A-Z][A-Z-]+(?!\w)(?!\s*=))?(?:\s+(?:COPY|ACTIVATE|CLOSE|NAME)\b)?)", re.I)
TOKEN = re.compile(r"(?P<text>'[^']*'?|\"[^\"]*\"?)|(?P<note>/\*.*?(?:\*/|$))|(?P<sub>/\s*[A-Za-z][\w-]*)|(?P<key>\b[A-Z][A-Z-]{1,}\b(?!\d)(?!\w))")


def colours(line: str, start: bool) -> list[str]:
    """Color each character in a line of SPSS syntax. start indicates whether the line begins a command."""
    out = ["fg"] * len(line)
    if start and line.lstrip().startswith("*"):
        return ["note"] * len(line)
    at = 0
    m = COMMAND.match(line) if start else None
    if m and m[1] == m[1].upper():
        out[m.start(1):m.end(1)] = ["command"] * (m.end(1) - m.start(1))
        at = m.end(1)
    for m in TOKEN.finditer(line, at):
        out[m.start():m.end()] = [m.lastgroup] * (m.end() - m.start())
    return out


HANG = re.compile(r"\s*(?:(?:\d{1,2}[.、)]?|[·•⎿❯-])\s+)?")


class Para(NamedTuple):
    """A display paragraph. kind is said for user input, text for AI replies, code for syntax, or gap for a blank line."""
    kind: str
    lead: str       # First-line prefix
    text: str
    start: bool = False
    end: str = ""   # Mark the first (a) and last (z) lines of a syntax block for extra vertical spacing.

    def draw(self, room: int, width, cell: int) -> list[tuple[str, tuple]]:
        """Split into (character, tag) pairs. Mark automatic breaks as soft so copying can omit them."""
        base = {"said": ("band", "said"), "code": ("block",)}.get(self.kind, ())
        mark = {"text": "answer", "said": "ask"}.get(self.kind, "dim")
        out = [(c, (*base, mark, *(("zh",) if wide(c) else ()))) for c in self.lead]
        text = self.text
        ink = colours(text, self.start) if self.kind == "code" else ["fg"] * len(text) if self.kind == "text" else ["said"] * len(text)
        if self.kind == "text" and text.lstrip().startswith("⎿"):
            ink[text.index("⎿")] = "dim"
        if self.kind == "text" and text.lstrip().startswith("└ "):
            ink = ["metric"] * len(text)
        if self.kind == "text" and re.match(r"\s*(?:已做 \d+ 项检验|\d+ tests so far) ·", text):
            ink = ["dim"] * len(text)
        head = len(HANG.match(text)[0]) if self.kind != "code" else len(text) - len(text.lstrip()) + 2
        lead_cells = sum(2 if wide(c) else 1 for c in self.lead)
        pad = " " * (min(lead_cells + head, max(2, room // cell // 2)))
        i, zh = 0, chinese(text)
        first = lead_cells * cell
        # Exclude leading indentation from wrapping.
        lines = fold(text[head:] if self.kind != "code" else text.lstrip(), room, first + width(text[:head] if self.kind != "code" else text[:len(text) - len(text.lstrip())]), len(pad) * cell, width)
        lines[0] = (text[:head] if self.kind != "code" else text[:len(text) - len(text.lstrip())]) + lines[0]
        for n, line in enumerate(lines):
            if n:
                while i < len(text) and text[i].isspace() and not line.startswith(text[i]):  # Spaces removed during wrapping
                    out.append((text[i], (*base, "hid")))
                    i += 1
                out += [("\n", (*base, "zh", "soft")), *((" ", (*base, "soft")) for _ in pad)]
            for c in line:
                out.append((c, (*base, ink[i], *(("zh",) if zh[i] else ()))))
                i += 1
        end = tuple(f"pad{x}" for x in self.end)
        return [(c, (*t, *end)) for c, t in out] + [("\n", (*base, "zh", *end))]


OPTION = re.compile(r"\s{1,8}(\d{1,2})(?:[.、)]\s*|\s+)\S")
HINT = re.compile(r"\besc\b|\b1\s*[-–]\s*\d", re.I)


def choices(all_: list[Para]) -> list[tuple[int, str]]:
    """Check whether the last message ends in numbered choices. Return each choice's paragraph index and number."""
    out: list[tuple[int, str]] = []
    for i in range(len(all_) - 1, -1, -1):
        p = all_[i]
        if p.kind == "gap":
            continue
        m = OPTION.match(p.lead + p.text) if p.kind == "text" else None
        if m:
            out.insert(0, (i, m[1]))
        elif p.kind != "text" or not (p.text.startswith("  ") or (not out and HINT.search(p.text))):
            break  # Indented lines explain the choice above. An optional final line lists keyboard shortcuts.
    return out if len(out) > 1 and [int(n) for _, n in out] == list(range(1, len(out) + 1)) else []


def paras(entries) -> list[Para]:
    out: list[Para] = []
    for who, lines in entries:
        if out:
            out.append(Para("gap", "", ""))
        if who == "我":
            for i, x in enumerate("\n".join(lines).split("\n")):
                out.append(Para("said", "      " if i else prompt(True), x))
            continue
        start, first = True, who in {"AI", "StatSide"}
        for i, x in enumerate(lines):
            if x.startswith(CODE):
                x = x[1:].rstrip()
                before, after = i and lines[i - 1].startswith(CODE), i + 1 < len(lines) and lines[i + 1].startswith(CODE)
                if not before:
                    start = True
                    if first:
                        out.append(Para("text", prompt(False), L("SPSS 语法", "SPSS syntax")))
                        first = False
                    if out[-1].kind != "gap":
                        out.append(Para("gap", "", ""))
                out.append(Para("code", "  ", x, start, ("" if before else "a") + ("" if after else "z")))
                start = not x.strip() or x.endswith(".") or (start and x.lstrip().startswith("*") and x.endswith("."))
                if not after and i + 1 < len(lines) and lines[i + 1].strip() and not lines[i + 1].lstrip().startswith("⎿"):
                    out.append(Para("gap", "", ""))
                continue
            for y in x.split("\n"):
                if not y.strip():
                    if out and out[-1].kind != "gap" and not first:
                        out.append(Para("gap", "", ""))
                    continue
                y = y.lstrip() if y.lstrip().startswith("⎿") else y[2:] if y.startswith("  ") else y  # Reserve two columns on the left here.
                # Left-align statistics and conclusions while keeping branch lines on the prompt side.
                lead = "    " if y.startswith("└ ") else "      " if re.match(r"(?:已做 \d+ 项检验|\d+ tests so far) ·", y) else "  "
                out.append(Para("text", prompt(False, notice=who == "StatSide") if first else lead, y.rstrip()))
                first = False
        while out and out[-1].kind == "gap":
            out.pop()
    return out


def joined(old: list, new: list) -> tuple[list, bool]:
    """Append new chat content to the current display. Return (content to display, whether the chat changed). Keep older entries on screen even if trimmed from the incoming history."""
    if not old or new[:1] == old[:1]:
        return new, not old and len(new) > 1
    for k in range(1, len(old)):
        n = len(old) - k
        if new and old[k] == new[0] and old[k:][:len(new)] == new[:n]:
            return (old[:k] + new)[-KEEP:], False
    return new, True


class Pace:
    """Start at a steady typing rate and gradually speed up for longer text."""

    def __init__(self):
        self.v0, self.v1, self.at, self.owed = SPEED, SPEED, 0.0, 0.0

    def more(self, n: int, now: float, fresh: bool) -> None:
        v = SPEED if fresh else self.speed(now)
        self.v0, self.v1, self.at = v, max(SPEED, 2 * n / CAP - v), now
        if fresh:
            self.owed = 0.0

    def speed(self, now: float) -> float:
        return self.v0 + (self.v1 - self.v0) * min(1.0, max(0.0, (now - self.at) / CAP))

    def due(self, now: float, dt: float) -> int:
        self.owed += self.speed(now) * min(dt, 0.25)
        n = int(self.owed)
        self.owed -= n
        return n


# ---------- Window ----------

class Terminal:
    def __init__(self, title: str = "AI Assistant", theme: str = "dark", size: int = SIZE):
        self.title, self.theme, self.size = title, theme, size
        self.jobs: queue.SimpleQueue = queue.SimpleQueue()
        self.lock = threading.Lock()
        self.sent: deque = deque()      # Submitted but not yet collected
        self.resetting = None
        self.taken: list[str] = []      # Collected but not yet in the chat
        self.box, self.busy, self.esc = "", "", False
        self.sensitive = False  # Never save key input to history, even if the format is invalid.
        self.error: BaseException | None = None
        self.thread: threading.Thread | None = None
        self.ready, self.still = threading.Event(), threading.Event()
        self.revision = 0
        self.reference_levels = ()
        self.choice_count = None
        self.scoring_prompt = False
        self.still.set()
        self.closed = False
        self.hwnd = 0
        self.menu_of = self.switch = None
        self.label = ""
        self.place: tuple | None = None

    # ---------- Methods for other threads ----------

    def open(self, rect: tuple | None = None, focus: bool = True) -> None:
        """rect gives left, top, width and height in physical screen pixels, including borders. None centers the window. Tests use focus=False to avoid taking focus and hide the title bar and taskbar entry."""
        if self.alive():
            return self.front()
        self.closed, self.error = False, None
        self.ready.clear()
        self.thread = threading.Thread(target=self._life, args=(rect, focus), name="terminal", daemon=True)
        self.thread.start()
        if not self.ready.wait(15) or self.error:
            raise Gone(f"terminal did not open: {self.error!r}")

    def close(self) -> None:
        if self.thread and self.thread.is_alive():
            self.jobs.put(lambda ui: ui.quit())
            if threading.current_thread() is not self.thread:
                self.thread.join(5)
        self.closed = True

    def alive(self) -> bool:
        return bool(self.thread and self.thread.is_alive() and self.ready.is_set() and not self.closed)

    def rect(self) -> tuple | None:
        """Return the window bounds, using the previous bounds while minimized or maximized. Available even after closing."""
        return self.place

    def front(self) -> None:
        self._do(lambda ui: ui.front())

    def reply(self, text: str) -> bool:
        return bool(FRESH_REPLY.fullmatch(text)
                    or self.choice_count != 0 and desk_commands.approval(text)
                    or self.scoring_prompt and desk_commands.CORRECT.fullmatch(text)
                    or desk_commands.reference_level(text, self.reference_levels))

    def unsafe_paste(self, text: str) -> bool:
        if "\n" not in text and "\r" not in text:
            return False
        return multiline_reply(text) or self.reply(text.strip())

    def show(self, entries, busy: str = "", early=None, menu=(), status: str = "", typing: str | None = None) -> None:
        got = [(who, tuple(lines)) for who, lines in entries]
        early = tuple(early or ())
        self._check()
        with self.lock:
            self.revision += 1
            # A queued question can become an exact choice on a later preview.
            self.sent = deque(q for q in self.sent if not self.reply(q))
            if busy and not self.busy:
                self.esc = False
            self.busy = busy
            self.still.clear()
        self._do(lambda ui: ui.show(got, busy, early, tuple(menu), status, typing))

    def discard_pending(self) -> None:
        """A queued question belongs to the chat and dataset where it was submitted."""
        with self.lock:
            self.sent.clear()
            self.taken.clear()
            token = self.resetting = object()

        def discard(ui):
            ui.fill("")
            ui.inp.edit_reset()
            ui.back, ui.draft, ui.past, ui.pasted = 0, "", [], {}
            ui.options = []
            ui.pick(-1)
            with self.lock:
                if self.resetting is token:
                    self.resetting = None

        self._do(discard)

    def take(self) -> str | None:
        with self.lock:
            if not self.sent:
                return None
            q = self.sent.popleft()
            self.taken.append(self.visible(q))
            return q

    def visible(self, q: str) -> str:
        return "[API Key]" if self.sensitive or connect.contains_key(q) else q

    def typed(self) -> str:
        return self.box

    def stopped(self) -> bool:
        return self.esc

    def wait_shown(self, timeout: float = 30) -> bool:
        end = time.monotonic() + timeout
        while self.alive() and time.monotonic() < end:
            if self.still.wait(0.1):
                return True
        return self.still.is_set()

    def on_menu(self, callback) -> None:
        self.menu_of = callback

    def on_switch(self, callback, label: str = "") -> None:
        self.switch, self.label = callback, label
        if self.alive():
            self._do(lambda ui: ui.layout())

    def _check(self) -> None:
        if not self.alive():
            raise Gone(f"terminal is closed: {self.error!r}" if self.error else "terminal is closed")

    def _do(self, f) -> None:
        self._check()
        self.jobs.put(f)

    # ---------- UI thread ----------

    def _life(self, rect, focus) -> None:
        ui = None
        try:
            u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # Set DPI awareness for this thread alone to keep text sharp on high-DPI displays.
        except AttributeError:
            pass
        try:
            while not self.jobs.empty():
                self.jobs.get()
            ui = _Window(self, rect, focus)
            self.ready.set()
            ui.root.mainloop()
        except BaseException as e:
            self.error = e.with_traceback(None)  # Retaining the traceback could let another thread collect Tk objects.
        finally:
            self.closed = True
            if ui:
                ui.drop()
            ui = None
            gc.collect()  # Collect Tk objects on their own thread to prevent a crash on exit.
            self.still.set()
            self.ready.set()

class _Window:
    """For use on the UI thread only."""

    def __init__(self, t: Terminal, rect, focus):
        import tkinter as tk
        from tkinter import font
        self.t, self.tk, self.fonts = t, tk, font
        self.root = r = tk.Tk(className="statside")
        r.withdraw()
        r.title(t.title)
        self.icon = tk.PhotoImage(master=r, width=32, height=32)  # Prompt chevron on a dark square
        self.icon.put("#1e1e1e", to=(0, 0, 32, 32))
        for i in range(8):
            self.icon.put("#7cb7ff", to=(10 + i, 8 + i, 15 + i, 9 + i))
            self.icon.put("#7cb7ff", to=(10 + i, 23 - i, 15 + i, 24 - i))
        r.iconphoto(True, self.icon)
        r.report_callback_exception = self.broke
        self.dpi, self.scale = 0, 1.0
        self.c = THEMES[t.theme]
        r.configure(bg=self.c["bg"])
        self.entries: list = []         # Finalized chat history
        self.all: list[Para] = []       # All paragraphs to display
        self.flat: list[list] = []      # Characters grouped by paragraph
        self.rows: list[int] = []       # Line count per paragraph
        self.at_para, self.at_char = 0, 0
        self.slow: set[int] = set()     # Paragraphs to reveal one character at a time
        self.stick, self.pace, self.then = True, Pace(), time.monotonic()
        self.busy, self.since = "", 0.0
        self.status, self.under = "", ()
        self.menu: list[tuple[str, str]] = []
        self.chosen, self.shut, self.asked = 0, "", ""
        self.past: list[str] = []
        self.draft_revision = None
        self.pasted: dict[str, str] = {}  # Map placeholders to original text.
        self.back, self.draft = 0, ""
        self.room, self.sized, self.last = 0, None, None
        self.high, self.overflow = 1, False
        self.options: list[tuple[int, str]] = []  # Numbered choices in the last message as (paragraph index, number) pairs
        self.picked = -1
        self.widths: dict = {}
        self.answers: queue.SimpleQueue = queue.SimpleQueue()

        self.clip = tk.Frame(r, bd=0)  # Mask the blank line that always ends the chat.
        self.view = tk.Text(self.clip, bd=0, highlightthickness=0, padx=0, pady=0, wrap="none", cursor="arrow", takefocus=0, exportselection=False, undo=False, state="disabled")
        self.inp = tk.Text(r, bd=0, highlightthickness=0, padx=0, pady=0, wrap="char", exportselection=False, undo=True, maxundo=200, height=1)
        self.mark = tk.Label(r, text="❯", bd=0, padx=0, pady=0, anchor="nw")
        self.lines = [tk.Frame(r, bd=0), tk.Frame(r, bd=0)]
        self.glyph = tk.Label(r, bd=0, padx=0, pady=0, anchor="w")
        small = lambda: tk.Text(r, bd=0, highlightthickness=0, padx=0, pady=0, wrap="none", takefocus=0, state="disabled", cursor="arrow", height=1)
        self.work, self.wait, self.foot, self.link = small(), small(), small(), small()
        self.link.configure(cursor="hand2")
        self.said = ""
        self.bar = tk.Frame(r, bd=0, cursor="arrow")
        self.keys()
        if rect and focus and not u32.MonitorFromRect(ctypes.byref(wintypes.RECT(rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3])), 0):
            rect = None  # The previous monitor has been disconnected.
        if not rect:
            a = dock.work_area(dock.user32.GetForegroundWindow() or 0)
            k = u32.GetDpiForSystem() / 96
            w, h = min(round(START[0] * k), a.right - a.left), min(round(START[1] * k), a.bottom - a.top)
            rect = ((a.left + a.right - w) // 2, (a.top + a.bottom - h) // 2, w, h)
        x, y, w, h = rect
        r.overrideredirect(not focus)
        r.geometry(f"{w}x{h}+{x}+{y}")
        r.update_idletasks()
        t.hwnd = int(r.wm_frame(), 16)
        if not focus:  # Tool window without activation
            u32.SetWindowLongW(wintypes.HWND(t.hwnd), -20, u32.GetWindowLongW(wintypes.HWND(t.hwnd), -20) | 0x08000080)
        dock.dwmapi.DwmSetWindowAttribute(wintypes.HWND(t.hwnd), 20, ctypes.byref(ctypes.c_int(t.theme == "dark")), 4)  # Use a dark title bar too.
        self.dress(u32.GetDpiForWindow(wintypes.HWND(t.hwnd)))
        r.minsize(round(300 * self.scale), round(220 * self.scale))
        r.protocol("WM_DELETE_WINDOW", self.quit)
        r.deiconify()
        r.update_idletasks()
        dock.user32.SetWindowPos(t.hwnd, None, x, y, w, h, dock.SWP_NOZORDER | dock.SWP_NOACTIVATE)
        r.update_idletasks()
        self.look()
        if t.box:  # Preserve unsent input when reopening the window.
            self.fill(t.box)
        if focus:
            self.front()
        self.beat()

    # ---------- Appearance ----------

    def dress(self, dpi: int) -> None:
        """Scale fonts for the display. Chinese characters must be twice as wide as Latin characters for columns to align."""
        self.dpi, self.scale = dpi or 96, (dpi or 96) / 96
        have = set(self.fonts.families(self.root))
        first = lambda names: next((n for n in names if n in have), names[-1])
        self.en = self.fonts.Font(self.root, family=first(LATIN), size=-round(self.t.size * self.scale))
        self.cell = self.en.measure("0")
        self.zh = self.fonts.Font(self.root, family=first(CHINESE), size=-2 * self.cell)
        self.tall = max(self.zh.metrics("linespace"), self.en.metrics("linespace"))
        self.widths.clear()
        c, one = self.c, max(1, round(self.scale))
        for w in (self.view, self.inp, self.work, self.wait, self.foot, self.link):
            w.configure(font=self.en, bg=c["bg"], fg=c["fg"], insertbackground=c["fg"], insertwidth=2 * one, selectbackground=c["select"], selectforeground=c["fg"], inactiveselectbackground=c["select"])
            for name in ("said", "fg", "dim", "accent", "pick", "command", "sub", "key", "text", "note", "ask", "answer", "metric"):
                w.tag_configure(name, foreground=c[name])
            w.tag_configure("band", background=c["band"])
            w.tag_configure("block", background=c["block"])
            w.tag_configure("zh", font=self.zh)
            w.tag_configure("hid", elide=True)
            w.tag_configure("pada", spacing1=round(6 * self.scale))
            w.tag_configure("padz", spacing3=round(6 * self.scale))
            w.tag_configure("on", foreground=c["pick"])
            w.tag_raise("on")
            w.tag_raise("sel")
        self.mark.configure(bg=c["bg"], font=self.en, fg=c["ask"])
        self.glyph.configure(bg=c["bg"], font=self.en, fg=c["accent"])
        for w in self.lines:
            w.configure(bg=c["rule"])
        self.clip.configure(bg=c["bg"])
        self.bar.configure(bg=c["thumb"])
        self.sized = None

    def width(self, text: str) -> int:
        """Measure the text width in pixels."""
        n = 0
        for c, zh in zip(text, chinese(text)):
            if (c, zh) not in self.widths:
                self.widths[c, zh] = (self.zh if zh else self.en).measure(c)
            n += self.widths[c, zh]
        return n

    def count(self, w, what: str, end: str) -> int:
        return int(self.root.tk.call(w._w, "count", "-update", f"-{what}", "1.0", end) or 0)  # Without -update, the count is an estimate.

    def layout(self) -> None:
        """Lay out the status, input, queued messages and spinner from the bottom up. Give the remaining space to the chat. For short chats, place the input directly after the messages as in a terminal."""
        W, H = self.root.winfo_width(), self.root.winfo_height()
        if W < 50 or H < 50:
            return
        side, bar = round(10 * self.scale), round(6 * self.scale)
        room = max(self.cell * 16, W - 2 * side - bar)
        if (room, self.dpi) != self.sized:
            self.sized, self.room = (room, self.dpi), room
            self.again()
        t, gap, one = self.tall, round(5 * self.scale), max(1, round(self.scale))
        rows = min(MOST, self.count(self.inp, "displaylines", "end-1c") + 1)
        self.footer()
        foot = max(1, int(self.foot.index("end-1c").split(".")[0])) * t
        waiting = self.waiting()
        below = gap + one + gap + rows * t + gap + one + gap + foot + gap + waiting * t + (2 * t + t // 2 if self.busy else t // 2)
        full = self.count(self.view, "ypixels", "end-1c linestart")
        space = max(t, H - below - gap)
        tall = min(full, space)
        y = gap
        self.high = max(1, tall)
        self.clip.place(x=side, y=y, width=room, height=self.high)
        self.view.place(x=0, y=0, width=room, height=self.high + self.en.metrics("linespace"))
        y += tall
        if self.busy:
            y += t
            self.glyph.place(x=side, y=y, width=2 * self.cell, height=t)
            self.work.place(x=side + 2 * self.cell, y=y, width=room - 2 * self.cell, height=t)
            y += t + t // 2
        else:
            self.glyph.place_forget()
            self.work.place_forget()
            y += t // 2 if full else 0
        if waiting:
            self.wait.place(x=side, y=y, width=room, height=waiting * t)
            y += waiting * t
        else:
            self.wait.place_forget()
        y += gap
        self.lines[0].place(x=side, y=y, width=room, height=one)
        y += one + gap
        self.mark.place(x=side, y=y + (t - self.en.metrics("linespace")) // 2, width=2 * self.cell)
        self.inp.place(x=side + 2 * self.cell, y=y, width=room - 2 * self.cell, height=rows * t)
        y += rows * t + gap
        self.lines[1].place(x=side, y=y, width=room, height=one)
        y += one + gap
        link = self.width(self.t.label)
        self.foot.place(x=side, y=y, width=max(1, room - (link + 2 * self.cell if link and not self.menu else 0)), height=foot)
        if link and not self.menu:
            self.put(self.link, [(self.t.label, "accent")])
            self.link.place(x=side + room - link, y=y, width=link, height=t)
        else:
            self.link.place_forget()
        self.overflow = full > tall + 1
        self.root.update_idletasks()  # Apply the new size before scrolling to avoid using the old height.
        self.grown()

    def grown(self) -> None:
        """Scroll to the bottom after the chat grows."""
        if self.stick or not self.overflow:
            self.view.yview_moveto(1.0 if self.overflow else 0.0)
        self.thumb()

    def thumb(self) -> None:
        a, b = self.view.yview()
        h = self.high
        if not self.overflow or b - a >= 0.999:
            return self.bar.place_forget()
        size = max(round(24 * self.scale), round(h * (b - a)))
        top = round((h - size) * a / max(1e-6, 1 - (b - a)))
        w = round(5 * self.scale)
        self.bar.place(x=self.root.winfo_width() - w - round(2 * self.scale), y=round(5 * self.scale) + top, width=w, height=size)

    def put(self, w, runs, clear: bool = True) -> None:
        """Write to a small text widget. Each item in runs is a (text, tags...) tuple."""
        w.configure(state="normal")
        if clear:
            w.delete("1.0", "end")
        for text, *tags in runs:
            for piece, zh in _runs(text):
                w.insert("end", piece, (*tags, *(("zh",) if zh else ())))
        w.configure(state="disabled")

    def waiting(self) -> int:
        with self.t.lock:
            some = [*self.t.taken, *self.t.sent]
        rows = [self.t.visible(q).replace("\n", " ") for q in some[-3:]]
        self.put(self.wait, [x for i, q in enumerate(rows) for x in (("\n" if i else "", "zh"), ("❯ " + self.short(q, self.room - 3 * self.cell), "dim"))])
        return len(rows)

    def short(self, text: str, room: int) -> str:
        if room < self.width("…"):
            return ""
        if self.width(text[:room]) <= room:  # Allow at least one pixel per character.
            return text[:room]
        used, n = self.width("…"), 0
        while used + (w := self.width(text[n])) <= room:
            used, n = used + w, n + 1
        return text[:n] + "…"

    def footer(self) -> None:
        room = self.room - 2 * self.cell
        if self.menu:
            top = max(0, min(self.chosen - MOST // 2, len(self.menu) - MOST))
            some = self.menu[top:top + MOST]
            col = min(max(self.width(a) for a, _ in some) + 3 * self.cell, room * 3 // 5)
            runs = []
            for i, (a, b) in enumerate(some, top):
                tag, a = "pick" if i == self.chosen else "dim", self.short(a, col - self.cell)
                fill = " " * max(1, (col - self.width(a)) // self.cell)
                runs += [("\n", "zh")] if i > top else []
                runs += [("❯ " if i == self.chosen else "  ", tag), (a + fill + self.short(b, room - col), tag)]
            return self.put(self.foot, runs)
        rows = [self.short(x.strip(), room) for x in self.under] or [self.short(self.status.strip(), room - (self.width(self.t.label) + 2 * self.cell if self.t.label else 0))]
        self.put(self.foot, [x for i, q in enumerate(rows) for x in (("\n" if i else "", "zh"), ("  " + q, "dim"))])

    # ---------- Chat content ----------

    def show(self, entries, busy, early, menu, status, typing) -> None:
        with self.t.lock:
            self.t.taken.clear()
        self.draft_revision = None
        merged, new = joined(self.entries, entries)
        want = paras([*merged, *([("AI", early)] if early else [])])
        last = max((i for i, p in enumerate(want) if p.kind == "said"), default=-1)
        same = 0
        while same < min(len(want), len(self.all)) and want[same] == self.all[same]:
            same += 1
        if new:
            self.stick = True
        self.entries = merged
        self.change(want, same, set() if new else {i for i in range(max(same, last + 1), len(want)) if want[i].kind != "said"})
        if busy and not self.busy:
            self.since = time.monotonic()
        self.busy, self.status, self.under = busy, status, menu
        if typing is not None and typing != self.text():
            self.fill(typing)
        self.pick(-1)
        self.options = [] if busy or early else choices(self.all)
        if self.t.choice_count is not None and len(self.options) != self.t.choice_count:
            self.options = []
        if self.picked >= len(self.options):
            self.picked = -1
        self.spin()
        self.layout()

    def pick(self, k: int) -> None:
        """Draw the prompt chevron before choice k. Use -1 for no selection."""
        v = self.view
        if k == self.picked or (k >= 0 and self.at_para < len(self.all)):
            return
        v.configure(state="normal")
        for j, sign in ((self.picked, " "), (k, "❯")):
            if 0 <= j < len(self.options):
                i = self.options[j][0]
                n = 1 + sum(self.rows[:i])
                if self.all[i].lead == "  " and v.get(f"{n}.0") in " ❯":
                    v.insert(f"{n}.1", sign)
                    v.delete(f"{n}.0")
                v.tag_remove("on", f"{n}.0", f"{n + self.rows[i]}.0")
                if sign == "❯":
                    v.tag_add("on", f"{n}.0", f"{n + self.rows[i]}.0")
                    v.see(f"{n}.0")
        v.configure(state="disabled")
        self.picked = k

    def change(self, want: list[Para], same: int, slow: set[int]) -> None:
        """Replace paragraphs starting at index same. Resume unfinished output and keep visible characters when the current paragraph grows."""
        if want == self.all and len(self.flat) == len(want):
            if self.at_para >= len(self.flat) and self.t.jobs.empty():
                self.t.still.set()
            return
        self.pick(-1)
        self.options = []
        was_idle = self.at_para >= len(self.all)
        kept = 0
        if same < len(self.all) and same < len(want):
            a, b = self.all[same], want[same]
            if (a.kind, a.lead) == (b.kind, b.lead) and a.kind == "text":
                n = 0
                while n < min(len(a.text), len(b.text)) and a.text[n] == b.text[n]:
                    n += 1
                shown = len(self.flat[same]) if self.at_para > same else self.at_char if self.at_para == same else 0
                kept = min(n, sum("soft" not in t for _, t in self.flat[same][:shown]) - len(a.lead))
        if self.at_para > same or (self.at_para == same and self.at_char):
            self.wipe(same)
        self.all = self.all[:same] + want[same:]
        self.flat = self.flat[:same] + [p.draw(self.room, self.width, self.cell) for p in want[same:]] if self.room else [[] for _ in want]
        self.rows = [sum(c == "\n" for c, _ in f) for f in self.flat]
        self.slow = {i for i in self.slow if i < same} | slow
        if kept > 0 and self.at_para == same:
            i = n = 0
            while i < len(self.flat[same]) and n < kept + len(want[same].lead):
                n += "soft" not in self.flat[same][i][1]
                i += 1
            self.emit(self.flat[same][:i])
            self.at_char = i
        left = sum(len(f) for f in self.flat[self.at_para:]) - self.at_char
        if left:
            self.t.still.clear()
            self.pace.more(left, time.monotonic(), was_idle)
            if was_idle:
                self.then = time.monotonic()
        self.step(0)

    def wipe(self, para: int) -> None:
        self.view.configure(state="normal")
        self.view.delete(f"{1 + sum(self.rows[:para])}.0", "end-1c")
        self.view.configure(state="disabled")
        self.at_para, self.at_char = para, 0

    def emit(self, some: list) -> None:
        """Append at the end, batching adjacent characters with matching tags for speed."""
        self.view.configure(state="normal")
        i = 0
        while i < len(some):
            j = i
            while j < len(some) and some[j][1] == some[i][1]:
                j += 1
            self.view.insert("end-1c", "".join(c for c, _ in some[i:j]), some[i][1])
            i = j
        self.view.configure(state="disabled")

    def step(self, n: int) -> bool:
        """Reveal n characters. Show unpaced paragraphs in full and syntax one line at a time."""
        some, moved = [], False
        while self.at_para < len(self.flat):
            f, i = self.flat[self.at_para], self.at_para
            if i in self.slow and self.all[i].kind == "text":
                if n <= 0:
                    break
                k = min(n, len(f) - self.at_char)
                while self.at_char + k < len(f) and (f[self.at_char + k][1] and ("soft" in f[self.at_char + k][1] or "hid" in f[self.at_char + k][1]) or f[self.at_char + k][0] == "\n"):
                    k += 1  # Exclude line breaks and indentation from the character count.
            elif i in self.slow and self.all[i].kind == "code":
                if n < 1:
                    break
                k = len(f) - self.at_char
            else:
                k = len(f) - self.at_char
            some += f[self.at_char:self.at_char + k]
            n -= k if i in self.slow else 0
            if self.all[i].kind == "code" and i in self.slow and n < 0:
                self.pace.owed += n  # Show the full line, then pause.
                n = 0
            self.at_char += k
            if self.at_char >= len(f):
                self.at_para, self.at_char = self.at_para + 1, 0
            moved = True
        if some:
            self.emit(some)
        if self.at_para >= len(self.flat):
            self.slow.clear()
            if self.t.jobs.empty():
                self.t.still.set()
        return moved

    def rush(self) -> None:
        """Reveal all remaining text at once."""
        self.slow.clear()
        if self.step(0):
            self.layout()

    def again(self) -> None:
        """Reflow all text after a width change."""
        if not self.all:
            return
        top = self.view.yview()[0]
        on = self.picked
        self.picked = -1
        done, part = self.at_para, self.at_char
        real = sum("soft" not in t for _, t in self.flat[done][:part]) if done < len(self.flat) else 0
        self.view.configure(state="normal")
        self.view.delete("1.0", "end")
        self.view.configure(state="disabled")
        self.flat = [p.draw(self.room, self.width, self.cell) for p in self.all]
        self.rows = [sum(c == "\n" for c, _ in f) for f in self.flat]
        self.emit([x for f in self.flat[:done] for x in f])
        if done < len(self.flat):
            i = n = 0
            while n < real:
                n += "soft" not in self.flat[done][i][1]
                i += 1
            self.emit(self.flat[done][:i])
            self.at_char = i
        self.pick(on)
        if not self.stick:
            self.view.yview_moveto(top)

    # ---------- Main loop ----------

    def beat(self) -> None:
        if self.t.closed:
            return
        now = time.monotonic()
        try:
            for _ in range(50):
                self.t.jobs.get_nowait()(self)
        except queue.Empty:
            pass
        if self.gone:
            return
        while not self.answers.empty():
            self.menu_came(*self.answers.get())
        if self.at_para < len(self.flat):
            if self.step(self.pace.due(now, now - self.then)):
                self.grown() if self.overflow else self.layout()
                self.root.update_idletasks()
        elif self.t.jobs.empty():
            self.t.still.set()
        self.then = now
        if self.busy:
            self.spin()
        self.look()
        if not self.gone:
            self.root.after(15 if self.at_para < len(self.flat) else 30, self.beat)

    gone = False

    def spin(self) -> None:
        if not self.busy:
            return
        s = time.monotonic() - self.since
        self.glyph.configure(text=GLYPHS[int(s / 0.08) % len(GLYPHS)])
        took = f"{int(s)}s" if s < 60 else f"{int(s) // 60}m {int(s) % 60}s"
        text = f"{self.busy.rstrip('….')}… ({took} · {L('esc 中断', 'esc to interrupt')})"
        if text != self.said:
            self.said = text
            self.put(self.work, [(self.short(text, self.room - 2 * self.cell), "dim")])

    def look(self) -> None:
        """Reflow when the window size or monitor scaling changes."""
        h = self.t.hwnd
        if dock.user32.IsIconic(h):
            return
        if not dock.user32.IsZoomed(h):
            a = dock.outer_rect(h)
            self.t.place = (a.left, a.top, a.right - a.left, a.bottom - a.top)
        dpi = dock.user32.GetDpiForWindow(h)
        if dpi and dpi != self.dpi:
            self.dress(dpi)
            self.last = None
        size = (self.root.winfo_width(), self.root.winfo_height())
        if size != self.last:
            self.last = size
            self.layout()

    def front(self) -> None:
        if dock.user32.IsIconic(self.t.hwnd):
            dock.user32.ShowWindow(self.t.hwnd, 9)
        u32.SetForegroundWindow(self.t.hwnd)
        self.root.focus_force()
        self.inp.focus_set()

    def quit(self) -> None:
        self.gone = self.t.closed = True
        self.root.quit()

    def drop(self) -> None:
        try:
            self.root.destroy()
        except Exception:
            pass
        self.t.hwnd = 0
        self.__dict__.clear()

    def broke(self, kind, e, trace) -> None:
        """Report UI errors so the window does not silently freeze."""
        self.t.error = e.with_traceback(None)
        self.quit()

    # ---------- Input ----------

    def keys(self) -> None:
        i, v, r = self.inp, self.view, self.root
        i.bind("<Return>", self.enter)
        i.bind("<KP_Enter>", self.enter)
        i.bind("<Shift-Return>", lambda e: self.type("\n"))
        i.bind("<Control-j>", lambda e: self.type("\n"))
        i.bind("<Tab>", lambda e: self.choose(False) if self.menu else "break")
        i.bind("<Up>", lambda e: self.updown(-1))
        i.bind("<Down>", lambda e: self.updown(1))
        i.bind("<Escape>", self.escape)
        i.bind("<<Modified>>", self.modified)
        i.bind("<<Paste>>", self.paste)
        i.bind("<FocusIn>", lambda e: self.ime())
        for w in (i, v, self.wait, self.foot):
            w.bind("<<Copy>>", self.copy)
        for w in (i, v, r, self.wait, self.foot, self.mark):
            w.bind("<MouseWheel>", self.wheel)
            w.bind("<Control-MouseWheel>", lambda e: self.zoom(2 if e.delta > 0 else -2))
        for w in (i, v, r):
            for key, step in (("equal", 2), ("plus", 2), ("KP_Add", 2), ("minus", -2), ("KP_Subtract", -2), ("0", 0)):
                w.bind(f"<Control-{key}>", lambda e, by=step: self.zoom(by))
        i.bind("<Prior>", lambda e: self.page(-1))
        i.bind("<Next>", lambda e: self.page(1))
        i.bind("<Control-End>", lambda e: self.bottom())
        v.bind("<ButtonRelease-1>", lambda e: self.root.after_idle(self.inp.focus_set))
        v.bind("<Key>", lambda e: None if e.state & 4 else (self.inp.focus_set(), self.type(e.char) if e.char and e.char.isprintable() else None, "break")[-1])
        for w in (self.mark, self.foot, self.wait, self.work, self.clip):
            w.bind("<ButtonRelease-1>", lambda e: self.inp.focus_set())
        self.link.bind("<Button-1>", lambda e: (self.t.switch and threading.Thread(target=self.t.switch, daemon=True).start(), "break")[-1])
        self.bar.bind("<B1-Motion>", self.drag)
        self.bar.bind("<Button-1>", lambda e: setattr(self, "grab", e.y))

    def composing(self) -> bool:
        """Check for active IME composition. Enter selects a candidate during composition instead of submitting."""
        h = u32.GetFocus()
        c = imm.ImmGetContext(h) if h else None
        if not c:
            return False
        try:
            return imm.ImmGetCompositionStringW(c, 8, None, 0) > 0
        finally:
            imm.ImmReleaseContext(h, c)

    def ime(self) -> None:
        """Show the pinyin composition at the caret in the same font size as the main text."""
        class LOGFONTW(ctypes.Structure):
            _fields_ = [("height", ctypes.c_long), *((n, ctypes.c_long) for n in ("width", "esc", "orient", "weight")), ("flags", ctypes.c_byte * 8), ("face", ctypes.c_wchar * 32)]
        h = u32.GetFocus()
        c = imm.ImmGetContext(h) if h else None
        if c:
            f = LOGFONTW(height=-2 * self.cell, weight=400, face=self.zh.actual("family")[:31])
            imm.ImmSetCompositionFontW(c, ctypes.byref(f))
            imm.ImmReleaseContext(h, c)

    def text(self) -> str:
        """Return the input with placeholders expanded to the original text."""
        s = self.inp.get("1.0", "end-1c")
        for sign, full in self.pasted.items():
            s = s.replace(sign, full)
        return s

    def brief(self, s: str) -> str:
        if len(s) <= LONG and s.count("\n") < 4 * MOST:
            return s
        sign = next((k for k, v in self.pasted.items() if v == s), "")
        if not sign:
            n, lines = len(self.pasted) + 1, s.count("\n")
            sign = L(f"[粘贴的文字 #{n} · {len(s)} 字]", f"[Pasted text #{n} +{lines} lines]" if lines else f"[Pasted text #{n} · {len(s)} characters]")
            self.pasted[sign] = s
        return sign

    def type(self, s: str) -> str:
        if self.inp.tag_ranges("sel"):
            self.inp.delete("sel.first", "sel.last")
        self.inp.insert("insert", s)
        self.inp.see("insert")
        return "break"

    def fill(self, s: str) -> None:
        previous = self.text()
        forget = previous and (self.t.sensitive or connect.contains_key(previous))
        self.inp.delete("1.0", "end")
        if forget:
            self.inp.edit_reset()
            self.pasted = {k: v for k, v in self.pasted.items() if v not in previous}
            self.draft = ""
        self.inp.insert("1.0", self.brief(s))
        self.inp.mark_set("insert", "end")
        self.modified()

    def _pending(self) -> bool:
        """Check under the queue lock so take() cannot move a message between checks."""
        return bool(self.t.sent or self.t.taken or self.t.busy or self.busy or not self.t.still.is_set())

    def modified(self, e=None) -> None:
        if e and not self.inp.edit_modified():
            return
        self.inp.edit_modified(False)
        previous = self.t.box
        self.t.box, s = self.text(), self.inp.get("1.0", "end-1c")
        # Track the first edit, including a partial command typed before rendering
        # finished. fill() and history recall do not count as typing.
        if not e or not s:
            self.draft_revision = None
        elif not previous:
            with self.t.lock:
                self.draft_revision = None if self._pending() else self.t.revision
        if s:
            self.pick(-1)
        self.inp.tag_remove("zh", "1.0", "end")
        for n, line in enumerate(s.split("\n"), 1):
            at = 0
            for piece, zh in _runs(line):
                if zh:
                    self.inp.tag_add("zh", f"{n}.{at}", f"{n}.{at + _units(piece)}")
                at += _units(piece)
        self.ask_menu(s)
        self.layout()
        self.inp.see("insert")

    def paste(self, e=None) -> str:
        try:
            s = self.root.clipboard_get()
        except self.tk.TclError:
            return "break"
        if self.t.unsafe_paste(s):
            self.draft_revision = None
            return "break"
        return self.type(self.brief(s.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")))

    def enter(self, e=None) -> str:
        if self.composing():
            return "break"
        if self.menu and self.asked == self.text() and getattr(self, "menu_selected", False):
            return self.choose(True)
        return self.send()

    def send(self) -> str:
        raw = self.text()
        typed = raw.strip()
        s = typed or (self.options[self.picked][1] if 0 <= self.picked < len(self.options) else "")
        if not s:
            return "break"
        fresh = self.t.reply(s)
        remember = typed and not fresh and not self.t.sensitive and not connect.contains_key(s)
        # A question can be waiting for take(), collected before the spinner starts,
        # or finished while its preview is still rendering. Never queue consent behind it.
        with self.t.lock:
            blocked = (self.t.resetting is not None or self.t.unsafe_paste(raw) or fresh and (
                self._pending() or typed and self.draft_revision != self.t.revision))
            if not blocked:
                self.t.sent.append(s)
        self.draft_revision = None
        self.pick(-1)
        if blocked:
            self.fill("")
            return "break"
        if remember:
            self.past = [x for x in self.past if x != s] + [s]
        self.options = []  # Already answered. Wait for the next question.
        self.back, self.draft, self.stick = 0, "", True
        self.slow.clear()
        self.step(0)
        self.fill("")
        return "break"

    def escape(self, e=None) -> str:
        if self.composing():
            return "break"
        if self.menu:
            self.menu, self.shut = [], self.text()
            self.layout()
        elif self.picked >= 0:
            self.pick(-1)
        else:
            self.t.esc = self.t.esc or bool(self.t.busy)
            self.rush()
        return "break"

    def updown(self, by: int) -> str | None:
        if self.menu:
            self.chosen = (self.chosen + by) % len(self.menu)
            self.menu_selected = True
            self.layout()
            return "break"
        if self.options and not self.t.box and not self.back and self.at_para >= len(self.all):
            self.pick((self.picked + by) % len(self.options) if self.picked >= 0 else 0 if by > 0 else len(self.options) - 1)
            self.thumb()
            return "break"
        edge = "1.0" if by < 0 else "end-1c"
        if self.inp.compare("insert display linestart", "!=", f"{edge} display linestart"):
            return None  # Allow normal vertical navigation in multiline input.
        if self.t.sensitive or connect.contains_key(self.text()):
            return "break"
        history = ("\n".join(x) for who, x in self.entries if who == "我")
        mine = [x for x in (self.past or history) if not self.t.reply(x.strip())]
        if by < 0 and self.back < len(mine):
            self.draft = self.draft if self.back else self.text()
            self.back += 1
        elif by > 0 and self.back:
            self.back -= 1
        else:
            return "break"
        self.shut = mine[-self.back] if self.back else ""
        self.fill(mine[-self.back] if self.back else self.draft)
        return "break"

    # ---------- / and @ ----------

    def ask_menu(self, s: str) -> None:
        # A delayed search for an earlier prefix must never replace the current draft.
        self.menu, self.menu_selected = [], False
        if not self.t.menu_of or not s or s[0] not in "/@／＠" or "\n" in s or s == self.shut:
            self.menu, self.asked = [], ""
            return
        self.asked = s
        out, ask = self.answers, self.t.menu_of

        def run() -> None:  # File searches can be slow. Keep input responsive.
            try:
                out.put((s, [(str(a), str(b)) for a, b in ask({"／": "/", "＠": "@"}.get(s[0], s[0]) + s[1:])]))
            except Exception:
                out.put((s, []))
        threading.Thread(target=run, daemon=True).start()

    def menu_came(self, s: str, rows: list) -> None:
        if s == self.asked and s == self.text():
            self.menu, self.chosen = rows, 0
            self.layout()

    def choose(self, go: bool) -> str:
        if not self.menu or self.asked != self.text():
            return "break"
        pick = self.menu[self.chosen][0]
        self.menu, self.asked = [], ""
        self.shut = pick if pick.startswith("/") else pick + " "
        self.fill(self.shut)
        return self.send() if go and pick.startswith("/") else "break"

    # ---------- Scrollback ----------

    def zoom(self, by: int) -> str:
        """Reflow only this terminal and leave the global SPSS font unchanged."""
        size = max(11, min(28, self.t.size + by)) if by else SIZE
        if size != self.t.size:
            self.t.size = size
            self.dress(self.dpi)
            self.said = None
            self.layout()
            self.ime()
        return "break"

    def wheel(self, e) -> str:
        self.view.yview_scroll(round(-e.delta / 120 * 3 * self.tall), "pixels")
        return self.looked()

    def page(self, by: int) -> str:
        self.view.yview_scroll(by * max(self.tall, self.high - 2 * self.tall), "pixels")
        return self.looked()

    def bottom(self) -> str:
        self.view.yview_moveto(1.0)
        return self.looked()

    def drag(self, e) -> None:
        h = self.high
        a, b = self.view.yview()
        self.view.yview_moveto(a + (e.y - self.grab) / max(1, h - self.bar.winfo_height()) * (1 - (b - a)))
        self.looked()

    def looked(self) -> str:
        """Suspend auto-scroll when the user scrolls up and resume at the bottom."""
        self.stick = self.view.yview()[1] >= 0.9999
        self.thumb()
        return "break"

    def copy(self, e=None) -> str:
        for w in (self.inp, self.view):
            at = w.tag_ranges("sel")
            if at:
                s = _hard(w, str(at[0]), str(at[1])) if w is self.view else w.get(*at)
                if s:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(s)
                break
        return "break"


def _units(s: str) -> int:
    return len(s) + sum(c > "\uffff" for c in s)  # Tk counts an emoji as two characters.


def _runs(text: str) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    for c, zh in zip(text, chinese(text)):
        if out and out[-1][1] == zh:
            out[-1] = (out[-1][0] + c, zh)
        else:
            out.append((c, zh))
    return out


def _hard(w, a: str, b: str) -> str:
    """Return the selection without automatic line breaks or the indentation they add."""
    out, on = [], "soft" in w.tag_names(a)
    for kind, value, _ in w.dump(a, b, text=True, tag=True):
        if value == "soft":
            on = kind == "tagon"
        elif kind == "text" and not on:
            out.append(value)
    return "\n".join(x.rstrip() for x in "".join(out).split("\n")).strip("\n")
