"""A requested row and subtraction order must survive analysis, /check, and an export."""
import io
import json
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from statside import display, lang, plan, results, tools
from statside import contrast
from test_desk import ask, my_files  # noqa: F401
from test_results import unequal_t_xml
from typed_fixture import typed  # noqa: F401

REAL = Path(__file__).with_name("spss27") / "sav_ttest.xml"
T = dict(method="ttest", group="gender", targets=["S1"])


def prepare(sav, q="", xml=None, **options):
    s, _, setup = sav
    spec = plan.build(s.ds, setup, [T | options], q)
    return results.read(xml or REAL.read_bytes(), spec["specs"])["steps"][0]


@pytest.mark.parametrize("row,expected", [("welch", "319.663"), ("pooled", "321")])
@pytest.mark.parametrize("order,n1,n2,sign", [(["女", "男"], "175", "148", 1), ([1, 2], "148", "175", -1)])
def test_row_by_group_order(sav, row, expected, order, n1, n2, sign):
    got = prepare(sav, row=row, order=order)
    table = got["table"]
    first, second = table["rows"]
    assert (first[2], second[2], first[6]) == (n1, n2, expected)
    assert (first[1], second[1]) == (("女", "男") if sign == 1 else ("男", "女"))
    assert first[5].startswith("−") == (sign < 0)
    assert first[8].startswith("−") == (sign < 0)
    assert ("第二行" if row == "welch" else "第一行") in got["notes"][0]
    assert "方差不齐" not in table["note"]
    c, = table["contrasts"]
    assert c["row"] == row and c["groups"] == [first[1], second[1]]
    assert c["difference"] == pytest.approx(sign * 1.191, abs=.0001)
    assert c["t"] == pytest.approx(sign * (1.438 if row == "welch" else 1.426), abs=.0006)
    assert c["cohen_d"] * sign > 0
    lo, hi = (-2.82036, .43835) if row == "welch" else (-2.83448, .45247)
    assert c["ci95"] == pytest.approx((-hi, -lo) if sign == 1 else (lo, hi), abs=.00001)
    assert "95% CI" in got["lines"][0]


@pytest.mark.parametrize("q", ["按不假定等方差这一行，用女生减男生", "用 Welch 检验，女组 − 男组",
                               "Use unequal variances. 女 minus 男", "Do not assume equal variances. 女减男"])
def test_explicit_natural_language_is_not_lost_by_a_legacy_step(sav, q):
    result = prepare(sav, q)
    assert result["table"]["rows"][0][1:3] == ["女", "175"]
    assert "319.663" in result["lines"][0] and "Welch" in result["notes"][0]


def test_request_pooled_even_if_levene_rejects(sav):
    xml = unequal_t_xml(REAL.read_bytes()).encode()
    assert prepare(sav, xml=xml)["table"]["rows"][0][6] != "321"
    for q in ("Use a pooled two-sided t test", "使用假定等方差行", "按第一行等方差结果"):
        assert prepare(sav, q, xml)["table"]["rows"][0][6] == "321"


@pytest.mark.parametrize("options", [dict(row="banana"), dict(order=[1, 1]), dict(order=["X", "女"]),
                                     dict(order="2,1"), dict(order=[True, 2]), dict(order=[1]), dict(row=["welch"])])
def test_ambiguous_or_bad_options_are_rejected(sav, options):
    with pytest.raises(plan.PlanError):
        prepare(sav, **options)


def test_inconsistent_question_and_parameters_stop_before_submit(sav):
    with pytest.raises(plan.PlanError):
        prepare(sav, "Welch t test", row="pooled")
    with pytest.raises(plan.PlanError):
        prepare(sav, "女减男", order=["男", "女"])


def test_tool_returns_the_executed_contrast_and_group_sizes(sav, tmp_path):
    # The standalone tool must still return a JSON-safe response after execution.
    s, _, setup = sav
    s.link = dict(name="DataSet1")
    used = []
    s.runner = lambda syntax, _: used.append(syntax) or REAL.read_bytes()
    box = tools.Box(tmp_path)
    box.desk = SimpleNamespace(s=s, setup=setup, sure=True)
    step = T | {"row": "welch", "order": [2, 1]}
    response, bad = box.call("analyse", {"question": "Welch 检验，女减男", "steps": [step]})
    assert not bad, response
    item, = response["results"]
    assert item["groups"] == [175, 148]
    assert item["contrasts"][0]["t"] > 0 and item["contrasts"][0]["row"] == "welch"
    assert json.loads(json.dumps(item, allow_nan=False)) == item
    assert box.last_steps == [step] and len(used) == 1


