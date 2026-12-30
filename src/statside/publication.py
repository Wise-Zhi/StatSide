"""Two Harness calls separated by a local, one-use file approval."""
from __future__ import annotations

import json
import secrets

from . import ai, plan, records, sample_audit, word
from .data import DataError
from .lang import L


FORMATS = ("word", "zip", "zip_with_word")
SAVE = """The user has confirmed exactly one immutable export preview in the SPSS interface.
Call save_report once using the supplied preview_id. Do not request a path, change the selection,
repeat the call or claim the file has been written. Stop after that tool call."""


class Save:
    """This short-lived channel cannot access the desktop, filesystem, data or unselected results."""
    def __init__(self):
        from .tools import _tool, S
        self.preview_id = secrets.token_hex(12)
        self.tools = [_tool("save_report", "Submit the approved preview for saving once. Stop after this call.",
                            {"preview_id": S})]
        self.off = self.recorded = self.failed = False

    def call(self, name, args):
        if (self.off or self.failed or self.recorded or name != "save_report"
                or args != {"preview_id": self.preview_id}):
            self.failed = True
            return {"error": "Approval is absent, expired or already consumed. Nothing saved."}, True
        self.recorded = True
        return {"recorded": True, "saved": False}, False


def offer(desk, selection, kind):
    """Show the very same IDs consumed by Word, ZIP, syntax and the SPSS rerun."""
    from . import interpretation
    if kind not in FORMATS:
        raise records.unavailable()
    source, house = desk._publication_source(), desk._scope_provider()
    folder = desk.folder().resolve()
    chosen = selection.resolve(desk.s, desk.setup)
    shown = []
    for r in chosen:
        for title, spec, step in zip(r["titles"], r["steps"], r["result"]["steps"], strict=True):
            table = step.get("table") or {}
            heading = table.get("title") or title
            details = [str(spec[k]) for k in ("kind", "row", "test", "posthoc") if spec.get(k)]
            if spec["method"] == "correlation" and not spec.get("kind"):
                details.append(plan.correlation_kind(spec))
            if spec.get("order"):
                details.append(" − ".join(map(str, spec["order"])))
            if reference := spec.get("reference"):
                details.append(L("参照 ", "Reference ") + f"{reference['field']} = {reference['level']}")
            fields = [r["record_ref"], *details, heading, sample_audit.summary(step)]
            shown.append("  " + " · ".join(x for x in fields if x))
    old = desk.mine() if kind == "word" else None
    if old and (old.resolve() != old or old.parent != folder):
        old = None
    before = word.snapshot(old)[0] if old else None
    if kind != "word":
        shown.extend([L("包含完整原始数据，即使只选了部分结果。分享前请检查隐私。",
                        "Includes the full original dataset even for a subset of results. Check privacy before sharing."),
                      "data.sav · analysis.sps · results.txt · README.txt" +
                      (" · report.docx" if kind == "zip_with_word" else ""),
                      L("将在 SPSS 中重跑所选语法以核对。", "The selected syntax will be rerun in SPSS for verification.")])
    shown.append(L("保存位置  ", "Folder  ") + str(folder))
    used = False

    def current(target):
        if (source != desk._publication_source() or house != desk._scope_provider()
                or folder != desk.folder().resolve() or desk.halt
                or target and (desk.mine() != target or target.resolve() != target or word.snapshot(target)[0] != before)):
            raise records.unavailable()
        if issue := desk._history_issue():
            raise DataError(issue)
        selection.resolve(desk.s, desk.setup)

    def save(target=None):
        nonlocal used
        if used:
            return
        used = True
        try:
            current(target)
            ticket = Save()
            payload = json.dumps({"preview_id": ticket.preview_id, "format": kind, "ids": selection.ids})
            interpretation.ask(desk, house, SAVE, payload, proposal=ticket)
            if ticket.failed or not ticket.recorded:
                raise DataError(L("未收到有效的保存指令，未写入文件。", "No valid save call. No file was written."))
            current(target)
            if kind == "word":
                desk.write(target, selection=selection, before=before)
            else:
                desk.zip(kind == "zip_with_word", selection=selection)
        except (DataError, ai.AIError, OSError, *ai.PROVIDER_IO_ERRORS) as error:
            desk.say(str(error) if isinstance(error, DataError) else
                     L("保存中断，请检查连接、数据和目标文件后重试。", "Save interrupted. Check connection, data and file."))

    options = [(L("另存新文件", "Save a new file"), save)]
    if old:
        options.append((L(f"覆盖 {old.name}（会替换当前内容）", f"Overwrite {old.name} (replaces its current contents)"),
                        lambda: save(old)))
    options.append((L("取消", "Cancel"), desk.no))
    name = "Word" if kind == "word" else "ZIP"
    desk.ways(L(f"仅导出以下结果到 {name}？", f"Export only these results to {name}?"), options, shown)
