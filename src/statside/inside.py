"""Entry point for use inside SPSS without a sidebar. Questions come from an SPSS dialog and replies appear in the Viewer.

Launched by spss_ext/STATSIDE_ASK.py. Exchange one JSON line in each direction per step.
First receive data and a question and return text and syntax. Then receive the SPSS results and return a conclusion.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import ai, plan, results
from .data import DataError
from .lang import L
from .memory import DEFAULT
from .server import Session, _most_people


def config() -> ai.Config:
    """Connect only if the user explicitly set STATSIDE_API_KEY. Never use keys from other applications."""
    e = os.environ
    return ai.Config(e.get("STATSIDE_API_KEY", ""), e.get("STATSIDE_API_URL") or ai.Config.base_url, e.get("STATSIDE_MODEL") or ai.Config.model)


def _name(profile: dict, variable: str) -> str:
    v = next((v for v in profile["variables"] if v["name"] == variable), None)
    return L(f"{variable}（{v['label']}）", f"{variable} ({v['label']})") if v and v["label"] else variable


def _parts(title: str, text: list[str], **more) -> dict:
    return {"parts": [{"title": title, "text": text}], **more}


def describe_setup(profile: dict, setup: dict) -> list[str]:
    out = []
    for s in setup["scales"]:
        out.append(f"· 量表“{s['name']}”：{len(s['items'])} 题（{s['items'][0]} 到 {s['items'][-1]}），{s['min']:g}–{s['max']:g} 分，"
                   f"{'取平均分' if s.get('score') == 'mean' else '算总分'}")
        out.append("  反向题：" + ("、".join(_name(profile, n) for n in s["reverse"]) if s["reverse"] else "没有"))
    for m in setup["missing"]:
        out.append(f"· {_name(profile, m['variable'])} 里的 {m['value']:g} 当作没有回答，不参加计算")
    return out or ["· 没有认出量表，按单个变量分析"]


class Inside:
    def __init__(self, store: Path | None = DEFAULT, cfg: ai.Config | None = None):
        self.s = Session(cfg or config(), store)
        self.plan: dict | None = None

    def ask(self, d: dict) -> dict:
        p = self.s.open("SPSS 当前数据.sav", Path(d["file"]).read_bytes(), {"name": "", "path": ""})
        saved = p["saved"]
        setup = saved or {"scales": p["scales"], "missing": p["missing_codes"], "clean": []}
        setup = {k: setup[k] for k in ("scales", "missing", "clean")}
        if d.get("reversed") is not None:  # The user specified reverse-scored items in the dialog.
            named = set(d["reversed"])
            stray = named - {n for s in setup["scales"] for n in s["items"]}
            if stray:
                raise DataError(f"{'、'.join(sorted(stray))} 不在认出的量表里，不能当反向题。")
            for s in setup["scales"]:
                s["reverse"] = [n for n in s["items"] if n in named]
        if not saved or d.get("reversed") is not None:
            if not d.get("confirm"):
                return _parts("先核对一下", ["第一次用这份问卷，我认出了这些：", "", *describe_setup(p, setup), "",
                        "反向题认错，结果就会全错，请对着问卷看一眼。",
                        "没问题：再点“问 AI”，勾上“上面的设置我核对过了”，然后确定。",
                        "反向题不对：在对话框里把真正的反向题选进“反向题”，再勾选、确定。"])
            self.s.remember({"setup": setup})
        r = self.s.ask({"question": d.get("question", ""), "setup": setup})
        if not r["steps"]:
            return _parts("回答", [r["reply"]])
        self.plan = self.s.plans[r["id"]]
        rules = [f"{s['name']}的反向题 {'、'.join(s['reverse'])}" for s in r["scoring"] if s["reverse"]]
        rules += [f"{_name(p, m['variable'])} 的 {m['value']:g} 算没有回答" for m in setup["missing"]]
        text = [f"做法：{r['reply']}", *(["按你核对过的设置：" + "；".join(rules)] if rules else [])]
        return _parts("问：" + d["question"].strip(), text, syntax=r["syntax"])

    def read(self, d: dict) -> dict:
        got, parts = results.read(Path(d["file"]).read_bytes(), self.plan["specs"]), []
        sample = self.plan["sample"]
        if sample and _most_people(got["steps"]) > sample["kept"]:
            raise DataError("剔除没有生效，这次的结果请不要用。")
        for title, s in zip(self.plan["titles"], got["steps"]):
            parts.append({"title": "答：" + s["verdict"].rstrip("。"), "text": [title, *s["lines"], *(f"注意：{n}" for n in s["notes"])]})
        parts[-1]["text"] += ["", *(f"注意：{x}" for x in got["problems"] + got["settings"]), "数字都取自上面的 SPSS 表格，可以逐个对照。"]
        return {"parts": parts}


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    me = Inside()
    for line in sys.stdin:
        d = json.loads(line)
        try:
            out = {"ask": me.ask, "read": me.read}[d["op"]](d)
        except (DataError, plan.PlanError, ai.AIError) as e:
            out = _parts("没有完成", [str(e)])
        except Exception as e:  # noqa: BLE001  Return the cause because the error dialog is hidden inside SPSS.
            out = _parts("没有完成", [f"程序出错了（{type(e).__name__}）：{e}"])
        print(json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
