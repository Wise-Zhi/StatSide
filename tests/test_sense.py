"""Catch swapped dependent and independent variables, reversed comparisons or signs, and mislabeled axes. Require consent before running AI-generated code."""

import glob

import pytest

from statside import free, lang, plan, results, sense
from test_agent import me  # noqa: F401
from test_desk import ask, my_files  # noqa: F401
from test_free import BAD, FACTOR, OK, approve_syntax, go, live, no_local_installation, spss_says, step  # noqa: F401
from typed_fixture import typed  # noqa: F401


@pytest.mark.parametrize("code,y,x", [
    ("REGRESSION\n  /MISSING LISTWISE\n  /DEPENDENT S1_score\n  /METHOD=ENTER S2_score age.", ["S1_score"], ["S2_score", "age"]),
    ("UNIANOVA S1_score BY gender grade WITH age\n  /DESIGN=gender grade gender*grade.", ["S1_score"], ["gender", "grade", "age"]),
    ("ONEWAY S1_score BY grade\n  /POSTHOC=TUKEY ALPHA(0.05).", ["S1_score"], ["grade"]),
    ("T-TEST GROUPS=gender(1 2)\n  /VARIABLES=S1_score.", ["S1_score"], ["gender"]),
    ("LOGISTIC REGRESSION VARIABLES gender\n  /METHOD=ENTER S1_score age.", ["gender"], ["S1_score", "age"]),
    ("NPAR TESTS\n  /K-W=S1_score BY grade(1 4).", ["S1_score"], ["grade"]),
    ("CURVEFIT\n  /VARIABLES=S1_score WITH S2_score\n  /CONSTANT\n  /MODEL=LINEAR\n  /PLOT FIT.", ["S1_score"], ["S2_score"]),
    ("PROCESS y=S1_score\n  /x=age\n  /m=S2_score\n  /model=4\n  /seed=1.", ["S1_score"], ["age", "S2_score"])])
def test_reads_who_explains_whom_from_the_syntax(code, y, x):
    assert [(list(a), list(b)) for a, b in sense.roles(free.commands(code))] == [(y, x)]


REG = "REGRESSION\n  /DEPENDENT S1_score\n  /METHOD=ENTER S2_score."


def test_swapped_variables_never_run(live):  # noqa: F811
    s, setup = live
    one = {**step(REG, "回归"), "outcome": "S2", "predictors": ["S1"]}
    with pytest.raises(plan.PlanError, match="搞反"):
        s.prepare("支持能不能预测焦虑", setup, [one])
    with pytest.raises(plan.PlanError, match="谁影响谁"):
        s.prepare("支持能不能预测焦虑", setup, [step(REG, "回归")])
    built = s.prepare("支持能不能预测焦虑", setup, [{**one, "outcome": "S1", "predictors": ["S2_score"]}])
    assert built["steps"][0]["roles"] == ["因变量（结果）：焦虑总分；自变量（用来解释它的）：社会支持总分"] and not s.ran


def test_centred_variables_count_as_the_original(live):  # noqa: F811
    s, setup = live
    code = "COMPUTE za=S2_score-56.\nCOMPUTE inter=za*(age-20).\nREGRESSION /DEPENDENT S1_score /METHOD=ENTER za age /METHOD=ENTER inter."
    s.prepare("调节", setup, [{**step(code, "调节"), "outcome": "S1", "predictors": ["S2", "age"]}])
    with pytest.raises(plan.PlanError, match="搞反"):
        s.prepare("调节", setup, [{**step(code, "调节"), "outcome": "S2", "predictors": ["S1", "age"]}])


def test_charts_use_the_apa_look_that_comes_with_spss(live, tmp_path, monkeypatch):  # noqa: F811
    s, setup = live
    monkeypatch.setattr(free, "_apa", lambda: tmp_path / "it's/APA_Styles.sgt")
    one = {**step("GRAPH /SCATTERPLOT(BIVAR)=S2_score WITH S1_score.", "图"), "outcome": "S1", "predictors": ["S2"]}
    go(s, setup, one)
    ran = s.ran[-1][0]
    assert "it''s/APA_Styles.sgt'." in ran and "FORMATS S1_score S2_score (F8.0)." in ran and ran.index("PRESERVE") < ran.index("CTEMPLATE") < ran.index("GRAPH") < ran.index("RESTORE")
    go(s, setup, {**one, "look": "color"})
    assert "CTEMPLATE" not in s.ran[-1][0]
    monkeypatch.setattr(free, "_apa", lambda: None)  # Older versions lack this template.
    go(s, setup, one)
    assert "CTEMPLATE" not in s.ran[-1][0]
    go(s, setup, step())
    assert "FORMATS" not in s.ran[-1][0]


