import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("STATSIDE_LANG", "zh")  # 测试不看这台电脑是什么语言
os.environ["STATSIDE_HOME"] = tempfile.mkdtemp(prefix="statside-test-")  # 也不读、不写真的用户文件夹

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "sample"))
import make_sample  # noqa: E402

from statside.server import Session  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def sample_files():
    if not (make_sample.HERE / "焦虑问卷_模拟.xlsx").exists():
        make_sample.main()


def opened(ext):
    s = Session()
    p = s.open(f"问卷{ext}", (make_sample.HERE / f"焦虑问卷_模拟{ext}").read_bytes())
    if ext == ".xlsx":
        p["scales"][0]["name"], p["scales"][1]["name"] = "焦虑", "社会支持"
    setup = {"scales": p["scales"], "missing": [{"variable": m["variable"], "value": m["value"]} for m in p["missing_codes"]]}
    return s, p, setup


@pytest.fixture(params=[".sav", ".xlsx"])
def survey(request):
    return opened(request.param)


@pytest.fixture
def sav():
    return opened(".sav")
