"""Replay simulated survey tables without a provider or a live SPSS session."""

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from statside import display, lang, package, report, scope_review, spss
from test_desk import me, my_files  # noqa: F401
from test_report import paragraphs


HERE = Path(__file__).parent
T = {"method": "ttest", "group": "gender", "targets": ["S1"]}


@pytest.fixture(params=["zh", "en"])
def client(me, request, preserve_ui_language, monkeypatch):
    d, _ = me
    lang.use(request.param)
    monkeypatch.setattr(spss, "home", lambda: None)
    return d


@pytest.mark.parametrize("question,source,method,stat", [
    ("只看女生，焦虑和社会支持有关系吗？", "pairs_female", "Pearson", "r(173) = −.34"),
    ("只看男生，计算焦虑和社会支持的 Spearman 相关。", "selected_rank_male", "Spearman", "rs(146)"),
    ("控制年龄以后，焦虑和社会支持还有相关吗？", "partial_age", "Pearson", "r(316)"),
], ids=["female-pearson", "male-spearman", "age-adjusted"])
def test_paper_names_the_verified_method_once_without_expanding_chat(client, question, source, method, stat):
    d = client
    steps = scope_review.steps_for(scope_review.match(question, d.s.profile, d.setup))
    d.s.runner = lambda *_: (HERE / "oms_scope" / f"{source}.xml").read_bytes()
    result = d.s.run(d.s.prepare_confirmed(question, d.setup, steps))
    first = d.tell(steps, result)
    assert sum(stat in line for line in first) == 1
    if source != "partial_age":
        assert any(lang.L("越高", "Higher") in line for line in first)
    line, = [line for line in d._verified_lines() if stat in line]
    assert line.count(method) == 1
    assert (lang.L("偏相关", "partial correlation") in line) == (source == "partial_age")
    assert ("Spearman" if method == "Pearson" else "Pearson") not in line


def comparison(d, order, row="welch", effect=True):
    root = ET.parse(HERE / "spss27" / "sav_ttest.xml").getroot()
    if not effect:
        command = root.find("{*}command")
        command.remove(command.find("{*}pivotTable[@subType='Independent Samples Effect Sizes']"))
    d.s.runner = lambda *_: ET.tostring(root)
    question = "比较男女焦虑" if row == "auto" else "比较男女焦虑，用 Welch"
    question += "，女减男" if order == [2, 1] else "，男减女"
    d.s.run(d.s.prepare(question, d.setup, [T | dict(order=order, row=row)]))
    record, = d.s.done.values()
    word = "\n".join(paragraphs(d.s.report({"setup": d.setup})[1]))
    return record, word, "\n".join(display.review_output(record))


def test_sample_overview_distinguishes_missing_cases_from_filters(client):
    record, word, _ = comparison(client, [2, 1])
    intro = word.split(lang.L("分析结果", "Results"))[0]
    assert lang.L("没有剔除", "none were excluded") not in intro
    assert "326" in intro and "323" in intro and lang.L("缺失", "missing") in intro
    assert lang.L("3 份因", "3 cases with") in intro
    assert lang.L("有效 323/326", "323/326 valid") in word
    assert "175" in word and "148" in word
    assert record["sample"] is None


def test_package_uses_the_same_verified_counts(client):
    record, _, _ = comparison(client, [2, 1])
    readme = package._readme("Survey", client.s, [record], [], "", False, False, False)
    tables = package._tables([record])
    assert lang.L("没有剔除", "none excluded") not in readme
    assert "323" in readme and lang.L("缺失", "missing") in readme
    assert tables.count(lang.L("有效 323/326", "323/326 valid")) == 1


@pytest.mark.parametrize("case", ["scoped", "merged", "complete", "one_missing"])
def test_sample_summary_uses_only_the_applicable_denominator(client, case):
    record, _, _ = comparison(client, [2, 1])
    item, = record["result"]["steps"]
    sections = [dict(item, title="Test")] * (2 if case == "merged" else 1)
    total = {"complete": 323, "one_missing": 324}.get(case, 326)
    doc = report.build(dict(rows=total, scoped=case == "scoped", sections=sections))
    intro = "\n".join(paragraphs(doc)).split(lang.L("分析结果", "Results"))[0]
    assert lang.L("3 份因", "3 cases with") not in intro
    if case == "scoped":
        assert lang.L("未另筛选", "without an additional filter") not in intro
    elif case == "one_missing":
        assert lang.L("1 份因", "1 case with") in intro
    elif case == "complete":
        assert lang.L("均有效", "all 323 cases were valid") in intro.lower()


@pytest.mark.parametrize("row,effect", [("welch", True), ("auto", False)])
def test_check_and_word_explain_only_the_values_actually_reversed(client, row, effect):
    _, word, check = comparison(client, [2, 1], row, effect)
    for text in (word.split(lang.L("附录", "Appendix"))[0], check):
        note, = [line for line in text.splitlines() if "男 − 女" in line]
        assert "女 − 男" in note and "SPSS" in note
        assert all(x in note for x in ("t", lang.L("均值差", "mean difference"),
                                       lang.L("反号", "negat"), lang.L("交换", "swap")))
        assert ("Cohen's d" in note) == effect
        assert ("t(319.663) = 1.438" if row == "welch" else "t(321) = 1.426") in text
        if effect:
            assert "95% CI [−0.438, 2.820]" in text and "Cohen's d = 0.16" in text


def test_original_order_never_claims_a_reversal(client):
    _, word, check = comparison(client, [1, 2])
    for text in (word, check):
        assert "t(319.663) = −1.438" in text and "Cohen's d = −0.16" in text
        assert "95% CI [−2.820, 0.438]" in text
        assert lang.L("反号", "negat") not in text and "女 − 男" not in text
