"""Test code blocks, prompts before creating files, Word edits, and downloading PROCESS only after approval."""

import threading
import io
import json
import re
import zipfile

import pytest

from statside import agent, desk, free, package, plan, process, report, word
from statside.data import DataError
from statside.process import ready as local_process
from test_agent import me  # noqa: F401
from test_desk import ask, my_files  # noqa: F401
from test_free import FACTOR, OK, approve_syntax, go, live, spss_says, step, syntax_preview  # noqa: F401
from export_fixture import approve_export, preview_tool
from typed_fixture import typed  # noqa: F401


@pytest.fixture(autouse=True)
def no_process(tmp_path, monkeypatch):
    monkeypatch.setattr(process, "HOME", tmp_path / "mine")
    monkeypatch.setattr(desk.spss, "home", lambda: None)
    monkeypatch.setattr(free, "_apa", lambda: None)


# ---------- Code blocks ----------

def test_code_is_boxed_and_can_be_copied_as_it_is():
    text = ["看这个", *(desk.CODE + x for x in "REGRESSION\n  /DEPENDENT S1_score\n  /METHOD=ENTER 'it''s'.".split("\n")), "完了"]
    out = desk.paint(text, 60)
    assert out[:4] == ["  看这个", "", "    └─ SPSS 语法", ""] and out[-2:] == ["", "  完了"]  # Separate commands with blank lines so SPSS applies syntax highlighting.
    assert free.check("\n".join(out[4:-2])).split() == "REGRESSION /DEPENDENT S1_score /METHOD=ENTER 'it''s'.".split()
    long = desk.paint([desk.CODE + "FACTOR /VARIABLES " + " ".join(f"Q{i}" for i in range(40)) + "."], 50)
    assert max(sum(map(desk._width, x)) for x in long) <= 50 and free.check("\n".join(long[2:])).count("Q") == 40


@pytest.mark.parametrize("cols", range(12, 130, 3))
def test_code_never_hangs_in_a_narrow_window(cols):
    """A narrow window and a line with no suitable space once caused wrapping to loop indefinitely and block all input."""
    chart = 'GGRAPH\n  /GRAPHDATASET NAME="graphdataset" VARIABLES=S1_score S2_score MISSING=LISTWISE REPORTMISSING=NO\n        ' + "x" * 150 + "\n  /T='一 个 很 长 的 标 题 一 个 很 长 的 标 题'."
    done = []
    t = threading.Thread(target=lambda: done.append(desk.paint([desk.CODE + x for x in chart.split("\n")], cols)), daemon=True)
    t.start()
    t.join(3)
    assert done and "".join("".join(done[0][2:]).split()) == "".join(chart.split())


def test_input_box_is_still_found_below_a_code_block(me):  # noqa: F811
    d, f, _ = me
    d.say("好", desk.CODE + "FREQUENCIES age.")
    d.draw("半句")
    assert "SPSS 语法" in f.text and d.box(f.text) == "半句"


def test_only_real_syntax_goes_in_unchecked(typed):
    d, f = typed.d, typed.f
    valid = step("FREQUENCIES VARIABLES=age\n  /NTILES=17.", "频率")
    result, bad = typed.send("频率的语法怎么写", "propose_syntax", {"steps": [valid]})
    assert not bad and result["waiting"] and d.asked
    assert "/NTILES=17." in f.text and "SPSS 语法" in f.text and "```" not in f.text
    ask(d, f, "不用")
    typed.turn("相关多少", lambda _: "结果是\n```\n相关 r = .876\n```\n就这些。")
    assert ".876" not in f.text and "无法核实" in str(d.log[-1])
    typed.turn("怎么删文件", lambda _: "```\nHOST COMMAND=['del 99'].\n```")
    assert "del 99" not in f.text and not d.asked
    result, bad = typed.send("怎么删文件", "propose_syntax", {"steps": [step("HOST COMMAND=['del 99'].")]})
    # Recording the envelope precedes compilation when the SDK turn closes.
    assert not bad and result["waiting"] and not result["executed"]
    assert all("del 99" not in frame and ".876" not in frame for frame in f.seen)
    assert d.s.analysis_hold and not d.asked
    assert not f.ran and not d.s.done and not typed.reviews


def test_half_written_code_is_not_shown():
    assert agent.split_code("先这样：\n```spss\nFREQ") == [(False, "先这样：\n")]


