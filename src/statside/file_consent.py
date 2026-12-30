"""Ephemeral, single-turn access to one file next to the active dataset."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import word
from .data import DataError
from .lang import L


def expired():
    return DataError(L("文件、数据或聊天已变化。请重新选择文件。", "The file, data or chat changed. Select the file again."))


def menu_action(desk, path):
    """Bind a finder result to the file that was listed, including outside the project."""
    def identity():
        try:
            if not path.is_file() or path.absolute() != path.resolve(strict=True):
                return None
            return word._identity(path.stat())
        except (OSError, RuntimeError):
            return None

    original = identity()

    def select():
        if original is None or original != identity():
            raise expired()
        desk.load(path)

    return select


def _identity(desk, path: Path):
    # Do not open the document while asking for permission.
    try:
        if (not desk.data.get("path") or path.parent != desk.folder().resolve()
                or path.resolve(strict=True) != path or not path.is_file()):
            raise expired()
        return word._identity(path.stat())
    except (OSError, RuntimeError):
        raise expired() from None


@dataclass(frozen=True)
class Request:
    kind: str
    path: Path
    question: str
    binding: tuple = field(repr=False)
    identity: tuple

    @classmethod
    def capture(cls, desk, kind, path, question):
        path = path.absolute()
        # The same Brain can select a different provider between prompt and click.
        # Keep this frozen provider in memory only, out of repr and chat history.
        binding = desk._publication_source(), desk.brain, desk._scope_provider()
        return cls(kind, path, question, binding, _identity(desk, path))

    def _check_binding(self, desk):
        source, brain, provider = self.binding
        if (brain is not desk.brain or source != desk._publication_source() or provider != desk._scope_provider()
                or self.identity != _identity(desk, self.path)):
            raise expired()

    def check(self, desk):
        # The active values can change without changing the SPSS name or path.
        self._check_binding(desk)
        desk.s.require_live(desk.setup)
        self._check_binding(desk)

    def document(self, desk):
        if self.kind != "read":
            raise expired()
        self.check(desk)
        source, body = word.snapshot(self.path)
        self._check_binding(desk)
        if source.identity != self.identity:
            raise expired()
        return source, body
