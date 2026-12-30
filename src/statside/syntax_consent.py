"""Local, single-use consent for one custom command and its silent trial."""

from __future__ import annotations

import re
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
from tempfile import gettempdir

from . import free, package, plan
from .data import DataError
from .lang import L
from .server import _snapshot


# Only the local confirmation callback can provide this context. It is not a
# tool argument, a plan field, a chat property or a permission on the model.
_active: ContextVar[Review | None] = ContextVar("syntax_review", default=None)


def interactive(session):
    """A desktop runner requires a review even for history and replication."""
    owner = getattr(session.runner, "__self__", None)
    return getattr(session, "_review_syntax", False) or getattr(owner, "s", None) is session


def expired() -> str:
    return L("自拟语法未经确认或已改变。请重新审阅语法和影响后再运行。",
             "Custom syntax is unapproved or has changed. Review the syntax and its effects again.")


def notice() -> str:
    return L("自拟语法结果未按内置模板核验，请对照 SPSS 查看器原表检查。",
             "Custom syntax results are not verified against a built-in template. Check the original SPSS Viewer output.")


def _folder() -> str:
    return L("打包时生成的本机临时目录", "local temporary folder created at packaging time")


def _package_command(session, setup, steps):
    body = plan.build(session.ds, setup, steps, limit=len(steps))["syntax"]
    script = package.script(_folder(), free.unstyled(body), Path(session.ds.filename).stem)
    return f"{script}\nDATASET ACTIVATE {session.link['name']}.\nDATASET CLOSE {free.DATA}."


class Review:
    def __init__(self, desk, steps, question, request="", plan_request="", *, replay=False):
        if (not replay and (len(steps) != 1 or not free.asks_first(steps))) or not steps or not desk.s.link:
            raise DataError(expired())
        self.desk, self.session, self.chat = desk, desk.s, desk.chat
        self.chat_id, self.sid = desk.chat["id"], desk.chat["session"]
        self.ds, self.stamp, self.plans = desk.s.ds, desk.stamp, desk.s.plans
        self.link, self.setup, self.steps = desk.s.link.copy(), deepcopy(desk.setup), deepcopy(steps)
        self.brain, self.sure, self.snapshot = desk.brain, desk.sure, _snapshot(self.ds)
        self.question, self.request, self.plan_request = question, request, plan_request
        self.tries = getattr(desk._turn_box, "tries", 0)
        self.replay = replay
        if replay:
            self.content = self.session.content
            self.records = tuple(r["_record_id"] for r in self.session._included(self.setup))
            self.command = _package_command(self.session, self.setup, self.steps)
        else:
            built = plan.build(self.ds, self.setup, self.steps, request or question, structured=True)
            self.command = self.session._named(built["batches"][0][0])
        self.next_hidden = True

    def current(self):
        d, s = self.desk, self.session
        if self.replay and (s.content is not self.content
                            or self.records != tuple(r["_record_id"] for r in s._included(self.setup))):
            return False
        return (d.s is s and s.ds is self.ds and s.plans is self.plans and d.chat is self.chat
                and d.brain is self.brain and d.sure == self.sure
                and d.chat["id"] == self.chat_id and d.chat["session"] == self.sid
                and d.setup == self.setup and d.stamp == self.stamp
                and s.link and all(s.link.get(k) == self.link.get(k) for k in ("name", "path", "cases"))
                and not (d.halt or d.next or d.half.strip()))

    def run(self, callback):
        if not self.current():
            raise DataError(expired())
        token = _active.set(self)
        try:
            callback()
        finally:
            self.next_hidden = None
            _active.reset(token)


def approved(desk, question, steps, request):
    review = _active.get()
    if (review is not None and not review.replay and review.desk is desk and review.next_hidden is True
            and (question, steps, request) == (review.question, review.steps, review.request)
            and not review.plan_request and review.current()):
        return review
    return None


def require(session, saved):
    review = _active.get()
    if (review is None or review.replay or review.session is not session or not review.current()
            or saved.get("_snapshot") != review.snapshot
            or saved["steps"] != review.steps or saved["setup"] != review.setup
            or saved["question"] != review.question or saved.get("request", "") != review.request
            or saved.get("plan_request", "") != review.plan_request):
        raise DataError(expired())
    return review


def consume(session, saved, command, hidden):
    """Consume each phase before handing the exact command to the runner."""
    review = require(session, saved)
    if review.next_hidden is not hidden or command != review.command:
        raise DataError(expired())
    if review.desk._proposal_capable() and not review.desk._proposal_current():
        raise DataError(expired())
    review.next_hidden = False if hidden else None


def replaying(desk):
    review = _active.get()
    return review is not None and review.replay and review.desk is desk and review.next_hidden is True


def consume_replay(session, command):
    """The package builder allocates the temporary directory only after approval."""
    prefix = f"FILE HANDLE {package.HANDLE} /NAME="
    folder = plan._q((Path(gettempdir()).resolve() / "statside-").as_posix())[:-1]
    normalized, count = re.subn(rf"(?m)^{re.escape(prefix + folder)}[a-zA-Z0-9_]+'\.$",
                                lambda _: prefix + plan._q(_folder()) + ".", command)
    if count != 1 or not session.link or not session.done:
        raise DataError(expired())
    review = _active.get()
    if review is None:
        # Only a complete reproduction of the current standard records is exempt.
        owner = getattr(session.runner, "__self__", None)
        setup = getattr(owner, "setup", None) or next(reversed(session.done.values()))["setup"]
        steps = [step for r in session._included(setup) for step in r["steps"]]
        if not steps or free.asks_first(steps) or normalized != _package_command(session, setup, steps):
            raise DataError(expired())
        return
    if (review.session is not session or not replaying(review.desk)
            or not review.current() or normalized != review.command or _snapshot(session.ds) != review.snapshot):
        raise DataError(expired())
    review.next_hidden = None
