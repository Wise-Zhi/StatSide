"""Accept complete scope clauses without relaxing the guard on an unscoped plan."""

import pytest

from statside import ai, scope, scope_review


@pytest.fixture
def lab():
    site = {"name": "batch", "label": "批次", "kind": "numeric", "role": "other",
            "unique": 3, "levels": [2, 4, 8], "value_labels": {"2": "春季", "4": "夏季", "8": "秋季"}}
    metrics = [{"name": name, "label": label, "kind": "numeric", "role": "other",
                "unique": 28, "value_labels": {}}
               for name, label in (("yield_b", "产量"), ("hours", "光照"), ("rain", "降雨量"))]
    return {"variables": [site, *metrics], "rows": 80}, {"scales": [], "missing": [], "clean": []}


ALL = ["春季", "夏季", "秋季"]


@pytest.mark.parametrize("text, levels", [
    ("按批次分开计算，春季和夏季和秋季各自的产量与光照的皮尔逊相关系数是多少？", ALL),
    ("按照批次分组分析，夏季、秋季、春季分别计算产量和光照的相关。", ALL),
    ("Could you report a separate Pearson correlation between yield_b and hours for each value of batch?", ALL),
    ("Report the correlation between yield_b and hours within each category of batch.", ALL),
    ("只保留批次为“秋季”的记录，求产量和光照之间的皮尔逊相关系数。", ["秋季"]),
    ("仅分析批次是「夏季」的个案，计算产量和光照的相关。", ["夏季"]),
    ('只保留批次为"夏季"的观测值，分析产量和光照的相关。', ["夏季"]),
])
def test_scoped_variants_cannot_be_pooled(lab, text, levels):
    assert scope.issue(text, *lab)
    assert scope_review.match(text, *lab) == {
        "mode": "split" if levels == ALL else "include", "field": "batch", "levels": levels,
        "targets": ["yield_b", "hours"], "kind": "pearson", "controls": [], "limit": 0}
    assert ai.request_issue(text, [{"method": "correlation", "targets": ["yield_b", "hours"]}], *lab)


@pytest.mark.parametrize("text", [
    "把降雨量作为控制变量，用全部记录计算产量与光照的皮尔逊偏相关系数。",
    "将降雨量设为控制变量，使用所有个案求产量和光照的偏相关。",
    "计算产量和光照的偏相关，以降雨量为控制变量。",
])
def test_control_role_and_full_record_clause(lab, text):
    assert not scope.issue(text, *lab)
    assert scope_review.match(text, *lab) == {
        "mode": "adjust", "field": "", "levels": [], "limit": 0,
        "targets": ["yield_b", "hours"], "kind": "pearson", "controls": ["rain"]}
    assert ai.request_issue(text, [{"method": "correlation", "targets": ["yield_b", "hours"]}], *lab)


@pytest.mark.parametrize("text", [
    "按批次分开计算，春季和夏季各自的产量和光照的相关。",
    "按批次分开计算，春季、春季、秋季各自的产量和光照的相关。",
    "按光照分开计算，春季、夏季、秋季各自的产量和光照的相关。",
    "按批次分组，春季和夏季合并，秋季单独算产量和光照的相关。",
    "按批次分开计算，春季、夏季、秋季各自的产量和光照的相关，再合并。",
    "只保留批次为“秋季”的记录，用全部记录求产量和光照的相关。",
    "只保留批次为“夏季”的前20条记录，计算产量和光照的相关。",
    "只保留批次为“春季」的个案，计算产量和光照的相关。",
    "只保留批次为“春季或秋季”的记录，计算产量和光照的相关。",
    "只保留批次不为“夏季”的记录，计算产量和光照的相关。",
    "请勿把降雨量作为控制变量，用全部记录计算产量与光照的相关。",
    "把降雨量作为控制变量，用前20条记录计算产量与光照的偏相关。",
    "把降雨量作为控制变量，用全部记录计算产量与光照的斯皮尔曼偏相关。",
    "把降雨量作为控制变量，用全部记录计算产量与光照的偏相关，仅夏季。",
    "把降雨量作为控制变量，用所有记录计算产量与光照的偏相关，排除夏季。",
    "Report separate correlations between yield_b and hours for each value of batch except spring.",
    "Report a correlation between yield_b and hours for each value of batch and one combined.",
    "Do not report a separate correlation between yield_b and hours for each value of batch.",
])
def test_exclusions_contradictions_and_mixed_scopes_are_not_confirmable(lab, text):
    assert scope_review.match(text, *lab) is None
