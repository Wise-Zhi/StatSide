"""A correct statistic cannot vouch for the rest of a model-written sentence."""
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from statside import display
from test_reviewed_answers import complete, confirm_age_code, confirmed, desktop  # noqa: F401
from test_desk import ask, my_files  # noqa: F401
from test_untrusted_turns import A_QUESTION, A, T_QUESTION, T, R_QUESTION, R, C_QUESTION, C


@pytest.mark.parametrize("question,step,claim,signal", [
    (A_QUESTION, A, "总体不显著，就不再做事后两两比较。", "F(3, 319)"),
    (A_QUESTION, A, "方差齐性的前提条件满足。", "F(3, 322)"),
    (R_QUESTION, R, "年龄是唯一有影响的因素。", "F(3, 315)"),
    (C_QUESTION, C, "问卷充分说明让大家多接受支持就有效。", "r(321)"),
    (T_QUESTION, T, "写的时候照抄就行。", "t(321)"),
    ("计算焦虑和社会支持的内部一致性信度。", {"method": "reliability", "targets": ["S1", "S2"]},
     "各题得分比较一致。", "Cronbach"),
    ("对性别、年龄和焦虑总分做描述统计。", {"method": "descriptives", "targets": ["gender", "age", "S1"]},
     "平均处于中上水平，大家得分差异不算小。", "20.34"),
    ("检验性别和年级是否有关联，做卡方检验。", {"method": "chisq", "targets": ["gender", "grade"]},
     "高年级女生一定占多数。", "χ²"),
    ("Compare anxiety by gender using an independent samples t-test.", T,
     "This is ready to publish without any further checks.", "t(321)"),
])
def test_first_answer_only_describes_the_checked_result(confirmed, monkeypatch, question, step, claim, signal):
    d, f = confirmed.d, confirmed.f
    if "age" in step.get("targets", []) + step.get("predictors", []):
        confirm_age_code(confirmed, monkeypatch, lambda q, name, args: confirmed.send(q, (name, args)))
    streamed = []
    def fake(client):
        streamed.append(list(d.saying))
        assert client.channel.pending and not f.ran
        d.hearing(claim + " More.")
        streamed.append(list(d.saying))
    out = complete(confirmed, monkeypatch, question, [step], "sav_" + step["method"], claim, after=fake)
    assert signal in out, out
    assert streamed == [[], []]  # No preamble before the tool or commentary after it.
    assert claim not in out
    assert all(claim not in frame for frame in f.seen)
    if step["method"] == "descriptives":
        assert "缺失" in out and "人没答" not in out
    record, = d.s.done.values()
    check = "\n".join(display.review_output(record))
    with ZipFile(BytesIO(d.s.report({"setup": d.setup})[1])) as doc:
        # Word keeps degrees of freedom together with a nonbreaking space.
        body = "".join(ET.fromstring(doc.read("word/document.xml")).itertext()).replace("\xa0", " ")
    for text in (check, body):
        assert signal in text
        assert claim not in text
        for line in record["result"]["steps"][0]["lines"]:
            assert line in text


def test_regression_and_anova_notes_do_not_claim_certainty():
    from statside import results
    from pathlib import Path
    source = Path(results.__file__).read_text(encoding="utf-8")
    assert "模型不成立时" not in source and "The model holds" not in source
    assert "do not report single pairwise comparisons" not in source