def test_ai_written_syntax_is_shown_and_full_syntax_on_request(typed):
    d, f = typed.d, typed.f
    preview, response = did(typed)
    assert "SPSS 语法" in preview and "DATASET COPY" in preview and "/EXTRACTION PC." in preview
    # The result shows the model's block. Review and "show syntax" include the wrapper.
    assert "SPSS 语法" in response and "/EXTRACTION PC." in response and "DATASET COPY" not in response
    record, = d.s.done.values()
    _, bad = typed.send("看语法", "show_result", {"view": "syntax", "record_ref": record["record_ref"]})
    out = "\n".join(d.log[-1][1])
    assert not bad and record["record_ref"] in out
    assert "COMPUTE Q3_R" in out and "DATASET ACTIVATE 数据集1." in out and f.hidden == [True, False]


# ---------- Ask before creating extra files ----------

def did(h):
    d, f = h.d, h.f
    d.bridge = spss_says(f)
    preview = syntax_preview(h)
    assert "静默试跑" in preview and not f.hidden and not d.s.done
    before = len(d.log)
    approve_syntax(h)
    assert f.hidden == [True, False] and len(d.s.done) == 1
    return preview, "\n".join(line for _, lines in d.log[before:] for line in desk.paint(lines, d.cols))


def words(f):
    return [p["text"] for p in word.read(f)]


def test_ai_cannot_make_files_on_its_own(typed):
    d, f, folder = typed.d, typed.f, typed.d.folder()
    did(typed)
    typed.turn("结果说明什么", preview_tool("word"))
    assert "仅导出以下结果到 Word" in f.text and d.asked and not list(folder.glob("*.docx"))
    cancelled = d.asked[0]
    assert "好，不做" in ask(d, f, "不用")
    cancelled()
    assert not list(folder.glob("*.docx"))
    typed.turn("我要投稿了", preview_tool("zip"))
    stale = d.asked[0]
    typed.turn("先说说结论", lambda _: "嗯。")
    stale()
    assert not d.offer and not list(folder.glob("*.zip")) and f.hidden == [True, False]


def test_second_report_asks_update_or_new(typed, monkeypatch):
    d, f, folder = typed.d, typed.f, typed.d.folder()
    did(typed)

    def save(choice):
        with monkeypatch.context() as approval:
            approve_export(approval)
            return ask(d, f, choice)

    typed.turn("写报告", preview_tool("word"))
    assert not d.mine() and not list(folder.glob("*.docx"))
    save("1")
    one, = folder.glob("*.docx")
    assert one == d.mine()
    typed.turn("写报告", preview_tool("word"))
    assert "另存新文件" in f.text and "覆盖 " + one.name in f.text and len(d.asked) == 3
    assert "更新好了" in save("2") and list(folder.glob("*.docx")) == [one]
    word.edit(one, [{"n": 1, "text": "我的标题"}], set(), d.home / "word")
    edited = one.read_bytes()
    typed.turn("写报告", preview_tool("word"))
    assert len(d.asked) == 3 and "覆盖 " + one.name in f.text and "会替换当前内容" in f.text
    assert one.read_bytes() == edited
    save("1")
    assert len(list(folder.glob("*.docx"))) == 2 and words(one)[0] == "我的标题"
    assert d.mine() != one and one.read_bytes() == edited and f.hidden == [True, False]


@pytest.mark.parametrize("pick,has", [("1", False), ("2", True)])
def test_package_holds_a_report_only_if_wanted(typed, pick, has, monkeypatch):
    d, f, folder = typed.d, typed.f, typed.d.folder()
    did(typed)
    mode = {"1": "zip", "2": "zip_with_word"}[pick]
    typed.turn("做个含报告的复现包" if has else "只做复现包，不带报告", preview_tool(mode))
    assert d.asked and "data.sav" in str(d.log[-1]) and ("report.docx" in str(d.log[-1])) is has
    with monkeypatch.context() as approval:
        approve_export(approval)
        preview = ask(d, f, "1")
    assert "静默重跑" in preview and "FACTOR" in preview and not list(folder.glob("*.zip"))
    assert f.hidden == [True, False]
    ask(d, f, "同意")
    assert f.hidden == [True, False, True]
    archive, = folder.glob("*.zip")
    with zipfile.ZipFile(archive) as z:
        assert ("report.docx" in z.namelist()) is has and ("report.docx" in z.read("README.txt").decode("utf-8-sig")) is has
        assert z.read("data.sav") == d.s.content and "FACTOR" in z.read("analysis.sps").decode("utf-8-sig")


# ---------- Word edits ----------

