"""Localhost-only server for the sidebar page."""

from __future__ import annotations

import json
import re
import secrets
import threading
import zlib
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

from . import ai, clean, connect, free, plan, report, results, sample_audit, scope, scope_review, spss
from .data import DataError, Dataset, drop_derived, load, to_sav_bytes
from .lang import L
from .local_http import content_length, discard
from .memory import Memory
from .recognize import recognize

STATIC = Path(__file__).parent / "static"
SAMPLE = Path(__file__).parent / "sample" / "zh" / "练习数据.sav"
MAX_UPLOAD = 100 * 1024 * 1024


def _model_error(error: Exception, key: str) -> ai.AIError:
    """Preserve safe provider guidance without exposing credentials or raw transport errors."""
    if isinstance(error, ai.PROVIDER_IO_ERRORS):
        return ai.AIError(ai.network_error())
    if isinstance(error, ai.AIError):
        message = str(error)
        if message == ai.network_error() or key.strip() not in message:
            return ai.AIError(message)
    return ai.AIError(L("在线模型未完成本次分析。请检查模型设置后重试。",
                        "The online model did not finish this analysis. Check the model settings and try again."))


def _expired_plan() -> DataError:
    return DataError(L("此分析计划已失效，请重新提问。", "This analysis plan has expired. Please ask again."))


def _rules(setup: dict) -> str:
    """Fingerprint exclusion criteria, scoring, and missing-value rules. Renaming does not change the rules."""
    pick = lambda xs, *ks: sorted(json.dumps([sorted(x[k]) if isinstance(x.get(k), list) else x.get(k) for k in ks]) for x in xs or [])
    return json.dumps([pick(setup.get("clean"), "id", "value"), pick(setup.get("missing"), "variable", "value"),
                       pick(setup.get("scales"), "id", "items", "reverse", "min", "max", "score")])


def _record_id(run: dict) -> bytes:
    """Bind the displayed steps to their question and executed plan. Keep this value in memory."""
    fields = [run.get(k) for k in ("question", "request", "steps", "syntax", "rules", "setup", "titles", "_confirmed_scope")]
    return sha256(json.dumps([fields, run["result"]], sort_keys=True, ensure_ascii=False).encode()).digest()


