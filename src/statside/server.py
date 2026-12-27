"""Localhost-only server for the sidebar page."""

from __future__ import annotations

import json
import re
import secrets
import threading
import zlib
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

from . import ai, clean, free, plan, report, results, sample_audit, scope, spss
from .data import DataError, Dataset, drop_derived, load, to_sav_bytes
from .lang import L
from .local_http import content_length, discard
from .memory import Memory
from .recognize import recognize

STATIC = Path(__file__).parent / "static"
SAMPLE = Path(__file__).parent / "sample" / "zh" / "练习数据.sav"
MAX_UPLOAD = 100 * 1024 * 1024


def _rules(setup: dict) -> str:
    """Fingerprint exclusion criteria, scoring, and missing-value rules. Renaming does not change the rules."""
    pick = lambda xs, *ks: sorted(json.dumps([sorted(x[k]) if isinstance(x.get(k), list) else x.get(k) for k in ks]) for x in xs or [])
    return json.dumps([pick(setup.get("clean"), "id", "value"), pick(setup.get("missing"), "variable", "value"),
                       pick(setup.get("scales"), "id", "items", "reverse", "min", "max", "score")])


def _record_id(run: dict) -> bytes:
    """Bind the displayed steps to their question and executed plan. Keep this value in memory."""
    fields = [run.get(k) for k in ("question", "request", "steps", "syntax", "rules", "setup", "titles")]
    return sha256(json.dumps([fields, run["result"]["steps"]], sort_keys=True, ensure_ascii=False).encode()).digest()


def _record_intact(run: dict) -> bool:
    try:
        return (run["_record_id"] == _record_id(run)
                and len(run["_oms"]) == len(run["batches"])
                and tuple(sha256(b).digest() for b in run["_oms"]) == run["_oms_checks"])
    except (KeyError, ValueError, TypeError):
        return False


def _sections(question: str, title: str, s: dict) -> list[dict]:
    """Format one report item. AI-generated analyses may produce several tables. Transpose wide, short tables such as the main independent-samples t-test table. If they still do not fit, refer readers to the Viewer."""
    if not s.get("free"):
        facts = sample_audit.summary(s)
        return [{"question": question, "title": title, "lines": [*s["lines"], *([facts] if facts else [])], "notes": s["notes"] or ([] if s["lines"] else [s["verdict"]]), "table": s.get("table")}]
    turned = lambda t: t if len(t["head"]) <= 9 or len(t["rows"]) > 8 else t | {"head": ["", *(r[0] for r in t["rows"])], "rows": [[h, *(r[i] for r in t["rows"])] for i, h in enumerate(t["head"][1:], 1)]}
    fit = [t for t in map(turned, s["tables"]) if len(t["head"]) <= 9 and len(t["rows"]) <= 40]
    lost = len(s["tables"]) - len(fit)
    more = [L(f"有 {lost} 张表太大，没有放进来，在 SPSS 查看器里。", f"{lost} table(s) were too large to include. They are in the SPSS Output Viewer.")] if lost else []
    more += [L("图在 SPSS 查看器里，右键复制就能贴到这里。", "The charts are in the SPSS Output Viewer. Right-click one to copy it here.")] if s["charts"] or not s["tables"] and not s["texts"] else []
    more += [L("文字形式的结果在 SPSS 查看器里。", "The text output is in the SPSS Output Viewer.")] if s["texts"] else []
    tables = [{"title": t["title"], "head": t["head"], "rows": t["rows"], "note": ""} for t in fit]
    return [{"question": question, "title": title, "lines": more, "notes": s["notes"], "table": tables[0] if tables else None}] + [
        {"question": question, "title": "", "lines": [], "notes": [], "table": t} for t in tables[1:]]


