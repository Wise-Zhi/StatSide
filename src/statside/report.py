"""Format confirmed settings and SPSS results as a Word report. Use existing text and numbers without interpretation or recalculation."""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from xml.sax.saxutils import escape

from .lang import L, live

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
TEXT_WIDTH, WIDE = 9026, 13958  # Printable A4 widths in portrait and landscape, in twentieths of a point
CELL_MARGIN = 60
live(globals(), LATE=lambda: L("剔除标准或计分设置在看过结果后改动过。", "The exclusion rules or scoring settings were changed after results had been seen."))

# Require a following comparison sign (=, < or >) to avoid styling letters in choices as statistical symbols.
SYMBOL = re.compile(r"(?<![A-Za-z0-9])(rs|SD|SE|M|r|t|p|F|N|n|V|d|β|α|χ|R)(?=²?(?:\([^()]*\))?\s*[=<>])|(?<![A-Za-z0-9])[αβ](?![A-Za-z0-9])")
HEAD_SYMBOL = re.compile(r"^(rs|SD|SE|M|r|t|p|F|N|n|B|V|df|β|α|χ)(?=²?$)|(?<=Cohen's )(d)$|(?<=Cronbach's )(α)$")
# Otherwise Word uses a Western font for Chinese quotes and dashes and SimSun for superscript 2 and e with an acute accent.
MARKS = re.compile(r"([“”‘’…—①-⑳㉑-㉟]+)|([\xa0²³éαβχ−]+)")
live(globals(), HINTS=lambda: {1: L('<w:rFonts w:hint="eastAsia"/>', '<w:rFonts w:eastAsia="Times New Roman"/>'), 2: '<w:rFonts w:eastAsia="Times New Roman"/>'})
PLAIN = re.compile(r"^[<>−–—\d.,\s%*()（）①-⑳、]*$")
NUMBER = re.compile(r"^<?−?(\d*)(\.\d+)?\**$")


def clean(x) -> str:
    """Strip characters forbidden in XML so the document can open."""
    return re.sub(r"[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]", "", str(x))


def flat(x) -> str:
    return re.sub(r"\s+", " ", clean(x)).strip()


def run(text: str, style: str = "") -> str:
    out = []
    for i, part in enumerate(MARKS.split(text)):
        if part:
            font = HINTS.get(i % 3, "")
            props = f"<w:rPr>{font}{style}</w:rPr>" if font or style else ""
            out.append(f'<w:r>{props}<w:t xml:space="preserve">{escape(part)}</w:t></w:r>')
    return "".join(out)


def _glue(text: str) -> str:
    """Use nonbreaking spaces in expressions like "M = 3.20" to keep the equals sign off the start of a line."""
    text = re.sub(r"(?<=[A-Za-zαβ²)]) ([=<>]) (?=[−.\d])", "\xa0\\1\xa0", text)
    text = re.sub(r"(\*) (?=p\b)", "\\1\xa0", text)
    return re.sub(r"(?<=\()([\d.]+), (?=[\dN])", "\\1,\xa0", text)


def runs(text, pattern: re.Pattern = SYMBOL) -> str:
    """Italicize statistical symbols and subscript the s in rs."""
    text, out, at = _glue(flat(text)), [], 0
    for m in pattern.finditer(text):
        sym = m.group(0)
        out += [run(text[at:m.start()]), run(sym[0] if sym == "rs" else sym, "<w:i/>")]
        if sym == "rs":
            out.append(run("s", '<w:i/><w:vertAlign w:val="subscript"/>'))
        at = m.end()
    return "".join([*out, run(text[at:])])


def para(text, style: str = "", props: str = "") -> str:
    return raw_para(runs(text), style, props)


def raw_para(content: str, style: str = "", props: str = "") -> str:
    ppr = (f'<w:pStyle w:val="{style}"/>' if style else "") + props
    return f"<w:p>{f'<w:pPr>{ppr}</w:pPr>' if ppr else ''}{content}</w:p>"


def width(text: str) -> float:
    """Estimate text width in units of one Chinese character."""
    return sum(1 if unicodedata.east_asian_width(c) in "WF" else 0.62 if c.isupper() or c in "—%" else 0.5 for c in text)


