"""Test AI-generated SPSS syntax. Allow arbitrary analysis methods, block file access and data fabrication, and verify reproducibility packages by rerunning them."""

import copy
import io
import re
import zipfile

import pytest

from conftest import opened
from statside import free, package, plan, results, spss


@pytest.fixture(autouse=True)
def no_local_installation(monkeypatch):
    monkeypatch.setattr(spss, "home", lambda: None)
    monkeypatch.setattr(spss, "installed", lambda: [])


FACTOR = "FACTOR\n  /VARIABLES Q1 Q2 Q3_R\n  /PRINT INITIAL KMO EXTRACTION\n  /EXTRACTION PC."
GGRAPH = """GGRAPH
  /GRAPHDATASET NAME="graphdataset" VARIABLES=age S1_score MISSING=LISTWISE
  /GRAPHSPEC SOURCE=INLINE.
BEGIN GPL
  SOURCE: s=userSource(id("graphdataset"))

  DATA: age=col(source(s), name("age"))
  GUIDE: axis(dim(1), label("Age!"))
  ELEMENT: point(position(age*S1_score))
END GPL."""


def test_factor_analysis_must_report_kmo():
    s, _, setup = opened(".sav")
    step = lambda code: [{"method": "syntax", "title": "因子分析", "syntax": code}]
    with pytest.raises(plan.PlanError, match="KMO"):
        plan.build(s.ds, setup, step(FACTOR.replace("KMO ", "")), "因子分析", 99)
    assert "KMO" in plan.build(s.ds, setup, step(FACTOR), "因子分析", 99)["syntax"]


@pytest.mark.parametrize("text", [
    FACTOR, GGRAPH,
    "* don't stop here.\nMEANS TABLES=S1_score BY gender.",
    "COMPUTE cx = S1_score - 20.\nCOMPUTE inter = cx * age.\nREGRESSION\n  /DEPENDENT S2_score\n  /METHOD=ENTER cx age inter.",
    "NPAR TESTS\n  /M-W= S1_score BY gender(1 2).",
    "AGGREGATE\n  /OUTFILE=* MODE=ADDVARIABLES\n  /BREAK=grade\n  /m=MEAN(S1_score).",
    "SELECT IF (gender = 1).\nFREQUENCIES VARIABLES=grade\n  /ORDER=ANALYSIS",
    "GLM Q1 Q2 BY gender\n  /WSFACTOR=t 2 Polynomial\n  /PLOT=PROFILE(t*gender)\n  /EMMEANS=TABLES(gender).",
    "MATRIX.\nCOMPUTE x = {1,2}.\nPRINT x.\nEND MATRIX.",
    "DO IF gender = 1.\nCOMPUTE a = 1.\nEND IF.\nLOGISTIC REGRESSION VARIABLES gender\n  /METHOD=ENTER S1_score.",
    "PREDICT THRU 5.", "GRAPH\n  /BAR(SIMPLE)=MEAN(S1_score) BY gender.",
])
def test_any_analysis_is_allowed(text):
    out = free.check(text)
    assert out.endswith(".") and out.startswith(text[:20])


@pytest.mark.parametrize("text", [
    "HOST COMMAND=['del x'].", "hos command=['del x'].", "+HOST COMMAND=['x'].", "ERASE FILE='a.sav'.", "eras file='a'.",
    "BEGIN PROGRAM PYTHON3.\nimport os\nEND PROGRAM.", "begin prog.\nx\nend program.", "INSERT FILE='x.sps'.", "INCLUDE 'x.sps'.", "SCRIPT 'x.py'.",
    "SAVE OUTFILE='x.sav'.", "SAVE TRANSLATE /TYPE=CSV.", "XSAVE OUTFILE='x'.", "GET FILE='x.sav'.", "GET DATA /TYPE=XLSX.", "DATA LIST FREE / x.\nBEGIN DATA\n1\nEND DATA.",
    "INPUT PROGRAM.\nEND INPUT PROGRAM.", "DATASET CLOSE ALL.", "NEW FILE.", "OUTPUT CLOSE *.", "OMS /SELECT ALL.", "SET PRINTBACK=NONE.", "MATCH FILES /FILE=*.", "ADD FILES /FILE=*.",
    "DEFINE !x ()\nHOST\n!ENDDEFINE.", "!x.", "SPSSINC TRANS RESULT=x /FORMULA \"f()\".", "EXTENSION ACTION=ADD.", "FILE HANDLE a /NAME='b'.", "CD 'C:'.",
    "REGRESSION\n  /DEPENDENT x\n  /METHOD=ENTER y\n  /OUTFILE=COVB('x.sav').", "FACTOR /VARIABLES a b /MATRIX=OUT('x.sav').", "CORRELATIONS\n  /VARIABLES=a b\n  /WRITE.",
    "DESCRIPTIVES VARIABLES=x\nHOST COMMAND=['x'].", "TITLE 'C:\\Users\\a'.", "COMPUTE x = RV.NORMAL(0,1).", "COMPUTE x = age / RV.NORMAL(0,1).", "COMPUTE x = UNIFORM(1).",
    "FREQUENCIES VARIABLES='x.", "DO IF a = 1.\nCOMPUTE b = 1.", "MATRIX.\nCOMPUTE x = 1.", "BEGIN GPL\nx", "DATASET ACTIVATE statside_data.", "", "GRAPH /BAR=x /TEMPLATE='http://a/b'.",
])
def test_files_code_and_invented_data_are_stopped(text):
    with pytest.raises(free.Refused):
        free.check(text)