def _most_people(steps: list[dict]) -> int:
    """Use the largest sample size in the SPSS output to check whether exclusions took effect."""
    found = [0]
    for s in steps:
        t = s.get("table") or {"head": [], "rows": []}
        found += [n for a, b, n in t.get("pair_counts", [])]
        for i, name in enumerate(t["head"]):
            if name in {"n", "N"}:
                found += [int(r[i]) for r in t["rows"] if r[i].isdigit()]
        found += [int(x) for x in re.findall(r"\b[nN] = (\d+)", " ".join(s["lines"]))]
    return max(found)


def _read_batches(batches: Iterable[tuple[bytes, list[dict]]]) -> dict:
    """Read tables in the same order for normal runs and language changes. Merge only duplicate notices across batches."""
    out = {"steps": [], "problems": [], "settings": []}
    for xml, specs in batches:
        batch = results.read(xml, specs)
        if len(batch["steps"]) != len(specs):
            raise ValueError("OMS step count mismatch")
        for k, v in batch.items():
            out[k] += [x for x in v if k == "steps" or x not in out[k]]
    return out


def _same_analysis(old: dict, new: dict) -> bool:
    """Allow changes only to scale names, score titles, and role descriptions. Check variables, order, and group codes even when methods match."""
    if old.get("contrast") != new.get("contrast") or any(old[k] != new[k] for k in ("method", "kind", "commands", "syntax")):
        return False
    for a, b in zip(old["refs"], new["refs"], strict=True):
        if a.scale and b.scale:
            b = replace(b, title=a.title, scale=b.scale | {"name": a.scale["name"]})
        if a != b:
            return False
    return True


def _replay(run: dict, built: dict) -> Iterable[tuple[bytes, list[dict]]]:
    """The reproducibility digest ignores notes and logs. Language changes require verifying the exact original output for each batch."""
    for data, check, (_, old), (_, new) in zip(run["_oms"], run["_oms_checks"], run["batches"], built["batches"], strict=True):
        if sha256(data).digest() != check or not all(_same_analysis(a, b) for a, b in zip(old, new, strict=True)):
            raise ValueError("OMS batch mismatch")
        yield zlib.decompress(data), new


def _complete(old: dict, new: dict) -> bool:
    """read may return partial results or report that automatic parsing failed without raising an exception."""
    if old["problems"] != new["problems"] or len(old["settings"]) != len(new["settings"]):
        return False
    for a, b in zip(old["steps"], new["steps"], strict=True):
        if len(a["lines"]) != len(b["lines"]) or len(a["notes"]) != len(b["notes"]):
            return False
        if a.get("free"):  # Custom syntax may have no lines and produce only charts or text.
            if not (b["tables"] or b["charts"] or b["texts"]):
                return False
            if any(a[k] != b[k] for k in ("free", "charts", "texts", "tests", "people")):
                return False
            for left, right in zip(a["tables"], b["tables"], strict=True):
                if left["title"] != right["title"] or [r[1:] for r in left["rows"]] != [r[1:] for r in right["rows"]]:
                    return False
        elif not b["lines"] or a["sources"] != b["sources"] or bool(a["table"]) != bool(b["table"]):
            return False
    return True