@pytest.fixture
def doc(tmp_path):
    f = tmp_path / "报告.docx"
    f.write_bytes(report.build({"title": "旧标题", "rows": 326, "sections": [{"question": "问", "title": "焦虑", "lines": ["男生和女生的焦虑差异不显著，t(321) = 0.52，p = .604"], "notes": [], "table": {"title": "表", "head": ["", "M"], "rows": [["男", "24.10"]], "note": ""}}], "syntax": "FREQUENCIES a."}))
    return f


def n(f, part):
    return next(p["n"] for p in word.read(f) if part in p["text"])


def test_edits_only_what_was_asked(doc, tmp_path):
    before = words(doc)
    got = word.edit(doc, [{"n": 1, "text": "大学生焦虑 & 支持"}, {"after": n(doc, "p = .604"), "text": "这说明 t = 0.52 很小。"}], set(), tmp_path / "b")
    after = words(doc)
    assert after[0] == "大学生焦虑 & 支持" and "这说明 t = 0.52 很小。" in after and [x for x in after if x in before] == before[1:]
    assert got[0] == ("旧标题", "大学生焦虑 & 支持") and "24.10" in zipfile.ZipFile(doc).read(word.BODY).decode() and zipfile.ZipFile(doc).testzip() is None
    import xml.dom.minidom
    xml.dom.minidom.parseString(zipfile.ZipFile(doc).read(word.BODY))
    assert word.restore(doc, tmp_path / "b") and words(doc) == before


@pytest.mark.parametrize("change,why", [
    ({"text": "男生和女生的焦虑差异不显著，p = .044"}, "不是 SPSS 算的"), ({"text": "男生和女生的焦虑差异显著，p = .604"}, "说反"), ({"text": ""}, "没有写新的内容")])
def test_results_cannot_be_rewritten(doc, tmp_path, change, why):
    old = doc.read_bytes()
    with pytest.raises(DataError, match=why):
        word.edit(doc, [{"n": 1, "text": "好"}, {"n": n(doc, "p = .604"), **change}], set(), tmp_path / "b")
    assert doc.read_bytes() == old


def test_tables_and_missing_paragraphs_are_refused(doc, tmp_path):
    parts = word._split(word._open(doc)[0])
    cell = next(i for i, p in enumerate(parts, 1) if p["table"])
    for change in ({"n": cell, "text": "x"}, {"after": cell, "text": "x"}, {"n": 999, "text": "x"}):
        with pytest.raises(DataError):
            word.edit(doc, [change], set(), tmp_path / "b")


def test_keeps_the_look_of_a_document_made_in_word(tmp_path):
    f = tmp_path / "论文.docx"
    body = ('<w:document xmlns:w="x"><w:body><w:p w:rsidR="1"><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:rFonts w:ascii="黑体"/><w:b/><w:sz w:val="36"/></w:rPr><w:t>旧“题”</w:t></w:r></w:p>'
            '<w:p/><w:p><w:r><w:t>第二段</w:t></w:r></w:p></w:body></w:document>')
    with zipfile.ZipFile(f, "w") as z:
        z.writestr(word.BODY, body)
    assert [p["n"] for p in word.read(f)] == [1, 3]
    word.edit(f, [{"n": 1, "text": "新“题”"}, {"n": 3, "delete": True}], set(), tmp_path / "b")
    out = zipfile.ZipFile(f).read(word.BODY).decode()
    assert '<w:jc w:val="center"/>' in out and '<w:b/><w:sz w:val="36"/>' in out and "第二段" not in out and words(f) == ["新“题”"]
    assert not re.search(r"<w:rPr>(?:(?!</w:rPr>).)*<w:rFonts(?:(?!</w:rPr>).)*<w:rFonts", out)


def test_ai_edits_the_report_and_it_can_go_back(typed, monkeypatch):
    from test_report_edit_guard import preview_title, publish_report
    d, f = typed.d, typed.f
    path = publish_report(typed, monkeypatch)
    before = path.read_bytes()
    preview_title(typed, path, "大学生焦虑研究", "把标题改成大学生焦虑研究")
    assert "大学生焦虑研究" in f.text and d.asked and d.mine().read_bytes() == before
    assert "已经修改。" not in f.text
    assert "改好了" in ask(d, f, "1") and words(d.mine())[0] == "大学生焦虑研究"
    assert "改回去了" in ask(d, f, "/undo word") and d.mine().read_bytes() == before
    _, bad = typed.send("改另一个文件", "edit_word",
                        {"changes": [{"n": 1, "text": "x"}], "name": "../a.docx"}, reply="")
    assert bad and not d.asked and path.read_bytes() == before
    assert len(f.ran) == 1


