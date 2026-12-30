"""Exercise the desktop review boundary with a scripted model and recorded output."""

import pytest

from statside import desk, free, lang, package
from statside.data import DataError
from test_agent import me  # noqa: F401
from test_desk import ask, my_files  # noqa: F401
from test_free import BAD, FACTOR, spss_says, step
from typed_fixture import typed  # noqa: F401


@pytest.fixture
def window(me, preserve_ui_language, monkeypatch):
    d, f, _ = me
    ask(d, f, "对")
    assert d.sure and not f.ran
    monkeypatch.setattr(free, "_apa", lambda: None)
    monkeypatch.setattr(d, "oops", lambda error: pytest.fail(f"Unexpected {type(error).__name__}: {error}"))
    d.bridge = spss_says(f)
    return d, f


def offer(window, item=None, *, proposal=False, question="做因子分析"):
    d, f = window
    args = {"question": question, "steps": [item or step()]}

    def propose(box):
        result, bad = (box.call("propose_plan", {"items": [args | {"why": "检查结构"}]})
                       if proposal else box.call("analyse", args))
        assert not bad and "waiting" in result, result
        return ""

    d.brain.script = [propose, lambda _: ""]
    preview = ask(d, f, question)
    assert not f.hidden and not d.s.done and not d.s.plans, preview
    if proposal:
        assert "分析方案" in preview
        preview = ask(d, f, "1")
        assert not f.hidden
    assert d.asked, preview
    return preview


@pytest.mark.parametrize("proposal", [False, True])
def test_menu_syntax_review_covers_the_actual_trial_and_visible_command(window, proposal):
    d, f = window
    preview = offer(window, step(FACTOR.rstrip(".")), proposal=proposal)
    assert "静默试跑" in preview and "数据副本" in preview and "未按内置模板核验" in preview
    assert "当前数据集" in preview and "计分列" in preview
    assert "DATASET COPY statside_copy" in preview and "/EXTRACTION PC." in preview
    assert "DATASET ACTIVATE 数据集1." in preview
    displayed = [line[1:] for line in d.log[-1][1] if line.startswith(desk.CODE)]
    submissions, bridge = [], d.bridge

    def capture(op, **args):
        if op == "run":
            submissions.append(args["syntax"])
        return bridge(op, **args)

    d.bridge = capture
    accept = d.asked[0]
    before = len(d.log)
    answer = ask(d, f, "同意")
    assert f.hidden == [True, False], answer
    assert [command.splitlines() for command in submissions] == [displayed, displayed]
    record, = d.s.done.values()
    result, = record["result"]["steps"]
    assert result["free"] and not result["sample_audit"]["counts"]
    assert any("未按内置模板核验" in "\n".join(lines) for _, lines in d.log[before:])
    accept()
    assert f.hidden == [True, False]


@pytest.mark.parametrize("change", ["no", "score", "chat", "data", "link", "hold", "command", "syntax", "display",
                                    "provider", "undo"])
def test_old_approval_cannot_run_even_a_trial(window, change):
    d, f = window
    offer(window)
    accept = d.asked[0]
    if change == "no":
        ask(d, f, "2")
    elif change == "score":
        d.setup["scales"][0]["reverse"] = []
    elif change == "chat":
        d.chat["id"] = "another-chat"
    elif change == "data":
        d.s.ds.frame.loc[0, "age"] = 35
    elif change == "link":
        d.s.link["name"] = "another_dataset"
    elif change == "hold":
        d.s.hold_analysis()
    elif change == "syntax":
        d.brain.box.wants[2][0]["syntax"] = FACTOR.replace("Q1 ", "Q4 ")
    elif change == "display":
        d.log[-1][1][:] = ["Edited preview"]
    elif change == "provider":
        d.brain_changed()
    elif change == "undo":
        ask(d, f, "/undo")
    else:
        ask(d, f, "/check")
    accept()
    assert not f.hidden and not d.s.done


def test_direct_calls_cannot_supply_consent_or_reuse_a_plan(window):
    d, f = window
    box = d.brain.box
    box.begin("做因子分析")
    _, failed = box.agreed("做因子分析", [step()])
    assert failed and not f.hidden
    box.begin("做因子分析")
    box.may_code = True
    box.call("analyse", {"question": "做因子分析", "steps": [step()]})
    assert not f.hidden
    ready = d.s.prepare("做因子分析", d.setup, [step()])
    saved = d.s.plans[ready["id"]]
    for action in (lambda: d.s.trial(saved), lambda: d.s.quietly(saved["syntax"]),
                   lambda: d.s._quietly(saved["syntax"], d.s.link),
                   lambda: d.s.run(ready | {"approved": True})):
        with pytest.raises(DataError):
            action()
    assert not f.hidden and not d.s.done


