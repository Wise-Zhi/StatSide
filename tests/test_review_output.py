"""Review the latest output on demand without rerunning the analysis or combining numbers from other sessions."""
from copy import deepcopy
from types import SimpleNamespace

from statside import ai, desk, lang, package, server
from test_desk import SAV, NoWindow, ask, me, my_files  # noqa: F401
from test_views import Spss, FakeTerminal


def latest(d):
    return "\n".join(d.log[-1][1])


def test_check_ttest_source_row_and_groups_do_not_trigger_analysis(me):
    d, f = me
    f.outputs = ["sav_correlation", "sav_ttest"]
    ask(d, f, "对")
    ask(d, f, "焦虑和社会支持有关系吗")
    ask(d, f, "/check")
    assert "相关性" in latest(d) and "n = 323" in latest(d)
    ask(d, f, "男生和女生的焦虑有差别吗")
    plans, history = deepcopy(d.chat["plans"]), list(d.full)
    ask(d, f, "/check")
    text = latest(d)
    assert "独立样本检验" in text and "第一行" in text and ".198" in text
    assert "男 n = 148" in text and "女 n = 175" in text and ".155" in text
    assert "相关性" not in text and "r(" not in text
    assert d.chat["plans"] == plans and d.full == history and len(f.ran) == 2


def test_no_output_for_old_setup_or_another_chat(me):
    d, f = me
    f.outputs = ["sav_ttest"]
    ask(d, f, "对")
    ask(d, f, "男生和女生的焦虑有差别吗")
    assert d.s.done
    d.setup = deepcopy(d.setup)
    d.setup["scales"][0]["reverse"] = []
    ask(d, f, "/check")
    assert "当前设置" in latest(d) and ".155" not in latest(d)
    ask(d, f, "/new")
    assert not d.s.done and not d.full
    ask(d, f, "/check")
    assert ".155" not in latest(d) and len(f.ran) == 1


def test_check_reports_problems_and_never_implies_a_new_run(me):
    d, f = me
    f.outputs = ["sav_ttest"]
    ask(d, f, "男生和女生的焦虑有差别吗")
    run = list(d.s.done.values())[-1]
    run["result"]["settings"] = ["Weight active"]
    run["result"]["problems"] = ["Read the original table"]
    # Simulate authentic warnings present at capture time, before the record is sealed.
    run["_record_id"] = server._record_id(run)
    ask(d, f, "/check")
    assert "Weight active" in latest(d) and "Read the original table" in latest(d)
    assert d.s.analysis_hold and ".155" not in latest(d)
    assert "重跑" not in latest(d) and len(f.ran) == 1


def test_check_terminal_english_and_blank(tmp_path, my_files, scripted_model):
    old = lang.now
    try:
        lang.use("en")
        f = Spss(SAV)
        d = desk.Desk(f, tmp_path / "store.json", ai.Config(), NoWindow())
        scripted_model(d.s, lambda: d.setup)
        d.terminal = FakeTerminal
        d.start("terminal")
        d.tick()
        d.tick()
        d.term.sent.append("/check")
        d.tick()
        assert "current settings" in latest(d) and not f.ran
        f.outputs = ["sav_ttest"]
        d.term.sent += ["Do 男 and 女 differ in 焦虑?", "/check"]
        d.tick()
        d.tick()
        # English chat, Chinese XML. Keep table names exactly as the Viewer displays them.
        assert "Check the last output" in latest(d) and "独立样本检验" in latest(d) and "n = 148" in latest(d) and len(f.ran) == 1
    finally:
        lang.use(old)


def test_no_comparable_output_is_not_an_exact_replication():
    s = SimpleNamespace(link={"name": "demo"}, quietly=lambda text: b'<outputTree xmlns="http://xml.spss.com/spss/oms"/>')
    match, message = package._check(s, "dummy", [])
    assert match is None and "没有可核对" in message