@pytest.mark.parametrize("code,x,y", [
    ("GRAPH /SCATTERPLOT(BIVAR)=S2_score WITH S1_score /MISSING=LISTWISE.", "S2_score", "S1_score"), ("GRAPH\n  /SCATTERPLOT(BIVAR)=age WITH S1_score BY gender.", "age", "S1_score"),
    ("GRAPH /BAR(SIMPLE)=MEAN(S1_score) BY grade /INTERVAL SE(1).", "grade", "S1_score"), ("GRAPH /ERRORBAR(CI 95)=S1_score BY grade.", "grade", "S1_score"),
    ("GRAPH /LINE(MULTIPLE)=MEAN(S1_score) BY grade BY gender.", "grade", "S1_score"), ("CURVEFIT /VARIABLES=S1_score WITH S2_score /MODEL=LINEAR /PLOT FIT.", "S2_score", "S1_score"),
    ("GRAPH /HISTOGRAM=age.", "", ""), ("GRAPH /BAR(SIMPLE)=COUNT BY grade.", "", ""), ("GRAPH /SCATTERPLOT(MATRIX)=age S1_score S2_score.", "", "")])
def test_which_variable_is_on_which_axis(code, x, y):
    assert sense.drawn(code, free.commands(code)) == ([((x,), (y,))] if x else [])


def test_swapped_axes_do_not_run_and_the_program_says_which_is_which(live):  # noqa: F811
    """In a live session, the AI wrote Anxiety WITH SocialSupport but told the user that social support was on the x-axis."""
    s, setup = live
    right = {"outcome": "S1", "predictors": ["S2"]}
    with pytest.raises(plan.PlanError, match="A 是横轴"):
        s.prepare("图", setup, [{**step("GRAPH /SCATTERPLOT(BIVAR)=S1_score WITH S2_score.", "图"), **right}])
    got = go(s, setup, {**step("GRAPH /SCATTERPLOT(BIVAR)=S2_score WITH S1_score.", "图"), **right})
    assert got["steps"][0]["roles"] == ["横轴：社会支持总分；纵轴：焦虑总分"]


CHART = '<outputTree xmlns="http://www.ibm.com/software/analytics/spss/xml/oms"><chartTitle/></outputTree>'


def draw_scatter(h, draft):
    """Only the syntax can identify the axes. A chart receipt contains no points."""
    d, f = h.d, h.f
    d.bridge = spss_says(f, CHART, CHART)
    chart = step("GRAPH /SCATTERPLOT(BIVAR)=S2_score WITH S1_score.", "图")
    chart.update(outcome="S1", predictors=["S2"])
    reply, bad = h.send("画社会支持与焦虑的散点图", "propose_syntax", {"steps": [chart]})
    assert not bad and reply["waiting"] and not reply["executed"] and not f.hidden
    assert d.asked and chart["syntax"] in f.text and not h.reviews

    def after_run(channel):
        assert f.hidden == [True, False] and channel.box.results and not channel.box.may_code
        d.hearing(draft)
        assert not d.saying
        return draft

    approve_syntax(h, after_run)
    record, = d.s.done.values()
    result, = record["result"]["steps"]
    assert result["charts"] == 1 and not result["tables"] and not h.answer_reviews
    assert d.log[-1][0] == "StatSide" and f.hidden == [True, False]
    shown = "\n".join(d.log[-1][1])
    assert result["verdict"] in shown and record["record_ref"] in shown
    return result, shown


@pytest.mark.parametrize("language, draft, wrong", [
    ("zh", "新图在查看器里了。横轴是焦虑，纵轴是社会支持。每个点是一个人。", "横轴是焦虑"),
    ("en", "The x-axis shows anxiety. Each dot is one person.", "The x-axis shows anxiety"),
])
def test_ai_does_not_get_to_name_the_axes(typed, language, draft, wrong):
    lang.use(language)
    result, shown = draw_scatter(typed, draft)
    axes, = result["roles"]
    assert axes in shown and all(wrong not in screen for screen in typed.f.seen)
    if language == "zh":
        assert axes == "横轴：社会支持总分；纵轴：焦虑总分" and "请在 SPSS 查看器核对图形" in shown
    else:
        assert axes.startswith("Horizontal axis: 社会支持") and "vertical axis: 焦虑" in axes
        assert "Check the chart in the SPSS Viewer" in shown


