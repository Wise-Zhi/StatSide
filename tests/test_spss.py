"""Test the connection layer with a fake SpssClient. Run the actual .bat file and launch real processes without touching SPSS."""

import json
import sys

import pytest

from conftest import make_sample, opened
from statside import plan, spss
from statside.data import DataError, drop_derived, load
from statside.server import Session

FAKE = '''
import json, os, re, shutil, sys, time
HERE = os.path.dirname(__file__)
state = json.load(open(os.path.join(HERE, "state.json"), encoding="utf-8"))
class Doc:
    def __init__(s, d): s.d = d
    def GetDocumentPath(s): return s.d["path"]
    def GetDatasetName(s): return s.d["name"]
    def GetCaseCount(s): return 326
    def GetVariableCount(s): return s.d.get("vars", 26)
    def IsModified(s): return s.d.get("modified", True)
class Docs:
    def Size(s): return len(state["docs"])
    def GetItemAt(s, i): return Doc(state["docs"][i])
def StartClient():
    if state.get("mode") == "crash": os._exit(5)
    if state.get("mode") == "hang": time.sleep(60)
def StopClient(): pass
def GetDataDocuments(): return Docs()
def GetActiveDataDoc(): return Doc(state["docs"][0])
def RunSyntax(text):
    with open(os.path.join(HERE, "ran.txt"), "a", encoding="utf-8") as f: f.write(text + "\\n=====\\n")
    out = re.search(r"OUTFILE='((?:[^']|'')*)'", text).group(1).replace("''", "'")
    shutil.copyfile(state["xml"] if text.count("OMS ") else state["sav"], out)
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    home = tmp_path / "Program Files (x86) & 统计"  # Spaces, parentheses, and & can cause parsing errors in cmd.
    home.mkdir()
    (home / "SpssClient.py").write_text(FAKE, encoding="utf-8")
    (home / "statisticspython3.bat").write_bytes(f'@set "PYTHONPATH=%~dp0"\r\n@"{sys.executable}" -X utf8 %*\r\n'.encode())
    monkeypatch.setattr(spss, "home", lambda: home)
    monkeypatch.setattr(spss, "_processes", lambda: {})  # Isolate the simulated connection from the actual desktop.

    class Fake:
        ran = property(lambda _: (home / "ran.txt").read_text(encoding="utf-8") if (home / "ran.txt").exists() else "")

        def set(self, *docs, mode="", **more):
            (home / "state.json").write_text(json.dumps({
                "docs": [{"path": p, "name": n, **more} for p, n in docs], "mode": mode,
                "sav": str(make_sample.HERE / "焦虑问卷_模拟.sav"),
                "xml": str(make_sample.HERE.parent / "tests/spss27/sav_ttest.xml")}), encoding="utf-8")
    return Fake()


A, B = (r"D:\论文\it's 甲.sav", "数据集1"), (r"D:\论文\乙.sav", "数据集2")


def test_read_ask_run(fake, scripted_model):
    fake.set(A, B)
    s = Session()
    p = s.open_from_spss({})
    assert p["linked"] and p["rows"] == 326 and p["filename"] == "it's 甲.sav"
    assert [o["title"] for o in p["others"]] == ["乙.sav"]
    assert fake.ran.startswith("DATASET ACTIVATE 数据集1.\nXSAVE")
    scripted_model(s)
    r = s.ask({"question": "不同性别的焦虑有差别吗", "setup": {"scales": p["scales"], "missing": []}})
    out = s.run({"id": r["id"], "syntax": "ERASE FILE='x'."})
    assert "t(321) = −1.43" in out["steps"][0]["lines"][0]
    # Identity snapshots may follow the requested analysis.
    analysis, = [part for part in fake.ran.split("\n=====\n") if "OMS " in part]
    # Execute on the verified active document without silently reactivating one.
    assert analysis.startswith("OMS /SELECT ALL") and fake.ran.count("DATASET ACTIVATE") == 1
    assert r["syntax"].strip() in analysis and "ERASE" not in fake.ran


def test_can_choose_the_other_dataset(fake):
    fake.set(A, B)
    p = Session().open_from_spss({"name": B[1]})
    assert p["filename"] == "乙.sav" and fake.ran.startswith("DATASET ACTIVATE 数据集2.")


@pytest.mark.parametrize("still_open", [False, True], ids=["closed", "switched"])
def test_refuses_when_dataset_was_closed(fake, scripted_model, still_open):
    fake.set(A, B)
    s = Session()
    p = s.open_from_spss({})
    scripted_model(s)
    r = s.ask({"question": "不同性别的焦虑有差别吗", "setup": {"scales": p["scales"], "missing": []}})
    before = fake.ran
    fake.set(B, A) if still_open else fake.set(B)
    with pytest.raises(spss.DataChanged, match="数据已变化或无法核实"):
        s.run({"id": r["id"]})
    assert fake.ran == before  # Verify the analysis did not run on a different dataset.


def test_unmodified_file_is_read_without_touching_spss(fake):
    fake.set((str(make_sample.HERE / "焦虑问卷_模拟.sav"), "数据集1"), modified=False)
    assert Session().open_from_spss({})["rows"] == 326
    assert fake.ran == ""  # Leave no trace in the user's output window.


def test_added_columns_are_noticed_before_running(fake, scripted_model):
    fake.set(A)
    s = Session()
    p = s.open_from_spss({})
    scripted_model(s)
    r = s.ask({"question": "不同性别的焦虑有差别吗", "setup": {"scales": p["scales"], "missing": []}})
    before = fake.ran
    fake.set(A, vars=27)
    with pytest.raises(spss.DataChanged):
        s.run({"id": r["id"]})
    # The live guard may re-read A. No user computation or switch to B is allowed.
    for part in filter(None, fake.ran[len(before):].split("\n=====\n")):
        lines = part.splitlines()
        assert len(lines) == 2 and lines[0].startswith("XSAVE OUTFILE='")
        assert lines[1] == "EXECUTE."
    assert "OMS " not in fake.ran and r["syntax"].strip() not in fake.ran


@pytest.mark.parametrize("titles, want", [
    (["*b 1.sav [数据集2] - IBM SPSS Statistics 数据编辑器", "a.sav [数据集1] - IBM SPSS Statistics 数据编辑器"], ("b 1.sav", "数据集2")),
    (["*输出1 [文档1] - IBM SPSS Statistics 查看器", "a[1].sav [数据集1] - IBM SPSS Statistics 数据编辑器"], ("a[1].sav", "数据集1")),
    (["Untitled1 [DataSet0] - IBM SPSS Statistics Data Editor"], None),
    (["*未标题1 [数据集0] - IBM SPSS Statistics 数据编辑器"], ("未标题1", "数据集0")),
    (["IBM SPSS Statistics - 记事本"], None)])
def test_active_dataset_comes_from_window_titles(monkeypatch, titles, want):
    monkeypatch.setattr(spss.dock, "find_windows", lambda pat, skip=0: [i for i, t in enumerate(titles) if pat.search(t)])
    monkeypatch.setattr(spss.dock, "title", lambda i: titles[i])
    assert spss.active() == (want and {"file": want[0], "name": want[1]})


def test_crash_and_hang_become_messages(fake, monkeypatch):
    fake.set(A, mode="crash")
    with pytest.raises(spss.SpssError, match="连不上"):
        spss.read_active()
    fake.set(A, mode="hang")
    monkeypatch.setitem(spss.TIMEOUT, "snapshot", 2)
    with pytest.raises(spss.SpssError, match="没有回应"):
        spss.read_active()


def test_only_known_plans_on_linked_data_run(fake, scripted_model):
    s, p, setup = opened(".sav")
    scripted_model(s)
    r = s.ask({"question": "不同性别的焦虑有差别吗", "setup": setup})
    for d in ({"id": r["id"]}, {"id": "x"}, {"syntax": "ERASE FILE='x'."}):
        with pytest.raises(DataError):
            s.run(d)
    assert fake.ran == ""


def test_text_groups_get_explicit_codes_and_rerun_cleanly():
    csv = "专业,分数\n" + "\n".join(f"{m},{i % 9}" for i, m in enumerate(["中文", "历史", "o'哲学"] * 10))
    ds = load("a.csv", csv.encode())
    v = ds.variables[0]
    v.kind, v.value_labels = "string", {}
    ds.frame[v.name] = [["中文", "历史", "o'哲学"][i % 3] for i in range(30)]
    b = plan.build(ds, {"scales": [], "missing": []}, [{"method": "anova", "group": v.name, "targets": [ds.variables[1].name]}])
    g = b["specs"][0]["refs"][0]
    for code, name in zip(g.codes_used, g.level_names, strict=True):
        assert f"('{name.replace(chr(39), chr(39) * 2)}'={code})" in b["syntax"]
    assert "AUTORECODE" not in b["syntax"] and "ELSE=SYSMIS" in b["syntax"]

    # On reload, detect and remove previous encoding columns so column names do not accumulate.
    import copy
    extra = copy.copy(v)
    extra.name, extra.label = g.column_used, f"{g.title}（数字编码）"
    ds.variables.append(extra)
    ds.frame[extra.name] = 1.0
    drop_derived(ds)
    assert extra.name not in ds.frame.columns


# ---------- SPSS instances ineligible for automatic connection ----------

def test_parallel_start_is_never_mistaken_for_our_worker(fake, monkeypatch):
    """Another Python program starts SPSS during connection, before its window appears."""
    fake.set(A)
    old = {10: ("stats.exe", 1), 1: ("explorer.exe", 0)}
    seen = iter([old, old | {77: ("stats.exe", 5), 5: ("python.exe", 3)}])
    monkeypatch.setattr(spss, "_manual", set())
    monkeypatch.setattr(spss, "_processes", lambda: next(seen))
    monkeypatch.setattr(spss, "_has_window", lambda pid: False)
    monkeypatch.setattr(spss.subprocess, "run", lambda *a, **k: pytest.fail("不能结束别人的进程"))
    assert spss.read_active()[0]["name"] == A[1]
    assert not spss.manual()


def test_hidden_copy_is_reported_without_closing_any_session(fake, tmp_path, monkeypatch):
    (tmp_path / "worker.pid").write_text("5", encoding="ascii")
    monkeypatch.setattr(spss, "_manual", set())
    monkeypatch.setattr(spss, "_processes", lambda: {77: ("stats.exe", 5)})
    monkeypatch.setattr(spss, "_has_window", lambda pid: False)
    monkeypatch.setattr(spss.subprocess, "run", lambda *a, **k: pytest.fail("不能强制关闭 SPSS"))
    with pytest.raises(spss.Manual, match="拖到这里"):
        spss._guard_connection(spss.home(), {}, tmp_path)
    assert spss.manual() and spss.active() is None
    with pytest.raises(spss.Manual):
        spss.read_active()


@pytest.mark.parametrize("ticket", [None, "", "bad", "0", "5"])
def test_only_new_hidden_direct_worker_children_are_reported(fake, tmp_path, monkeypatch, ticket):
    before = {10: ("stats.exe", 5)}
    after = before | {11: ("stats.exe", 1), 12: ("stats.exe", 5),
                      13: ("other.exe", 5), 14: ("stats.exe", 0)}
    if ticket is not None:
        (tmp_path / "worker.pid").write_text(ticket, encoding="ascii")
    monkeypatch.setattr(spss, "_manual", set())
    monkeypatch.setattr(spss, "_processes", lambda: after)
    monkeypatch.setattr(spss, "_has_window", lambda pid: pid == 12)
    spss._guard_connection(spss.home(), before, tmp_path)
    assert not spss.manual()


@pytest.mark.parametrize("running", [True, False])
def test_stop_launcher_uses_only_its_own_handle(monkeypatch, running):
    from unittest.mock import Mock
    launcher = Mock()
    launcher.poll.return_value = None if running else 0
    monkeypatch.setattr(spss.subprocess, "run", lambda *a, **k: pytest.fail("不能按进程号结束进程树"))
    spss._stop_launcher(launcher)
    assert launcher.terminate.call_count == int(running)


def test_process_list_is_real():
    import os
    me = spss._processes()[os.getpid()]
    assert me[0].startswith("python") and me[1] in spss._processes()


def test_no_python_component(tmp_path, monkeypatch):
    monkeypatch.setattr(spss, "_manual", set())
    monkeypatch.setattr(spss, "home", lambda: tmp_path)
    with pytest.raises(spss.Manual, match="没有装 Python"):
        spss.read_active()
    assert spss.manual()


@pytest.mark.parametrize("name", ["焦虑.sav [数据集1] - IBM SPSS Statistics 数据编辑器", "焦虑.sav [DataSet1] - IBM SPSS Statistics Data Editor",
                                  "焦虑.sav [資料集1] - IBM SPSS Statistics 資料編輯器", "*焦虑.sav [DataSet1] - IBM SPSS Statistics Subscription Data Editor"])
def test_titles_of_other_versions(name):
    assert spss.EDITOR.search(name).group(2) == "焦虑.sav"


def test_worker_runs_on_older_python():
    import ast
    ast.parse(spss.WORKER.read_text(encoding="utf-8"), feature_version=(3, 4))  # SPSS 25 ships with Python 3.4.
