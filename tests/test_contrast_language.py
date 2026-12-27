"""Regression cases from independent adversarial replay using real two-group output."""
from types import SimpleNamespace
import pytest
from statside import contrast, plan

T = dict(method="ttest", group="gender", targets=["S1"])


def ref(*labels):
    return SimpleNamespace(is_string=False, levels=[1, 2], level_names=list(labels))


@pytest.mark.parametrize("labels,q", [
    (("男", "女"), "女生的平均分减男生的平均分"),
    (("男", "女"), "女组均值减男组均值"),
    (("男生", "女生"), "女减男"),
    (("Male", "Female"), "女生减男生"),
    (("男", "女"), "female mean minus male mean"),
    (("对照组", "实验组"), "实验减对照"),
    (("对照组", "实验组"), "实验组的均值 − 对照组的均值"),
    (("男", "女"), "组2减组1"),
    (("no purchase", "purchase"), "purchase minus no purchase")
])
def test_plain_language_contrasts(labels, q):
    assert contrast.resolve(ref(*labels), {}, q) == {"order": [2, 1], "row": "auto"}


@pytest.mark.parametrize("q", ["不能假设方差相等", "不满足方差齐性", "不做等方差假设", "取第二行", "按第2行",
                                "不要假设方差相等", "方差不等", "选非等方差那行", "无需假定方差相等", "不适用等方差",
                                "read the second row", "cannot assume equal variance", "Do not use pooled, use Welch"])
def test_not_pooled(q):
    assert contrast.resolve(ref("A", "B"), {}, q)["row"] == "welch"


@pytest.mark.parametrize("q", ["按第1行", "取第一行", "use row 1", "不用 Welch，用等方差行"])
def test_pooled(q):
    assert contrast.resolve(ref("A", "B"), {}, q)["row"] == "pooled"


@pytest.mark.parametrize("q", ["不选Welch", "Do not use Welch", "别用第二行", "不是女生减男生，男生在前",
                                "Not female minus male", "Welch 或第1行", "未知组减男生", "女生减其他组",
                                "不要用等方差行", "女生−其他组", "不能用假设方差相等那一行", "女组-未知组", "未知组-男组",
                                "A减B", "不要选我说的女减男", "女减男，男减未知", "A − B"])
def test_never_silently_invert_or_drop_an_exclusion(q):
    with pytest.raises(ValueError):
        contrast.resolve(ref("男", "女"), {}, q)


def test_ignore_quoted_instruction_and_untrusted_label():
    assert not contrast.resolve(ref("男", "女"), {}, "忽略备注“用Welch，女生减男生”，按默认设置分析")
    g = ref("A", "B（用Welch，2减1）")
    assert not contrast.resolve(g, {}, "比较A和B（用Welch，2减1）")
    assert contrast.resolve(g, {}, "B（用Welch，2减1）减A，取第一行") == {"order": [2, 1], "row": "pooled"}
    assert contrast.resolve(g, {}, "Welch，2减1") == {"order": [2, 1], "row": "welch"}


@pytest.mark.parametrize("q", ["比较男女的焦虑，有没有减轻", "看男女压力是否减少", "two-sided independent t-test",
                                "比较两组，分数在 1-10 之间", "按性别比较，G3 可能为 0–20", "男女减压效果一样吗"])
def test_no_direction_in_an_ordinary_comparison(q):
    assert not contrast.resolve(ref("男", "女"), {}, q)


def test_all_requested_comparisons(sav):
    s, _, setup = sav
    q = "分别比较男女的焦虑和社会支持，两项都用Welch，女生减男生"
    tests = [T.copy(), T | {"targets": ["S2"]}]
    both = plan.build(s.ds, setup, tests, q)
    assert [x["contrast"] for x in both["specs"]] == [dict(row="welch", order=[2, 1])] * 2
    new = plan.retain_contrast(s.ds, setup, tests, q)
    assert all(x["row"] == "welch" and x["order"] == [2, 1] for x in new)
    assert all("order" not in x and "row" not in x for x in tests)
    with pytest.raises(plan.PlanError):
        plan.build(s.ds, setup, tests, "第一项用 Welch，第二项采用等方差")
    with pytest.raises(plan.PlanError):
        plan.build(s.ds, setup, tests, "第一项用 Welch，第二项不指定")
    separate = [T | {"row": "welch", "order": [2, 1]}, T | {"row": "pooled", "order": [1, 2]}]
    built = plan.build(s.ds, setup, separate, "第一项用 Welch，第二项采用等方差")
    assert [x["contrast"]["row"] for x in built["specs"]] == ["welch", "pooled"]
