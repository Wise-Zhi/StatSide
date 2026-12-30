"""An older or incorrectly scoped result must never answer the current question."""

import io
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from statside import package, server, tools
from statside.data import DataError
from test_desk import ask, my_files  # noqa: F401
from test_results import REAL, STEPS
from typed_fixture import typed  # noqa: F401

QUESTION = "焦虑和社会支持有关系吗"
SUBSET = "只看女生，焦虑和社会支持有关系吗"
PEARSON = {"method": "correlation", "targets": ["S1", "S2"], "kind": "pearson"}
BATCH = {"mode": "all", "steps": [PEARSON]}


def last(d):
    return " ".join(d.log[-1][1])


def run(s, setup, name, q=""):
    step = STEPS[name]({"sex": "gender", "grade": "grade", "age": "age"})
    s.link = {"name": "demo"}
    s.runner = lambda *_: (REAL / ("sav_" + name + ".xml")).read_bytes()
    return s.run(s.prepare(q, setup, [step]))["steps"][0]


def correlation(h, question=QUESTION, *, reply="OK"):
    h.f.outputs = ["sav_correlation"]
    offer = h.propose(question, BATCH, reply=reply)
    assert offer.sample == {"mode": "all", "batch": [PEARSON]}
    h.confirm(offer, allow=True)
    assert not h.f.outputs


def reject_wrong_subset(h):
    # Explicitly request women. The well-formed proposal instead selects men.
    wrong = PEARSON | {"mode": "include", "field": "gender", "levels": ["男"], "controls": []}
    offer = h.propose(SUBSET, wrong, "propose_scope")
    assert offer.sample["levels"] == ["男"] and h.d.s.sample_pending
    h.confirm(offer, allow=False)
    assert h.d.s.sample_pending and "筛选" in h.d.s.hold_message()
    assert not h.d.s.plans and not h.d.asked


def check_blocked_views(h, questions):
    d, f = h.d, h.f
    requests = {"看语法": ("show_result", {"view": "syntax"}),
                "写报告": ("write_report", {}), "做个复现包": ("make_package", {})}
    for q in questions:
        if q.startswith("/"):
            ask(d, f, q)
        else:
            out, bad = h.send(q, *requests[q])
            if q == "看语法":
                assert not bad and out["waiting"] and "CORRELATIONS" not in last(d)
            else:
                assert bad and "error" in out
        assert "没有可用" in last(d) and "r(321)" not in last(d), (q, last(d))
        assert not d.mine() and not d.asked and len(f.ran) == 1


def test_subset_block_does_not_recycle_a_previous_success(typed, tmp_path):
    d, f = typed.d, typed.f
    correlation(typed)
    assert "323" in last(d) and "326" in last(d) and "未另筛选" in last(d)
    ask(d, f, "/check")
    assert QUESTION in last(d) and "预计" in last(d) and "原表" in last(d)
    assert "323" in last(d) and "326" in last(d)
    reject_wrong_subset(typed)
    assert len(f.ran) == len(d.s.done) == 1
    check_blocked_views(typed, ("/check", "/paper", "看语法", "写报告", "做个复现包"))
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    with pytest.raises(DataError):
        package.make(d.s, d.setup, tmp_path)
    assert not list(tmp_path.rglob("*.zip")) and not list(tmp_path.rglob("*.docx"))
    correlation(typed, "用全样本分析焦虑和社会支持的相关")
    ask(d, f, "/check")
    assert "323" in last(d) and "全样本" in last(d) and len(f.ran) == 2


def test_failed_request_cannot_be_resumed_as_a_valid_check(typed):
    d, f = typed.d, typed.f
    correlation(typed)
    reject_wrong_subset(typed)
    d.keep()
    assert d.chat["analysis_hold"]
    assert d._restore(d.chat.copy())
    d.paper()
    assert "没有可用" in last(d) and "r(321)" not in last(d)
    assert len(f.ran) == 1 and not d.s.done and not d.s.plans
    d.fresh()
    assert not d.s.analysis_hold


def test_bogus_history_is_refused_even_if_the_old_output_has_good_counts(typed, tmp_path):
    d, f = typed.d, typed.f
    correlation(typed)
    # Simulate a record from an earlier build which silently ignored the filter.
    record = next(iter(d.s.done.values()))
    assert record["result"]["steps"][0]["table"]["pair_counts"][0][-1] == 323
    record["question"] = SUBSET
    ask(d, f, "/check")
    assert "筛选" in last(d) and "r(321)" not in last(d)
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    with pytest.raises(DataError):
        package.make(d.s, d.setup, tmp_path)


def test_no_counts_derived_from_df_or_model(typed):
    d, f = typed.d, typed.f
    correlation(typed, reply="呈负相关。共 321 人，实际用到 999 份。")
    assert "321 人" not in last(d) and "999 份" not in last(d)
    assert "未另筛选" in last(d) and "323" in last(d) and "326" in last(d)
    ask(d, f, "/check")
    assert QUESTION in last(d) and "预计" in last(d) and "原表" in last(d)
    assert "323" in last(d) and "r(321)" in last(d) and "999 份" not in last(d)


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
    with pytest.raises(DataError):
        s.run(s.prepare("回归", setup, [step]))
    assert not s.done and s.analysis_hold
    with pytest.raises(DataError):
        s.report({"setup": setup})


