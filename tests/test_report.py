"""Check Word reports for faithful content and file integrity. Layout was inspected separately in Word."""

import io
import xml.etree.ElementTree as ET
import zipfile

import pytest

from conftest import opened
from statside import plan, report, results
from test_results import REAL, STEPS

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def parts(content):
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        assert z.testzip() is None
        return {n: ET.fromstring(z.read(n)) for n in z.namelist()}


def text(e):
    return "".join(t.text or "" for t in e.iter(W + "t")).replace("\xa0", " ")


def paragraphs(content):
    return [text(p) for p in parts(content)["word/document.xml"].iter(W + "p")]


def grid(tbl):
    return [[text(c) for c in r.iter(W + "tc")] for r in tbl.iter(W + "tr")]


def data(**change):
    return {"title": "问卷分析", "rows": 326, "cleaning": None, "late": False, "scales": [], "missing": [], "sections": [], "syntax": ""} | change


def section(**change):
    return {"question": "", "title": "相关分析", "lines": [], "notes": [], "table": None} | change


@pytest.mark.parametrize("ext", [".sav", ".xlsx"])
def test_real_spss_outputs(ext):
    s, p, setup = opened(ext)
    n = {k: next(v["name"] for v in p["variables"] if w in v["label"]) for k, w in (("sex", "性别"), ("grade", "年级"), ("age", "年龄"))}
    sections = []
    for file, step in STEPS.items():
        b = plan.build(s.ds, setup, [step(n)])
        (r,) = results.read((REAL / f"{ext[1:]}_{file}.xml").read_bytes(), b["specs"])["steps"]
        sections.append({"question": file, "title": b["steps"][0]["title"], **{k: r[k] for k in ("lines", "notes", "table")}})
        report.build(data(sections=[sections[-1]]))
    doc = report.build(data(sections=sections, syntax=b["syntax"]))
    tables = list(parts(doc)["word/document.xml"].iter(W + "tbl"))
    assert [grid(t) for t in tables] == [[x["table"]["head"], *x["table"]["rows"]] for x in sections]
    got = paragraphs(doc)
    for x in sections:
        assert all(any(line.rstrip("。") == g.rstrip("。") for g in got) for line in x["lines"])


def test_reads_in_order():
    doc = report.build(data(
        cleaning={"kept": 312, "removed": 14, "text": "共收回 326 份，剔除 14 份。", "steps": [{"title": "时间过短", "rule": "少于 60 秒", "count": 14}]}, late=True,
        scales=[{"name": "焦虑", "items": 10, "reverse": ["Q3", "Q7"], "method": "sum", "min": 1, "max": 5.0}],
        missing=[{"variable": "年龄", "value": 999.0}, {"variable": "年龄", "value": -1}],
        sections=[section(question="有关系吗", lines=["r(3) = .10"], notes=["先核对题目。"])], syntax="FREQUENCIES a.\n  /ORDER=ANALYSIS.\n\nEXECUTE."))
    got = "\n".join(paragraphs(doc))
    order = ["问卷分析", "数据与计分", "共收回 326 份", report.LATE, "少于 60 秒", "1–5", "Q3、Q7", "年龄的 999、-1", "分析结果", "相关分析", "研究问题：有关系吗", "r(3) = .10。",
             "写论文前请核对", "相关分析：先核对题目。", "附录：SPSS 语法", "FREQUENCIES a.", "  /ORDER=ANALYSIS.\n\nEXECUTE."]
    at = [got.index(x) for x in order]
    assert at == sorted(at)


def test_says_nothing_that_did_not_happen():
    got = "\n".join(paragraphs(report.build(data(sections=[section()]))))
    assert "共有 326 份问卷，没有剔除。" in got and "没能自动读取" in got
    assert not any(x in got for x in (report.LATE, "请核对", "附录", "量表", "缺失"))


def test_same_question_is_written_once():
    got = paragraphs(report.build(data(sections=[section(question="甲"), section(question="甲"), section(question="乙")])))
    assert [x for x in got if x.startswith("研究问题")] == ["研究问题：甲", "研究问题：乙"]


