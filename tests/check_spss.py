"""Check edge cases in a real SPSS instance in about a minute. Close it normally afterward to release the license.

SPSS must be able to start, with a campus network connection for network licenses. No other SPSS instance should be open.
SciPy computes expected values independently of SPSS.
"""

import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyreadstat

from statside import plan, results, spss
from statside.server import Session

EXE = Path(sys.argv[1] if len(sys.argv) > 1 else r"C:\Program Files\IBM\SPSS\Statistics\27\stats.exe")
bad = 0


def check(what, ok, detail=""):
    global bad
    bad += not ok
    print("通过" if ok else "失败", what, "" if ok else detail, flush=True)


def make(path):
    r, n = np.random.default_rng(7), 150
    major, sex = np.repeat(["中文", "历史", "哲学"], 50), np.tile([1.0, 2.0], 75)
    stress = np.where(major == "中文", r.normal(20, 2, n), np.where(major == "历史", r.normal(25, 8, n), r.normal(35, 5, n))).round()
    sleep = np.where(sex == 1, r.normal(8, 0.5, n), r.normal(6, 2, n)).round(1)
    post = (stress - 4 + r.normal(0, 3, n)).round()
    smoke = ((sex == 1) & (r.random(n) < 0.7) | (sex == 2) & (r.random(n) < 0.2)).astype(float)
    df = pd.DataFrame(dict(major=major, sex=sex, stress=stress, sleep=sleep, post=post, smoke=smoke))
    df.loc[3, "stress"] = np.nan
    pyreadstat.write_sav(df, str(path), column_labels=dict(major="专业", sex="性别", stress="压力", sleep="睡眠", post="后测", smoke="吸烟"),
                         variable_value_labels=dict(sex={1.0: "男", 2.0: "女"}, smoke={0.0: "不吸", 1.0: "吸"}))
    return df


BAD = {"same": [4, 14], "fast": [24, 34, 44], "blank": [54], "dup": [61]}  # Zero-based row numbers


def make_dirty(path):
    r, n, q = np.random.default_rng(11), 120, [f"Q{i}" for i in range(1, 13)]
    trait = r.normal(3, 0.8, n)
    x = np.clip(np.round(trait[:, None] + r.normal(0, 0.8, (n, 12))), 1, 5)
    x[:, [2, 6]] = 6 - x[:, [2, 6]]
    df = pd.DataFrame(x, columns=q)
    df.insert(0, "ID", np.arange(1.0, n + 1))
    df["major"] = r.choice(["中文", "历史"], n)
    df["time"] = r.integers(80, 300, n).astype(float)
    df.loc[BAD["same"], q] = [[2.0] * 12, [5.0] * 12]
    df.loc[BAD["fast"], "time"] = [5.0, 10.0, 20.0]
    df.loc[BAD["blank"], q[:4]] = np.nan
    df.loc[BAD["dup"], q + ["major", "time"]] = df.loc[60, q + ["major", "time"]].to_list()
    df.loc[70, "time"] = np.nan  # Missing completion times must not count as too fast.
    pyreadstat.write_sav(df, str(path), column_labels=dict(ID="编号", major="专业", time="答题用时（秒）"))
    return df


def main():
    if spss.home():
        sys.exit("请先保存并关掉已经打开的 SPSS，再运行这个脚本。")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        f = Path(d) / "难 题's.sav"
        df = make(f)
        app = subprocess.Popen([str(EXE), str(f)])
        try:
            for _ in range(45):
                if spss.home():
                    break
                time.sleep(1)
            else:
                sys.exit("SPSS 45 秒内没有启动好。如果停在启动画面，多半是没拿到授权，请检查校园网或 VPN。")
            time.sleep(3)
            run_all(df)
            run_clean(Path(d) / "脏 数据.sav")
        finally:
            if app.poll() is None:
                print("测试结束。请检查输出并正常关闭本次打开的 SPSS，及时归还授权。", flush=True)
    sys.exit(f"{bad} 项失败" if bad else 0)


