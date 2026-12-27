"""Generate a simulated anxiety questionnaire entirely from a random seed. No real survey data is used.

Run python sample/make_sample.py
Outputs: \\u7126\\u8651\\u95ee\\u5377_\\u6a21\\u62df.sav with variable labels and \\u7126\\u8651\\u95ee\\u5377_\\u6a21\\u62df.xlsx with Wenjuanxing-style headers and text choices.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import pyreadstat

HERE = Path(__file__).parent

ANXIETY = [
    "我感到紧张不安", "我会无缘无故地害怕", "我觉得心里平静", "我容易心烦意乱", "我担心会有不好的事发生",
    "我感到坐立不安", "我能够安静地坐着", "我睡不好觉", "我感到心跳加快", "我难以集中注意力",
]
SUPPORT = [
    "遇到困难时有人陪在我身边", "我能与家人分享快乐和忧伤", "家人能给我具体的帮助", "我能从家人那里得到情感支持",
    "有人是我真正的安慰来源", "朋友能真正地帮助我", "困难时我可以依靠朋友", "我能与家人讨论难题",
    "朋友能与我分享快乐和忧伤", "生活中有人关心我的感受", "家人愿意协助我做决定", "我能与朋友讨论难题",
]
REVERSED = {3, 7}  # Reverse-scored items on the anxiety scale
GENDER = {1: "男", 2: "女"}
GRADE = {1: "大一", 2: "大二", 3: "大三", 4: "大四"}
AGREE5 = {1: "完全不符合", 2: "比较不符合", 3: "一般", 4: "比较符合", 5: "完全符合"}
AGREE7 = {1: "极不同意", 2: "很不同意", 3: "稍不同意", 4: "中立", 5: "稍同意", 6: "很同意", 7: "极同意"}


def build(n: int = 326, seed: int = 20261224) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    gender = rng.choice([1, 2], n, p=[0.45, 0.55])
    grade = rng.choice([1, 2, 3, 4], n, p=[0.3, 0.28, 0.24, 0.18])
    support = rng.normal(0, 1, n)
    anxiety = -0.40 * support + 0.30 * (gender == 2) + 0.08 * (grade - 2) + rng.normal(0, 0.9, n)

    df = pd.DataFrame({
        "ID": np.arange(1, n + 1),
        "gender": gender,
        "grade": grade,
        "age": 17 + grade + rng.integers(0, 3, n),
    })
    for i in range(1, 11):
        raw = 2.8 + 0.75 * anxiety + rng.normal(0, 0.8, n)
        score = np.clip(np.round(raw), 1, 5)
        df[f"Q{i}"] = 6 - score if i in REVERSED else score
    for i in range(11, 23):
        raw = 4.6 + 1.0 * support + rng.normal(0, 1.0, n)
        df[f"Q{i}"] = np.clip(np.round(raw), 1, 7)
    df = df.astype(float)
    df.loc[rng.choice(n, 4, replace=False), "age"] = 999
    df.loc[rng.choice(n, 3, replace=False), "Q5"] = np.nan
    return df


def main() -> None:
    df = build()
    labels = {"ID": "编号", "gender": "性别", "grade": "年级", "age": "年龄"}
    labels |= {f"Q{i}": f"焦虑：{t}" for i, t in enumerate(ANXIETY, 1)}
    labels |= {f"Q{i}": f"社会支持：{t}" for i, t in enumerate(SUPPORT, 11)}
    values = {"gender": GENDER, "grade": GRADE}
    values |= {f"Q{i}": AGREE5 for i in range(1, 11)}
    values |= {f"Q{i}": AGREE7 for i in range(11, 23)}
    pyreadstat.write_sav(
        df, str(HERE / "焦虑问卷_模拟.sav"), column_labels=labels, variable_value_labels=values,
        variable_measure={"gender": "nominal", "grade": "ordinal", "age": "scale"},
    )

    x = pd.DataFrame({"序号": df["ID"].astype(int)})
    x["1、您的性别"] = df["gender"].map(GENDER)
    x["2、您的年级"] = df["grade"].map(GRADE)
    x["3、您的年龄"] = df["age"]
    for i, t in enumerate(ANXIETY, 1):
        x[f"4、请根据最近一周的感受作答—{t}"] = df[f"Q{i}"]
    for i, t in enumerate(SUPPORT, 11):
        x[f"5、请选择您对下列说法的同意程度—{t}"] = df[f"Q{i}"]
    x.to_excel(HERE / "焦虑问卷_模拟.xlsx", index=False)


if __name__ == "__main__":
    main()