@pytest.mark.parametrize("file", sorted(glob.glob("tests/spss27/*_anova.xml")))
def test_post_hoc_direction_follows_the_real_means(file):
    tables = results.free(open(file, "rb").read())["tables"]
    got = sense.pairs(tables)
    mean = {tuple(r[0].split("，")[::2]): float(r[2]) for r in tables[0]["rows"] if "总计" not in r[0]}
    assert got and all(mean[(k.split("，")[0], a)] > mean[(k.split("，")[0], b)] for k, a, b, *_ in got)
    assert all("没有哪两组差异显著" in x for x in sense.say_pairs(got))


def test_significant_pairs_are_written_by_the_program():
    t = {"title": "多重比较", "head": ["", "平均值差值 (I-J)", "标准误差", "显著性", "95% 置信区间，下限"], "rows": [["图基 HSD，大一，大二", "-3.20", "1", ".012", "-5"], ["图基 HSD，大二，大一", "3.20", "1", ".012", "1"], ["图基 HSD，大二，大三", "1.00", "1", ".800", "-1"]]}
    assert sense.say_pairs(sense.pairs([t])) == ["两两比较（图基 HSD）：大二高于大一（差 3.20，p = .012）"]


KNOWN = {("女生", "男生"), ("大三", "大一")}


@pytest.mark.parametrize("said,ok", [
    ("女生的焦虑比男生高。", True), ("男生的焦虑比女生高。", False), ("男生高于女生。", False), ("女生低于男生。", False), ("女生的焦虑比男生低。", False),
    ("男生的焦虑比女生低。", True), ("大一的得分高于大三。", False), ("不能说男生比女生高。", True), ("大三的得分显著高于大一。", True)])
def test_reversed_comparisons_are_removed(said, ok):
    assert bool(sense.directions([said], KNOWN)) is ok
    assert sense.directions([said], KNOWN | {(b, a) for a, b in KNOWN}) == [said]


def test_reversed_in_english_and_in_signs():
    k = {("Female", "Male")}
    assert not sense.directions(["Male students scored higher than Female students."], k) and sense.directions(["Female students scored higher than Male students."], k)
    lines = ["焦虑与社会支持显著负相关，r(321) = −.34，p < .001"]
    assert not sense.signs(["两者是正相关。"], lines) and not sense.signs(["支持越高，焦虑越高。"], lines) and sense.signs(["支持越高，焦虑越低。"], lines)
    assert sense.signs(["两者是正相关。"], lines + ["r(321) = .20"])


def test_real_sentence_gives_the_order():
    assert sense.order(["男（M = 28.32，SD = 7.05）与女（M = 29.51，SD = 7.82）的焦虑总分差异不显著"]) == {("女", "男")}


GPL = """GGRAPH
  /GRAPHDATASET NAME="g" VARIABLES=S1_score S2_score
  /GRAPHSPEC SOURCE=INLINE.
BEGIN GPL
  SOURCE: s=userSource(id("g"))
  DATA: S1=col(source(s), name("S1_score"))
  DATA: S2=col(source(s), name("S2_score"))
  GUIDE: axis(dim(1), label("%s"))
  GUIDE: axis(dim(2), label("%s"))
  ELEMENT: point(position(S1*S2))
END GPL."""


def test_swapped_axis_names_are_refused(live):  # noqa: F811
    s, setup = live
    with pytest.raises(plan.PlanError, match="写反了"):  # DeepSeek reversed these in a live SPSS session.
        s.prepare("散点图", setup, [step(GPL % ("社会支持", "焦虑"), "图")])
    s.prepare("散点图", setup, [step(GPL % ("焦虑", "社会支持"), "图")])


# ---------- Ask before running AI-generated code ----------

@pytest.mark.parametrize("code,own", [(FACTOR, False), (REG, False), ("COMPUTE z=S1_score*age.\nEXECUTE.\nUNIANOVA S1_score BY gender WITH z.", False), ("GRAPH /SCATTERPLOT(BIVAR)=age WITH S1_score.", False),
                                      ("DO IF age > 20.\nCOMPUTE a=1.\nEND IF.\nFREQ a.", False), (GPL % ("a", "b"), True), ("MATRIX.\nCOMPUTE a=1.\nPRINT a.\nEND MATRIX.", True), ("LOOP #i=1 TO 3.\nEND LOOP.", True), ("ZZZZ a.", True)])