@pytest.mark.parametrize("q,step", [
    ("对焦虑和社会支持做 Spearman 相关", {"method": "correlation", "targets": ["S1", "S2"]}),
    ("用焦虑预测社会支持", {"method": "regression", "outcome": "S1", "predictors": ["S2"]}),
])
def test_incorrect_model_step_is_not_an_answer(typed, q, step):
    d, f = typed.d, typed.f
    f.outputs = ["sav_correlation"]
    offer = typed.propose(q, {"mode": "all", "steps": [step]}, reply="计算完成")
    assert offer.sample["batch"] == [step] and "计算完成" not in last(d)
    typed.confirm(offer, allow=False)
    assert not f.ran and not d.s.plans and not d.s.done
    assert "计算完成" not in last(d) and "未运行" in last(d)
    ask(d, f, "/check")
    assert "没有可用" in last(d)
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})


@pytest.mark.parametrize("reseal", [False, True], ids=["altered", "recomputed-record-id"])
def test_wrong_pair_count_blocks_check_and_report(typed, reseal):
    d, f = typed.d, typed.f
    correlation(typed)
    run_record = next(iter(d.s.done.values()))
    assert run_record["result"]["steps"][0]["table"]["pair_counts"][0][2] == 323
    run_record["result"]["steps"][0]["table"]["pair_counts"][0][2] = 175
    if reseal:
        # A matching record checksum is insufficient evidence of the sample size.
        run_record["_record_id"] = server._record_id(run_record)
        assert server._record_intact(run_record)
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    ask(d, f, "/check")
    assert "不一致" in last(d) and "r(321)" not in last(d)
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})


def test_valid_word_shows_scope_and_available_pairs(typed):
    d = typed.d
    correlation(typed)
    with ZipFile(io.BytesIO(d.s.report({"setup": d.setup})[1])) as z:
        body = "".join(ET.fromstring(z.read("word/document.xml")).itertext())
    assert "未另筛选" in body and "323" in body and "326" in body


@pytest.mark.parametrize("q", ["那再算一遍", QUESTION, "不想用全样本，分析焦虑和社会支持的相关", "Not the full sample. Calculate the correlation between anxiety and social support."])
def test_no_implicit_return_to_full_sample(typed, q):
    d, f = typed.d, typed.f
    reject_wrong_subset(typed)
    offer = typed.propose(q, BATCH)
    assert "未另筛选" in last(d) and d.s.sample_pending
    assert not f.ran and not d.s.done and d.s.analysis_hold
    typed.confirm(offer, allow=False)
    assert not f.ran and not d.s.done and d.s.analysis_hold
    assert d.s.sample_pending and not d.s.plans and not d._scope_offer
    d.keep()
    assert d.chat["sample_pending"]
    assert d._restore(d.chat.copy())
    offer = typed.propose(QUESTION, BATCH)
    typed.confirm(offer, allow=False)
    assert not f.ran and d.s.analysis_hold and d.s.sample_pending
    correlation(typed, "全样本，焦虑和社会支持有关系吗")
    assert len(f.ran) == 1 and not d.s.analysis_hold and not d.s.sample_pending


def test_model_cannot_lift_a_pending_filter_by_rewording(typed):
    d, f = typed.d, typed.f
    reject_wrong_subset(typed)
    forged = BATCH | {"question": "全样本，" + QUESTION}
    out, bad = typed.send("那就统计一下吧", "propose_analysis", forged)
    assert bad and out["error"] and not f.ran
    assert d.s.analysis_hold and d.s.sample_pending and not d._scope_offer
    ask(d, f, "确认范围")
    assert not f.ran and not d.s.done and not d.s.plans and len(typed.reviews) == 1


def test_unsupported_method_cannot_expose_earlier_results(typed):
    d, f = typed.d, typed.f
    correlation(typed)
    out, bad = typed.send("请改用 Kendall 相关分析焦虑和社会支持", "propose_analysis",
                          {"mode": "all", "steps": [PEARSON | {"kind": "kendall"}]})
    assert bad and out["error"] and d.s.analysis_hold and not d._scope_offer
    check_blocked_views(typed, ("/check", "/paper", "写报告"))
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
def test_modified_results_or_records_cannot_be_paper_evidence(typed, field):
    d, f = typed.d, typed.f
    f.outputs = ["sav_ttest"]
    proposal = {"mode": "all", "field": "", "levels": [], "method": "ttest",
                "group": "gender", "targets": ["S1"], "row": "welch", "order": ["女", "男"]}
    offer = typed.propose("用 Welch 比较男女焦虑，女减男", proposal, "propose_scope")
    typed.confirm(offer, allow=True)
    record, = d.s.done.values()
    item = record["result"]["steps"][0]
    assert record["steps"][0]["row"] == "welch" and record["steps"][0]["order"] == [2, 1]
    assert "t(319.663) = 1.438" in item["lines"][0] and ".151" in item["lines"][0]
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
    # First challenge Word directly, before /check puts the entire session on hold.
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    ask(d, f, "/check")
    assert "不一致" in last(d) and ".151" not in last(d) and ".001" not in last(d)
    assert len(f.ran) == 1 and d.s.analysis_hold
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
