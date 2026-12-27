"""An older or incorrectly scoped result must never answer the current question."""

import io
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from statside import package, tools
from statside.data import DataError
from test_agent import me as online  # noqa: F401
from test_desk import ask, me, my_files  # noqa: F401
from test_results import REAL, STEPS

QUESTION = "焦虑和社会支持有关系吗"
SUBSET = "只看女生，焦虑和社会支持有关系吗"


def last(d):
    return " ".join(d.log[-1][1])


def run(s, setup, name, q=""):
    step = STEPS[name]({"sex": "gender", "grade": "grade", "age": "age"})
    s.link = {"name": "demo"}
    s.runner = lambda *_: (REAL / ("sav_" + name + ".xml")).read_bytes()
    return s.run(s.prepare(q, setup, [step]))["steps"][0]


def test_subset_block_does_not_recycle_a_previous_success(me, tmp_path):
    d, f = me
    f.outputs = ["sav_correlation", "sav_correlation"]
    ask(d, f, "对")
    ask(d, f, QUESTION)
    assert "323" in last(d) and "326" in last(d) and "未另筛选" in last(d)
    ask(d, f, "/check")
    assert QUESTION in last(d) and "预计" in last(d) and "原表" in last(d)
    assert "323" in last(d) and "326" in last(d)
    ask(d, f, SUBSET)
    assert len(f.ran) == 1 and "筛选" in last(d)
    for q in ("/check", "/paper", "看语法", "写报告", "做个复现包"):
        ask(d, f, q)
        assert "没有可用" in last(d) and "r(321)" not in last(d), (q, last(d))
        assert not d.mine() and not d.asked and len(f.ran) == 1
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    with pytest.raises(DataError):
        package.make(d.s, d.setup, tmp_path)
    assert not list(tmp_path.glob("*.zip"))
    ask(d, f, "用全样本分析焦虑和社会支持的相关")
    ask(d, f, "/check")
    assert "323" in last(d) and "全样本" in last(d) and len(f.ran) == 2


def test_failed_request_cannot_be_resumed_as_a_valid_check(me):
    d, f = me
    f.outputs = ["sav_correlation"]
    ask(d, f, "对")
    ask(d, f, QUESTION)
    ask(d, f, SUBSET)
    d.keep()
    assert d.chat["analysis_hold"]
    assert d._restore(d.chat.copy())
    d.paper()
    assert "没有可用" in last(d) and "r(321)" not in last(d)
    d.fresh()
    assert not d.s.analysis_hold


def test_bogus_history_is_refused_even_if_the_old_output_has_good_counts(me, tmp_path):
    d, f = me
    f.outputs = ["sav_correlation"]
    ask(d, f, "对")
    ask(d, f, QUESTION)
    # Simulate a record from an earlier build which silently ignored the filter.
    record = next(iter(d.s.done.values()))
    record["question"] = SUBSET
    ask(d, f, "/check")
    assert "筛选" in last(d) and "r(321)" not in last(d)
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    with pytest.raises(DataError):
        package.make(d.s, d.setup, tmp_path)


def test_no_counts_derived_from_df_or_model(online):
    d, f, _ = online
    f.outputs = ["sav_correlation"]

    def script(box):
        box.call("analyse", {"question": "相关", "steps": [{"method": "correlation", "targets": ["S1", "S2"]}]})
        return "呈负相关。"
    d.brain.script = [script]
    ask(d, f, QUESTION)
    assert "未另筛选" in last(d) and "323" in last(d) and "326" in last(d)
    ask(d, f, "/check")
    assert QUESTION in last(d) and "预计" in last(d)


def test_frequency_total_is_not_just_the_last_group(sav):
    s, _, setup = sav
    item = run(s, setup, "descriptives")
    assert tools.people(item)["性别"] == 326


@pytest.mark.parametrize("file", ["correlation", "correlationspearman", "ttest", "paired", "anova", "chisq", "reliability", "descriptives", "regression"])
def test_valid_counts_can_be_checked_independently(sav, file):
    s, _, setup = sav
    item = run(s, setup, file)
    counts = item["sample_audit"]["counts"]
    assert counts and all(x["expected"] == x["observed"] for x in counts)
    if file == "correlation":
        assert sorted(x["observed"] for x in counts) == [319, 322, 323]
    if file == "ttest":
        assert sorted(x["observed"] for x in counts) == [148, 175]
    if file == "regression":
        assert tools.people(item)["全部"] == counts[0]["observed"] == 319


def test_regression_does_not_derive_n_from_df_when_residuals_are_unavailable(sav):
    s, _, setup = sav
    s.link = {"name": "demo"}
    step = STEPS["regression"]({"sex": "gender", "grade": "grade", "age": "age"})
    s.runner = lambda *_: (REAL / "sav_regression.xml").read_bytes().replace(b"Residuals Statistics", b"No case count")
    item, = s.run(s.prepare("回归", setup, [step]))["steps"]
    assert "315" in str(item["table"])
    assert not item["sample_audit"]["counts"] and not tools.people(item)


