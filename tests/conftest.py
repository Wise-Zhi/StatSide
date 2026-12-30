import os
import sys
import tempfile
from copy import deepcopy
from pathlib import Path

import pytest

os.environ.setdefault("STATSIDE_LANG", "zh")  # Keep tests independent of the machine's language.
os.environ["STATSIDE_HOME"] = tempfile.mkdtemp(prefix="statside-test-")  # Never read from or write to real user folders.

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "sample"))
import make_sample  # noqa: E402

from statside.server import Session  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def sample_files():
    if not (make_sample.HERE / "焦虑问卷_模拟.xlsx").exists():
        make_sample.main()


def opened(ext):
    s = Session()
    p = s.open(f"问卷{ext}", (make_sample.HERE / f"焦虑问卷_模拟{ext}").read_bytes())
    if ext == ".xlsx":
        p["scales"][0]["name"], p["scales"][1]["name"] = "焦虑", "社会支持"
    # The simulated questionnaire has an explicit key in sample/make_sample.py.
    scales = deepcopy(p["scales"])
    for scale, high in zip(scales, (5, 7), strict=True):
        scale.update(min=1, max=high)
    age = next(v["name"] for v in p["variables"] if "年龄" in v["label"])
    setup = {"scales": scales, "missing": [{"variable": age, "value": 999}]}
    return s, p, setup


@pytest.fixture(params=[".sav", ".xlsx"])
def survey(request):
    return opened(request.param)


@pytest.fixture
def preserve_ui_language():
    """A question may change translated constants as well as the active locale."""
    from statside import lang
    previous = lang.now
    lang.use("zh")
    try:
        yield
    finally:
        lang.use(previous)


@pytest.fixture
def sav():
    return opened(".sav")


@pytest.fixture
def scripted_model(monkeypatch):
    """Opt in to a canned provider reply. No change to the unconfigured path."""
    import json
    from replay import replay_plan
    from statside import ai, connect

    sessions = {}

    def respond(cfg, messages, timeout):
        session, setup = sessions[id(cfg)]
        question = messages[-1]["content"]
        if len(messages) >= 5 and question.startswith(("这个计划不成立", "This plan does not work")):
            question = messages[-3]["content"]
        setup = setup() if callable(setup) else setup
        setup = setup or {"scales": session.profile["scales"], "missing": []}
        return json.dumps(replay_plan(question, session.profile, setup), ensure_ascii=False)

    def attach(session, setup=None):
        session.config = ai.Config("test-provider", "https://testing.invalid")
        sessions[id(session.config)] = session, setup
        monkeypatch.setattr(ai, "_post", respond)
        monkeypatch.setattr(connect, "require_inference", lambda h, **_: None)
        return session

    return attach
