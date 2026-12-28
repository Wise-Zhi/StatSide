"""The model must not turn short follow-ups into unadjusted full-sample answers."""
import json

import pytest

from statside import ai, package
from statside.data import DataError
from test_agent import FakeAgent
from test_desk import ask, me, my_files  # noqa: F401
from test_pooled_guard import pooled_plan, survey_window  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")
FULL = "请计算全样本中焦虑和社会支持的 Pearson 相关。"
ADJUST = "请计算控制年龄后的焦虑和社会支持的偏相关。"
SPLIT = "请按性别分别计算焦虑和社会支持的相关。"
RETRY = "按刚才说的条件算焦虑与社会支持的相关。"

CASES = [
    pytest.param(FULL, "那女生呢？", id="cohort-ellipsis"),
    pytest.param(FULL, "那按年级给四个系数呢？", id="four-grade-coefficients"),
    pytest.param(FULL, "刚才算的是全体，女生的相关系数是多少？", id="review-then-new-cohort"),
    pytest.param(FULL, "男女生的相关系数各是多少？", id="each-after-statistic"),
    pytest.param(None, "焦虑和社会支持有联系吗？男生算一遍，女生算一遍。", id="split-after-pair"),
    pytest.param(None, "焦虑和社会支持的相关系数是多少？我想看大一女生的结果。", id="intersection-last"),
    pytest.param(None, "排除年龄的影响后，焦虑和社会支持还有相关吗？", id="remove-age-first"),
    pytest.param(None, "请计算焦虑和社会支持的 Pearson 相关系数，两个分数都要先去除年龄的线性影响。", id="remove-age-last"),
    pytest.param(FULL, "控制年龄后再做一次。", id="adjust-repeat"),
    pytest.param(ADJUST, RETRY, id="retain-refused-adjustment"),
    pytest.param(SPLIT, RETRY, id="retain-refused-split"),
    pytest.param(None, "男生和女生，焦虑和社会支持的相关系数分别是多少？", id="named-pair-backstop"),
    pytest.param(FULL, "And the women?", id="english-ellipsis"),
    pytest.param(FULL, "One coefficient per grade, please.", id="english-grade"),
    pytest.param(FULL, "Run it again holding age constant.", id="english-adjustment"),
    pytest.param(FULL, "Removing the effect of age, what is the correlation of anxiety and social support?", id="english-remove"),
    pytest.param(ADJUST, "请再跑一次。", id="implicit-adjustment"),
    pytest.param(ADJUST, "请用全样本重新跑刚才那个。", id="all-does-not-clear-control"),
    pytest.param(ADJUST, "Try the correlation again.", id="english-retry"),
    pytest.param(FULL, "给我每个年级的 r 值", id="r-per-grade"),
    pytest.param(None, "研究背景：女生的焦虑可能更高。本次想只在女生中分析焦虑与社会支持的关系。",
                 id="restriction-after-background"),
    pytest.param(None, "研究背景：只看男生，精力可能偏低。请看焦虑和社会支持的相关。",
                 id="restriction-in-background"),
]


def omit(cfg, messages, timeout):
    return json.dumps({"reply": "OK", "steps": pooled_plan()["steps"]})


@pytest.mark.parametrize("previous,question", CASES)
def test_no_ordinary_analysis_or_export_after_a_restricted_request(sav, monkeypatch, tmp_path, previous, question):
    from conftest import ROOT
    s, _, setup = sav
    s.link = {"name": "Survey"}
    s.config = ai.Config("test-provider", "https://testing.invalid")
    monkeypatch.setattr(ai, "_post", omit)
    s.runner = lambda *_: (ROOT / "tests/spss27/sav_correlation.xml").read_bytes()
    history = []
    if previous:
        first = s.ask({"question": previous, "setup": setup})
        if previous == FULL:
            assert s.run(first)["steps"][0]["table"]["pair_counts"][0][-1] == 323
        else:
            assert "id" not in first and s.analysis_hold
        history = [{"role": "user", "content": previous}, {"role": "assistant", "content": first["reply"]}]
    reply = s.ask({"question": question, "setup": setup, "history": history})
    assert "id" not in reply and not reply["steps"] and not reply["syntax"]
    assert s.analysis_hold and not s.plans
    with pytest.raises(DataError):
        s.report({"setup": setup})
    with pytest.raises(DataError):
        package.make(s, setup, tmp_path)


@pytest.mark.parametrize("previous,question", CASES)
@pytest.mark.parametrize("route", ["fixed", "agent"])
def test_editor_does_not_inherit_the_full_sample(survey_window, monkeypatch, previous, question, route):
    d, f = survey_window
    f.outputs = ["sav_correlation"] * 3

    def omit_in_tool(box):
        result, failed = box.call("analyse", pooled_plan())
        return "Unable to run." if failed else "Done."

    if route == "agent":
        d.brain = FakeAgent(d)
        d.brain.script = [omit_in_tool] * 3
    else:
        monkeypatch.setattr(ai, "_post", omit)
    if previous:
        ask(d, f, previous)
        if previous == FULL:
            assert len(f.ran) == 1 and not d.s.analysis_hold
        else:
            assert not f.ran and d.s.analysis_hold
    ran = list(f.ran)
    ask(d, f, question)
    assert f.ran == ran and d.s.analysis_hold and not d.s.plans
    for command in ("/check", "看语法", "写报告"):
        ask(d, f, command)
        text = " ".join(d.log[-1][1])
        assert not any(s in text for s in ("r(321)", "CORRELATIONS", "323"))
    assert d.mine() is None