def test_row_choices_survive_real_session_reword_and_word_export(typed):
    d, f = typed.d, typed.f
    s, setup = d.s, d.setup
    q = "Welch 检验，女减男"
    proposal = T | {"mode": "all", "field": "", "levels": [], "row": "welch", "order": ["女", "男"]}
    offer = typed.propose(q, proposal, "propose_scope")
    preview = "\n".join(d.log[-1][1])
    assert "Welch" in preview and "女 − 男" in preview
    assert not f.ran and not s.done
    f.outputs = ["sav_ttest"]
    typed.confirm(offer, allow=True)
    run, = s.done.values()
    assert run["question"] == q
    assert run["steps"][0]["row"] == "welch" and run["steps"][0]["order"] == [2, 1]
    item, = run["result"]["steps"]
    assert tools.groups(item) == [175, 148]
    chosen, = item["table"]["contrasts"]
    assert chosen["row"] == "welch" and chosen["t"] == pytest.approx(1.438, abs=.0006)
    ask(d, f, "/check")
    check = "\n".join(d.log[-1][1])
    assert "第二行" in check and check.index("女 n = 175") < check.index("男 n = 148")
    assert "  Welch（不假定等方差） · 女 − 男。" not in check
    assert "女 − 男" in run["result"]["steps"][0]["table"]["note"]
    before = lang.now
    try:
        lang.use("en")
        assert s.reword(setup)
        after, = s.done.values()
        assert "second row" in after["result"]["steps"][0]["notes"][0]
        assert "  Welch (equal variances not assumed) · " not in "\n".join(display.review_output(after))
        with ZipFile(io.BytesIO(s.report({"setup": setup})[1])) as z:
            text = "".join(ET.fromstring(z.read("word/document.xml")).itertext()).replace("\xa0", " ")
        assert "t(319.663) = 1.438" in text and "Welch" in text
        assert "95% CI [−0.438, 2.820]" in text and "t(321)" not in text
        assert len(f.ran) == 1 and not f.outputs
    finally:
        lang.use(before)


@pytest.mark.parametrize("q", ["请用Welch检验，女减男", "请按Welch’s t检验比较", "采用不假设方差相等的独立样本检验"])
def test_mixed_language_requests(sav, q):
    assert "319.663" in prepare(sav, q)["lines"][0]


def test_unequal_and_reversed_in_english():
    ref = SimpleNamespace(is_string=False, levels=[0, 1], level_names=["No purchase", "Purchase"])
    assert contrast.resolve(ref, {}, "Use unequal variances, purchase minus no purchase.") == {"row": "welch", "order": [1, 0]}
    assert contrast.resolve(ref, {}, "Use pooled t, No purchase − Purchase.") == {"row": "pooled", "order": [0, 1]}
    assert contrast.resolve(ref, {}, "Compare purchases by group.") == {}
    with pytest.raises(ValueError):
        contrast.resolve(ref, {}, "Use Welch, Purchase minus Missing.")
    ref.level_names = ["Same", "Same"]
    with pytest.raises(ValueError):
        contrast.resolve(ref, {"order": ["Same", "Same"]}, "")


def test_two_comparisons_use_separate_instructions_and_keep_one_command_each(sav):
    s, _, setup = sav
    spec = plan.build(s.ds, setup, [T | dict(row="welch", order=[2, 1]), T | dict(row="pooled", order=[1, 2])])
    assert [x["commands"] for x in spec["specs"]] == [1, 1]
    root = ET.fromstring(REAL.read_bytes())
    root.extend(list(root))
    a, b = results.read(ET.tostring(root), spec["specs"])["steps"]
    assert a["table"]["rows"][0][1:3] == ["女", "175"]
    assert "t(319.663) = 1.438" in a["lines"][0]
    assert b["table"]["rows"][0][1:3] == ["男", "148"]
    assert "t(321) = −1.426" in b["lines"][0]


def test_no_silent_substitution_of_missing_welch_row(sav):
    xml = REAL.read_bytes().replace('text="不假定等方差"'.encode(), b'text="unknown"')
    assert not prepare(sav, xml=xml, row="welch")["lines"]
    assert "t(321)" in prepare(sav, xml=xml, row="pooled")["lines"][0]


def test_explicit_choice_does_not_require_a_levene_value(sav):
    xml = REAL.read_bytes().replace(b'number="0.19812249343573"', b'')
    assert "t(319.663)" in prepare(sav, xml=xml, row="welch")["lines"][0]
    assert "t(321)" in prepare(sav, xml=xml, row="pooled")["lines"][0]


def test_display_changes_cannot_mutate_chosen_groups(sav):
    s, _, setup = sav
    s.link = {"name": "DataSet1"}
    s.runner = lambda *_: REAL.read_bytes()
    p = s.prepare("女减男", setup, [T])
    p["steps"][0]["contrast"]["order"].reverse()
    got = s.run({"id": p["id"]})
    assert got["steps"][0]["table"]["rows"][0][1] == "女"


def test_scripted_independent_sample_welch_not_descriptive(sav, scripted_model):
    scripted_model(sav[0])
    s, _, setup = sav
    ready = s.ask({"question": "比较男生和女生的焦虑平均分，独立样本Welch检验，女生减男生", "setup": setup})
    step, = s.plans[ready["id"]]["steps"]
    assert step["method"] == "ttest" and step["row"] == "welch" and step["order"] == [2, 1]