def step(text=FACTOR, title="因子分析"):
    return {"method": "syntax", "title": title, "syntax": text}


def test_runs_on_a_copy_with_scores_ready(sav):
    s, _, setup = sav
    out = plan.build(s.ds, setup, [step(FACTOR.replace("Q1", "S1_score")), {"method": "ttest", "group": "gender", "targets": ["S1"]}, step(GGRAPH, "散点图")])
    text = out["syntax"]
    assert text.index("COMPUTE S1_score") < text.index("DATASET COPY statside_copy WINDOW=HIDDEN.") < text.index("FACTOR") < text.index("DATASET CLOSE statside_copy.") < text.index("T-TEST")
    assert "语法由 AI 编写" in text and "MISSING VALUES age (999)." in text
    assert [[x["method"] for x in specs] for _, specs in out["batches"]] == [["syntax"], ["ttest"], ["syntax"]]
    assert "".join(x for x, _ in out["batches"]).count("COMPUTE S1_score") == 1


def test_removed_answers_are_left_out_in_the_copy(sav):
    s, _, setup = sav
    s.ds.frame.loc[:3, [n for x in setup["scales"] for n in x["items"]]] = 2
    setup = setup | {"clean": [{"id": "same", "value": None}]}
    text = plan.build(s.ds, setup, [step()])["syntax"]
    assert re.search(r"SET RNG=\S+ \S+\nSELECT IF \(statside_keep = 1\)\.\nFACTOR", text) and "TEMPORARY" not in text


OK = """<outputTree xmlns="http://www.ibm.com/software/analytics/spss/xml/oms"><command command="Factor Analysis" text="因子分析">
<pivotTable subType="Notes" text="附注"><dimension axis="row"><category text="时间"><cell text="%s"/></category></dimension></pivotTable>
<pivotTable subType="KMO and Bartlett Test" text="KMO 和巴特利特检验"><dimension axis="row" text="统计"><category text="KMO"><dimension axis="column"><category text="值"><cell text=".812" number="0.8123"/></category></dimension></category>
<category text="显著性"><dimension axis="column"><category text="值"><cell text=".000" number="0"/></category></dimension></category></dimension></pivotTable></command></outputTree>"""
BAD = """<outputTree xmlns="http://www.ibm.com/software/analytics/spss/xml/oms"><textBlock text="日志"><line>&gt;错误号 4285 列 3。文本：Q99</line><line>&gt;变量名不对。</line></textBlock></outputTree>"""


@pytest.fixture
def live():
    """A session connected to simulated SPSS that returns prepared output on execution."""
    s, _, setup = opened(".sav")
    s.link, s.ran, s.replies = {"path": "x", "name": "数据集1", "cases": 326, "variables": 30}, [], []

    def run(syntax, link):
        s.ran.append((syntax, link.get("hidden", False)))
        return (s.replies.pop(0) if s.replies else OK % len(s.ran)).encode()
    s.runner = run
    return s, setup


def go(s, setup, *steps):
    return s.run({"id": s.prepare("问题", setup, list(steps))["id"], "setup": setup})


