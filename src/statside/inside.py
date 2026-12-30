"""Entry point for use inside SPSS without a sidebar. Questions come from an SPSS dialog and replies appear in the Viewer.

Launched by spss_ext/STATSIDE_ASK.py. Exchange one JSON line in each direction per step.
First receive data and a question and return text and syntax. Then receive the SPSS results and return a conclusion.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import ai, plan, results, sample_audit, scoring
from .data import DataError
from .lang import L
from .memory import DEFAULT
from .server import Session, _snapshot


def config() -> ai.Config:
    """Connect only if the user explicitly set STATSIDE_API_KEY. Never use keys from other applications."""
    e = os.environ
    return ai.Config(e.get("STATSIDE_API_KEY", "").strip(), e.get("STATSIDE_API_URL", ai.Config.base_url).strip(),
                     e.get("STATSIDE_MODEL", ai.Config.model).strip())


def _name(profile: dict, variable: str) -> str:
    v = next((v for v in profile["variables"] if v["name"] == variable), None)
    return L(f"{variable}（{v['label']}）", f"{variable} ({v['label']})") if v and v["label"] else variable


def _parts(title: str, text: list[str], **more) -> dict:
    return {"parts": [{"title": title, "text": text}], **more}


def describe_setup(profile: dict, setup: dict) -> list[str]:
    out = []
    for s in setup["scales"]:
        score = L("取平均分", "mean") if s.get("score") == "mean" else L("算总分", "sum")
        bounds = f"{s['min']:g}–{s['max']:g}" if s["min"] is not None else L("理论范围未提供", "range not supplied")
        out.append(L(f"· 量表“{s['name']}”：{len(s['items'])} 题（{', '.join(s['items'])}），{bounds}，{score}",
                     f"· {s['name']} has {len(s['items'])} items ({', '.join(s['items'])}), {bounds}, using the {score}."))
        reverse = L("、", ", ").join(_name(profile, n) for n in s["reverse"])
        out.append(L("  反向题：", "  Reverse-scored items: ") + (reverse or L("没有", "none")))
    for m in setup["missing"]:
        name = _name(profile, m["variable"])
        out.append(L(f"· {name} 里的 {m['value']:g} 当作没有回答，不参加计算",
                     f"· Treat {m['value']:g} in {name} as missing and exclude it from calculations."))
    if hints := scoring.suggestions(profile, setup):
        out.append(L(f"· 候选缺失码，未应用：{hints}", f"· Possible missing codes, not applied: {hints}"))
    return out or [L("· 没有认出量表，按单个变量分析", "· No scales detected. Use individual variables.")]


class Inside:
    def __init__(self, store: Path | None = DEFAULT, cfg: ai.Config | None = None):
        self.s = Session(cfg or config(), store)
        self.plan: dict | None = None
        self._reviewed = None

    def ask(self, d: dict) -> dict:
        self.plan = None  # Only the current question can authorize reading its SPSS output.
        if not self.s.config.ready:
            self.s.hold_analysis()
            return _parts(L("请先设置在线模型", "Set up an online model"), [
                L("请用 STATSIDE_MODEL 指定在线模型并设置 STATSIDE_API_KEY。若设置了 STATSIDE_API_URL，请使用在线服务的 HTTPS 地址。本次未运行分析。",
                  "Choose an online model with STATSIDE_MODEL and set STATSIDE_API_KEY. If you set STATSIDE_API_URL, use the provider’s HTTPS address. No analysis was run.")])
        content = Path(d["file"]).read_bytes()
        # SPSS sends a fresh snapshot on each turn. Reopening identical data is not a filter decision.
        if self.s.sample_pending and self.s.content == content:
            if issue := self.s.sample_issue(d.get("question", "")):
                return _parts(L("回答", "Answer"), [issue])
        p = self.s.open(L("SPSS 当前数据.sav", "Current SPSS data.sav"), content, {"name": "", "path": ""})
        saved = p["saved"]
        setup = saved or {"scales": p["scales"], "missing": [], "clean": []}
        setup = {k: setup[k] for k in ("scales", "missing", "clean")}
        if d.get("reversed") is not None:  # The user specified reverse-scored items in the dialog.
            named = set(d["reversed"])
            stray = named - {n for s in setup["scales"] for n in s["items"]}
            if stray:
                raise DataError(L(f"{'、'.join(sorted(stray))} 不在认出的量表里，不能当反向题。",
                                  f"{', '.join(sorted(stray))} cannot be reverse-scored because they are outside the detected scales."))
            for s in setup["scales"]:
                s["reverse"] = [n for n in s["items"] if n in named]
        # Remember only a review of this exact snapshot and key in this running dialog.
        key = (_snapshot(self.s.ds), json.dumps([[row["id"], row["name"], row["items"], row["reverse"],
                                                  row["min"], row["max"], row.get("score", "sum")]
                                                 for row in setup["scales"]]))
        if d.get("confirm") is True:
            self.s.remember({"setup": setup})
            self._reviewed = key
        r = self.s.ask({"question": d.get("question", ""), "setup": setup})
        if (r.get("scoring") or d.get("reversed") is not None) and self._reviewed != key:
            self.s.hold_analysis()
            return _parts(L("先核对一下", "Check the settings"), [L("请核对这份问卷的计分规则。", "Review these questionnaire settings."),
                        "", *describe_setup(p, setup), "",
                        L("反向题认错，结果就会全错，请对着问卷看一眼。", "Check the reverse-scored items against the questionnaire."),
                        L("没问题：再点“问 AI”，勾上“上面的设置我核对过了”，然后确定。", "Open Ask AI again, confirm that you checked the settings and click OK."),
                        L("反向题不对：在对话框里把真正的反向题选进“反向题”，再勾选、确定。", "If needed, correct the reverse-scored items in the dialog before confirming.")])
        if not r["steps"]:
            return _parts(L("回答", "Answer"), [r["reply"]])
        self.plan = self.s.plans[r["id"]]
        rules = [L(f"{s['name']}的反向题 {'、'.join(s['reverse'])}", f"reverse-score {', '.join(s['reverse'])} for {s['name']}")
                 for s in r["scoring"] if s["reverse"]]
        rules += [L(f"{_name(p, m['variable'])} 的 {m['value']:g} 算没有回答", f"treat {m['value']:g} in {_name(p, m['variable'])} as missing")
                  for m in setup["missing"]]
        text = [L("做法：", "Plan: ") + r["reply"]]
        if rules:
            text.append(L("按你核对过的设置：", "Confirmed settings: ") + L("；", ", ").join(rules))
        return _parts(L("问：", "Question: ") + d["question"].strip(), text, syntax=r["syntax"])

    def read(self, d: dict) -> dict:
        if self.plan is None or self.s.analysis_hold:
            raise DataError(L("本次没有可核对的分析结果，请重新提问。",
                              "There is no result to review for this request. Please ask again."))
        # A dialog asks once and may return exactly one SPSS output. A later
        # read must never attach a different table to the previous question.
        pending, self.plan = self.plan, None
        self.s.analysis_hold = True
        if not any(saved is pending for saved in self.s.plans.values()):
            raise DataError(self.s.hold_message())
        got, parts = results.read(Path(d["file"]).read_bytes(), pending["specs"]), []
        self.s.verify_output(pending, got)
        self.s.analysis_hold = False
        note = L("注意：", "Note: ")
        for title, s in zip(pending["titles"], got["steps"], strict=True):
            counts = sample_audit.summary(s)
            parts.append({"title": L("答：", "Answer: ") + s["verdict"].rstrip("。"), "text": [title, *s["lines"], *([counts] if counts else []), *(note + n for n in s["notes"])]})
        parts[-1]["text"] += ["", *(note + x for x in got["problems"] + got["settings"]),
                             L("数字都取自上面的 SPSS 表格，可以逐个对照。", "You can check each number against the SPSS tables above.")]
        return {"parts": parts}


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    me = Inside()
    for line in sys.stdin:
        try:
            d = json.loads(line)
            out = {"ask": me.ask, "read": me.read}[d["op"]](d)
        except (DataError, plan.PlanError, ai.AIError) as e:
            out = _parts(L("没有完成", "Not completed"), [str(e)])
        except Exception:  # Raw exceptions may contain credentials or file contents.
            out = _parts(L("没有完成", "Not completed"), [L("未能完成请求，请检查输入后重试。", "The request failed. Check the input and try again.")])
        print(json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