def test_strange_text_never_breaks_the_file():
    bad = "a<b>&amp; \"x\" 'y' \x00\x0b\x1f\ud800\ufffe =SUM(A1) ∑😀 ]]>"
    kept = "a<b>&amp; \"x\" 'y' =SUM(A1) ∑😀 ]]>"
    t = {"title": bad, "head": [bad, bad], "rows": [[bad, "1"], [bad + "\n第二行", bad]], "note": bad}
    doc = report.build(data(title=bad, cleaning={"kept": 1, "removed": 1, "text": bad, "steps": [{"title": bad, "rule": bad, "count": 1}]},
                            scales=[{"name": bad, "items": 3, "reverse": [bad], "method": "mean", "min": 0, "max": 1}], missing=[{"variable": bad, "value": 9}],
                            sections=[section(question=bad, title=bad, lines=[bad], notes=[bad], table=t)], syntax=bad + "\n\t" + bad))
    p = parts(doc)
    assert kept in paragraphs(doc) and p["docProps/core.xml"][0].text == kept
    assert grid(list(p["word/document.xml"].iter(W + "tbl"))[-1])[2][0] == kept + " 第二行"


def test_three_lines_only():
    t = {"title": "标题", "head": ["变量", "M"], "rows": [["甲", "1.20"], ["乙", "−10.34***"]], "note": "说明"}
    body = parts(report.build(data(sections=[section(table=t)])))["word/document.xml"]
    (tbl,) = body.iter(W + "tbl")
    edges = [(e.tag.removeprefix(W), e.get(W + "sz")) for b in tbl.iter(W + "tblBorders") for e in b]
    assert edges == [("top", "12"), ("bottom", "12")]
    rows = list(tbl.iter(W + "tr"))
    assert [len(list(r.iter(W + "tcBorders"))) for r in rows] == [2, 0, 0]
    assert {(e.tag.removeprefix(W), e.get(W + "sz")) for b in rows[0].iter(W + "tcBorders") for e in b} == {("bottom", "6")}
    assert [len(list(r.iter(W + "tblHeader"))) for r in rows] == [1, 0, 0] and all(list(r.iter(W + "cantSplit")) for r in rows)
    assert len({t.get(W + "pos") for r in rows[1:] for t in r.iter(W + "tab")}) == 1  # Align decimal points across both rows.
    flat = list(body.iter())
    title, note = (next(i for i, e in enumerate(flat) if e.tag == W + "p" and text(e).startswith(x)) for x in ("表 1", "注：说明"))
    assert title < flat.index(tbl) < note


def test_symbols_are_italic_but_ordinary_letters_are_not():
    line = "班级 F 与 t 班：t(3) = −1.20，p < .001，rs(5) = .30，R² = .10，χ²(2, N = 9) = 3.00，Cohen's d = 0.10，SD = 2.00，M班"
    xml = parts(report.build(data(sections=[section(lines=[line])])))["word/document.xml"]
    p = next(x for x in xml.iter(W + "p") if text(x).startswith("班级"))
    assert text(p) == line + "。"
    assert [text(r) for r in p.iter(W + "r") if r.find(f"{W}rPr/{W}i") is not None] == ["t", "p", "r", "s", "R", "χ", "N", "d", "SD"]


@pytest.mark.parametrize("columns, landscape", [(5, False), (12, True), (40, True)])
def test_tables_stay_on_the_page(columns, landscape):
    t = {"title": "x", "head": ["变量", *map(str, range(columns))], "rows": [["很长很长的变量名称" * 3, *["−.34***"] * columns]], "note": ""}
    xml = parts(report.build(data(sections=[section(table=t), section(lines=["后面"])])))["word/document.xml"]
    (tbl,) = xml.iter(W + "tbl")
    total = sum(int(c.get(W + "w")) for c in tbl.iter(W + "gridCol"))
    assert total <= (report.WIDE if landscape else report.TEXT_WIDTH)
    pages = [s.get(W + "orient") for s in xml.iter(W + "pgSz")]
    assert pages == ([None, "landscape", None] if landscape else [None])


def test_every_part_is_declared():
    p = parts(report.build(data(syntax="a.")))
    ct = "{http://schemas.openxmlformats.org/package/2006/content-types}Override"
    assert {o.get("PartName")[1:] for o in p["[Content_Types].xml"].iter(ct)} == {n for n in p if not n.endswith(".rels") and n != "[Content_Types].xml"}
    used = {e.get(W + "val") for e in p["word/document.xml"].iter() if e.tag in {W + "pStyle", W + "tblStyle"}}
    assert used <= {s.get(W + "styleId") for s in p["word/styles.xml"].iter(W + "style")}