def test_tried_quietly_first_then_shown(live):
    s, setup = live
    out = go(s, setup, step())["steps"][0]
    assert [h for _, h in s.ran] == [True, False]
    assert "DATASET ACTIVATE 数据集1." in s.ran[1][0] and "statside_data" not in s.ran[1][0]
    assert ".812" in out["text"] and out["tables"][0]["rows"][0] == ["KMO", ".812"] and out["free"]


def test_spss_errors_go_back_to_the_ai_and_nothing_is_shown(live):
    s, setup = live
    s.replies = [BAD]
    with pytest.raises(plan.SpssSaid, match="Q99.*变量名不对"):
        go(s, setup, step())
    assert [h for _, h in s.ran] == [True] and not s.done


def test_unnamed_data_is_not_touched(live):
    s, setup = live
    s.link["name"] = ""
    with pytest.raises(Exception, match="没有名字"):
        go(s, setup, step())
    assert not s.ran


def test_package_is_rerun_and_compared(live, tmp_path):
    s, setup = live
    go(s, setup, step())
    got = package.make(s, setup, tmp_path, "deepseek-flash", word=True)
    text, hidden = s.ran[-1]
    assert got.same and "可核对的输出一致" in got.said[0] and hidden
    assert "GET FILE='statside_files/data.sav'." in text and text.rstrip().endswith("DATASET CLOSE statside_data.") and "DATASET ACTIVATE 数据集1.\nDATASET CLOSE" in text
    with zipfile.ZipFile(got.file) as z:
        assert set(z.namelist()) == {"data.sav", "analysis.sps", "results.txt", "report.docx", "README.txt"}
        assert z.read("data.sav") == s.content
        sps, readme = z.read("analysis.sps").decode("utf-8-sig"), z.read("README.txt").decode("utf-8-sig")
        assert "FACTOR" in sps and "数据集1" not in sps and "deepseek-flash" in readme and "因子分析" in readme and ".812" in z.read("results.txt").decode("utf-8-sig")
        assert zipfile.ZipFile(io.BytesIO(z.read("report.docx"))).testzip() is None
    assert package.make(s, setup, tmp_path).file != got.file


def test_package_says_so_when_the_rerun_differs(live, tmp_path):
    s, setup = live
    go(s, setup, step())
    s.replies = [(OK % 1).replace("0.8123", "0.8124")]
    got = package.make(s, setup, tmp_path)
    assert got.same is False and "先别交出去" in got.said[0]
    s.replies = [BAD]
    assert package.make(s, setup, tmp_path).same is False


def test_tables_with_two_way_heads():
    xml = """<x xmlns="http://www.ibm.com/software/analytics/spss/xml/oms"><pivotTable subType="A" text="T"><dimension axis="row"><category text="a"><dimension axis="column"><group text="95% CI"><category text="下限"><cell text="1.2" number="1.2"/></category></group><category text="N"><cell text="30" number="30"/></category></dimension></category></dimension></pivotTable></x>"""
    t = results.free(xml.encode())["tables"][0]
    assert t["head"] == ["", "95% CI，下限", "N"] and t["rows"] == [["a", "1.2", "30"]] and t["people"] == [30]


# ---------- Chat window ----------

from test_agent import me  # noqa: E402, F401
from test_desk import ask, my_files  # noqa: E402, F401
from typed_fixture import typed  # noqa: E402, F401


def spss_says(f, *replies):
    """Simulate SPSS by returning prepared output for AI-generated syntax and preserving normal behavior otherwise."""
    f.hidden, left, old = [], list(replies), f.__call__

    def call(op, **r):
        if op == "run" and "DATASET COPY" in r["syntax"] or op == "run" and "GET FILE" in r["syntax"]:
            f.hidden.append(r.get("hidden", False))
            open(r["file"], "w", encoding="utf-8").write(left.pop(0) if left else OK % 1)
            return {"done": True, "cases": 326, "variables": 34}
        return old(op, **r)
    return call


def propose_factor(box, code=FACTOR):
    reply, bad = box.call("analyse", {"question": "做因子分析", "steps": [step(code)]})
    assert not bad and "waiting" in reply and not box.results
    return ""


def syntax_preview(h, code=FACTOR, question="帮我做因子分析"):
    result, bad = h.send(question, "propose_syntax", {"steps": [step(code)]})
    assert not bad and result["waiting"] and not result["executed"], result
    assert h.d.asked and not h.f.hidden and not h.d.s.done and not h.reviews
    return h.f.text