def test_knows_builtin_features_from_own_code(code, own):
    assert free.own(code) is own


def test_own_code_is_shown_first_and_only_runs_after_yes(typed):
    d, f = typed.d, typed.f
    d.bridge = spss_says(f)
    one = step(GPL % ("焦虑", "社会支持"), "自定义图")
    q = "画个特别的图"
    typed.send(q, "propose_syntax", {"steps": [one]})
    assert "reason" in "".join(d.log[-1][1]) and not d.asked and not f.hidden
    args = {"steps": [one | {"reason": "SPSS 菜单里没有这种图，这段代码自己画点。"}]}
    typed.send(q, "propose_syntax", args)
    out = "\n".join(d.log[-1][1])
    assert "要运行 AI 自己写的代码吗" in out and "BEGIN GPL" in out and not f.hidden
    assert "SPSS 菜单里没有这种图" not in out and "静默试跑" in out

    def second(channel):
        assert channel.box.results and f.hidden == [True, False] and not channel.box.may_code
        return "画好了。"

    typed.allow, typed.action = True, (q, second)
    assert "画好了" in ask(d, f, "同意") and f.hidden
    typed.action = None
    n = len(f.hidden)
    typed.send("再画一张", "propose_syntax", args)
    assert "要运行 AI 自己写的代码吗" in d.log[-1][1][0] and len(f.hidden) == n
    assert "好，不运行" in ask(d, f, "不用") and len(f.hidden) == n


@pytest.mark.parametrize("answer", ["同意", "不用"])
def test_plan_shows_custom_code_before_running_it(typed, answer):
    d, f = typed.d, typed.f
    d.bridge = spss_says(f)
    custom = {**step(GPL % ("焦虑", "社会支持"), "自定义图"), "reason": "菜单里没有这种图，要自己画。"}

    got, bad = typed.send("请先列一个画图方案", "propose_plan",
                          {"items": [{"question": "画图", "why": "检查关系", "steps": [custom]}]})
    assert not bad and "waiting" in got and "分析方案" in d.log[-1][1][0] and not f.hidden
    out = ask(d, f, "1")
    assert not f.hidden and "BEGIN GPL" in out and "END GPL" in out
    typed.allow = True
    ask(d, f, answer)
    assert f.hidden == ([True, False] if answer == "同意" else [])


def test_model_written_menu_command_waits_for_approval(typed):
    d, f = typed.d, typed.f
    d.bridge = spss_says(f)
    typed.send("做因子分析", "propose_syntax", {"steps": [step()]})
    preview = "\n".join(d.log[-1][1])
    assert "FACTOR" in preview and "静默试跑" in preview and not f.hidden and not d.s.done
    typed.allow, typed.action = True, ("做因子分析", lambda _: "好了。")
    assert "SPSS 自带的功能" in ask(d, f, "同意") and f.hidden == [True, False]


def test_no_guessing_what_a_chart_looks_like(typed):
    said = "散点图画好了。趋势线看着是在往下走，也就是社会支持越高焦虑越低。图在查看器里。"
    result, shown = draw_scatter(typed, said)
    assert "请在 SPSS 查看器核对图形" in shown and "1 张图" in result["verdict"]
    for claim in ("趋势线看着是在往下走", "社会支持越高焦虑越低"):
        assert claim not in shown and all(claim not in screen for screen in typed.f.seen)


def test_broken_quotes_go_back_to_the_ai_with_the_reason(me):  # noqa: F811
    d, f, _ = me
    d.bridge = spss_says(f)
    said = []
    d.brain.script = [lambda box: said.append(box.call("analyse", {"question": "x", "steps": [step("MATRIX.\nPRINT 'a.\nEND MATRIX.")]})[0]) or "没做成。"]
    ask(d, f, "算一下")
    assert "引号" in said[0]["error"] and not d.asked


def test_a_chart_is_not_counted_as_a_test(me):  # noqa: F811
    d, f, _ = me
    d.note("图", [step("GRAPH /HISTOGRAM=age.", "图")], [("图", ["SPSS 算好了，查看器里有 1 张图。"], 0, "")])
    assert not d.chat["tests"] and "图" in d.full


