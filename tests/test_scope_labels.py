"""Score names in model replies have to identify one specific, configured measurement."""
import json

import pytest

from statside import scope_review
from test_confirmed_scope import client, proposal  # noqa: F401
from test_desk import ask, me, my_files  # noqa: F401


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


def test_generated_title_in_real_correlation_preview(client):
    d, f, calls, options, start = client
    start()
    options["value"] = proposal() | {"targets": ["焦虑总分", "社会支持总分"]}
    ask(d, f, "确认范围")
    assert len(f.ran) == len(calls) == 1 and "r(146)" in " ".join(d.log[-1][1])


def test_unresolved_identifier_explains_why_the_scope_was_not_run(client):
    d, f, calls, options, start = client
    start()
    options["value"] = proposal() | {"targets": ["未知名称", "社会支持总分"]}
    ask(d, f, "确认范围")
    assert len(calls) == 1 and not f.ran and not d.s.done and d.s.analysis_hold
    explanation = " ".join(d.log[-1][1])
    assert "名称" in explanation and "未提交" in explanation and "未知名称" not in explanation
    for q in ("/check", "看语法", "写报告"):
        ask(d, f, q)
        assert not f.ran and not d.mine() and len(calls) == 1