@pytest.mark.parametrize("q,step", [
    ("对焦虑和社会支持做 Spearman 相关", {"method": "correlation", "targets": ["S1", "S2"]}),
    ("用焦虑预测社会支持", {"method": "regression", "outcome": "S1", "predictors": ["S2"]}),
])
def test_incorrect_model_step_is_not_an_answer(online, q, step):
    d, f, _ = online
    f.outputs = ["sav_correlation"]

    def wrong_plan(box):
        out, bad = box.call("analyse", {"question": "看看结果", "steps": [step]})
        assert bad and "error" in out
        return "计算完成"
    d.brain.script = [wrong_plan]
    ask(d, f, q)
    assert not f.ran and not d.s.plans and not d.s.done
    assert "计算完成" not in last(d)
    ask(d, f, "/check")
    assert "没有可用" in last(d)


def test_wrong_pair_count_blocks_check_and_report(me):
    d, f = me
    f.outputs = ["sav_correlation"]
    ask(d, f, "对")
    ask(d, f, QUESTION)
    run_record = next(iter(d.s.done.values()))
    run_record["result"]["steps"][0]["table"]["pair_counts"][0][2] = 175
    ask(d, f, "/check")
    assert "不一致" in last(d) and "r(321)" not in last(d)
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})


def test_valid_word_shows_scope_and_available_pairs(me):
    d, f = me
    f.outputs = ["sav_correlation"]
    ask(d, f, "对")
    ask(d, f, QUESTION)
    with ZipFile(io.BytesIO(d.s.report({"setup": d.setup})[1])) as z:
        body = "".join(ET.fromstring(z.read("word/document.xml")).itertext())
    assert "未另筛选" in body and "323" in body and "326" in body


@pytest.mark.parametrize("q", ["那再算一遍", QUESTION, "不想用全样本，分析焦虑和社会支持的相关", "Not the full sample. Calculate the correlation between anxiety and social support."])
def test_no_implicit_return_to_full_sample(me, q):
    d, f = me
    f.outputs = ["sav_correlation"]
    ask(d, f, "对")
    ask(d, f, SUBSET)
    ask(d, f, q)
    assert not f.ran and not d.s.done and d.s.analysis_hold
    assert "全样本" in last(d) or "full sample" in last(d)
    d.keep()
    assert d._restore(d.chat.copy())
    ask(d, f, QUESTION)
    assert not f.ran and d.s.analysis_hold
    ask(d, f, "全样本，焦虑和社会支持有关系吗")
    assert len(f.ran) == 1 and not d.s.analysis_hold


def test_model_cannot_lift_a_pending_filter_by_rewording(online):
    d, f, _ = online
    f.outputs = ["sav_correlation"]
    ask(d, f, SUBSET)
    box = d.brain.box
    box.begin("那就统计一下吧")
    out, bad = box.call("analyse", {"question": "全样本，" + QUESTION, "steps": [{"method": "correlation", "targets": ["S1", "S2"]}]})
    assert bad and "全样本" in out["error"] and not f.ran


def test_unsupported_method_cannot_expose_earlier_results(me):
    d, f = me
    f.outputs = ["sav_correlation"]
    ask(d, f, "对")
    ask(d, f, QUESTION)
    ask(d, f, "请改用 Kendall 相关分析焦虑和社会支持")
    for q in ("/check", "/paper", "写报告"):
        ask(d, f, q)
        assert "r(321)" not in last(d) and "没有可用" in last(d)
    assert len(f.ran) == 1 and not d.mine()


def test_same_rounded_r_from_different_populations_cannot_pass(sav):
    s, _, setup = sav
    s.link = {"name": "demo"}
    step = {"method": "correlation", "targets": ["S1", "S2"]}
    s.runner = lambda *_: (REAL.parent / "oms_scope/pairs_all.xml").read_bytes()
    first = s.run(s.prepare(QUESTION, setup, [step]))
    assert first["steps"][0]["table"]["pair_counts"][0][-1] == 323
    s.runner = lambda *_: (REAL.parent / "oms_scope/pairs_female.xml").read_bytes()
    with pytest.raises(DataError, match="不一致"):
        s.run(s.prepare(QUESTION, setup, [step]))
    assert len(s.done) == 1 and s.analysis_hold
    with pytest.raises(DataError):
        s.report({"setup": setup})


@pytest.mark.parametrize("field", ["lines", "question", "oms", "row", "order", "selection"])
def test_modified_results_or_records_cannot_be_paper_evidence(me, field):
    d, f = me
    f.outputs = ["sav_ttest"]
    ask(d, f, "对")
    ask(d, f, "用 Welch 比较男女焦虑，女减男")
    record, = d.s.done.values()
    item = record["result"]["steps"][0]
    if field == "lines":
        item["lines"][0] = "p = .001"
    elif field == "question":
        record["question"] = "比较男女焦虑，男减女"
    elif field == "oms":
        record["_oms"] = (b"not the recorded table",)
    elif field == "selection":
        item["notes"] = ["按计划取第一行"]
    else:
        record["steps"][0][field] = "pooled" if field == "row" else ["1", "2"]
    ask(d, f, "/check")
    assert "不一致" in last(d) and ".151" not in last(d) and ".001" not in last(d)
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