def test_a_fixed_version_of_approved_code_is_asked_about_again(typed):
    """Consent covers the exact syntax approved. A revision must prompt again."""
    d, f = typed.d, typed.f
    d.bridge = spss_says(f, BAD, CHART, CHART)
    one = {**step(GPL % ("焦虑", "社会支持"), "自定义图"), "reason": "菜单里没有这种图，要自己画。"}
    revised = one | {"title": "改过的图", "syntax": one["syntax"].replace('NAME="g"', 'NAME="g2"').replace('id("g")', 'id("g2")')}
    receipt, bad = typed.send("画个特别的图", "propose_syntax", {"steps": [one]})
    prompt = "要运行 AI 自己写的代码吗"
    assert not bad and receipt["waiting"] and not receipt["executed"] and not f.hidden
    assert prompt in d.log[-1][1][0] and 'NAME="g"' in f.text
    old = d.asked[0]

    def repair(channel):
        names = {tool["name"] for tool in channel.tools}
        assert {"propose_syntax", "propose_analysis"} <= names and "analyse" not in names
        assert f.hidden == [True] and not channel.box.results
        out, bad = channel.call("propose_syntax", {"request_id": channel.request_id, "steps": [revised]})
        assert not bad and out["waiting"] and not out["executed"]
        return ""

    out = approve_syntax(typed, repair)
    assert sum(prompt in lines[0] for _, lines in d.log if lines) == 2 and 'NAME="g2"' in out
    assert d.asked and f.hidden == [True] and not d.s.done and not d.chat["plans"]
    retry = typed.inputs[-1]
    assert "修改后再交给用户审阅" in retry and "用 analyse" not in retry and "Q99" not in retry
    old()
    assert f.hidden == [True] and len(typed.reviews) == 1
    approve_syntax(typed)
    assert f.hidden == [True, True, False] and len(d.s.done) == 1
    assert [r["proposal"]["custom_syntax"][0]["syntax"] for r in typed.reviews] == [one["syntax"], revised["syntax"]]


def test_outcome_made_in_the_same_step(typed):
    """COUNT creates n5 on the analysis copy. Only the later scale needs source-item missingness."""
    d, f = typed.d, typed.f
    d.bridge = spss_says(f)
    one = {**step("COUNT n5 = Q1 TO Q10 (5).\nT-TEST GROUPS=gender(1 2) /VARIABLES=n5.", "选 5 的题数"), "outcome": "n5", "predictors": ["gender"]}
    second = one | {"syntax": one["syntax"].replace("=n5", "=S1_score"), "outcome": "S1_score"}
    got = []

    def after_run(channel):
        result, = channel.box.results
        assert not channel.failed and not channel.box.may_code
        got.append(result)
        return "好了。"

    for i, (question, item) in enumerate([("男女选 5 的题数", one), ("焦虑呢", second)]):
        preview, bad = typed.send(question, "propose_syntax", {"steps": [item]})
        assert not bad and preview["waiting"] and not preview["executed"] and d.asked
        assert "静默试跑" in f.text and len(got) == i and f.hidden == [True, False] * i
        typed.allow, typed.action = True, (question, after_run)
        try:
            ask(d, f, "同意")
        finally:
            typed.allow, typed.action = False, None
        assert f.hidden == [True, False] * (i + 1) and len(typed.reviews) == i + 1
        assert typed.reviews[-1]["user_message"] == question
        assert typed.reviews[-1]["proposal"]["custom_syntax"][0]["syntax"] == item["syntax"]
    assert got[0]["roles"] == ["因变量（结果）：n5；自变量（用来解释它的）：性别"]
    assert "n5" not in got[0]["not_answered"]
    assert got[1]["not_answered"]["Q5"] == 3


def test_the_t_test_table_itself_goes_into_the_report():
    """A live report included only group statistics because the main test table was dropped for having 10 columns."""
    from statside.server import _sections
    g = results.free(open("tests/spss27/sav_ttest.xml", "rb").read())
    got = _sections("问题", "标题", {**g, "free": True, "notes": []})
    assert len(got) == 3 and not got[0]["lines"]
    t = got[1]["table"]
    assert t["head"] == ["", "焦虑总分，假定等方差", "焦虑总分，不假定等方差"] and ["平均值等同性 t 检验，t", "-1.426", "-1.438"] in t["rows"] and len(t["rows"]) == 9