def run_all(df):
    s = Session()
    seen = spss.active()
    check("从窗口标题认出数据", seen is not None and seen["file"] == "难 题's.sav", seen)
    check("读取文件名带空格和引号的数据", s.open_from_spss({})["filename"] == "难 题's.sav")

    def go(*steps):
        b = plan.build(s.ds, {"scales": [], "missing": []}, list(steps))
        out = results.read(spss.run(b["syntax"], s.link), b["specs"])
        return out, ["\n".join(x["lines"]) for x in out["steps"]]

    anova = {"method": "anova", "group": "major", "targets": ["stress"]}
    paired = {"method": "paired", "targets": ["stress", "post"]}
    out, (text,) = go(anova)
    check("方差不齐时用 Welch", "F(2, 76.96) = 218.11，p < .001" in text, text)
    check("组名没有对错", all(f"{g}（M = {x.mean():.2f}" in text for g, x in df.groupby("major")["stress"]), text)
    check("事后比较", "Games-Howell" in text and "哲学高于中文" in text and "哲学高于历史" in text, text)
    again, _ = go(anova)
    check("重复运行不报错", again["problems"] == [] and again["steps"] == out["steps"], again)
    _, (text,) = go({"method": "ttest", "group": "sex", "targets": ["sleep", "stress"]})
    check("t 检验选对行", "t(80.92) = 7.78" in text and "t(147) = 0.68" in text, text)
    _, texts = go(paired, {"method": "chisq", "targets": ["sex", "smoke"]},
                  {"method": "regression", "outcome": "stress", "predictors": ["sex", "sleep"]})
    check("多步：配对 t", "t(148) = 18.67" in texts[0] and "d = 1.53" in texts[0], texts[0])
    check("多步：卡方", "= 36.53，p < .001" in texts[1], texts[1])
    check("多步：回归", "= 0.56" in texts[2] and "β = −.01" in texts[2] and "β = .08" in texts[2], texts[2])
    spss_only = lambda syntax: subprocess_syntax(syntax, s.link)
    spss_only("SORT CASES BY sex.\nSPLIT FILE LAYERED BY sex.")
    out, _ = go(paired)
    check("拆分文件时有提醒", any("拆分" in x for x in out["settings"]), out)
    spss_only("SPLIT FILE OFF.\nCOMPUTE f_=(sex=1).\nFILTER BY f_.")
    out, _ = go(paired)
    check("筛选个案时有提醒", any("过滤" in x for x in out["settings"]), out)


def run_clean(path):
    df = make_dirty(path)
    old = Session()
    old.open_from_spss({})
    subprocess_syntax(f"FILTER OFF.\nGET FILE='{path}'.\nDATASET NAME dirty.", old.link)
    s = Session()
    p = s.open_from_spss({"name": "dirty"})
    p["scales"][0]["reverse"] = ["Q3", "Q7"]
    setup = {"scales": p["scales"], "missing": [], "clean": [{"id": k, "value": None} for k in BAD]}
    q = [f"Q{i}" for i in range(1, 13)]
    good = df.drop(index=[i for rows in BAD.values() for i in rows])
    score = good[q].assign(Q3=6 - good.Q3, Q7=6 - good.Q7).sum(axis=1)
    want = f"M = {score.mean():.2f}，SD = {score.std():.2f}，n = {len(good)}"

    def go():
        b = plan.build(s.ds, setup, [{"method": "descriptives", "targets": ["major", p["scales"][0]["id"]]}])
        return results.read(spss.run(b["syntax"], s.link), b["specs"])

    out = go()
    text = "\n".join(out["steps"][0]["lines"])
    check("剔除后的人数、平均分和标准差", want in text, f"应为 {want}，得到 {text} {out['problems']}")
    subprocess_syntax("SORT CASES BY Q5 Q1.", s.link)
    check("在 SPSS 里排序后再剔除，结果不变", want in "\n".join(go()["steps"][0]["lines"]))
    subprocess_syntax("COMPUTE g_=(major='中文').\nFILTER BY g_.", s.link)
    out, part = go(), good.major == "中文"
    text = "\n".join(out["steps"][0]["lines"])
    check("用户自己的筛选照样生效", f"M = {score[part].mean():.2f}" in text and f"n = {part.sum()}" in text, text)


def subprocess_syntax(syntax, link):
    try:
        spss.run(syntax, link)
    except spss.SpssError:
        pass  # Settings commands produce no output tables. This is expected.


if __name__ == "__main__":
    main()