class Session:
    def __init__(self, config: ai.Config | None = None, store: Path | None = None, runner=None):
        self.runner = runner or (lambda syntax, link: spss.run(syntax, link))
        self.lock = threading.Lock()
        self.config = config or ai.Config()
        self.memory = Memory(store)  # Skip recording if no path was supplied.
        self.ds: Dataset | None = None
        self.profile: dict | None = None
        self.dock = None  # Set by app.py in desktop mode.
        self.link: dict | None = None  # One-click execution requires data read from SPSS.
        self.plans: dict[str, dict] = {}
        self.done: dict[str, dict] = {}  # Completed analyses for the report
        self.analysis_hold = False
        self.sample_pending = False
        self.unreadable = False
        self.content = b""  # Data file as opened, for the reproducibility package
        self.first: dict[str, str] = {}  # Rules in effect when results first appeared for each dataset. Retain them across reloads.

    def open(self, name: str, content: bytes, link: dict | None = None) -> dict:
        ds = load(name, content)
        if link:
            drop_derived(ds)
        profile = recognize(ds) | {"linked": bool(link)}
        profile["saved"] = self.memory.recall(ds, profile["missing_codes"])
        with self.lock:
            self.ds, self.profile, self.link, self.plans, self.done, self.content = ds, profile, link, {}, {}, content
            self.analysis_hold = False
            self.sample_pending = False
            self.unreadable = False
        return profile

    def hold_analysis(self, sample=False) -> None:
        """Invalidate outstanding actions without erasing earlier completed records."""
        with self.lock:
            self.analysis_hold = True
            self.unreadable = False
            self.sample_pending |= sample
            self.plans.clear()

    def sample_issue(self, request: str) -> str:
        """Only the user's own explicit decision can resolve a previous sample restriction."""
        if not self.sample_pending:
            return ""
        full = re.search(r"全样本|全部样本|所有(?:人|样本|受访者)|不分男女|"
                         r"\b(?:(?:full|entire|whole) (?:sample|dataset|data set)|all (?:cases|participants|respondents))\b", request, re.I)
        negative = re.search(r"不要|不想|不用|不应|不能|不取|别用|排除|并非|不是|"
                             r"\b(?:no|not|never|without|except|exclude|\w+n['’]t)\b", request, re.I)
        if full and not negative:
            return ""
        return L("上次的样本筛选还没有解决。请先打开只含目标样本的数据，或明确说“用全样本”并重述分析问题。",
                 "The earlier filter is unresolved. Open data containing only the intended cases, or repeat the question and explicitly request the full sample.")

    def hold_message(self) -> str:
        if not self.analysis_hold:
            return ""
        if self.unreadable:
            return L("没能自动读懂这次的 SPSS 原表，没有可用结果。请在查看器中手动核对。不会沿用上次的数字。",
                     "I could not read the SPSS table for this request. No result is available. Check the Viewer manually. Previous results are hidden.")
        if self.sample_pending:
            return L("这次筛选请求没有可用结果。未完成筛选，请勿沿用上一题的数字。",
                     "No result is available for this filter request. The filter was not applied. Do not reuse earlier results.")
        return L("这次请求没有可用结果，不能沿用上次的数字。请明确样本和分析方法后再分析。",
                 "No result is available for this request. Do not reuse previous numbers. Specify the sample and method and run again.")

    def review_issue(self, record: dict) -> str:
        for key in ("request", "question"):
            if issue := scope.issue(record.get(key) or "", self.profile or {}, record["setup"]):
                return issue
        if not _record_intact(record):
            return L("原问题、分析计划或统计结果与保存的记录不一致。请重新分析。",
                     "The request, analysis plan or results differ from the saved record. Run the analysis again.")
        try:
            sample_audit.verify(self.ds, record)
        except DataError as error:
            return str(error)
        return ""

    def ensure_reportable(self, setup: dict) -> None:
        if issue := self.hold_message():
            raise DataError(issue)
        for record in self._included(setup):
            if issue := self.review_issue(record):
                raise DataError(issue)

    def open_from_spss(self, d: dict) -> dict:
        info, content = spss.read_active(str(d.get("name") or ""))
        title = lambda x: Path(x["path"]).name or x["name"] or L("SPSS 当前数据", "Current SPSS data")
        me = {k: info[k] for k in ("path", "name", "cases", "variables")}
        profile = self.open(Path(title(info)).stem + ".sav", content, me)
        profile["dataset"] = me["name"]
        profile["others"] = [{"name": x["name"], "title": title(x)} for x in info["open"] if x["variables"] and x["name"] != me["name"]]
        return profile

    def run(self, d: dict) -> dict:
        """Run only syntax generated by this application. The page cannot submit syntax."""
        saved = self.plans.get(str(d.get("id")))
        if not saved:
            raise DataError(L("数据已经换过了，请重新提问。", "The data has changed. Please ask again."))
        if not self.link:
            raise DataError(L("这份数据不是从 SPSS 里读取的，不能一键运行。", "This data was not read from SPSS, so it cannot be run directly."))
        recovering = self.analysis_hold
        self.analysis_hold = True
        self.unreadable = False
        self.trial(saved)
        oms, digest = [], []  # Keep these only in completed records in done. Exclude them from plans, API responses, and reports.

        def capture():
            for syntax, specs in saved["batches"]:
                xml = self.runner(self._named(syntax), self.link)
                oms.append(zlib.compress(xml))
                digest.extend(results.digest(xml))
                yield xml, specs

        out = _read_batches(capture())
        checks = tuple(sha256(data).digest() for data in oms)
        if saved["sample"] and _most_people(out["steps"]) > saved["sample"]["kept"]:
            raise DataError(L(f"剔除没有生效：应该只算 {saved['sample']['kept']} 份，SPSS 却用了更多。这次结果请不要用，重新读取数据再试。", f"The removal did not work: only {saved['sample']['kept']} responses should count, but SPSS used more. Please do not use this result; read the data again and retry."))
        with self.lock:
            if self.plans.get(str(d["id"])) is not saved:
                raise DataError(L("运行时数据换过了，请重新提问。", "The data changed while running. Please ask again."))
            sample_audit.attach(self.ds, saved, out)
            if (recovering or self.done) and any(not x.get("free") and not x.get("table") for x in out["steps"]):
                self.unreadable = True
                raise DataError(self.hold_message())
            repeated = []
            for pid, previous in self.done.items():
                # An explicit rerun by ID replaces its own result. A second plan
                # must never add conflicting numbers to the same report.
                if pid == str(d["id"]):
                    continue
                if (saved["rules"] == previous["rules"] and saved["steps"] == previous["steps"]
                        and (saved.get("request") or saved["question"]) == (previous.get("request") or previous["question"])
                        and not any(step["method"] == "syntax" for step in saved["steps"])):
                    if previous["digest"] != digest:
                        raise DataError(L("相同问题和设置得到了不一致的原表。请检查数据和 SPSS 设置，再重新读取数据。",
                                          "The same question and settings produced different tables. Check the data and SPSS settings, then reload."))
                    repeated.append(pid)
            for pid in repeated:
                self.done.pop(pid)
            self.first.setdefault(self.ds.filename, saved["rules"])
            replaced = self.done.pop(str(d["id"]), None)
            record = {**saved, "result": out, "digest": digest, "_oms": tuple(oms), "_oms_checks": checks,
                      "_display_specs": saved["specs"]}
            if replaced and replaced["digest"] != digest:
                record["updated"] = True
            record["_record_id"] = _record_id(record)
            self.done[str(d["id"])] = record
            self.analysis_hold = False
            self.sample_pending = False
        return deepcopy(out) | {"report": self._report_size(d.get("setup") or saved["setup"])}

    def reword(self, setup: dict) -> bool:
        """After a language change, regenerate results for the current settings from the original output. Leave all results unchanged on any mismatch."""
        with self.lock:
            changed = {}
            try:
                rules = _rules(setup)
                for pid, run in self.done.items():
                    if run["rules"] != rules:
                        continue
                    if not _record_intact(run):
                        return False
                    built = plan.build(self.ds, setup, run["steps"], run["question"], limit=len(run["steps"]))
                    if built["sample"] != run["sample"] or _rules(run["setup"]) != rules:
                        return False
                    out = _read_batches(_replay(run, built))
                    if not _complete(run["result"], out):
                        return False
                    sample_audit.attach(self.ds, built | {"setup": setup, "steps": run["steps"]}, out)
                    changed[pid] = run | {"result": out, "titles": [s["title"] for s in built["steps"]], "scoring": built["scoring"],
                                          "_display_specs": built["specs"]}
                    changed[pid]["_record_id"] = _record_id(changed[pid])
            except Exception:  # Never rerun analyses to compensate for incomplete records, invalid plans, or corrupt OMS output.
                return False
            self.done.update(changed)  # Replace values at existing keys to preserve completion order.
            return True

    def _named(self, syntax: str) -> str:
        """AI-generated syntax runs on a copy. The original dataset needs a name so we can switch back to it afterward."""
        if free.COPY not in syntax:
            return syntax
        if not re.match(r"^[^\W\d][\w.]*$", self.link.get("name") or ""):
            raise DataError(L("这份数据在 SPSS 里没有名字，我没法放心地跑。关掉它，用“文件 > 打开 > 数据”重新打开一次就行。", "This data has no dataset name in SPSS, so I cannot run this safely. Close it and open it again with File > Open > Data."))
        return free.named(syntax, self.link["name"])

    def quietly(self, syntax: str) -> bytes:
        """Run once without adding output to the Viewer."""
        link = {**self.link, "hidden": True}
        try:
            return self.runner(syntax, link)
        finally:
            self.link.update({k: link[k] for k in ("cases", "variables")})

    def trial(self, saved: dict) -> None:
        """Test AI-generated syntax silently first. Return SPSS errors verbatim to the AI for correction without cluttering the Viewer."""
        for syntax, specs in saved["batches"]:
            if specs[0]["method"] != plan.FREE:
                continue
            head = "" if syntax.startswith(saved["head"]) else saved["head"] + "\n"
            got = results.free(self.quietly(self._named(head + syntax)))
            if got["errors"]:
                raise plan.SpssSaid(L("SPSS 报错：", "SPSS reported an error: ") + " ".join(got["errors"])[:900])
            if not got["tables"] and not got["charts"] and not got["texts"] and not re.search(r"\b(?:GGRAPH|GRAPH|XGRAPH|IGRAPH|/PLOT)\b", specs[0]["syntax"], re.I):
                raise plan.SpssSaid(L("SPSS 没有给出任何结果。", "SPSS produced no output. ") + free.ALONE() + " " + " ".join(got["said"])[:600])

    def audit(self, d: dict) -> dict:
        """Compute locally and keep results out of AI requests."""
        ds, _ = self._need()
        setup = d.get("setup", {})
        done = clean.apply(ds, setup)
        done.pop("keep")
        levels = d.get("levels") or setup.get("clean")  # Count cases using the thresholds shown on the page, even for unchecked rules.
        return clean.audit(ds, setup | {"clean": levels}) | {"applied": done, "report": self._report_size(setup)}

    def remember(self, d: dict) -> dict:
        """Record settings only after the user confirms them."""
        ds, profile = self._need()
        setup = d.get("setup", {})
        plan.Context(ds, setup)  # Skip invalid settings.
        return {"saved": self.memory.save(ds, setup, profile["missing_codes"])}

    def forget(self, _: dict) -> dict:
        self.memory.forget()
        return self.status()

    def _included(self, setup: dict) -> list[dict]:
        """Include only analyses run with current settings to avoid mixing samples in one report."""
        return [r for r in list(self.done.values()) if r["rules"] == _rules(setup)]

    def _report_size(self, setup: dict) -> dict:
        use = self._included(setup)
        return {"count": len(use), "skipped": len(self.done) - len(use)}

    def report(self, d: dict) -> tuple[str, bytes]:
        ds, _ = self._need()
        setup = d.get("setup", {})
        self.ensure_reportable(setup)
        use = self._included(setup)
        if not use:
            raise DataError(L("还没有按现在的设置运行过分析，先运行一个再生成报告。", "Nothing has been run with the current settings yet. Run an analysis before making the report."))
        used = {s["name"] for r in use for s in r["scoring"]}
        cleaning = None
        if setup.get("clean"):
            cleaning = clean.apply(ds, setup)
            cleaning.pop("keep")
        # Use the same plan for the body and appendix so candidate missing codes for unrelated variables are never reported as applied.
        combined = plan.build(ds, setup, [x for r in use for x in r["steps"]], limit=10**6)
        missing = set(combined["missing_variables"])
        body = report.build({
            "title": L(f"{Path(ds.filename).stem} 分析报告", f"{Path(ds.filename).stem} analysis report"), "rows": len(ds.frame), "cleaning": cleaning,
            "late": self.first[ds.filename] != use[-1]["rules"],
            "scales": [{"name": s["name"], "items": len(s["items"]), "reverse": s.get("reverse", []), "min": s["min"], "max": s["max"],
                        "method": "mean" if s.get("score") == "mean" else "sum"} for s in setup.get("scales", []) if s["name"] in used],
            "missing": [{"variable": ds.var(m["variable"]).label or m["variable"], "value": m["value"]}
                        for m in setup.get("missing", []) if m["variable"] in missing],
            "sections": [x for r in use for t, s in zip(r["titles"], r["result"]["steps"]) for x in _sections(r.get("request") or r["question"], t, s)],
            # Combine the syntax and include data preparation statements only once.
            "syntax": free.named(free.unstyled(combined["syntax"]), (self.link or {}).get("name") or free.DATA),
        })
        return L(f"{Path(ds.filename).stem} 分析报告.docx", f"{Path(ds.filename).stem} analysis report.docx"), body

    def _need(self) -> tuple[Dataset, dict]:
        if self.ds is None:
            raise DataError(L("请先打开一份数据。", "Please open some data first."))
        return self.ds, self.profile

    def status(self) -> dict:
        c = self.config
        return {"ready": c.ready, "has_key": bool(c.api_key), "base_url": c.base_url, "model": c.model, "spss": spss.home() is not None, "active": spss.active(),
                "remembered": self.memory.count(), "manual": spss.manual(),
                "dock": self.dock.status() if self.dock else None}

    def set_dock(self, d: dict) -> dict:
        if self.dock:
            self.dock.enable(bool(d.get("on")))
        return self.status()

    def configure(self, d: dict) -> dict:
        base = str(d.get("base_url") or ai.Config.base_url).strip()
        key = str(d.get("api_key") or "").strip()
        if not key and base == self.config.base_url:  # Do not reuse the old API key when switching providers.
            key = self.config.api_key
        new = ai.Config("" if d.get("clear") else key, base, str(d.get("model") or ai.Config.model).strip())
        new.check()
        self.config = new
        return self.status()

    def sent(self, d: dict) -> dict:
        _, profile = self._need()
        return ai.describe(profile, d.get("setup", {}))

    def ask(self, d: dict) -> dict:
        ds, profile = self._need()
        setup, question = d.get("setup", {}), str(d.get("question", "")).strip()
        if not question:
            raise DataError(L("请先写下想分析什么。", "Please write what you want to analyse first."))
        plan.Context(ds, setup)  # Report invalid settings to the user before contacting the model.
        if issue := scope.issue(question, profile, setup) or self.sample_issue(question):
            self.hold_analysis(sample=True)
            return {"reply": issue, "steps": [], "syntax": "", "by": "rule"}
        question = question[:2000]
        if ai.CHEATING.search(question):
            self.hold_analysis()
            return {"reply": ai.CHEATING_REPLY, "steps": [], "syntax": "", "by": "rule"}
        if self.config.ready:
            # The sidebar appends even locally refused turns to its history.
            history, blocked = [], False
            for turn in d.get("history", [])[-6:]:
                if turn.get("role") != "assistant":
                    blocked = bool(scope.issue(str(turn.get("content", "")), profile, setup))
                if not blocked:
                    history.append(turn)
            out = ai.ask_model(self.config, question, ai.describe(profile, setup), history,
                               lambda steps: plan.build(ds, setup, steps, question))
            by = "ai"
        else:
            out, by = ai.ask_offline(question, profile, setup), "offline"
        if not out["steps"]:
            self.hold_analysis()
            return {"reply": out["reply"], "steps": [], "syntax": "", "by": by}
        if by == "ai" and (issue := ai.plan_issue(question, out["steps"], profile, setup)):
            self.hold_analysis()
            return {"reply": issue, "steps": [], "syntax": "", "by": "rule"}
        return {"reply": out["reply"], "by": by, **self.prepare(question, setup, out["steps"])}

    def prepare(self, question: str, setup: dict, steps: list[dict], limit: int = plan.MAX_STEPS, *, request: str = "") -> dict:
        """Generate and store syntax for subsequent execution by ID only."""
        ds, profile = self._need()
        if issue := scope.issue(question, profile, setup) or scope.issue(request, profile, setup) or self.sample_issue(request or question):
            self.hold_analysis(sample=True)
            raise plan.PlanError(issue)
        setup, steps = deepcopy(setup), deepcopy(steps)  # The desktop app may rename items or adjust scoring in place.
        try:
            built = plan.build(ds, setup, steps, question, limit)
        except plan.PlanError:
            self.hold_analysis()
            raise
        for step, spec in zip(steps, built["specs"]):
            if spec.get("contrast"):
                step.update(deepcopy(spec["contrast"]))
        built.pop("missing_variables")
        pid = secrets.token_urlsafe(8)
        self.plans[pid] = {"syntax": built["syntax"], "specs": built.pop("specs"), "batches": built.pop("batches"), "head": built.pop("head"), "question": question, "sample": built["sample"], "steps": steps,
                           "setup": setup, "rules": _rules(setup), "scoring": built["scoring"], "titles": [s["title"] for s in built["steps"]]}
        if request:
            self.plans[pid]["request"] = request
        return {"id": pid, **deepcopy(built)}

    def export(self) -> tuple[str, bytes]:
        ds, _ = self._need()
        return Path(ds.filename).stem + "_整理后.sav", to_sav_bytes(ds)