def approve_syntax(h, script=lambda _: ""):
    question = h.turns[-1][0]
    before = len(h.reviews)
    h.allow, h.action = True, (question, script)
    try:
        out = ask(h.d, h.f, "同意")
    finally:
        h.allow, h.action = False, None
    assert len(h.reviews) == before + 1 and h.reviews[-1]["user_message"] == question
    assert len({item["review_id"] for item in h.reviews}) == len(h.reviews)
    return out


def retry_factor(channel):
    result, bad = channel.call("propose_syntax", {"request_id": channel.request_id, "steps": [step()]})
    assert not bad and result["waiting"] and not result["executed"], result
    return ""


def test_ai_fixes_its_own_syntax(typed, monkeypatch):
    from statside import interpretation
    from test_reviewed_answers import verdict
    d, f = typed.d, typed.f
    d.bridge = spss_says(f, BAD)
    assert "Q99x" in syntax_preview(typed, FACTOR.replace("Q1", "Q99x"))
    first = d.asked[0]
    assert "Q1 Q2 Q3_R" in approve_syntax(typed, retry_factor)
    assert d.asked and f.hidden == [True] and not d.chat["plans"]
    first()
    assert f.hidden == [True]
    # SPSS errors may include row values. The SDK receives repair instructions only.
    error = typed.inputs[-1]
    assert "修改后再交给用户审阅" in error and "变量名不对" not in error and "4285" not in error
    draft = "KMO 是 0.81，适合做因子分析。解释了 77.7% 的变化。"

    def explain(channel):
        assert ".812" in channel.box.results[0]["tables"]
        assert ".812" not in typed.inputs[-1]
        return "请在 SPSS 查看器核对 KMO。"

    out = approve_syntax(typed, explain)
    assert "请在 SPSS 查看器核对 KMO" in out and "未按内置模板核验" in out
    assert "论文写法参考" not in out.split("因子分析")[-1]
    record, = d.s.done.values()
    assert record["result"]["steps"][0]["tables"][0]["rows"][0] == ["KMO", ".812"]
    assert f.hidden == [True, True, False] and len(d.chat["plans"]) == 1
    assert sum(d.chat["tests"].values()) == record["result"]["steps"][0]["tests"] == 0

    def review(client, house, instructions, payload):
        import json
        request = json.loads(payload)
        if request.get("purpose") != "answer":
            return typed.reviewer(client, house, instructions, payload)
        assert request["draft"] == draft and len(request["records"]) == 1
        reviewed, = request["records"]
        assert reviewed["record_ref"] == record["record_ref"] and reviewed["steps"][0]["viewer_only"]
        return verdict(request, "quote", {"record_ref": reviewed["record_ref"], "step": 1, "line": 1})

    monkeypatch.setattr(interpretation, "ask", review)
    result, bad = typed.send("说明这次因子分析的结果", "read_result", {"record_ref": record["record_ref"]}, reply=draft)
    assert not bad and result["steps"][0]["viewer_only"]
    assert "无法核实" in str(d.log[-1]) and f.hidden == [True, True, False]
    assert all("77.7" not in frame and "KMO 是 0.81" not in frame for frame in f.seen)


def test_after_several_failures_it_must_say_so(typed, monkeypatch):
    from statside import agent
    d, f = typed.d, typed.f
    d.bridge = spss_says(f, *[BAD] * 9)
    said = []
    original = agent.Box.stuck

    def observe(box, error):
        result = original(box, error)
        said.append(str(result))
        return result

    monkeypatch.setattr(agent.Box, "stuck", observe)
    syntax_preview(typed)
    for attempt in range(4):
        assert d.asked and f.hidden == [True] * attempt
        out = approve_syntax(typed, retry_factor if attempt < 3 else lambda _: "SPSS 没跑出来。")
        assert "变量名不对" not in typed.inputs[-1] and "4285" not in typed.inputs[-1]
    assert "不要再试了" in said[-1] and "不许自己估计" in said[-1] and "不要再试了" not in said[0]
    assert "没跑出来" in out and not d.chat["plans"] and not d.asked and f.hidden == [True] * 4
    assert not d.s.done and len(typed.reviews) == 4


