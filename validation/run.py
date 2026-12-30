"""Run python validation/run.py --help from the repository root."""

import argparse
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
# Isolated Python omits the script directory. Resolve the bundled checks locally.
if sys.flags.safe_path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixtures import ROOT, SAMPLES, load_inputs, require


def product_data(inputs, out):
    # Load pure Python modules from the working tree only during replay or measurement.
    os.environ["STATSIDE_LANG"] = "zh"
    os.environ.setdefault("STATSIDE_HOME", str(out / ".statside"))
    if sys.path[0] != str(ROOT / "src"):
        sys.path.insert(0, str(ROOT / "src"))
    import numpy as np
    from statside import data

    require(Path(data.__file__).resolve().is_relative_to(ROOT / "src"), "请使用当前工作树的 statside")
    datasets = {}
    for ext, path in SAMPLES.items():
        ds = data.load(path.name, path.read_bytes())
        match = np.array_equal(ds.frame.to_numpy(float), inputs[ext].to_numpy(float), equal_nan=True)
        require(match, f"{ext} 产品载入值或行序与独立输入不符")
        datasets[ext] = ds
    return datasets


def main():
    commands = {
        "inputs": "核对两种输入 / check sample alignment",
        "numeric": "独立复算 818 个坐标 / compare OMS cells",
        "controls": "检测五种已知偏差 / run negative controls",
        "replay": "回放 20 份语法日志并比对 38 行 / replay syntax and rows",
        "measurement": "抽样与合成压力测试 / stress-test scale recognition",
        "all": "全部运行 / run all checks",
    }
    parser = argparse.ArgumentParser(description="StatSide 模拟夹具离线校验 / offline fixture checks")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for name, help_text in commands.items():
        cmd = sub.add_parser(name, help=help_text, description=help_text)
        cmd.add_argument("-o", "--output", type=Path, default=ROOT / "build" / "validation",
                         help="报告目录 / report directory (build/validation)")
    args = parser.parse_args()
    out = args.output.resolve()
    if any(out.is_relative_to(ROOT / folder) for folder in ("validation", "src", "sample", "tests")):
        parser.error("请将报告写到源码和夹具之外 / choose a separate output directory")
    out.mkdir(parents=True, exist_ok=True)
    inputs = load_inputs(out)
    if args.command in ("numeric", "controls", "replay", "all"):
        import numeric
        expected = numeric.run(out, inputs)
        if args.command in ("controls", "all"):
            import controls
            controls.run(out, inputs["sav"], expected)
        if args.command in ("replay", "all"):
            datasets = product_data(inputs, out)
            import replay
            replay.run(out, datasets, expected)
    if args.command in ("measurement", "all"):
        datasets = product_data(inputs, out)
        import measurement
        measurement.run(out, datasets)


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(f"校验失败 / failed  {exc}")
