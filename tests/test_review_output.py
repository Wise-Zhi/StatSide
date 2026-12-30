"""Review the latest output on demand without rerunning the analysis or combining numbers from other sessions."""
from copy import deepcopy
from types import SimpleNamespace

from statside import lang, package, server
from test_desk import ask, my_files  # noqa: F401
from test_views import say, terminal  # noqa: F401
from typed_fixture import typed  # noqa: F401


GROUP = "男生和女生的焦虑有差别吗"
TTEST = {"method": "ttest", "group": "gender", "targets": ["S1"]}


def latest(d):
    return "\n".join(d.log[-1][1])


def approved(h, question, step):
    before = list(h.f.ran)
    offer = h.propose(question, {"mode": "all", "steps": [step]})
    assert offer.sample == {"mode": "all", "batch": [step]}
    assert h.f.ran == before and ("confirm scope" if lang.now == "en" else "确认范围") in latest(h.d)
    h.confirm(offer, allow=True)
    record = h.d._recent_result()
    assert record["question"] == question and record["steps"] == [step]
    return record


def test_check_ttest_source_row_and_groups_do_not_trigger_analysis(typed):
    d, f = typed.d, typed.f
    f.outputs = ["sav_correlation", "sav_ttest"]
    first = approved(typed, "焦虑和社会支持有关系吗", {"method": "correlation", "targets": ["S1", "S2"]})
    ask(d, f, "/check")
    assert "相关性" in latest(d) and "n = 323" in latest(d) and first["record_ref"] in latest(d)
    second = approved(typed, GROUP, TTEST)
    plans, history = deepcopy(d.chat["plans"]), list(d.full)
    ask(d, f, "/check")
    text = latest(d)
    assert "独立样本检验" in text and "第一行" in text and ".198" in text
    assert "男 n = 148" in text and "女 n = 175" in text and ".155" in text
    assert "相关性" not in text and "r(" not in text
    assert second["record_ref"] in text and first["record_ref"] not in text
    assert len(typed.turns) == len(typed.reviews) == 2 and not f.outputs
    assert d.chat["plans"] == plans and d.full == history and len(f.ran) == 2


def test_no_output_for_old_setup_or_another_chat(typed):
    d, f = typed.d, typed.f
    f.outputs = ["sav_ttest"]
    run = approved(typed, GROUP, TTEST)
    ask(d, f, "/check")
    assert d.s.done and run["record_ref"] in latest(d) and ".155" in latest(d)
    d.setup = deepcopy(d.setup)
    d.setup["scales"][0]["reverse"] = []
    ask(d, f, "/check")
    assert "当前设置" in latest(d) and ".155" not in latest(d) and run["record_ref"] not in latest(d)
    ask(d, f, "/new")
    assert not d.s.done and not d.full
    ask(d, f, "/check")
    assert ".155" not in latest(d) and run["record_ref"] not in latest(d) and len(f.ran) == 1
    assert len(typed.turns) == len(typed.reviews) == 1


def test_check_reports_problems_and_never_implies_a_new_run(typed):
    d, f = typed.d, typed.f
    f.outputs = ["sav_ttest"]
    run = approved(typed, GROUP, TTEST)
    run["result"]["settings"] = ["Weight active"]
    run["result"]["problems"] = ["Read the original table"]
    # Simulate authentic warnings present at capture time, before the record is sealed.
    run["_record_id"] = server._record_id(run)
    ask(d, f, "/check")
    assert "Weight active" in latest(d) and "Read the original table" in latest(d)
    assert d.s.analysis_hold and ".155" not in latest(d)
    assert "重跑" not in latest(d) and len(f.ran) == 1
    assert len(typed.turns) == len(typed.reviews) == 1


def test_check_terminal_english_and_blank(terminal):
    old = lang.now
    try:
        lang.use("en")
        d, f = terminal.d, terminal.f
        say(d, "confirm scoring")
        assert d.sure and not f.ran and not terminal.turns
        say(d, "/check")
        assert "current settings" in latest(d) and not f.ran
        f.outputs = ["sav_ttest"]
        run = approved(terminal, "Do 男 and 女 differ in 焦虑?", TTEST)
        say(d, "/check")
        # English chat, Chinese XML. Keep table names exactly as the Viewer displays them.
        assert "Check the last output" in latest(d) and "独立样本检验" in latest(d) and "n = 148" in latest(d) and len(f.ran) == 1
        assert run["record_ref"] in d.term.text and f.text is None
        assert len(terminal.turns) == len(terminal.reviews) == 1
    finally:
        lang.use(old)


def test_no_comparable_output_is_not_an_exact_replication():
    s = SimpleNamespace(link={"name": "demo"}, quietly=lambda text: b'<outputTree xmlns="http://xml.spss.com/spss/oms"/>')
    match, message = package._check(s, "dummy", [])
    assert match is None and "没有可核对" in message