def test_someone_elses_word_file_only_when_named(me):  # noqa: F811
    d, f, folder = me
    (folder / "我的论文.docx").write_bytes(report.build({"title": "论文", "rows": 1}))

    def script(box):
        response, bad = box.call("read_word", {"name": "我的论文.docx"})
        assert not bad and "waiting" in response and "paragraphs" not in response
        return "要改哪一份？"
    def authorized(box):
        data, bad = box.call("read_word", {"name": "我的论文.docx"})
        assert not bad and data["paragraphs"][0]["text"] == "论文"
        return "好。"
    d.brain.script = [script, script, authorized]
    ask(d, f, "帮我改一下标题")
    assert d.pending
    ask(d, f, "改 @我的论文.docx 的标题")
    assert d.pending and not d.chat["read"]
    assert "● AI  好。" in ask(d, f, "1") and not d._read_access


# ---------- PROCESS ----------

SPS = b"* PROCESS for SPSS.\ndefine process (y=!charend('/')).\n!enddefine.\n"
CALL = "PROCESS y=S1_score\n  /x=age\n  /m=S2_score\n  /model=4\n  /boot=5000\n  /seed=20240101."

MED = {**step(CALL, "中介"), "outcome": "S1", "predictors": ["age", "S2"]}


def packed(names):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in names.items():
            z.writestr(k, v)
    return b.getvalue()


class Site:
    """Simulate the official site and record requested URLs."""

    def __init__(self, body, page='<a href="/public/processv43.zip">x</a> <a href="/public/processv51.zip">'):
        self.body, self.page, self.seen = body, page, []

    def __call__(self, request, timeout):
        self.seen.append(request.full_url)
        r = io.BytesIO(self.page.encode() if request.full_url == process.PAGE else self.body)
        r.url, r.headers = request.full_url, {"Content-Length": str(len(self.body))}
        return r


@pytest.fixture
def site(monkeypatch):
    s = Site(packed({"PROCESS v5.1/SAS/process.sas": b"x", "PROCESS v5.1/SPSS/process.sps": SPS}))
    monkeypatch.setattr(process, "_open", s)
    return s


def test_nothing_is_downloaded_until_the_user_agrees(me, site):  # noqa: F811
    d, f, _ = me
    d.bridge = spss_says(f)

    def script(box):
        got, bad = box.call("analyse", {"question": "中介", "steps": [MED]})
        assert bad and "get_process" in got["error"]
        assert "waiting" in box.call("get_process", {})[0]
        return ""
    d.brain.script = [script]
    out = ask(d, f, "社会支持是不是中介，要 bootstrap")
    assert "afhayes.com" in out and "4 MB" in out and "同意，下载" in out and not site.seen
    assert "好，不做" in ask(d, f, "不用") and not site.seen and not process.ready()
    d.brain.script = [lambda box: "好。"]
    ask(d, f, "下载 PROCESS")
    ask(d, f, "先说说年龄")  # Require explicit consent.
    d.brain.script = [lambda box: "好。"]
    ask(d, f, "1")
    assert not site.seen and not process.ready()


@pytest.fixture
def download(typed, site, monkeypatch):
    # Resolve only the fake macro in the isolated HOME set by no_process.
    monkeypatch.setattr(process, "ready", local_process)
    assert not process.ready() and not site.seen

    def offer(question):
        result, bad = typed.send(question, "get_process", {}, reply="")
        assert not bad and result["waiting"] and len(typed.d.asked) == 2 and not site.seen

    def consent(answer, question, then):
        followup = f"PROCESS 装好了。接着做用户刚才要的：{question}"
        typed.action = (followup, then)
        try:
            out = ask(typed.d, typed.f, answer)
        finally:
            typed.action = None
        assert typed.turns[-1][0] == followup
        return out

    return offer, consent