class Report:
    def __init__(self):
        self.body: list[str] = []
        self.tables = 0

    def add(self, text, style: str = "", props: str = "") -> None:
        if flat(text):
            self.body.append(para(text, style, props))

    def table(self, t: dict) -> int:
        self.tables += 1
        head, rows = [flat(x) for x in t["head"]], [[flat(x) for x in r] for r in t["rows"]]
        seq = f'<w:fldSimple w:instr=" SEQ {L("表", "Table")} \\* ARABIC "><w:r><w:t>{self.tables}</w:t></w:r></w:fldSimple>'
        fit = _fit(head, rows, TEXT_WIDTH)
        wide = None if fit else _fit(head, rows, WIDE) or _squeeze(head, rows)
        if wide:  # Give the table its own landscape page if it still does not fit.
            self.body.append(raw_para("", "TableNote", _section(False)))
        self.body.append(raw_para(run(L("表 ", "Table ")) + seq + run("  ") + runs(t["title"]), "Caption"))
        self.body.append(_table(head, rows, bool(t.get("note")), *(fit or wide)))
        if t.get("note"):
            self.body.append(raw_para(run(L("注：", "Note. ")) + runs(t["note"]), "TableNote"))
        else:
            self.body.append(raw_para("", "TableNote", '<w:spacing w:before="0" w:after="60" w:line="200" w:lineRule="exact"/>'))
        if wide:
            self.body.append(raw_para("", "TableNote", _section(True)))
        return self.tables


def _section(landscape: bool) -> str:
    """End the current section. Call before and after a landscape table."""
    size = 'w:w="16838" w:h="11906" w:orient="landscape"' if landscape else 'w:w="11906" w:h="16838"'
    return (f'<w:sectPr><w:footerReference w:type="default" r:id="rId4"/><w:pgSz {size}/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>')


def _is_text(rows: list[list[str]], i: int) -> bool:
    """Left-align and wrap text such as group names and rules. Center numbers and keep them intact."""
    return i == 0 or any(not PLAIN.match(r[i]) for r in rows)


