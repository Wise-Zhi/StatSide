"""只监听本机的小服务，给侧边栏页面用。"""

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

from . import ai, clean, free, plan, report, results, spss
from .data import DataError, Dataset, drop_derived, load, to_sav_bytes
from .lang import L
from .local_http import content_length, discard
from .memory import Memory
from .recognize import recognize

STATIC = Path(__file__).parent / "static"
SAMPLE = Path(__file__).parent / "sample" / "zh" / "练习数据.sav"
MAX_UPLOAD = 100 * 1024 * 1024


def _rules(setup: dict) -> str:
    """剔除标准、计分和缺失值的指纹。改名字不算改规则。"""
    pick = lambda xs, *ks: sorted(json.dumps([sorted(x[k]) if isinstance(x.get(k), list) else x.get(k) for k in ks]) for x in xs or [])
    return json.dumps([pick(setup.get("clean"), "id", "value"), pick(setup.get("missing"), "variable", "value"),
                       pick(setup.get("scales"), "id", "items", "reverse", "min", "max", "score")])


def _sections(question: str, title: str, s: dict) -> list[dict]:
    """报告里的一项。AI 写的分析可能有好几张表，列多行少的横竖对调（独立样本 t 检验那张最要紧的表就是这样），还放不下的只说在查看器里。"""
    if not s.get("free"):
        return [{"question": question, "title": title, "lines": s["lines"], "notes": s["notes"] or ([] if s["lines"] else [s["verdict"]]), "table": s.get("table")}]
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
    """SPSS 输出里出现过的最大人数，用来核对剔除有没有生效。"""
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
    """正式运行与换语言按相同顺序读表，跨批次只合并重复的提示。"""
    out = {"steps": [], "problems": [], "settings": []}
    for xml, specs in batches:
        batch = results.read(xml, specs)
        if len(batch["steps"]) != len(specs):
            raise ValueError("OMS step count mismatch")
        for k, v in batch.items():
            out[k] += [x for x in v if k == "steps" or x not in out[k]]
    return out


def _same_analysis(old: dict, new: dict) -> bool:
    """只允许量表名称、得分标题和角色说明变化。方法相同也要核对变量、顺序和组码。"""
    if old.get("contrast") != new.get("contrast") or any(old[k] != new[k] for k in ("method", "kind", "commands", "syntax")):
        return False
    for a, b in zip(old["refs"], new["refs"], strict=True):
        if a.scale and b.scale:
            b = replace(b, title=a.title, scale=b.scale | {"name": a.scale["name"]})
        if a != b:
            return False
    return True


def _replay(run: dict, built: dict) -> Iterable[tuple[bytes, list[dict]]]:
    """复现用的 digest 忽略附注和日志，换语言则要逐批核对同一份原文。"""
    for data, check, (_, old), (_, new) in zip(run["_oms"], run["_oms_checks"], run["batches"], built["batches"], strict=True):
        if sha256(data).digest() != check or not all(_same_analysis(a, b) for a, b in zip(old, new, strict=True)):
            raise ValueError("OMS batch mismatch")
        yield zlib.decompress(data), new


