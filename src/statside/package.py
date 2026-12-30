"""Build a reproduction package containing everything needed besides SPSS to reproduce the results exactly. Rerun it from scratch in SPSS and compare every cell."""

from __future__ import annotations

import io
import re
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, free, plan, process, report, results, sample_audit, spss
from .data import DataError
from .lang import L

HANDLE = free.PROC.split("/")[0]


@dataclass
class Package:
    file: Path
    said: list[str] = field(default_factory=list)
    same: bool | None = None  # None means the rerun could not be performed.


def script(folder: str, body: str, title: str) -> str:
    """Generate a single end-to-end syntax file. Only one line needs editing on another computer."""
    return "\n".join([
        L(f"* {title}：复现用的 SPSS 语法.", f"* {title}: SPSS syntax for replication."),
        L("* 用法：把下面引号里的文件夹改成你解压到的地方，然后按 Ctrl+A 全选，再按 Ctrl+R 运行.", "* How to run: change the folder in quotes below to where you unzipped this package, press Ctrl+A, then Ctrl+R."),
        f"FILE HANDLE {HANDLE} /NAME={plan._q(folder)}.", "",
        f"GET FILE='{HANDLE}/data.sav'.", f"DATASET NAME {free.DATA}.", "", body.rstrip(), ""])


def personal(s) -> list[str]:
    """Flag columns that may identify respondents. Let the user decide whether to remove them."""
    out = []
    for v in s.profile["variables"]:
        if v["role"] == "id" or re.search(r"姓名|名字|学号|电话|手机|邮箱|微信|QQ|身份证|地址|\b(?:name|phone|mobile|e-?mail|address|IP|student ?(?:id|no|number))\b", f"{v['name']} {v['label']}", re.I) or (v["kind"] == "string" and v["unique"] > 20):
            out.append(v["name"])
    return out


def _tables(use: list[dict]) -> str:
    out = []
    for r in use:
        out += [f"# {r.get('request') or r['question']}", r["record_ref"], ""]
        for t, x in zip(r["titles"], r["result"]["steps"]):
            out += [f"## {t}", *x["lines"], *([] if x["lines"] else [x["verdict"]])]
            if sources := x.get("sources"):
                out.append(L("原表  ", "Source tables  ") + " · ".join(sources))
            if facts := sample_audit.summary(x):
                out.append(facts)
            for g in x.get("tables") or [x["table"]] if x.get("tables") or x.get("table") else []:
                out += ["", g["title"], *("\t".join(str(c) for c in row) for row in (g["head"], *g["rows"])), *([g["note"]] if g.get("note") else [])]
            out += ["", *x.get("texts", []), ""]
    return "\n".join(out)


def _readme(title: str, s, use: list[dict], said: list[str], model: str, word: bool, macro: bool, charts: bool) -> str:
    v = spss.version(spss.home()) if spss.home() else ()
    mine = [t for r in use for t, x in zip(r["titles"], r["result"]["steps"]) if x.get("free")]
    kept = use[-1]["sample"]
    total = len(s.ds.frame)
    if kept:
        sample = L(f"共 {total} 份，按语法中的标准剔除 {kept['removed']} 份，保留 {kept['kept']} 份。",
                   f"The rules in the syntax excluded {kept['removed']} of {total} cases and retained {kept['kept']}.")
    else:
        items = [item for r in use for item in r["result"]["steps"]]
        scoped = any(item.get("sample_audit", {}).get("scope") for item in items)
        sample = report.sample_overview(total, items, scoped)
    return "\n".join([
        L(f"{title} 复现包", f"Replication package: {title}"), "=" * 40, "",
        L("怎么重跑", "How to run"),
        L("1. 解压到一个文件夹。", "1. Unzip everything into one folder."),
        L("2. 用 SPSS 打开 analysis.sps，把开头 FILE HANDLE 那一行引号里的文件夹改成你解压的地方。", "2. Open analysis.sps in SPSS and change the folder in the FILE HANDLE line near the top to where you unzipped it."),
        L("3. 按 Ctrl+A，再按 Ctrl+R。将查看器原表与 results.txt 核对，注意语法注释中的检验行和差值方向。",
          "3. Press Ctrl+A, then Ctrl+R. Compare the Viewer tables with results.txt, checking the test row and subtraction order in the syntax comments."), "",
        L("里面有什么", "Contents"),
        L("data.sav      本次分析使用的数据快照，可能包含个人信息", "data.sav      data snapshot used for this analysis, potentially including personal information"),
        L("analysis.sps  从计分到分析的全部 SPSS 语法", "analysis.sps  all SPSS syntax, from scoring to analysis"),
        L("results.txt   当时得到的结果", "results.txt   the results obtained"),
        *([L("report.docx   分析报告", "report.docx   the analysis report")] if word else []), "",
        *([L("还需要 PROCESS", "PROCESS is also needed"), L(f"有的分析用了 Andrew F. Hayes 的 PROCESS 宏（{process.version()} 版）。作者不允许转发，所以这里没有。请从 {process.PAGE} 下载，把里面的 process.sps 放进这个文件夹，再运行。",
             f"Some analyses use the PROCESS macro by Andrew F. Hayes (version {process.version()}). It may not be redistributed, so it is not included. Download it from {process.PAGE} and put process.sps in this folder before running."), ""] if macro else []),
        *([L("图的样子", "How the charts look"), L("原来的图套了 SPSS 自带的 APA 模板。重跑时图的数据一样，样子是你那台 SPSS 的默认样子。想要一样的外观：编辑 > 选项 > 图表 > 图表模板，选安装文件夹 Looks 里的 APA_Styles.sgt。",
             "The original charts used the APA template that comes with SPSS. A rerun shows the same data in your own default look. To match the look: Edit > Options > Charts > Chart Template, then pick APA_Styles.sgt in the Looks folder of the installation."), ""] if charts else []),
        L("软件", "Software"),
        "IBM SPSS Statistics " + (".".join(map(str, v[:3])) if v else L("（版本没读到）", "(version not detected)")),
        L(f"语法由 statside {__version__} 生成，所有数字都由 SPSS 计算。", f"The syntax was produced with statside {__version__}. Every number was computed by SPSS.") + (L(f"使用的 AI 模型：{model}。", f" AI model used: {model}.") if model else ""),
        *([L("下面这些分析的语法是 AI 编写的：", "The AI wrote the syntax for these analyses: ") + L("；", "; ").join(mine)] if mine else []), "",
        L("样本", "Sample"),
        sample, "",
        L("核对", "Check"), *said, time.strftime("%Y-%m-%d"), ""])


