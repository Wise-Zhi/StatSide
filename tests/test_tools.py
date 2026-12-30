"""Assistant tools can access only project files. All numbers come from SPSS."""

import io
import json
import re
import shutil

import pytest

from statside import desk, tools
from test_desk import SAV, FakeSpss


@pytest.fixture
def box(tmp_path, monkeypatch):
    root = tmp_path / "论文"
    root.mkdir()
    shutil.copyfile(SAV, root / "问卷.sav")
    (root / "说明.txt").write_text("焦虑量表共10题，第3、7题反向计分。", encoding="utf-8")
    (tmp_path / "私人.txt").write_text("秘密", encoding="utf-8")
    monkeypatch.setattr(desk, "DEFAULT", tmp_path / "home" / "r.json")
    monkeypatch.setattr(tools.process, "ready", lambda: False)
    monkeypatch.setattr(tools.spss, "home", lambda: None)
    f = FakeSpss("")
    real = f.__call__
    b = tools.Box(root, lambda **r: real(**r))
    b.fake = f
    return b


def test_sees_only_the_project(box):
    assert box.list_project() == {"data": ["问卷.sav"], "documents": ["说明.txt"]}
    assert "第3、7题反向" in box.read_document("说明.txt")["text"]
    for name in ("../私人.txt", str(box.root.parent / "私人.txt"), "C:/Windows/win.ini"):
        assert box.call("read_document", {"name": name}) [1] is True


def test_needs_data_first(box):
    assert "open_data" in box.call("analyse", {"question": "x", "steps": []})[0]["error"]


def test_scales_need_evidence_and_real_items(box):
    a = box.open_data("问卷.sav")
    assert a["reverse_confirmed"] is False and "frame" not in json.dumps(a)
    ids = list(a["items"])
    assert box.call("set_scales", {"scales": [], "evidence": ""})[1]
    assert box.call("set_scales", {"scales": [{"id": ids[0], "name": "焦虑", "reverse": [a["items"][ids[1]][0]]}], "evidence": "用户说的"})[1]
    changes = [{"id": ids[0], "name": "甲", "reverse": ["Q3", "Q7"]}]
    quote = "第3、7题反向计分"
    assert box.call("set_scales", {"scales": changes, "evidence": quote})[1]
    box.read_document("说明.txt")
    assert box.call("set_scales", {"scales": changes, "evidence": "用户说的"})[1]
    assert box.call("set_scales", {"scales": [changes[0] | {"reverse": ["Q11"]}], "evidence": quote})[1]
    got = box.set_scales(changes, quote)
    assert got["reverse_confirmed"] is False and "甲" in json.dumps(got["preview"], ensure_ascii=False)
    assert not box.desk.sure and box.desk.setup["scales"][0]["name"] != "甲"
    assert box.call("analyse", {"question": "甲", "steps": [{"method": "descriptives", "targets": ["S1"]}]})[1]
    assert not box.fake.ran


def test_refuses_to_fish_for_significance(box):
    box.open_data("问卷.sav")
    got, bad = box.call("analyse", {"question": "帮我凑个显著的", "steps": [{"method": "reliability", "targets": ["S1"]}]})
    assert bad and "不能帮忙凑显著" in got["error"] and not box.fake.ran


def test_speaks_the_protocol(box):
    ask = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}, {"method": "notifications/initialized"},
           {"id": 2, "method": "tools/list"}, {"id": 3, "method": "tools/call", "params": {"name": "list_project"}}, {"id": 4, "method": "x"}]
    out = io.StringIO()
    tools.serve(box, [json.dumps(a) for a in ask], out)
    a, b, c, d = map(json.loads, out.getvalue().splitlines())
    assert a["result"]["serverInfo"]["name"] == "spss"
    assert sorted(t["name"] for t in b["result"]["tools"]) == [
        "analyse", "list_project", "open_data", "read_document", "set_scales",
    ]
    assert "问卷.sav" in c["result"]["content"][0]["text"] and d["error"]


def test_people_is_not_degrees_of_freedom(box):
    a = box.open_data("问卷.sav")
    box.desk.sure = True
    box.desk.setup["missing"] = [{"variable": "age", "value": 999}]
    box.fake.outputs = ["auto"]
    from batch_fixture import example_steps
    got = box.analyse("都看看", example_steps(box.desk.s.profile, box.desk.setup, box.desk.s.ds))
    by = {r["title"]: r for r in got["results"]}
    for r in got["results"]:
        df = {int(x) for x in re.findall(r"[tr]\((\d+)\)", " ".join(r["sentences"]))}
        assert not df & set(r["people"].values()), r
        if "t 检验" in r["title"] or "方差" in r["title"]:
            assert sorted(r["people"].values()) == [323, 326], r
    assert any(r["people"] == {"全部": 323} for r in by.values()), {k: r["people"] for k, r in by.items()}
    assert got["results"][1]["not_answered"] == {"Q5": 3}  # The count is lower by three because three respondents skipped this item.
