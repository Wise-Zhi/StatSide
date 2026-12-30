"""Score names in model replies have to identify one specific, configured measurement."""
import json

import pytest

from statside import scope_review
from test_confirmed_scope import SPLIT
from test_desk import ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401


def model_reply(sav, token, **changes):
    s, _, setup = sav
    text = "分年级做男女焦虑总分的独立样本 t 检验。"
    desired = dict(method="ttest", mode="split", field="grade", levels=["大一", "大二", "大三", "大四"],
                   limit=0, group="gender", targets=["S1"], outcome="", predictors=[])
    data = s.profile
    if extra := changes.pop("extra", None):
        data = {**data, "variables": [*data["variables"], data["variables"][0] | extra]}
    setup["scales"][0].update(changes)
    reply = {**desired, "targets": [token]}
    def review(instructions, payload):
        assert set(json.loads(payload)) == {"question", "scales", "variables"}
        return json.dumps(reply)
    return scope_review._interpret(None, text, data, setup, reviewer=review, procedure=True)


@pytest.mark.parametrize("token", ["S1", "S1_score", "焦虑", "焦虑总分", "焦虑 total score"])
def test_displayed_sum_resolves_without_changing_the_question(sav, token):
    assert model_reply(sav, token)["targets"] == ["S1"]


@pytest.mark.parametrize("token", ["焦虑总分", "焦虑 total score"])
def test_total_cannot_authorize_a_mean(sav, token):
    assert model_reply(sav, token, score="mean")["targets"] == [None]


@pytest.mark.parametrize("token", ["焦虑均分", "焦虑 mean score"])
def test_mean_requires_matching_scoring(sav, token):
    assert model_reply(sav, token)["targets"] == [None]
    assert model_reply(sav, token, score="mean")["targets"] == ["S1"]


@pytest.mark.parametrize("token", ["焦虑平均分", "总分", "焦虑总", "焦虑原始分", "焦虑总分2", "anxiety"])
def test_no_fuzzy_label_matching(sav, token):
    assert model_reply(sav, token)["targets"] == [None]


def test_generated_label_cannot_shadow_variables_or_other_scales(sav):
    assert model_reply(sav, "焦虑总分", extra={"name":"Qextra", "label":"焦虑总分", "role":"item"})["targets"] != ["S1"]
    assert model_reply(sav, "S1_score", extra={"name":"s1_score", "label":"其他", "role":"item"})["targets"] != ["S1"]
    sav[2]["scales"][1]["name"] = "焦虑总分"
    assert model_reply(sav, "焦虑总分")["targets"] == [None]


def split_by_gender(title):
    return dict(method="correlation", mode="split", field="gender", levels=["男", "女"],
                targets=[title, "社会支持总分"], kind="pearson", controls=[])


def test_generated_title_in_real_correlation_preview(typed):
    d, f = typed.d, typed.f
    offer = typed.propose(SPLIT, split_by_gender("焦虑总分"), "propose_scope")
    assert offer.sample["targets"] == ["S1", "S2"] and "确认范围" in " ".join(d.log[-1][1])
    f.outputs = ["../oms_scope/selected_both"]
    typed.confirm(offer, allow=True)
    assert len(f.ran) == len(typed.reviews) == 1
    assert all(t in " ".join(d.log[-1][1]) for t in ("r(146)", "r(173)"))


def test_unresolved_identifier_explains_why_the_scope_was_not_run(typed):
    d, f = typed.d, typed.f
    result, bad = typed.send(SPLIT, "propose_scope", split_by_gender("未知名称"))
    assert bad and "error" in result and not d._scope_offer and not typed.reviews
    assert len(typed.turns) == 1 and not f.ran and not d.s.done and d.s.analysis_hold
    explanation = " ".join(d.log[-1][1])
    ask(d, f, "/check")
    assert "r(146)" not in str(d.log[-1])
    for q, tool, args in (("看语法", "show_result", {"view": "syntax", "record_ref": "SS-NOTFOUND"}),
                          ("写报告", "preview_report", {"ids": ["SS-NOTFOUND"], "format": "word"})):
        assert typed.send(q, tool, args)[1]
        assert not f.ran and not d.mine() and not d.offer and not typed.reviews
    assert "名称" in explanation and "未提交" in explanation and "未知名称" not in explanation, explanation
