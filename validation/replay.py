"""Replay only archived raw OMS output. Evaluate syntax, cross-language parsing, and independently computed table bodies separately."""

import xml.etree.ElementTree as ET

from statside import plan, results

import check_tables
from fixtures import FIELDS, ITEMS, ROOT, SCALES, XML, hashes, require, write_json


def simulation_setup(ext):
    """Use the archived simulation's scoring key and age convention, independent of suggestions."""
    first, second = ITEMS[ext][:10], ITEMS[ext][10:]
    return {
        "scales": [
            dict(id="S1", name=SCALES[0], items=first, min=1, max=5,
                 reverse=[first[2], first[6]], score="sum"),
            dict(id="S2", name=SCALES[1], items=second, min=1, max=7,
                 reverse=[], score="sum"),
        ],
        "missing": [{"variable": FIELDS[ext][2], "value": 999}],
        "clean": [],
    }


def batches(ext):
    sex, grade, age = FIELDS[ext]
    both = ["S1", "S2"]
    cases = {
        "descriptives": dict(method="descriptives", targets=[sex, age, "S1"]),
        "reliability": dict(method="reliability", targets=both),
        "correlation": dict(method="correlation", targets=both + [age]),
        "correlationspearman": dict(method="correlation", targets=both, kind="spearman"),
        "ttest": dict(method="ttest", group=sex, targets=["S1"]),
        "anova": dict(method="anova", group=grade, targets=both),
        "paired": dict(method="paired", targets=both),
        "chisq": dict(method="chisq", targets=[sex, grade]),
        "regression": dict(method="regression", outcome="S1", predictors=["S2", sex, age]),
    }
    for method, step in cases.items():
        yield f"{ext}_{method}", {method: step}
    if ext == "sav":
        cases["ttest"] = dict(method="ttest", group=sex, targets=both)
        steps = list(cases.items())
        yield "english_1", dict(steps[:5])
        yield "english_2", dict(steps[5:])


def normalize(lines):
    # Ignore comments and the OMSEND used for capture. Collapse whitespace only for these fixed logs.
    code = [line for line in lines if line and not line.strip().startswith(("*", "OMSEND"))]
    return " ".join(" ".join(code).split())


def table_index(raw):
    """Independently map localized table names to OMS table types from archived XML. Stop on ambiguity."""
    index = {}
    for node in raw.findall(".//{*}pivotTable"):
        kind = node.get("subType", "")
        if not kind or kind in ("Warnings", "Notes"):
            continue
        title = " ".join((node.get("text") or kind).split())
        require(index.setdefault(title, kind) == kind, f"同名原表存在不同类型 {title}")
    return index


def canonical_step(step, index):
    titles = step.get("sources", [])
    require(titles and all(t in index for t in titles), f"原表名无法定位 {titles}")
    return {**step, "sources": [index[t] for t in titles]}


def same_output(method, en, zh):
    if method != "ttest":
        return en == zh
    # English independent-samples t-test output also includes S2. Compare only the shared S1 rows and text.
    return (en["sources"] == zh["sources"]
            and en["notes"][:1] == zh["notes"]
            and en["lines"][:1] == zh["lines"]
            and en["table"]["rows"][:2] == zh["table"]["rows"])


def run(out, datasets, expected):
    files, rendered = {}, {}
    presets = {ext: simulation_setup(ext) for ext in datasets}
    for ext, ds in datasets.items():
        require(ds.source == ext, f"{ext} 模拟问卷格式与预设不符")
        for name, cases in batches(ext):
            xml = (XML / f"{name}.xml").read_bytes()
            # Compile fixed inputs for comparison only. Never submit a live analysis.
            built = plan.build(ds, presets[ext], list(cases.values()), structured=True)
            root = ET.fromstring(xml)
            index = table_index(root)
            logged = normalize(node.text for node in root.findall(".//{*}line"))
            syntax = normalize(built["syntax"].splitlines())
            parsed = results.read(xml, built["specs"])
            steps = {}
            for method, got in zip(cases, parsed["steps"], strict=True):
                ready = bool(got["lines"] and got["table"] and got["table"]["rows"])
                original = got.get("sources", [])
                got = canonical_step(got, index)
                step = {"lines_and_rows": ready, "viewer_titles": original, "oms_subtypes": got["sources"]}
                if name.startswith("english"):
                    zh = rendered[f"sav_{method}"]
                    step["same_s1" if method == "ttest" else "same_as_zh"] = (
                        ready and bool(zh["table"]) and same_output(method, got, zh)
                    )
                else:
                    rendered[name] = got
                steps[method] = step
            files[name] = {
                "preset": ext, "analysis_steps": list(cases.values()),
                "syntax_match": bool(syntax) and syntax == logged, "steps": steps,
                "problems": len(parsed["problems"]), "settings": len(parsed["settings"]),
            }

    matches = sum(f["syntax_match"] for f in files.values())
    clean = all(not (f["problems"] or f["settings"]) for f in files.values())
    steps = [step for f in files.values() for step in f["steps"].values()]
    complete = sum(step["lines_and_rows"] for step in steps)
    equivalent = [v for step in steps for k, v in step.items() if k.startswith("same_")]
    sources = ["data", "recognize", "plan", "results", "sense", "lang", "clean", "free", "process"]
    write_json(out / "replay.json", {
        "mode": "archived_oms", "presets": presets,
        "source_sha256": hashes(ROOT / "src" / "statside" / f"{m}.py" for m in sources),
        "xml_sha256": hashes(XML / f"{name}.xml" for name in files),
        "files": files, "syntax_matched": matches, "steps_with_rows": complete,
        "language_matched": sum(equivalent),
    })
    rows = check_tables.check(expected, rendered)
    write_json(out / "tables.json", rows)
    passed = sum(row["passed"] for row in rows)
    print(f"replay   语法 / syntax  {matches}/{len(files)}   输出 / steps  {complete}/{len(steps)}"
          f"   中英 / paired outputs  {sum(equivalent)}/{len(equivalent)}")
    print(f"tables   表体 / rendered rows  {passed}/{len(rows)}")
    require(clean and matches == len(files) == 20 and complete == len(steps) == 27
            and sum(equivalent) == len(equivalent) == 9, "语法、解析或跨语言对照未通过，见 replay.json")
    require(passed == len(rows) == 38, "中文表体复验未通过，见 tables.json")