@pytest.mark.parametrize("answer", ["不用", "同意"])
def test_menu_repair_needs_another_approval(window, answer):
    d, f = window
    d.bridge = spss_says(f, BAD)
    offer(window)
    revised = step(FACTOR.replace("Q1 ", "Q4 "))
    d.brain.script = [lambda box: box.call("analyse", {"question": "做因子分析", "steps": [revised]}) and "",
                      lambda _: ""]
    preview = ask(d, f, "1")
    assert f.hidden == [True] and not d.s.done and "Q4 Q2" in preview and d.asked
    ask(d, f, answer)
    assert f.hidden == ([True] if answer == "不用" else [True, True, False])
    assert len(d.s.done) == int(answer == "同意")


def test_approved_callback_cannot_substitute_a_different_command(window, monkeypatch):
    d, f = window
    offer(window)
    original = d.code

    def replace(question, steps, request):
        steps[0]["syntax"] = FACTOR.replace("Q1 ", "Q4 ")
        original(question, steps, request)

    monkeypatch.setattr(d, "code", replace)
    ask(d, f, "1")
    assert not f.hidden and not d.s.done


def test_english_review_explains_data_changes_and_each_execution(window):
    lang.use("en")
    code = "COMPUTE copy_age=age.\nFREQUENCIES copy_age"
    preview = offer(window, step(code, "Age"), question="Please run custom syntax")
    assert "silent trial" in preview and "copy" in preview and "Viewer" in preview
    assert "active dataset" in preview and "score columns" in preview
    assert "COMPUTE copy_age=age." in preview and "FREQUENCIES copy_age." in preview
    assert "not verified" in preview


def test_invalid_syntax_is_rejected_without_offering_it(window):
    d, f = window
    box = d.brain.box
    box.begin("做因子分析")
    _, bad = box.call("analyse", {"question": "做因子分析", "steps": [step("SAVE OUTFILE='bad.sav'.")]})
    assert bad and not box.wants and not f.hidden and not d.s.plans


def test_changed_live_snapshot_cancels_before_the_trial(window, monkeypatch):
    d, f = window
    offer(window)
    monkeypatch.setattr(d, "_proposal_capable", lambda: True)
    monkeypatch.setattr(d, "_proposal_current", lambda: False)
    ask(d, f, "同意")
    assert not f.hidden and not d.s.done


def test_live_snapshot_must_still_match_after_the_trial(window, monkeypatch):
    d, f = window
    offer(window)
    monkeypatch.setattr(d, "_proposal_capable", lambda: True)
    monkeypatch.setattr(d, "_proposal_current", lambda: not f.hidden)
    ask(d, f, "同意")
    assert f.hidden == [True] and not d.s.done


def test_chat_change_during_trial_prevents_visible_submission(window):
    d, f = window
    offer(window)
    bridge = d.bridge

    def switch_chat(op, **args):
        response = bridge(op, **args)
        if op == "run" and args.get("hidden"):
            d.chat["id"] = "replaced"
        return response

    d.bridge = switch_chat
    ask(d, f, "1")
    assert f.hidden == [True] and not d.s.done


def test_wrapping_the_runner_does_not_bypass_replay_consent(window):
    d, f = window
    offer(window)
    ask(d, f, "1")
    assert f.hidden == [True, False]
    runner = d.s.runner
    d.s.runner = lambda syntax, link: runner(syntax, link)
    with pytest.raises(DataError):
        d.s.run({"id": next(iter(d.s.done)), "setup": d.setup})
    assert f.hidden == [True, False]


@pytest.mark.parametrize("bad_code", ["FREQUENCIES age.\x1b[2K", "FREQUENCIES age.\u202e", ["FACTOR"]])
def test_non_text_or_invisible_controls_cannot_change_the_review(window, bad_code):
    d, f = window
    box = d.brain.box
    box.begin("做因子分析")
    _, bad = box.call("analyse", {"question": box.q, "steps": [step(bad_code)]})
    assert bad and not box.wants and not f.hidden and not d.s.plans