def make_server(session: Session, port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: dict):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def _host_ok(self) -> bool:
            port = self.server.server_address[1]
            return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

        def do_GET(self):
            if not self._host_ok():
                return self._json(403, {"error": "拒绝访问"})
            if self.path.split("?")[0] != "/":
                return self._json(404, {"error": "没有这个页面"})
            html = (STATIC / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", token)
            csp = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"
            self._send(200, html.encode(), "text/html; charset=utf-8", {"Content-Security-Policy": csp})

        def do_POST(self):
            size = content_length(self.headers)
            key = self.headers.get("X-Token", "")
            if not self._host_ok() or not key.isascii() or not secrets.compare_digest(key, token):
                discard(self, size)
                return self._json(403, {"error": "拒绝访问"})
            if size is None:
                discard(self, size)
                return self._json(400, {"error": "无法确定正文长度。"})
            if size > MAX_UPLOAD:
                discard(self, size)
                return self._json(413, {"error": "文件超过 100 MB。"})
            body = self.rfile.read(size)
            try:
                if self.path == "/api/load":
                    return self._json(200, session.open(unquote(self.headers.get("X-Filename", "")), body))
                if self.path == "/api/sample":
                    return self._json(200, session.open(SAMPLE.name, SAMPLE.read_bytes()))
                if self.path in {"/api/export", "/api/report"}:
                    name, content = session.export() if self.path == "/api/export" else session.report(json.loads(body or b"{}"))
                    return self._send(200, content, "application/octet-stream", {"X-Filename": quote(name)})
                actions = {"/api/ask": session.ask, "/api/config": session.configure, "/api/sent": session.sent, "/api/dock": session.set_dock, "/api/run": session.run, "/api/audit": session.audit, "/api/remember": session.remember, "/api/forget": session.forget,
                           "/api/from-spss": session.open_from_spss,
                           "/api/status": lambda _: session.status()}
                if self.path not in actions:
                    return self._json(404, {"error": "没有这个接口"})
                self._json(200, actions[self.path](json.loads(body or b"{}")))
            except spss.DataChanged as e:
                self._json(400, {"error": str(e), "changed": True})
            except (DataError, plan.PlanError, ai.AIError, spss.SpssError) as e:
                self._json(400, {"error": str(e)})
            except Exception as e:
                self._json(500, {"error": f"程序出错了：{type(e).__name__}"})
                raise

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server, f"http://127.0.0.1:{server.server_address[1]}/"