def _check(s, text: str, want: list[str]) -> tuple[bool | None, str]:
    """Open the packaged data, run the bundled syntax from the beginning, and compare results cell by cell."""
    name = (s.link or {}).get("name") or ""
    if not re.match(r"^[^\W\d][\w.]*$", name):
        return None, L("没有重跑核对：现在开着的数据在 SPSS 里没有名字。请照说明自己跑一遍。", "Not rerun: the open data has no dataset name in SPSS. Please run it once yourself, following the readme.")
    try:
        xml = s.quietly(f"{text}\nDATASET ACTIVATE {name}.\nDATASET CLOSE {free.DATA}.")
    except spss.SpssError as e:
        return None, L(f"没能重跑核对：{e}", f"Could not rerun it to check: {e}")
    got, bad = results.digest(xml), results.free(xml)["errors"]
    if bad:
        return False, L("重跑时 SPSS 报错，先别交出去：", "SPSS reported an error on the rerun, so do not submit this yet: ") + " ".join(bad)[:300]
    if not want and not got:
        return None, L("没有可核对的表格或文字，请直接检查 SPSS 查看器中的输出。", "No comparable tables or text. Check the original output in the SPSS Viewer.")
    if got == want:
        return True, L(f"SPSS 重跑后，{len(want)} 项可核对的输出一致。图形及统计方法需另行检查。", f"The SPSS rerun matched all {len(want)} comparable outputs. Check charts and method choices separately.")
    s.differs = [(a, b) for a, b in zip(got, want) if a != b][:3]  # For troubleshooting
    off = sum(a != b for a, b in zip(got, want)) + abs(len(got) - len(want))
    return False, L(f"重跑的结果和原来不一样（{off} 张表），先别交出去。多半是 SPSS 里开着筛选、加权或拆分文件，关掉以后打“重新分析”再做一次。",
                    f"The rerun does not match ({off} tables differ), so do not submit this yet. A filter, weight or split file is probably switched on in SPSS. Turn it off, type “rerun”, then make the package again.")


def make(s, setup: dict, where: Path, model: str = "", word: bool = False, *, selection=None) -> Package:
    from . import records
    use = records.selected(s, setup, selection, replay=True)
    if not use:
        raise DataError(L("还没有按现在的设置做过分析。", "Nothing has been run with the current settings yet."))
    title = Path(s.ds.filename).stem
    body = plan.build(s.ds, setup, [x for r in use for x in r["steps"]], limit=10**6)["syntax"]
    charts, body = free.STYLE in body, free.unstyled(body)
    with tempfile.TemporaryDirectory(prefix="statside-", ignore_cleanup_errors=True) as d:
        box = Path(d).resolve()
        (box / "data.sav").write_bytes(s.content)
        macro = free.PROC in body
        if macro and process.ready():
            (box / "process.sps").write_bytes(process.ready().read_bytes())
        same, line = _check(s, script(box.as_posix(), body, title), [x for r in use for x in r["digest"]])
    if word and same is not True:
        raise DataError(L("未生成 Word 报告或复现包。", "No Word report or replication package was created. ") + line)
    said = [line]
    who = personal(s)
    if who:
        said.append(L(f"注意：数据里这些列可能认得出是谁，交出去之前先想好要不要删：{'、'.join(who[:8])}", f"Note: these columns may identify people. Decide whether to remove them before sharing: {', '.join(who[:8])}"))
    name = L(f"{title} 复现包", f"{title} replication package")
    target, k = where / f"{name}.zip", 2
    while target.exists():
        target, k = where / f"{name}{k}.zip", k + 1
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("data.sav", s.content)
        z.writestr("analysis.sps", script(L("C:/改成你的文件夹", "C:/change/this/folder"), body, title).replace("\n", "\r\n").encode("utf-8-sig"))
        z.writestr("results.txt", _tables(use).replace("\n", "\r\n").encode("utf-8-sig"))
        if word:
            z.writestr("report.docx", s.report({"setup": setup}, selection=selection)[1])
        z.writestr("README.txt", _readme(title, s, use, said, model, word, macro, charts).replace("\n", "\r\n").encode("utf-8-sig"))
    try:
        with target.open("xb") as file:
            file.write(buf.getvalue())
    except OSError:
        raise DataError(L(f"写不进 {where}，请把数据放到自己的文件夹里再试。", f"I cannot write to {where}. Move the data into a folder of your own and try again.")) from None
    return Package(target, said, same)
