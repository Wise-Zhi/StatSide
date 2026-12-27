"""测量自动提示的稳定性。保留每次抽样的指标，不写逐人答卷。"""

import numpy as np
import pandas as pd
from statside import data, recognize

from fixtures import FIELDS, ITEMS, ROOT, hashes, require, write_csv, write_json

SEED, TRIALS = 20261226, 100
SIZES = (19, 20, 40, 80, 160)


def assess(dataset, indices):
    ext = dataset.source
    frame = dataset.frame.iloc[indices].reset_index(drop=True)
    sample = data.Dataset(dataset.filename, ext, frame, dataset.variables)
    profile = recognize.recognize(sample)
    groups = profile["scales"]
    # 题号来自既定计分键，不用识别器返回的分组作为参考。
    items = ITEMS[ext]
    truth = [items[:10], items[10:]]
    complete = int(frame[truth[0]].notna().all(axis=1).sum())
    exact = [g["items"] for g in groups] == truth
    bounds = [(g["min"], g["max"]) for g in groups] == [(1, 5), (1, 7)]
    key = {items[2], items[6]}
    suggested = {item for group in groups for item in group["reverse"]}
    age = FIELDS[ext][2]
    missing = int((frame[age] == 999).sum())
    candidates = {(m["variable"], m["value"], m["count"]) for m in profile["missing_codes"]}
    return dict(scales=len(groups), complete_s1=complete, items_exact=int(exact),
                bounds_and_items=int(exact and bounds), reverse_exact=int(suggested == key),
                missed=len(key - suggested), spurious=len(suggested - key),
                scoring_exact=int(exact and bounds and suggested == key), age999=missing,
                missing_exact=int(candidates == ({(age, 999, missing)} if missing else set())))


def subsamples(datasets):
    rng = np.random.default_rng(SEED)
    for n in (*SIZES, 326):
        for trial in range(TRIALS if n < 326 else 1):
            # 同一次两种格式共用行索引。全样本仅查一次，保留原行序。
            ix = rng.choice(326, n, replace=False) if n < 326 else np.arange(n)
            for ext, ds in datasets.items():
                yield dict(ext=ext, n=n, trial=trial, **assess(ds, ix))


def generated():
    """全为正向题。两种情境共用 U 和噪声，第二种把负相关的两个构念混在一起。"""
    rng = np.random.default_rng(SEED + 1)
    keys = [f"Q{i}" for i in range(1, 11)]
    labels = {i: str(i) for i in range(1, 6)}
    variables = [data.Variable(k, f"量表：题{i}", value_labels=labels) for i, k in enumerate(keys, 1)]
    for trial in range(TRIALS):
        u, v = rng.normal(size=(2, 200))
        noise = rng.normal(0, .7, (200, 10))
        for case in ("one_factor", "two_factors"):
            z = u[:, None] + noise
            if case == "two_factors":
                z[:, 6:] = (-.6 * u + .8 * v)[:, None] + noise[:, 6:]
            frame = pd.DataFrame(np.clip(np.rint(3 + z), 1, 5), columns=keys)
            groups = recognize.recognize(data.Dataset("generated", "sav", frame, variables))["scales"]
            flags = [item for group in groups for item in group["reverse"]]
            yield dict(case=case, trial=trial, scales=len(groups), flagged=len(flags),
                       flagged_items=" ".join(flags))


def run(out, datasets):
    print("measurement 识别压力测试 / sampling and simulation ...", flush=True)
    samples, synthetic = list(subsamples(datasets)), list(generated())
    require(len(samples) == 2 * (len(SIZES) * TRIALS + 1) and len(synthetic) == 2 * TRIALS, "测量记录数不符")
    write_csv(out / "subsamples.csv", samples)
    write_csv(out / "generated.csv", synthetic)
    frame = pd.DataFrame(samples)
    frame["below_20"] = frame.complete_s1 < 20
    frame["with_999"] = frame.age999 > 0
    cols = ["below_20", "items_exact", "bounds_and_items", "reverse_exact", "scoring_exact",
            "with_999", "missing_exact", "missed", "spurious"]
    groups = frame.groupby(["ext", "n"])
    counts = groups[cols].sum()
    counts.insert(0, "trials", groups.size())
    flags = pd.DataFrame(synthetic).groupby(["case", "scales", "flagged"]).size().reset_index(name="trials")
    write_json(out / "measurement.json", {
        "sampling_seed": SEED, "simulation_seed": SEED + 1,
        "sha256": hashes(ROOT / "src" / "statside" / f"{m}.py" for m in ("data", "recognize")),
        "subsamples": counts.reset_index().to_dict("records"), "generated": flags.to_dict("records"),
    })
    print(counts[["trials", "below_20", "items_exact", "reverse_exact", "scoring_exact"]].to_string())
    print(flags.to_string(index=False))