@pytest.mark.parametrize("allow", [False, True])
def test_mcp_syntax_proposal_only_opens_the_local_review(typed, monkeypatch, allow):
    d, f = typed.d, typed.f
    monkeypatch.setattr(free, "_apa", lambda: None)
    d.bridge = spss_says(f)
    question = "做因子分析"
    reply, bad = typed.send(question, "propose_syntax", {"steps": [step()]})
    assert not bad and reply["waiting"] and not reply["executed"]
    assert d.asked and "FACTOR" in f.text and not f.hidden and not typed.reviews
    delayed = d.asked[0]
    typed.allow = allow
    typed.action = (question, lambda channel: "")
    try:
        ask(d, f, "1")
    finally:
        typed.action, typed.allow = None, False
    delayed()
    assert len(typed.reviews) == 1 and typed.reviews[0]["user_message"] == question
    assert f.hidden == ([True, False] if allow else []) and len(d.s.done) == int(allow)


def test_approval_does_not_authorize_a_second_hidden_package_run(window, tmp_path):
    d, f = window
    offer(window)
    ask(d, f, "1")
    assert len(d.s.done) == 1 and not d.s.analysis_hold
    with pytest.raises(DataError):
        package.make(d.s, d.setup, tmp_path)
    assert f.hidden == [True, False] and not list(tmp_path.glob("*.zip"))


@pytest.mark.parametrize("change", ["syntax", "folder"])
@pytest.mark.parametrize("proposal", [False, True])
def test_package_review_rejects_a_changed_rerun(window, monkeypatch, change, proposal):
    d, f = window
    monkeypatch.setattr(desk.connect, "house", lambda *_: None)
    offer(window, proposal=proposal)
    ask(d, f, "1")
    assert len(d.s.done) == 1 and f.hidden == [True, False]
    from export_fixture import approve_export, preview_tool
    approve_export(monkeypatch)
    d.brain.script = [preview_tool("zip")]
    ask(d, f, "做个复现包")
    assert d.asked and "做个复现包" in d.brain.heard[-1][1]
    preview = ask(d, f, "1")
    assert "静默重跑" in preview and "Q1 Q2 Q3_R" in preview and "临时目录" in preview
    original = package.script

    def changed(folder, body, title):
        if change == "syntax":
            body = body.replace("Q1 Q2 Q3_R", "Q4 Q2 Q3_R")
        else:
            folder = "other-folder"
        return original(folder, body, title)

    monkeypatch.setattr(package, "script", changed)
    ask(d, f, "同意")
    assert f.hidden == [True, False] and not list(d.folder().glob("*.zip"))


def test_custom_input_cannot_be_disguised_as_a_standard_package(window, tmp_path, monkeypatch):
    d, f = window
    f.outputs = ["sav_correlation"]
    d.bridge = f
    built = d.s.prepare("做相关分析", d.setup, [{"method": "correlation", "targets": ["S1", "S2"]}])
    d.s.run(built)
    original = package._check
    monkeypatch.setattr(package, "_check", lambda s, text, want: original(s, text + FACTOR, want))
    with pytest.raises(DataError):
        package.make(d.s, d.setup, tmp_path)
    assert len(f.ran) == 1 and not list(tmp_path.glob("*.zip"))


def test_trial_data_change_is_not_retried_on_the_replacement_data(window):
    d, f = window
    offer(window)
    attempts, bridge = [], d.bridge

    def changed(op, **args):
        if op == "run":
            attempts.append(args.get("hidden", False))
            return {"changed": True}
        return bridge(op, **args)

    d.bridge = changed
    ask(d, f, "1")
    assert attempts == [True] and not d.s.done


def test_review_describes_selection_and_recoding_in_the_actual_block(window):
    text = "SELECT IF (gender = 2).\nRECODE age (999=SYSMIS).\nFREQUENCIES age."
    preview = offer(window, step(text), question="请执行这段自拟语法")
    assert "筛选" in preview and "重编码" in preview
    assert "SELECT IF (gender = 2)." in preview and "RECODE age (999=SYSMIS)." in preview


def test_desktop_cannot_skip_review_by_calling_quietly_with_raw_input(window):
    d, f = window
    with pytest.raises(DataError):
        d.s.quietly(FACTOR)
    assert not f.ran and not f.hidden


def test_desktop_standard_replication_keeps_its_existing_path(window, tmp_path):
    d, f = window
    f.outputs = ["sav_correlation", "sav_correlation"]
    d.bridge = f
    built = d.s.prepare("做相关分析", d.setup, [{"method": "correlation", "targets": ["S1", "S2"]}])
    d.s.run(built)
    assert package.make(d.s, d.setup, tmp_path).same
    assert len(f.ran) == 2 and "GET FILE" in f.ran[1]