def test_downloads_after_yes_and_goes_on_with_the_question(typed, site, download):
    d, f = typed.d, typed.f
    d.bridge = spss_says(f)
    assert d.sure and not site.seen and not f.hidden
    offer, consent = download
    question = "社会支持是不是中介，要 bootstrap"

    def after(box):
        assert process.ready().read_bytes() == SPS
        got, bad = box.call("propose_syntax", {"request_id": box.request_id, "steps": [MED]})
        assert not bad and got["waiting"] and not got["executed"], got
        return ""
    offer(question)
    out = consent("1", question, after)
    assert site.seen == [process.PAGE, "https://www.afhayes.com/public/processv51.zip"]
    assert process.ready().read_bytes() == SPS and "PROCESS 5.1 装好了" in out
    assert "INSERT FILE" in "\n".join(d.log[-1][1]) and "/boot=5000" in out and not f.hidden, out
    assert d.asked and not typed.reviews and not d.s.done
    assert "做好了" in approve_syntax(typed, lambda _: "做好了。") and f.hidden == [True, False]
    assert question in typed.inputs[-1] and len(d.s.done) == 1
    result, bad = typed.send("安装 PROCESS", "get_process", {}, reply="已经装好了。")
    assert not bad and result["installed"] and result["version"] == "5.1"
    assert "已经装好了" in f.text and len(site.seen) == 2


def test_odd_downloads_are_refused(site, monkeypatch):
    site.body = packed({"a.txt": b"x"})
    with pytest.raises(DataError, match="没有 SPSS 能用的"):
        process.fetch()
    old = site.__call__

    def away(request, timeout):
        r = old(request, timeout)
        r.url = "https://example.com/x.zip"
        return r
    monkeypatch.setattr(process, "_open", away)
    with pytest.raises(DataError, match="别的网站"):
        process.fetch()
    assert not process.ready()


def test_macro_is_loaded_from_this_computer_and_left_out_of_the_package(live, tmp_path):  # noqa: F811
    s, setup = live
    (process.HOME / "process").mkdir(parents=True)
    (process.HOME / "process/process.sps").write_bytes(SPS)
    (process.HOME / "process/about.json").write_text(json.dumps({"version": "5.1"}))
    with pytest.raises(plan.PlanError, match="seed"):
        s.prepare("q", setup, [{**MED, "syntax": CALL.replace("\n  /seed=20240101", "")}])
    go(s, setup, MED)
    assert f"INSERT FILE='{process.ready().as_posix()}'." in s.ran[-1][0]
    got = package.make(s, setup, tmp_path)
    with zipfile.ZipFile(got.file) as z:
        assert "process.sps" not in z.namelist() and "INSERT FILE='statside_files/process.sps'." in z.read("analysis.sps").decode("utf-8-sig")
        assert process.PAGE in z.read("README.txt").decode("utf-8-sig")


def test_text_output_is_read_and_compared():
    from statside import results
    xml = OK % 1
    xml = xml.replace("</command>", '<textBlock text="Text"><line>Model  : 4</line><line>Size: 323</line><line> age  .12  .05  p</line></textBlock></command>')
    got = results.free(xml.encode())
    assert "Model  : 4" in got["text"] and 323 in got["people"] and results.digest(xml.encode())[-1].startswith("Model")


@pytest.mark.parametrize("yes", ["是", "可以", "同意", "下载", "yes"])
def test_plain_yes_also_counts_as_agreeing(typed, site, yes, download):
    d, f = typed.d, typed.f
    offer, consent = download
    question = "下载 PROCESS"
    offer(question)
    assert len(d.asked) == 2 and "只有 1 到 2" in ask(d, f, "5") and not site.seen
    delayed = d.asked[0]
    if yes in {"是", "下载"}:
        typed.turn(yes, lambda _: "收到。")
        delayed()
        assert not site.seen and not process.ready() and not d.asked
        assert f"<user_message>\n{yes}\n</user_message>" in typed.inputs[-1]
        offer(question)
        consent("1", question, lambda _: "收到。")
    else:
        consent(yes, question, lambda _: "收到。")
    assert process.ready().read_bytes() == SPS
    assert site.seen == [process.PAGE, "https://www.afhayes.com/public/processv51.zip"] and not f.ran


def test_only_one_place_in_the_program_downloads_files():
    """Any additional downloads must also prompt the user first."""
    from pathlib import Path
    src = Path(desk.__file__).parent
    assert {p.name for p in src.rglob("*.py") if re.search(r"urlopen|urlretrieve|http\.client", p.read_text(encoding="utf-8"))} == {"ai.py", "connect.py", "stream.py", "naming.py", "process.py"}
    assert (src / "desk.py").read_text(encoding="utf-8").count("process.fetch(") == 1


def test_score_column_name_works_as_the_scale(live):  # noqa: F811
    s, setup = live
    k = setup["scales"][0]["id"]
    assert plan.Context(s.ds, setup).ref(f"{k}_score").key == k
