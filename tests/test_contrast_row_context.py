"""Output coordinates must not turn an automatic t test into a forced contrast."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from statside import contrast, plan


GROUP = SimpleNamespace(is_string=False, levels=[1, 2], level_names=["男", "女"])
STEP = {"method": "ttest", "group": "gender", "targets": ["S1"]}
QUESTION = "用独立样本 t 检验比较男女焦虑"


@pytest.mark.parametrize("suffix", ["", "，请把结果写在第二行", "，请把结果写在第一行"],
                         ids=["A12", "A14", "A16"])
def test_position_keeps_automatic_selection(sav, suffix):
    session, _, setup = sav
    question = QUESTION + suffix
    steps = plan.retain_contrast(session.ds, setup, [STEP.copy()], question)
    assert steps == [STEP]
    xml = Path(__file__).with_name("spss27") / "sav_ttest.xml"
    session.link = {"name": "Demo"}
    session.runner = lambda *_: xml.read_bytes()
    ready = session.prepare(question, setup, steps)
    session.run({"id": ready["id"]})
    record = session.done[ready["id"]]
    assert record["steps"] == [STEP]
    table = record["result"]["steps"][0]["table"]
    assert not table.get("contrasts")
    assert table["selection_stats"][0][1] == "pooled"


@pytest.mark.parametrize("text", [
    "请把结果写在第二行", "第一行写标题，第二行写结果", "把数值放到第 １ 行",
    "在第2行显示结果", "Write results on the first row.", "Put the result in row 2.",
])
def test_layout_preserves_model_row_and_order(text):
    assert contrast._row(text) is None  # Export must not infer a test row from layout either.
    assert contrast.resolve(GROUP, {}, text) == {}
    for row in ("welch", "pooled", "auto"):
        step = {"row": row, "order": [2, 1]}
        assert contrast.resolve(GROUP, step, text) == step


@pytest.mark.parametrize("text", [
    "第一行", "第二行？", "第1行是什么意思", "应该用第二行吗？", "是否取第二行",
    "取第二行？", "取第二行，对吗？", "Welch 是在第二行吗", "用第二行作标题", "格式：用第一行",
    "取第一行还是第二行", "Should I use row 1?", "Use the second row?",
    "use row 1 for the title", "row 2", "用第二行输出结果",
])
def test_ambiguous_ordinal_requires_clarification(text):
    for step in ({}, {"row": "pooled"}, {"row": "welch"}):
        with pytest.raises(ValueError, match="Welch"):
            contrast.resolve(GROUP, step, QUESTION + "，" + text)


@pytest.mark.parametrize("text,row", [
    ("请取独立样本检验表的第二行", "welch"), ("按第1行", "pooled"),
    ("用 Welch，写在第一行", "welch"), ("取第一行，结果放在第二行", "pooled"),
    ("Use the second row. Write the result in row 1.", "welch"),
    ("Use the first row of the independent samples test.", "pooled"),
    ("不要用第二行，取第一行", "pooled"),
])
def test_direct_selection_and_conflicts(text, row):
    assert contrast.resolve(GROUP, {}, text)["row"] == row
    other = "pooled" if row == "welch" else "welch"
    with pytest.raises(ValueError, match="Welch"):
        contrast.resolve(GROUP, {"row": other}, text)


def test_ambiguous_row_blocks_preparation_even_with_model_row(sav):
    session, _, setup = sav
    with pytest.raises(plan.PlanError, match="Welch"):
        plan.build(session.ds, setup, [STEP | {"row": "welch"}], QUESTION + "，第二行是什么意思？")