def test_a_plan_with_ai_syntax_is_tried_only_after_review(typed):
    d, f = typed.d, typed.f
    d.bridge = spss_says(f, BAD)

    def script(code=FACTOR):
        item = {"question": "结构如何", "why": "看有几个因子", "steps": [step(code)]}
        receipt, bad = typed.send(q, "propose_plan", {"items": [item]})
        assert not bad and "waiting" in receipt

    q = "我的假设是量表有两个因子"
    script(FACTOR.replace("Q1", "Q99"))
    assert "自拟语法" in f.text and not d.chat["plans"] and not f.hidden
    assert "Q99" in ask(d, f, "1") and not f.hidden
    typed.allow = True
    out = ask(d, f, "同意")
    assert "这一条 SPSS 没跑出来" in out and "Q99" in out.split("这一条 SPSS 没跑出来")[-1]
    assert f.hidden == [True] and not d.chat["plans"]
    assert len(typed.reviews) == 1 and len(typed.turns) == 1
    script()
    assert "Q1 Q2 Q3_R" in ask(d, f, "1") and f.hidden == [True]
    out = ask(d, f, "同意")
    assert d.chat["plans"] and "查看器里有 1 张表" in out and f.hidden == [True, True, False]
    assert len(typed.reviews) == 2 and typed.reviews[0]["review_id"] != typed.reviews[1]["review_id"]


def test_package_from_the_window(typed, monkeypatch):
    from export_fixture import approve_export, preview_tool
    d, f, folder = typed.d, typed.f, typed.d.folder()
    d.bridge = spss_says(f)
    assert "FACTOR" in syntax_preview(typed)
    approve_syntax(typed)
    assert f.hidden == [True, False]
    for consent in ("不用", "同意"):
        typed.turn("做个复现包", preview_tool("zip"))
        assert d.asked and "data.sav" in f.text and not list(folder.glob("*.zip"))
        with monkeypatch.context() as approval:
            approve_export(approval)
            review = ask(d, f, "1")
        assert "静默重跑" in review and "GET FILE" in review and f.hidden == [True, False]
        assert not list(folder.glob("*.zip"))
        out = ask(d, f, consent)
        if consent == "不用":
            assert not list(folder.glob("*.zip")) and f.hidden == [True, False]
    assert f.hidden == [True, False, True]
    assert "复现包做好了" in out and "可核对的输出一致" in out and len(list(folder.glob("*复现包.zip"))) == 1


# ---------- Errors recorded in Chinese SPSS 27 on 2026-12-26 ----------

@pytest.mark.parametrize("name,says", [("err_table", "Q99"), ("err_option", "无效的关键字"), ("err_log", "4023"), ("err_half", "Q99")])
def test_real_errors_are_never_taken_for_results(live, name, says):
    from pathlib import Path
    xml = (Path(__file__).parent / f"spss27/{name}.xml").read_bytes()
    assert says in " ".join(results.free(xml)["errors"])
    s, setup = live
    s.replies = [xml.decode("utf-8")]
    with pytest.raises(plan.SpssSaid, match=says):
        go(s, setup, step())


def test_running_number_of_a_model_is_not_a_difference():
    x = lambda n, r: ('<x xmlns="http://www.ibm.com/software/analytics/spss/xml/oms"><pivotTable subType="Model Description" text="模型描述"><category><cell text="MOD_%d"/><cell text="%s"/></category></pivotTable></x>' % (n, r)).encode()
    assert results.digest(x(1, ".12")) == results.digest(x(7, ".12")) != results.digest(x(7, ".13"))


def test_a_step_without_output_is_explained_to_the_ai(live):
    """In SPSS 27, a step containing only COMPUTE returned a file containing just </outputTree>."""
    s, setup = live
    s.replies = ["</outputTree>\r\n"]
    with pytest.raises(plan.SpssSaid, match="同一步"):
        go(s, setup, step("NOTACOMMAND x."))
    for code in ("COMPUTE n5 = 0.\nEXECUTE.", "VECTOR v = Q1 TO Q10.\nLOOP #i = 1 TO 10.\n+ COMPUTE a = v(#i).\nEND LOOP."):
        with pytest.raises(plan.PlanError, match="同一步"):
            s.prepare("x", setup, [step(code)])
    assert not free.only_prepares("COMPUTE a = 1.\nFREQUENCIES a.") and not free.only_prepares("AGGREGATE /BREAK=a /b=MEAN(c).\nLIST a.")