def _complete(old: dict, new: dict) -> bool:
    """read 可能只读出部分内容，或返回“没能自动读懂”，不一定抛异常。"""
    if old["problems"] != new["problems"] or len(old["settings"]) != len(new["settings"]):
        return False
    for a, b in zip(old["steps"], new["steps"], strict=True):
        if len(a["lines"]) != len(b["lines"]) or len(a["notes"]) != len(b["notes"]):
            return False
        if a.get("free"):  # 自定义语法没有 lines，可能只有图或文字输出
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
        self.memory = Memory(store)  # 不给路径就不记
        self.ds: Dataset | None = None
        self.profile: dict | None = None
        self.dock = None  # 桌面模式下由 app.py 填入
        self.link: dict | None = None  # 数据是从 SPSS 里读来的，才能一键运行
        self.plans: dict[str, dict] = {}
        self.done: dict[str, dict] = {}  # 已经运行过的分析，写报告用
        self.content = b""  # 打开时的数据文件，做复现包用
        self.first: dict[str, str] = {}  # 每份数据第一次看到结果时的规则，重新读取也不清

    def open(self, name: str, content: bytes, link: dict | None = None) -> dict:
        ds = load(name, content)
        if link:
            drop_derived(ds)
        profile = recognize(ds) | {"linked": bool(link)}
        profile["saved"] = self.memory.recall(ds, profile["missing_codes"])
        with self.lock:
            self.ds, self.profile, self.link, self.plans, self.done, self.content = ds, profile, link, {}, {}, content
        return profile

    def open_from_spss(self, d: dict) -> dict:
        info, content = spss.read_active(str(d.get("name") or ""))
        title = lambda x: Path(x["path"]).name or x["name"] or L("SPSS 当前数据", "Current SPSS data")
        me = {k: info[k] for k in ("path", "name", "cases", "variables")}
        profile = self.open(Path(title(info)).stem + ".sav", content, me)
        profile["dataset"] = me["name"]
        profile["others"] = [{"name": x["name"], "title": title(x)} for x in info["open"] if x["variables"] and x["name"] != me["name"]]
        return profile

    def run(self, d: dict) -> dict:
        """只运行本程序自己生成过的语法，页面不能传语法进来。"""
        saved = self.plans.get(str(d.get("id")))
        if not saved:
            raise DataError(L("数据已经换过了，请重新提问。", "The data has changed. Please ask again."))
        if not self.link:
            raise DataError(L("这份数据不是从 SPSS 里读取的，不能一键运行。", "This data was not read from SPSS, so it cannot be run directly."))
        self.trial(saved)
        oms, digest = [], []  # 只跟随 done 里的完成记录，不能放进计划、接口返回值或报告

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
            self.first.setdefault(self.ds.filename, saved["rules"])
            self.done.pop(str(d["id"]), None)
            self.done[str(d["id"])] = {**saved, "result": out, "digest": digest, "_oms": tuple(oms), "_oms_checks": checks}
        return out | {"report": self._report_size(d.get("setup") or saved["setup"])}

    def reword(self, setup: dict) -> bool:
        """切换语言后用原始输出重写当前设置下的结果。任何一项对不上就全部保留原样。"""
        with self.lock:
            changed = {}
            try:
                rules = _rules(setup)
                for pid, run in self.done.items():
                    if run["rules"] != rules:
                        continue
                    built = plan.build(self.ds, setup, run["steps"], run["question"], limit=len(run["steps"]))
                    if built["sample"] != run["sample"] or _rules(run["setup"]) != rules:
                        return False
                    out = _read_batches(_replay(run, built))
                    if not _complete(run["result"], out):
                        return False
                    changed[pid] = run | {"result": out, "titles": [s["title"] for s in built["steps"]], "scoring": built["scoring"]}
            except Exception:  # 旧记录不全、计划失效或 OMS 损坏都不能靠重跑来补
                return False
            self.done.update(changed)  # 替换原键，不改变完成顺序
            return True

    def _named(self, syntax: str) -> str:
        """AI 写的语法在副本上跑，跑完要按名字切回来，所以数据集得有名字。"""
        if free.COPY not in syntax:
            return syntax
        if not re.match(r"^[^\W\d][\w.]*$", self.link.get("name") or ""):
            raise DataError(L("这份数据在 SPSS 里没有名字，我没法放心地跑。关掉它，用“文件 > 打开 > 数据”重新打开一次就行。", "This data has no dataset name in SPSS, so I cannot run this safely. Close it and open it again with File > Open > Data."))
        return free.named(syntax, self.link["name"])

    def quietly(self, syntax: str) -> bytes:
        """跑一遍，但不往查看器里放东西。"""
        link = {**self.link, "hidden": True}
        try:
            return self.runner(syntax, link)
        finally:
            self.link.update({k: link[k] for k in ("cases", "variables")})

    def trial(self, saved: dict) -> None:
        """AI 写的语法先悄悄试一遍，出错就把 SPSS 的原话交回去让它改，不弄乱用户的查看器。"""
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
        """只在本机算，结果不发给 AI。"""
        ds, _ = self._need()
        setup = d.get("setup", {})
        done = clean.apply(ds, setup)
        done.pop("keep")
        levels = d.get("levels") or setup.get("clean")  # 没勾选的规则也按页面上的阈值数人数
        return clean.audit(ds, setup | {"clean": levels}) | {"applied": done, "report": self._report_size(setup)}

    def remember(self, d: dict) -> dict:
        """用户确认过设置之后才记。"""
        ds, profile = self._need()
        setup = d.get("setup", {})
        plan.Context(ds, setup)  # 不成立的设置不记
        return {"saved": self.memory.save(ds, setup, profile["missing_codes"])}

    def forget(self, _: dict) -> dict:
        self.memory.forget()
        return self.status()

    def _included(self, setup: dict) -> list[dict]:
        """报告只收按当前设置算的分析，免得一份报告里混着两种样本。"""
        return [r for r in list(self.done.values()) if r["rules"] == _rules(setup)]

    def _report_size(self, setup: dict) -> dict:
        use = self._included(setup)
        return {"count": len(use), "skipped": len(self.done) - len(use)}

    def report(self, d: dict) -> tuple[str, bytes]:
        ds, _ = self._need()
        setup = d.get("setup", {})
        use = self._included(setup)
        if not use:
            raise DataError(L("还没有按现在的设置运行过分析，先运行一个再生成报告。", "Nothing has been run with the current settings yet. Run an analysis before making the report."))
        used = {s["name"] for r in use for s in r["scoring"]}
        cleaning = None
        if setup.get("clean"):
            cleaning = clean.apply(ds, setup)
            cleaning.pop("keep")
        # 正文与附录使用同一份计划，避免把无关变量的候选缺失编码写成已执行的操作。
        combined = plan.build(ds, setup, [x for r in use for x in r["steps"]], limit=10**6)
        missing = set(combined["missing_variables"])
        body = report.build({
            "title": L(f"{Path(ds.filename).stem} 分析报告", f"{Path(ds.filename).stem} analysis report"), "rows": len(ds.frame), "cleaning": cleaning,
            "late": self.first[ds.filename] != use[-1]["rules"],
            "scales": [{"name": s["name"], "items": len(s["items"]), "reverse": s.get("reverse", []), "min": s["min"], "max": s["max"],
                        "method": "mean" if s.get("score") == "mean" else "sum"} for s in setup.get("scales", []) if s["name"] in used],
            "missing": [{"variable": ds.var(m["variable"]).label or m["variable"], "value": m["value"]}
                        for m in setup.get("missing", []) if m["variable"] in missing],
            "sections": [x for r in use for t, s in zip(r["titles"], r["result"]["steps"]) for x in _sections(r["question"], t, s)],
            # 合成一份，准备数据的语句只写一遍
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
        if not key and base == self.config.base_url:  # 换了服务商就不沿用旧 Key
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
        setup, question = d.get("setup", {}), str(d.get("question", "")).strip()[:2000]
        if not question:
            raise DataError(L("请先写下想分析什么。", "Please write what you want to analyse first."))
        plan.Context(ds, setup)  # 设置本身有问题就先告诉用户，不去问模型
        if ai.CHEATING.search(question):
            return {"reply": ai.CHEATING_REPLY, "steps": [], "syntax": "", "by": "rule"}
        if self.config.ready:
            out = ai.ask_model(self.config, question, ai.describe(profile, setup), d.get("history", []),
                               lambda steps: plan.build(ds, setup, steps, question))
            by = "ai"
        else:
            out, by = ai.ask_offline(question, profile, setup), "offline"
        if not out["steps"]:
            return {"reply": out["reply"], "steps": [], "syntax": "", "by": by}
        return {"reply": out["reply"], "by": by, **self.prepare(question, setup, out["steps"])}

    def prepare(self, question: str, setup: dict, steps: list[dict], limit: int = plan.MAX_STEPS) -> dict:
        """生成语法并记下来，之后只能按编号运行。"""
        ds, _ = self._need()
        setup, steps = deepcopy(setup), deepcopy(steps)  # 桌面端可能在原对象上改名或调整计分
        built = plan.build(ds, setup, steps, question, limit)
        for step, spec in zip(steps, built["specs"]):
            if spec.get("contrast"):
                step.update(deepcopy(spec["contrast"]))
        built.pop("missing_variables")
        pid = secrets.token_urlsafe(8)
        self.plans[pid] = {"syntax": built["syntax"], "specs": built.pop("specs"), "batches": built.pop("batches"), "head": built.pop("head"), "question": question, "sample": built["sample"], "steps": steps,
                           "setup": setup, "rules": _rules(setup), "scoring": built["scoring"], "titles": [s["title"] for s in built["steps"]]}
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