def _fit(head: list[str], rows: list[list[str]], room: int) -> tuple[int, list[int]] | None:
    """Choose font size in half-points and column widths. Wrap long text first, then shrink the font. Return None if neither works."""
    cell = [max((width(r[i]) for r in rows), default=0) for i in range(len(head))]
    need = [max(c, width(h)) + 0.3 for c, h in zip(cell, head)]
    for size, least in ((21, 9), (18, 9), (15, 7)):
        floor = [min(n, least) if _is_text(rows, i) else max(cell[i] + 0.3, min(n, 4.3)) for i, n in enumerate(need)]
        twips = lambda ems: [int(n * size * 10) + 2 * CELL_MARGIN for n in ems]
        cols, floor = twips(need), twips(floor)
        if sum(floor) > room:
            continue
        while (over := sum(cols) - room) > 0:  # Narrow the widest column at each step.
            k = max((i for i in range(len(cols)) if cols[i] > floor[i]), key=cols.__getitem__)
            cols[k] = max(floor[k], cols[k] - min(over, 100))
        return size, [c + (room - sum(cols)) // len(cols) for c in cols]
    return None


def _squeeze(head: list[str], rows: list[list[str]]) -> tuple[int, list[int]]:
    """If landscape still falls short, allocate widths proportionally to keep the table on the page even at the expense of appearance."""
    need = [max(width(r[i]) for r in [head, *rows]) + 1 for i in range(len(head))]
    return 15, [max(int(WIDE * n / sum(need)), 200) for n in need]


def _table(head: list[str], rows: list[list[str]], has_note: bool, size: int, cols: list[int]) -> str:
    em, inner = size * 10, [c - 2 * CELL_MARGIN for c in cols]
    left = [_is_text(rows, i) for i in range(len(head))]
    numeric = [not left[i] and all(NUMBER.match(r[i]) or r[i] == "—" for r in rows) for i in range(len(head))]

    def place(i: int, text: str) -> str:
        if left[i]:
            return '<w:jc w:val="left"/>'
        if not numeric[i] or not NUMBER.match(text):
            return '<w:jc w:val="center"/>'
        before = [width(re.match(r"^[<−\d]*", r[i])[0]) for r in rows if NUMBER.match(r[i])]
        after = [width(re.sub(r"^[<−\d]*", "", r[i])) for r in rows if NUMBER.match(r[i])]
        pos = (inner[i] - (max(before) + max(after)) * em) / 2 + max(before) * em
        return f'<w:tabs><w:tab w:val="decimal" w:pos="{int(max(pos, 0))}"/></w:tabs><w:jc w:val="left"/>'

    font = f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
    together = len(rows) <= 15  # Keep short tables on one page. For long tables, keep the caption with the header.

    def line(cells: list[str], top: bool, keep: bool) -> str:
        out = []
        for i, text in enumerate(cells):
            jc = ('<w:jc w:val="left"/>' if left[i] else '<w:jc w:val="center"/>') if top else place(i, text)
            content = runs(text, HEAD_SYMBOL if top else SYMBOL).replace("<w:rPr>", "<w:rPr>\0").replace("<w:r><w:t", f"<w:r><w:rPr>{font}</w:rPr><w:t")
            content = re.sub(r"\0((?:<w:rFonts[^>]*/>)?(?:<w:i/>)?)", lambda m: m.group(1) + font, content)
            edge = '<w:tcBorders><w:bottom w:val="single" w:sz="6" w:space="0" w:color="auto"/></w:tcBorders>' if top else ""
            props = ("<w:keepNext/>" if keep else "") + jc
            out.append(f'<w:tc><w:tcPr><w:tcW w:w="{cols[i]}" w:type="dxa"/>{edge}<w:vAlign w:val="center"/></w:tcPr>'
                       + raw_para(content, "TableText", props) + "</w:tc>")
        return f'<w:tr><w:trPr><w:cantSplit/>{"<w:tblHeader/>" if top else ""}</w:trPr>{"".join(out)}</w:tr>'

    body = [line(head, True, True)]
    for n, r in enumerate(rows):
        last = n == len(rows) - 1
        body.append(line(r, False, has_note if last else together or n == 0 or n == len(rows) - 2))
    rule = lambda side: f'<w:{side} w:val="single" w:sz="12" w:space="0" w:color="auto"/>'
    return ('<w:tbl><w:tblPr><w:tblStyle w:val="ThreeLine"/>'
            f'<w:tblW w:w="{sum(cols)}" w:type="dxa"/><w:jc w:val="center"/><w:tblBorders>{rule("top")}{rule("bottom")}</w:tblBorders><w:tblLayout w:type="fixed"/>'
            f'<w:tblCellMar><w:left w:w="{CELL_MARGIN}" w:type="dxa"/><w:right w:w="{CELL_MARGIN}" w:type="dxa"/></w:tblCellMar>'
            '<w:tblLook w:val="0020" w:firstRow="1" w:lastRow="0" w:firstColumn="0" w:lastColumn="0" w:noHBand="1" w:noVBand="1"/></w:tblPr>'
            f'<w:tblGrid>{"".join(f"<w:gridCol w:w=\"{c}\"/>" for c in cols)}</w:tblGrid>{"".join(body)}</w:tbl>')


def _n(x) -> str:
    return f"{x:g}" if isinstance(x, float) else str(x)


def sample_overview(total: int, sections: list[dict], scoped: bool) -> str:
    """Summarize uncleaned data without generalizing one test's sample to other analyses."""
    if scoped:
        return L(f"原始数据共有 {total} 份。各项分析的样本范围和有效人数列在相应结果下。",
                 f"The dataset contains {total} cases. Each result gives its own sample and valid case count.")
    table = (sections[0].get("table") or {}) if len(sections) == 1 else {}
    # Combine the two disjoint groups only for a single, unrestricted outcome.
    if table.get("contrasts") and len(table["rows"]) == 2:
        column = table["head"].index("n")
        valid = sum(int(row[column]) for row in table["rows"])
        missing = total - valid
        if missing == 0:
            return L(f"未另筛选，选入的 {total} 份数据均有效。",
                     f"No additional filter was applied. All {total} cases were valid for this test.")
        if missing > 0:
            return L(f"未另筛选，选入全部 {total} 份。其中 {missing} 份因检验所需数据缺失未计入，有效 {valid} 份。",
                     f"All {total} cases were selected without an additional filter. The test used {valid} valid cases "
                     f"and omitted {missing} {'case' if missing == 1 else 'cases'} with missing data on the required variables.")
    return L(f"原始数据共有 {total} 份，未设置全局剔除规则。各项分析的有效人数可能因所需数据缺失而减少，详见相应结果。",
             f"The dataset contains {total} cases. No global exclusion rules were applied. "
             "Missing values can reduce the valid count shown for each analysis.")


def _data(r: Report, d: dict) -> None:
    c = d.get("cleaning")
    if c:
        r.add(c.get("text") or L(f"共收回 {c['kept'] + c['removed']} 份问卷，剔除 {c['removed']} 份，保留 {c['kept']} 份。", f"{c['kept'] + c['removed']} responses were collected, {c['removed']} were excluded and {c['kept']} were kept."))
    elif d.get("scoped") or any(section.get("table") for section in d.get("sections", [])):
        r.add(sample_overview(d["rows"], d.get("sections", []), bool(d.get("scoped"))))
    else:
        r.add(L(f"共有 {d['rows']} 份问卷，没有剔除。", f"There were {d['rows']} responses; none were excluded."))
    if d.get("late"):
        r.add(LATE)
    if c and c.get("steps"):
        r.table({"title": L("问卷剔除记录", "Excluded Responses"), "head": [L("检查项", "Check"), L("剔除标准", "Exclusion rule"), L("剔除份数", "Excluded")], "rows": [[s["title"], s["rule"], s["count"]] for s in c["steps"]], "note": ""})
    if d.get("scales"):
        r.add(L("量表的计分方式如下。反向题先反向计分，再计算得分；量表中有任何一题缺失，该份问卷不计该量表得分。", "The scales were scored as follows. Reverse-scored items were recoded first. If any item of a scale was missing, no score was computed for that response.")
              if any(s["reverse"] for s in d["scales"]) else L("量表的计分方式如下。量表中有任何一题缺失，该份问卷不计该量表得分。", "The scales were scored as follows. If any item of a scale was missing, no score was computed for that response."))
        r.table({"title": L("量表与计分", "Scales and Scoring"), "head": [L("量表", "Scale"), L("题数", "Items"), L("每题计分", "Item range"), L("反向题", "Reverse-scored"), L("得分", "Score")], "note": "", "rows": [
            [s["name"], s["items"], f"{_n(s['min'])}–{_n(s['max'])}" if s["min"] is not None else L("未提供", "Not supplied"), L("、", ", ").join(s["reverse"]) or L("无", "None"), L("均分", "Mean") if s["method"] == "mean" else L("总分", "Total")] for s in d["scales"]]})
    codes: dict[str, list[str]] = {}
    for m in d.get("missing") or []:
        codes.setdefault(flat(m["variable"]), []).append(_n(m["value"]))
    if codes:
        r.add(L("以下编码按缺失值处理：" + "；".join(f"{k}的 {'、'.join(v)}" for k, v in codes.items()) + "。",
                "These codes were treated as missing values: " + "; ".join(f"{', '.join(v)} in {k}" for k, v in codes.items()) + "."))


def _analyses(r: Report, sections: list[dict]) -> list[tuple[str, str]]:
    """Write each analysis and return notices to list separately."""
    checks, asked, ref = [], "", ""
    for s in sections:
        t = s.get("table")
        if s["title"]:
            r.add(s["title"], "Heading2")
        if s.get("ref") and s["ref"] != ref:
            ref, asked = s["ref"], ""
            r.add(L("记录 ", "Record ") + ref, "Question")
        if flat(s.get("question") or "") != asked:
            asked = flat(s.get("question") or "")
            r.add(asked and L(f"研究问题：{asked}", f"Research question: {asked}"), "Question")
        for x in s["lines"]:
            r.add(x if re.search(r"[。.！？]$", flat(x)) else flat(x) + L("。", "."))
        if not s["lines"] and not t:
            r.add(L("这一步的结果没能自动读取，请到 SPSS 的输出窗口查看。", "The result of this step could not be read automatically. Please see the SPSS Output Viewer."))
        where = s["title"]
        if t:
            k = r.table(t)
            where += L(f"（表 {k}）", f" (Table {k})")
        checks += [(where, n) for n in s.get("notes") or []]
    return checks


def build(d: dict) -> bytes:
    r = Report()
    r.add(flat(d.get("title") or "") or L("数据分析报告", "Data Analysis Report"), "Title")
    r.add(L("数据与计分", "Data and Scoring"), "Heading1")
    _data(r, d)
    if d.get("sections"):
        r.add(L("分析结果", "Results"), "Heading1")
        checks = _analyses(r, d["sections"])
        if checks:
            r.add(L("写论文前请核对", "Check Before You Write"), "Heading1")
            r.add(L("这一节是提醒，不是论文正文，定稿时请删掉。", "This section is a reminder, not part of the paper. Delete it from the final version."), "Reminder")
            for where, note in checks:
                r.add(where + L("：", ": ") + flat(note), "ReminderItem")
    if flat(d.get("syntax") or ""):
        r.add(L("附录：SPSS 语法", "Appendix: SPSS Syntax"), "Heading1", "<w:pageBreakBefore/>")
        recorded = [s for s in d.get("sections", []) if s.get("ref") and s["title"]]
        if recorded:
            r.add(L("以下脚本用于合并重跑，计分步骤只列一次。可在相应会话中查看实际提交的语法。",
                    "This combined rerun script includes scoring once. The original commands are available in the corresponding session."), "Question")
            for i, s in enumerate(recorded, 1):
                source = (" · ".join(s["sources"]) if not s["custom"]
                          else L("自拟语法，需核对原表", "Custom syntax, check the original tables"))
                r.add(f"{i}. {s['ref']} · {s['title']} · {source}", "Question")
        for row in clean(d["syntax"]).strip("\r\n").splitlines():
            r.body.append(raw_para(run(row.replace("\t", "    ")), "Syntax"))
    return _package("".join(r.body), flat(d.get("title") or ""))


def _style(kind: str, sid: str, name: str, ppr: str = "", rpr: str = "", based: str = "Normal", extra: str = "") -> str:
    if sid not in {"Normal", "Title", "Heading1", "Heading2", "Caption", "Footer"}:
        extra += ' w:customStyle="1"'
    base = f'<w:basedOn w:val="{based}"/>' if based else ""
    return (f'<w:style w:type="{kind}" w:styleId="{sid}"{extra}><w:name w:val="{name}"/>{base}<w:qFormat/>'
            + (f"<w:pPr>{ppr}</w:pPr>" if ppr else "") + (f"<w:rPr>{rpr}</w:rPr>" if rpr else "") + "</w:style>")


def _styles() -> str:
    fonts = lambda east, west="Times New Roman": f'<w:rFonts w:ascii="{west}" w:hAnsi="{west}" w:eastAsia="{east}" w:cs="{west}"/>'
    bold = L("", "<w:b/>")  # SimHei applies only to Chinese text. Bold English headings separately.
    size = lambda half: f'<w:sz w:val="{half}"/><w:szCs w:val="{half}"/>'
    space = lambda before, after, line=360: f'<w:spacing w:before="{before}" w:after="{after}" w:line="{line}" w:lineRule="auto"/>'
    flush = '<w:ind w:firstLineChars="0" w:firstLine="0"/>'
    center = '<w:jc w:val="center"/>'
    return (f'<w:styles xmlns:w="{W}"><w:docDefaults><w:rPrDefault><w:rPr>{fonts("宋体")}{size(24)}'
            '<w:lang w:val="en-US" w:eastAsia="zh-CN" w:bidi="ar-SA"/></w:rPr></w:rPrDefault><w:pPrDefault/></w:docDefaults>'
            + _style("paragraph", "Normal", "Normal", space(0, 0) + '<w:ind w:firstLineChars="200" w:firstLine="480"/><w:jc w:val="both"/>', based="", extra=' w:default="1"')
            + _style("paragraph", "Title", "Title", space(0, 240) + flush + center, fonts("黑体") + bold + size(36))
            + _style("paragraph", "Heading1", "heading 1", "<w:keepNext/><w:keepLines/>" + space(360, 120) + flush + '<w:jc w:val="left"/><w:outlineLvl w:val="0"/>', fonts("黑体") + bold + size(30))
            + _style("paragraph", "Heading2", "heading 2", "<w:keepNext/><w:keepLines/>" + space(240, 60) + flush + '<w:jc w:val="left"/><w:outlineLvl w:val="1"/>', fonts("黑体") + bold + size(24))
            + _style("paragraph", "Question", L("研究问题", "Research Question"), "<w:keepNext/>" + space(0, 60), '<w:color w:val="595959"/>' + size(21))
            + _style("paragraph", "Caption", "caption", "<w:keepNext/><w:keepLines/>" + space(180, 60, 300) + flush + center, fonts("黑体") + bold + size(21))
            + _style("paragraph", "TableText", L("表格文字", "Table Text"), space(30, 30, 240) + flush, size(21))
            + _style("paragraph", "TableNote", L("表注", "Table Note"), "<w:keepLines/>" + space(60, 180, 264) + flush, size(18))
            + _style("paragraph", "Reminder", L("提醒", "Reminder"), "<w:keepNext/>" + space(0, 60) + flush, '<w:color w:val="8A4B00"/>' + size(21))
            + _style("paragraph", "ReminderItem", L("提醒条目", "Reminder Item"), '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>' + space(0, 40, 312)
                     + '<w:ind w:leftChars="0" w:left="420" w:hangingChars="200" w:hanging="420"/>', '<w:color w:val="8A4B00"/>' + size(21))
            + _style("paragraph", "Syntax", L("语法", "SPSS Syntax"), '<w:shd w:val="clear" w:color="auto" w:fill="F5F5F5"/>' + space(0, 0, 252) + flush + '<w:jc w:val="left"/>',
                     fonts("宋体", "Consolas") + "<w:noProof/>" + size(18))
            + _style("paragraph", "Footer", "footer", space(0, 0, 240) + flush + center, size(18))
            + '<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/><w:tblPr><w:tblInd w:w="0" w:type="dxa"/>'
              '<w:tblCellMar><w:top w:w="0" w:type="dxa"/><w:left w:w="108" w:type="dxa"/><w:bottom w:w="0" w:type="dxa"/><w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>'
            + '<w:style w:type="table" w:customStyle="1" w:styleId="ThreeLine"><w:name w:val="' + L("三线表", "Three-Line Table") + '"/><w:basedOn w:val="TableNormal"/><w:tblPr><w:tblBorders>'
              '<w:top w:val="single" w:sz="12" w:space="0" w:color="auto"/><w:bottom w:val="single" w:sz="12" w:space="0" w:color="auto"/></w:tblBorders></w:tblPr>'
              '<w:tblStylePr w:type="firstRow"><w:tcPr><w:tcBorders><w:bottom w:val="single" w:sz="6" w:space="0" w:color="auto"/></w:tcBorders></w:tcPr></w:tblStylePr></w:style></w:styles>')


def _package(body: str, title: str) -> bytes:
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    word, office = "application/vnd.openxmlformats-officedocument.wordprocessingml.", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
    parts = ["styles", "settings", "numbering", "footer"]
    files = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/word/document.xml" ContentType="{word}document.main+xml"/>'
            + "".join(f'<Override PartName="/word/{p}.xml" ContentType="{word}{p}+xml"/>' for p in parts)
            + '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>',
        "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{office}officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>',
        "docProps/core.xml": '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{escape(title)}</dc:title></cp:coreProperties>',
        "word/_rels/document.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i}" Type="{office}{p}" Target="{p}.xml"/>' for i, p in enumerate(parts, 1)) + "</Relationships>",
        "word/document.xml": f'<w:document xmlns:w="{W}" xmlns:r="{REL}"><w:body>{body}{_section(False)}</w:body></w:document>',
        "word/styles.xml": _styles(),
        "word/settings.xml": f'<w:settings xmlns:w="{W}"><w:characterSpacingControl w:val="compressPunctuation"/><w:compat>'
            '<w:compatSetting w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat></w:settings>',
        "word/numbering.xml": f'<w:numbering xmlns:w="{W}"><w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/><w:lvl w:ilvl="0"><w:start w:val="1"/>'
            '<w:numFmt w:val="bullet"/><w:lvlText w:val="•"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="420" w:hanging="420"/></w:pPr>'
            '<w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/></w:rPr></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>',
        "word/footer.xml": f'<w:ftr xmlns:w="{W}"><w:p><w:pPr><w:pStyle w:val="Footer"/></w:pPr><w:fldSimple w:instr=" PAGE "><w:r><w:t>1</w:t></w:r></w:fldSimple></w:p></w:ftr>',
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, (head + text).encode("utf-8"))
    return buf.getvalue()