def _record_intact(run: dict) -> bool:
    try:
        return (run["_record_id"] == _record_id(run)
                and len(run["_oms"]) == len(run["batches"]) > 0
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
    if (any(old.get(k) != new.get(k) for k in ("contrast", "selection", "condition", "codes", "controls", "indicators"))
            or any(old[k] != new[k] for k in ("method", "kind", "commands", "syntax"))):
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
        self.lock = threading.RLock()
        self._revision = 0  # Browser requests belong to one chat, dataset and provider selection.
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
        self.adjustment_pending = False
        self.unreadable = False
        self.content = b""  # Data file as opened, for the reproducibility package
        self.first: dict[str, str] = {}  # Rules in effect when results first appeared for each dataset. Retain them across reloads.

    def new_chat(self) -> None:
        """Retire all plans and results. Keep the dataset, settings and original scoring baseline."""
        with self.lock:
            self._revision += 1
            self.plans, self.done = {}, {}
            self.analysis_hold = False
            self.sample_pending = False
            self.adjustment_pending = False
            self.unreadable = False

    def open(self, name: str, content: bytes, link: dict | None = None) -> dict:
        ds = load(name, content)
        if link:
            drop_derived(ds)
        profile = recognize(ds) | {"linked": bool(link)}
        profile["saved"] = self.memory.recall(ds, profile["missing_codes"])
        with self.lock:
            self.ds, self.profile, self.link, self.content = ds, profile, link, content
            self.new_chat()
        return profile

    def hold_analysis(self, sample=False, adjustment=False) -> None:
        """Invalidate outstanding actions without erasing earlier completed records."""
        with self.lock:
            self.analysis_hold = True
            self.unreadable = False
            self.sample_pending |= sample
            self.adjustment_pending |= adjustment
            self.plans = {}  # Also invalidate in-flight replies that captured the previous plan set.

    def sample_issue(self, request: str) -> str:
        """A full sample and an unadjusted analysis are separate decisions."""
        previous = next(reversed(self.done.values()), None)
        last = previous["steps"][0]["selection"]["mode"] if previous and previous.get("_confirmed_scope") else ""
        full = re.search(r"全样本|全部样本|所有(?:人|样本|受访者)|不分男女|"
                         r"\b(?:(?:full|entire|whole) (?:sample|dataset|data set)|all (?:cases|participants|respondents))\b", request, re.I)
        negative = re.search(r"不要|不想|不用|不应|不能|不取|别用|排除|并非|不是|"
                             r"\b(?:no|not|never|without|except|exclude|\w+n['’]t)\b", request, re.I)
        if self.adjustment_pending or last == "adjust":
            plain = re.search(r"(?:普通|零阶|双变量)(?:\s*(?:Pearson|皮尔逊))?\s*相关"
                              r"|\b(?:ordinary|unadjusted|zero[- ]order|bivariate) (?:pearson )?correlation\b", request, re.I)
            if not plain or negative or ai.adjustment_requested(request):
                return L("上次的问题涉及控制变量。请重述分析变量和控制变量，或明确要求普通相关。新任务可用 /new。",
                         "The previous request involved controls. Specify both measures and the controls, or explicitly ask for an unadjusted correlation. Use /new for a new task.")
        if not (self.sample_pending or last and last != "adjust") or (full and not negative):
            return ""
        return L("上次的问题涉及样本筛选或分组。请重述组别和分析变量，或明确说“用全样本”并重述分析问题。",
                 "The previous request involved a filter or groups. Restate the groups and variables, or repeat the question and explicitly request the full sample.")

    def hold_message(self) -> str:
        if not self.analysis_hold:
            return ""
        if self.unreadable:
            return L("没能自动读懂这次的 SPSS 原表，没有可用结果。请在查看器中手动核对。不会沿用上次的数字。",
                     "I could not read the SPSS table for this request. No result is available. Check the Viewer manually. Previous results are hidden.")
        if self.adjustment_pending:
            return L("本次控制变量尚未核实，没有可用的偏相关结果。请勿沿用上次的数字。",
                     "The controls remain unverified. No partial correlation is available. Do not reuse previous numbers.")
        if self.sample_pending:
            return L("这次筛选请求没有可用结果。未完成筛选，请勿沿用上一题的数字。",
                     "No result is available for this filter request. The filter was not applied. Do not reuse earlier results.")
        return L("这次请求没有可用结果，不能沿用上次的数字。请解决前面的问题后重新提问。",
                 "No result is available for this request. Do not reuse previous numbers. Resolve the issue above and try again.")

    def review_issue(self, record: dict) -> str:
        if issue := self.hold_message():
            return issue
        if not _record_intact(record):
            return L("原问题、筛选条件、分析步骤或结果与记录不一致，无法核实。请重新分析。",
                     "The request, filter, steps or results differ from the saved record. Run the analysis again.")
        if record.get("_confirmed_scope"):
            for text in {record["question"], record.get("request") or record["question"]}:
                if issue := scope_review.conflict(text, self.profile, record["setup"], record["steps"]):
                    return issue
        else:
            for key in ("request", "question"):
                text = record.get(key) or ""
                if issue := (scope.issue(text, self.profile or {}, record["setup"])
                             or ai.request_issue(text, record["steps"], self.profile or {}, record["setup"])):
                    return issue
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

    def _runnable(self, plan_id: str) -> dict:
        saved = self.plans.get(plan_id)
        if not saved:
            raise _expired_plan()
        if not self.link:
            raise DataError(L("这份数据不是从 SPSS 里读取的，不能一键运行。", "This data was not read from SPSS, so it cannot be run directly."))
        return saved

    def _sidebar_run(self, d: dict) -> dict:
        """Check inference once per manual click, before any SPSS work, including trial syntax."""
        plan_id = str(d.get("id"))
        with self.lock:
            saved = self._runnable(plan_id)
            if d["revision"] != self._revision or ("setup" in d and _rules(d["setup"]) != saved["rules"]):
                raise _expired_plan()
            cfg = self.config
            if not cfg.ready:
                self.hold_analysis()
                raise ai.AIError(ai.model_required())
            provider = connect.House("openai-completions", cfg.base_url, cfg.model, cfg.api_key)
            plans, ds, link, original_link = self.plans, self.ds, self.link, self.link.copy()
            original_plan, previous = deepcopy(saved), self.done.get(plan_id)

        def verify() -> None:
            # Leave a newer chat, replacement plan or more recent result untouched.
            if (self._revision != d["revision"] or self.plans is not plans
                    or plans.get(plan_id) is not saved or self.done.get(plan_id) is not previous):
                raise _expired_plan() from None
            if (saved != original_plan or self.ds is not ds or self.link is not link or link != original_link
                    or self.config is not cfg or (cfg.base_url, cfg.model, cfg.api_key) != (provider.url, provider.model, provider.key)):
                self.hold_analysis()
                raise _expired_plan() from None

        try:
            connect.require_inference(provider)
        except Exception as error:
            with self.lock:
                verify()
                self.hold_analysis()
            raise _model_error(error, provider.key) from None
        return self._execute(d, verify)

    def run(self, d: dict) -> dict:
        """Execute an explicit plan from a caller that manages its own model connection."""
        return self._execute(d)

    def _execute(self, d: dict, verify: Callable[[], None] | None = None) -> dict:
        """Run only syntax generated by this application. The page cannot submit syntax."""
        plan_id = str(d.get("id"))
        with self.lock:
            if verify is not None:
                verify()
            saved = self._runnable(plan_id)
            self.analysis_hold = True
            self.unreadable = False

        def submit(syntax: str, *, hidden=False) -> bytes:
            with self.lock:
                if self.plans.get(plan_id) is not saved:
                    raise _expired_plan()
                command, link = self._named(syntax), self.link
            return self._quietly(command, link) if hidden else self.runner(command, link)

        self._trial(saved, lambda syntax: submit(syntax, hidden=True))
        oms, digest = [], []  # Keep these only in completed records in done. Exclude them from plans, API responses, and reports.

        def capture():
            for syntax, specs in saved["batches"]:
                xml = submit(syntax)
                oms.append(zlib.compress(xml))
                digest.extend(results.digest(xml))
                yield xml, specs

        out = _read_batches(capture())
        checks = tuple(sha256(data).digest() for data in oms)
        if saved["sample"] and _most_people(out["steps"]) > saved["sample"]["kept"]:
            raise DataError(L(f"剔除没有生效：应该只算 {saved['sample']['kept']} 份，SPSS 却用了更多。这次结果请不要用，重新读取数据再试。", f"The removal did not work: only {saved['sample']['kept']} responses should count, but SPSS used more. Please do not use this result; read the data again and retry."))
        with self.lock:
            if self.plans.get(plan_id) is not saved:
                raise _expired_plan()
            sample_audit.attach(self.ds, saved, out)
            unreadable = [item for item in out["steps"]
                          if not item.get("free") and (not item.get("table") or not item.get("sources"))]
            if unreadable:
                self.unreadable = True
                details = [item["verdict"] for item in unreadable if not item.get("table") and item.get("verdict")]
                raise DataError("\n".join(dict.fromkeys([*details, self.hold_message()])))
            repeated = []
            for pid, previous in self.done.items():
                # An explicit rerun by ID replaces its own result. A second plan
                # must never add conflicting numbers to the same report.
                if pid == plan_id:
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
            replaced = self.done.pop(plan_id, None)
            record = {**saved, "result": out, "digest": digest, "_oms": tuple(oms), "_oms_checks": checks,
                      "_display_specs": saved["specs"]}
            if replaced and replaced["digest"] != digest:
                record["updated"] = True
            record["_record_id"] = _record_id(record)
            self.done[plan_id] = record
            self.analysis_hold = False
            self.sample_pending = False
            self.adjustment_pending = False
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
        return self._quietly(syntax, self.link)

    def _quietly(self, syntax: str, target: dict) -> bytes:
        link = {**target, "hidden": True}
        try:
            return self.runner(syntax, link)
        finally:
            # An ongoing trial belongs to the original dataset even if a new one was opened.
            target.update({k: link[k] for k in ("cases", "variables") if k in link})

    def trial(self, saved: dict) -> None:
        """Test AI-generated syntax silently first. Return SPSS errors verbatim to the AI for correction without cluttering the Viewer."""
        self._trial(saved, lambda syntax: self.quietly(self._named(syntax)))

    @staticmethod
    def _trial(saved: dict, submit: Callable[[str], bytes]) -> None:
        for syntax, specs in saved["batches"]:
            if specs[0]["method"] != plan.FREE:
                continue
            head = "" if syntax.startswith(saved["head"]) else saved["head"] + "\n"
            got = results.free(submit(head + syntax))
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
        if self.analysis_hold:
            return []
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
            "scoped": any(r.get("_confirmed_scope") for r in use),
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
        with self.lock:
            if d.get("clear"):
                new = replace(self.config, api_key="")
            else:
                base = str(d.get("base_url", ai.Config.base_url) or "").strip()
                model = str(d.get("model", ai.Config.model) or "").strip()
                key = str(d.get("api_key") or "").strip()
                if not key and base == self.config.base_url:  # Never carry a key across providers.
                    key = self.config.api_key
                new = ai.Config(key, base, model)
                if key:
                    new.check()
                else:
                    new.check_endpoint()  # An incomplete selection cannot be used for chat.
            if new != self.config:
                self.config = new
                self._revision += 1
                if self.plans or self.done or not new.ready:
                    self.hold_analysis()
        return self.status()

    def sent(self, d: dict) -> dict:
        _, profile = self._need()
        return ai.describe(profile, d.get("setup", {}))

    def _unavailable(self, plans: dict) -> dict:
        if self.plans is plans:
            self.hold_analysis()
        return {"reply": ai.model_required(), "steps": [], "syntax": "", "by": "unavailable"}

    def ask(self, d: dict) -> dict:
        with self.lock:
            if d.get("revision", self._revision) != self._revision:
                raise DataError(L("对话已改变，请重新提问。", "The chat changed. Please ask again."))
            cfg, plans = self.config, self.plans
            if self.ds is None and not cfg.ready:
                return self._unavailable(plans)
            ds, profile = self._need()
            setup, question = d.get("setup", {}), str(d.get("question", "")).strip()
            if not question:
                raise DataError(L("请先写下想分析什么。", "Please write what you want to analyse first."))
            if issue := self.sample_issue(question):
                self.hold_analysis()
                return {"reply": issue, "steps": [], "syntax": "", "by": "rule"}
            if issue := scope.issue(question, profile, setup):
                self.hold_analysis(sample=True)
                return {"reply": issue, "steps": [], "syntax": "", "by": "rule"}
            question = question[:2000]
            if ai.CHEATING.search(question):
                self.hold_analysis()
                return {"reply": ai.CHEATING_REPLY, "steps": [], "syntax": "", "by": "rule"}
            if not cfg.ready:
                return self._unavailable(plans)
            try:
                plan.Context(ds, setup)  # Report invalid settings before contacting the model.
            except (plan.PlanError, DataError):
                self.hold_analysis()
                raise
        # The sidebar may include locally refused turns in its history.
        history, blocked = [], False
        for turn in d.get("history", [])[-6:]:
            if turn.get("role") != "assistant":
                blocked = bool(scope.issue(str(turn.get("content", "")), profile, setup))
            if not blocked:
                history.append(turn)
        try:
            out = ai.ask_model(cfg, question, ai.describe(profile, setup), history,
                               lambda steps: plan.build(ds, setup, steps, question))
        except Exception as error:
            with self.lock:
                if self.config is cfg and self.plans is plans:
                    self.hold_analysis()
            raise _model_error(error, cfg.api_key) from None
        # Do not publish a late plan after a data change, a hold or a key reset.
        with self.lock:
            if not self.config.ready:
                return self._unavailable(plans)
            if self.config is not cfg or self.plans is not plans:
                raise DataError(L("数据、模型或分析状态已改变，请重新提问。",
                                  "The data, model or analysis state changed. Please ask again."))
            if not out["steps"]:
                self.hold_analysis(adjustment=ai.adjustment_requested(question))
                return {"reply": out["reply"], "steps": [], "syntax": "", "by": "ai"}
            if issue := ai.request_issue(question, out["steps"], profile, setup):
                self.hold_analysis(adjustment=ai.adjustment_requested(question))
                return {"reply": issue, "steps": [], "syntax": "", "by": "rule"}
            return {"reply": out["reply"], "by": "ai", **self.prepare(question, setup, out["steps"])}

    def prepare(self, question: str, setup: dict, steps: list[dict], limit: int = plan.MAX_STEPS, *, request: str = "") -> dict:
        """Generate and store syntax for subsequent execution by ID only."""
        ds, profile = self._need()
        if issue := self.sample_issue(request or question):
            self.hold_analysis()
            raise plan.PlanError(issue)
        if issue := scope.issue(question, profile, setup) or scope.issue(request, profile, setup):
            self.hold_analysis(sample=True)
            raise plan.PlanError(issue)
        for text in dict.fromkeys([request, question]):
            if issue := ai.request_issue(text, steps, profile, setup):
                self.hold_analysis(adjustment=ai.adjustment_requested(text))
                raise plan.PlanError(issue)
        return self._prepare(question, setup, steps, limit, request)

    def prepare_confirmed(self, question: str, setup: dict, steps: list[dict]) -> dict:
        """Only the desktop confirmation handler may enter this path, never model tools."""
        _, profile = self._need()
        if issue := scope_review.conflict(question, profile, setup, steps):
            self.hold_analysis(sample=True)
            raise plan.PlanError(issue)
        return self._prepare(question, setup, steps, 12, "", confirmed=True)

    def _prepare(self, question, setup, steps, limit, request, *, confirmed=False):
        ds, _ = self._need()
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
        if confirmed:
            self.plans[pid]["_confirmed_scope"] = True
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

        def _stale(self):
            self._json(409, {"stale": True, "error": L("对话、数据或模型已改变。请刷新侧边栏后重试。",
                                                      "The chat, data or model changed. Refresh the sidebar and try again.")})

        def do_GET(self):
            if not self._host_ok():
                return self._json(403, {"error": "拒绝访问"})
            if self.path.split("?")[0] != "/":
                return self._json(404, {"error": "没有这个页面"})
            html = (STATIC / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", token)
            html = html.replace("__CHAT__", str(session._revision))
            html = html.replace("__LANG__", L("zh-CN", "en")).replace("__NETWORK_ERROR__", ai.network_error())
            csp = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"
            self._send(200, html.encode(), "text/html; charset=utf-8", {"Content-Security-Policy": csp})

        def do_POST(self):
            revision = session._revision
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
                data = {} if self.path == "/api/load" else json.loads(body or b"{}")
                with session.lock:
                    if revision != session._revision or self.headers.get("X-Chat", str(revision)) != str(revision):
                        return self._stale()
                    if self.path == "/api/new":
                        session.new_chat()
                        return self._json(200, {"revision": session._revision})
                    if self.path == "/api/load":
                        profile = session.open(unquote(self.headers.get("X-Filename", "")), body)
                        return self._json(200, profile | {"revision": session._revision})
                    if self.path == "/api/sample":
                        profile = session.open(SAMPLE.name, SAMPLE.read_bytes())
                        return self._json(200, profile | {"revision": session._revision})
                    settings = {"/api/config": session.configure, "/api/from-spss": session.open_from_spss,
                                "/api/remember": session.remember, "/api/forget": session.forget, "/api/dock": session.set_dock,
                                "/api/status": lambda _: session.status()}
                    if self.path in settings:
                        result = settings[self.path](data)
                        return self._json(200, result | {"revision": session._revision})
                    plans = session.plans
                # Keep the lock free during model requests, SPSS execution and document generation.
                if self.path in {"/api/export", "/api/report"}:
                    name, content = session.export() if self.path == "/api/export" else session.report(data)
                    if revision != session._revision or (self.path == "/api/report" and (plans is not session.plans or session.analysis_hold)):
                        return self._stale()
                    return self._send(200, content, "application/octet-stream", {"X-Filename": quote(name)})
                actions = {"/api/ask": session.ask, "/api/sent": session.sent, "/api/run": session._sidebar_run, "/api/audit": session.audit}
                if self.path not in actions:
                    return self._json(404, {"error": "没有这个接口"})
                result = actions[self.path](data | {"revision": revision})
                if revision != session._revision:
                    return self._stale()
                self._json(200, result)
            except spss.DataChanged as e:
                self._json(400, {"error": str(e), "changed": True})
            except (DataError, plan.PlanError, ai.AIError, spss.SpssError) as e:
                if revision != session._revision:
                    return self._stale()
                self._json(400, {"error": str(e)})
            except Exception as e:
                self._json(500, {"error": f"程序出错了：{type(e).__name__}"})
                raise

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server, f"http://127.0.0.1:{server.server_address[1]}/"
