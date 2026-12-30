"""Exercise the desktop-only reference choice without a model or a live SPSS session."""

import io
import json
import xml.etree.ElementTree as ET
from copy import deepcopy
from zipfile import ZipFile

import pyreadstat
import pytest

import test_desk
from statside import ai, answers, chats, intent, interpretation, package, plan, scope_review
from statside.data import DataError, Variable, to_sav_bytes
from test_desk import ask, me, my_files  # noqa: F401
from test_proposal import pilot  # noqa: F401
from test_regression_terms import simulated_oms


QUESTION = "做多元线性回归，控制性别、年龄和年级后，社会支持能否预测焦虑？"
SAMPLE = dict(mode="all", field="", levels=[], method="regression", outcome="S1",
              predictors=["S2"], controls=["gender", "age", "grade"])


def chosen(level="大一"):
    return [{"method": "regression", "outcome": "S1", "predictors": ["S2", "gender", "age", "grade"],
             "reference": {"field": "grade", "level": level}}]


def answer_turn(script, question):
    """Script a non-action reply. Its independent reviewer must never receive an approval request."""
    reviews = []
    used = {t[1] for t in script.turns} | {r["review_id"] for r in script.reviews}
    before = list(script.f.ran), list(script.d.s.done), list(script.sent)

    def review_answer(client, house, instructions, payload):
        data = json.loads(payload)
        assert client is script.d and house == client._scope_provider() and instructions == answers.REVIEW
        assert set(data) == {"purpose", "review_id", "question", "draft", "records", "inspections",
                             "clarification", "prior_clarification"}
        assert data["prior_clarification"] is None  # A reference picker is not a prior AI question.
        assert data["purpose"] == "answer" and data["question"] == question
        assert data["draft"] == "This text must never authorize execution."
        assert not data["records"] and not data["inspections"] and data["clarification"] is None
        assert data["review_id"] and data["review_id"] not in used | {script.turns[-1][1]}
        assert not client.s._tool_tickets and not reviews
        reviews.append(data)
        return json.dumps({"review_id": data["review_id"], "kind": "answer", "citations": []})

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(interpretation, "ask", review_answer)
        message = script.send(question, None)
    assert len(reviews) == 1 and script.turns[-1][2:] == (None, None)
    assert (script.f.ran, list(script.d.s.done), script.sent) == before
    assert not script.d._scope_offer and not script.d._reference_choice and not script.d._verified_reference
    return message


pytestmark = pytest.mark.usefixtures("preserve_ui_language")


@pytest.fixture
def window(pilot):
    return pilot[:2]


def verified(d, question=QUESTION, sample=None):
    """Legacy offer constructor for isolated compiler tests in test_tool_execution."""
    offer = scope_review.Offer(question, deepcopy(sample or SAMPLE), d.s.ds, json.dumps(d.setup, sort_keys=True),
                               d.chat["id"], d.stamp, ("test", "local", "fixture"), via_tool=True,
                               reference_context=scope_review._reference_context(d, d._scope_provider()))
    offer.consumed = True
    d._verified_reference = offer
    return offer


@pytest.fixture
def compiled(window, monkeypatch):
    d, f = window
    use_simulated_oms(d, f, monkeypatch)
    return d, f


def use_simulated_oms(d, f, monkeypatch):
    """Return independent synthetic OMS tables for the compiled reference and indicators."""
    d.setup["missing"] = [{"variable": "age", "value": 999}]
    # Mirror only the declaration the synthetic SPSS run actually applies.
    after = d.home / "after-regression.sav"
    frame, meta = pyreadstat.read_sav(str(test_desk.SAV), user_missing=True)
    pyreadstat.write_sav(frame, str(after), column_labels=meta.column_names_to_labels,
                         variable_value_labels=meta.variable_value_labels, missing_ranges={"age": [999]})

    def run(command, link):
        f.ran.append(command)
        spec, = next(reversed(d.s.plans.values()))["specs"]
        assert all(name in command for name in spec["indicators"])
        level = spec["reference"]["level"]
        code, = [k for k, v in d.s.ds.var("grade").value_labels.items() if v == level]
        if "MISSING VALUES age (999)." in command:
            monkeypatch.setattr(test_desk, "SAV", after)
        return ET.tostring(simulated_oms((d.s, d.s.profile, d.setup), spec, code))

    monkeypatch.setattr(d.s, "runner", run)


def confirm_roles(pilot, confirm="确认范围", question=QUESTION, sample=SAMPLE):
    d, f, script, sent, _ = pilot
    script.preview(question, sample)
    offer = d._scope_offer
    assert offer.sample == sample and not sent and not f.ran
    ask(d, f, confirm)
    assert sent == [question] and offer.consumed and not d._scope_offer
    assert d._reference_choice
    local = d._reference_choice.offer
    assert local.consumed and local.reference_verified and local.sample == sample and local.question == question
    assert local.session_data is offer.session_data and local.chat == offer.chat and local.setup == offer.setup
    assert not d.chat["session"]
    assert d.s.adjustment_pending and d.s.analysis_hold and not d.s.plans and not f.ran
    assert not d.s.done and not d._verified_reference
    d._reference_choice.require_current(d, d._scope_provider())
    return local


def select_level(pilot, choice, expected, question=QUESTION):
    d, f, script, sent, _ = pilot
    original = question + "\n" + choice

    def approve(request):
        assert request["user_message"] == original and request["proposal"] == {"steps": expected}
        assert not f.ran and d._verified_reference is None
        return request["review_id"]

    script.review = approve
    answer = ask(d, f, choice)
    assert sent == [question, original] and len(script.turns) == 1, answer
    assert d._verified_reference is None and not d._reference_choice
    return answer


@pytest.mark.parametrize("confirm,choice", [("确认范围", "参照组 大一"), ("confirm scope", "reference group 大三")])
def test_desktop_handoff_to_real_compiler_and_verification(pilot, monkeypatch, preserve_ui_language, confirm, choice):
    d, f, script, sent, _ = pilot
    use_simulated_oms(d, f, monkeypatch)
    confirm_roles(pilot, confirm)
    steps = chosen(choice.split()[-1])
    answer = select_level(pilot, choice, steps)
    assert len(f.ran) == 1 and len(sent) == 2, answer
    record, = d.s.done.values()
    assert record["steps"] == steps and record["question"] == QUESTION
    assert d._verified_reference is None and record["record_ref"] in answer
    assert not d.s.review_issue(record) and not d._history_issue()
    answer_turn(script, choice)
    assert len(f.ran) == 1 and len(sent) == 2


@pytest.mark.parametrize("text", ["/check", "/paper", "写报告"])
def test_intervening_request_does_not_publish_or_reuse_pending_reference(pilot, text):
    d, f, script, sent, _ = pilot
    confirm_roles(pilot)
    if text.startswith("/"):
        ask(d, f, text)
    else:
        answer_turn(script, text)
    assert d.s.hold_message() and not f.ran and not d.s.done and not d.mine()
    assert not d._reference_choice and not d._scope_offer
    answer_turn(script, "参照组 大一")
    assert sent == [QUESTION] and not f.ran and not d.s.plans and not d.s.done


def test_different_factor_three_levels_and_nonconsecutive_codes(pilot, tmp_path, monkeypatch):
    d, f, _, _, _ = pilot
    ds = deepcopy(d.s.ds)
    ds.frame["site"] = ds.frame.grade.map({1: -5, 2: 20, 3: 31, 4: 31})
    ds.variables.append(Variable("site", "校区", value_labels={-5: "North", 20: "East", 31: "West"}))
    new = tmp_path / "campus.sav"
    new.write_bytes(to_sav_bytes(ds))
    monkeypatch.setattr(test_desk, "SAV", new)
    f.data = f.data | {"path": str(new), "name": "Campus", "variables": len(ds.variables)}
    d.tick()
    d.tick()
    ask(d, f, "确认计分")
    assert d.sure and d._proposal_current()
    q = QUESTION.replace("年级", "校区")
    sample = SAMPLE | {"controls": ["gender", "age", "site"]}
    confirm_roles(pilot, question=q, sample=sample)
    steps = [dict(method="regression", outcome="S1", predictors=["S2", "gender", "age", "site"],
                  reference=dict(field="site", level="East"))]
    ready = capture_prepared(pilot, monkeypatch, "reference group East", steps, q)
    spec, = d.s.plans[ready["id"]]["specs"]
    assert list(spec["indicators"].values()) == [("site", -5), ("site", 31)] and not f.ran


@pytest.mark.parametrize("level", ["大一", "大三", "大四"])
def test_original_question_and_selected_level_survive_all_exports(compiled, pilot, tmp_path, level):
    d, f = compiled
    confirm_roles(pilot)
    steps = chosen(level)
    assert d.s.analysis_hold and not f.ran
    select_level(pilot, "参照组 " + level, steps)
    (pid, record), = d.s.done.items()
    ref = record["record_ref"]
    assert record["question"] == QUESTION and record["steps"] == steps
    assert not d.s.adjustment_pending and not d.s.review_issue(record)
    assert not d._history_issue() and not d._export_issue("写报告")
    for action in (d.check, d.paper):
        action()
        assert ref in "\n".join(d.log[-1][1])
    with ZipFile(io.BytesIO(d.s.report({"setup": d.setup})[1])) as doc:
        text = doc.read("word/document.xml").decode()
        assert ref in text and QUESTION in text and level in text
    assert len(f.ran) == 1
    made = package.make(d.s, d.setup, tmp_path, word=True)
    with ZipFile(made.file) as archive:
        assert ref in archive.read("results.txt").decode() and "TEMPORARY." in archive.read("analysis.sps").decode()
        assert "report.docx" in archive.namelist()
    assert made.same and len(f.ran) == 2
    with pytest.raises(DataError):
        d.s.run({"id": pid, "setup": d.setup})
    assert len(f.ran) == 2


@pytest.mark.parametrize("bad", [None, {}, "大一", {"field": "grade", "level": "大一"}])
def test_regular_model_and_confirmed_sample_routes_never_accept_reference(compiled, bad):
    d, f = compiled
    d.s.new_chat()
    steps = chosen()
    steps[0]["reference"] = bad
    plain = "用社会支持、性别、年龄和年级预测焦虑，做多元线性回归。"
    assert intent.schema_issue(steps) and ai.request_issue(plain, steps, d.s.profile, d.setup)
    for prepare in (d.s.prepare, d.s.prepare_confirmed, d.s._prepare_tool):
        with pytest.raises(plan.PlanError):
            prepare(plain, d.setup, steps)
    assert not d.s.plans and not f.ran


@pytest.mark.parametrize("bad", [None, {}, "", [], False, {"field": "grade", "level": "大一"}])
def test_syntax_and_nested_model_keys_are_rejected_even_when_empty(window, bad):
    d, f = window
    for step in (dict(method="syntax", syntax="FREQUENCIES age.", reference=bad),
                 dict(method="syntax", syntax="FREQUENCIES age.", look={"reference": bad})):
        assert intent.schema_issue([step]) and ai.request_issue("看年龄分布", [step], d.s.profile, d.setup)
        for prepare in (d.s.prepare, d.s.prepare_confirmed, d.s._prepare_tool):
            d.s.new_chat()
            with pytest.raises(plan.PlanError):
                prepare("看年龄分布", d.setup, [step])
    assert not d.s.plans and not f.ran


@pytest.mark.parametrize("where", ["top", "step", "syntax", "nested"])
def test_legacy_json_never_compiles_or_retries_reference(window, where, monkeypatch):
    d, f = window
    d.s.new_chat()
    body = {"reply": "Plan", "steps": [dict(method="correlation", targets=["S1", "S2"])]}
    if where == "top":
        body["reference"] = None
    elif where == "step":
        body["steps"][0]["reference"] = {}
    elif where == "syntax":
        body["steps"] = [dict(method="syntax", syntax="FREQUENCIES age.", reference="")]
    else:
        body["steps"][0]["look"] = [{"reference": False}]
    calls = []
    monkeypatch.setattr(ai, "_post", lambda *_: calls.append(1) or json.dumps(body))
    monkeypatch.setattr(plan, "build", lambda *_a, **_kw: pytest.fail("unexpected compilation"))
    reply = d.s.ask({"question": "焦虑和社会支持的相关", "setup": d.setup})
    assert not reply["steps"] and calls == [1] and not d.s.plans and d.s.analysis_hold and not f.ran


def test_no_verified_desktop_choice_keeps_prior_results_hidden(window, tmp_path):
    d, f = window
    d.s.new_chat()
    f.outputs = ["sav_correlation"]
    ready = d.s.prepare("相关", d.setup, [{"method": "correlation", "targets": ["S1", "S2"]}])
    d.s.run(ready)
    old = d.s.done[ready["id"]]["record_ref"]
    d._hold_turn(adjustment=True)
    with pytest.raises(plan.PlanError):
        d.s.prepare_referenced(QUESTION, d.setup, chosen())
    with pytest.raises(plan.PlanError):
        d.s._prepare_tool(QUESTION, d.setup, chosen(), reference=True)
    for action in (d.check, d.paper):
        action()
        assert old not in "\n".join(d.log[-1][1]) and d.s.hold_message()
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    with pytest.raises(DataError):
        package.make(d.s, d.setup, tmp_path)
    assert len(f.ran) == 1 and not d.s.plans


@pytest.mark.parametrize("question", [
    "用社会支持、性别、年龄和年级预测焦虑，做多元线性回归。",
    "不要运行。" + QUESTION,
], ids=["no-control", "no-run"])
def test_model_veto_prevents_reference_selection(pilot, question):
    d, f, script, sent, _ = pilot
    script.preview(question, SAMPLE)
    script.review = lambda _: "REJECT"
    ask(d, f, "确认范围")
    assert sent == [question] and script.reviews[0]["proposal"] == SAMPLE
    assert not d._reference_choice and not d._scope_offer and d.s.analysis_hold
    answer_turn(script, "参照组 大一")
    assert not f.ran and not d.s.plans and not d.s.done and sent == [question]


@pytest.mark.parametrize("fault", ["reject", "first-review-id", "transport", "changed", "queued"])
def test_selection_needs_a_fresh_review_bound_to_the_chosen_level(pilot, fault):
    d, f, script, sent, _ = pilot
    confirm_roles(pilot)
    text = "参照组 大三"

    def review(data):
        assert data["user_message"] == QUESTION + "\n" + text
        assert data["proposal"] == {"steps": chosen("大三")}
        if fault == "reject":
            return "REJECT"
        if fault == "first-review-id":
            return script.reviews[0]["review_id"]
        if fault == "transport":
            raise ai.AIError(ai.network_error())
        if fault == "changed":
            d.setup["scales"][0]["reverse"] = ["Q3"]
        else:
            d.half = "改用另一个组"
        return data["review_id"]

    script.review = review
    ask(d, f, text)
    assert sent == [QUESTION, QUESTION + "\n" + text]
    assert not d._verified_reference and not d._reference_choice and not d.s._tool_tickets
    assert not f.ran and not d.s.plans and not d.s.done and d.s.analysis_hold


@pytest.mark.parametrize("change", [
    "question", "not-reviewed", "sample", "stale", "settings", "chat", "new-chat", "session",
    "drop", "extra", "reorder", "outcome", "field", "alias", "code", "empty", "numeric",
    "duplicate-label", "missing-label", "extra-key", "mixed", "filter", "other-level", "unverified",
])
def test_mismatches_fail_before_compilation(pilot, change, monkeypatch):
    d, f, _, _, _ = pilot
    offer = confirm_roles(pilot)
    prepare = d.s._prepare_tool
    attempted = []
    original = d.chat
    if change == "chat":
        # A save conflict retires this conversation. Check its hold before
        # new_chat clears session state for the replacement conversation.
        fresh = d.fresh

        def check_before_reset():
            assert d.chat is original and d.s.analysis_hold and d.chat["analysis_hold"]
            assert not d.s.plans and not d.s.done and not d.s._tool_tickets
            fresh()

        monkeypatch.setattr(d, "fresh", check_before_reset)

    def tamper(q, setup, steps, **flags):
        # Corrupt one value between the reviewed handoff and the real compiler.
        assert d._verified_reference is offer and flags == {"reference": True}
        assert steps == chosen() and q == QUESTION
        attempted.append(q)
        step = steps[0]
        if change == "question":
            q += "。"
        elif change == "not-reviewed":
            offer.consumed = False
        elif change == "unverified":
            offer.reference_verified = False
        elif change == "sample":
            offer.sample["controls"].pop()
        elif change == "stale":
            f.data = f.data | {"name": "Changed"}
        elif change == "settings":
            assert d.setup["missing"] == []
            d.setup["missing"] = [{"variable": "age", "value": 999}]
            assert scope_review._setup(d) != offer.setup
        elif change == "chat":
            d.chat["id"] += "-changed"
        elif change == "new-chat":
            d.s.new_chat()
        elif change == "session":
            d.chat["session"] = "other"
        elif change == "drop":
            step["predictors"].remove("age")
        elif change == "extra":
            step["predictors"].append("Q1")
        elif change == "reorder":
            step["predictors"].reverse()
        elif change == "outcome":
            step["outcome"] = "S2"
        elif change == "field":
            step["reference"]["field"] = "gender"
        elif change in {"alias", "code", "empty", "numeric", "other-level"}:
            step["reference"]["level"] = {"alias": "大一 ", "code": "1", "empty": "",
                                           "numeric": 1, "other-level": "大三"}[change]
        elif change == "duplicate-label":
            d.s.ds.var("grade").value_labels[2] = "大一"
        elif change == "missing-label":
            del d.s.ds.var("grade").value_labels[3]
        elif change == "extra-key":
            step["reference"]["other"] = True
        elif change == "mixed":
            steps.append(deepcopy(step))
        elif change == "filter":
            step["selection"] = {}
        with pytest.raises(plan.PlanError) as denied:
            prepare(q, setup, steps, **flags)
        raise denied.value

    monkeypatch.setattr(plan, "build", lambda *_a, **_kw: pytest.fail("unexpected compilation"))
    monkeypatch.setattr(d.s, "_prepare_tool", tamper)
    select_level(pilot, "参照组 大一", chosen())
    assert attempted == [QUESTION] and not d.s._tool_tickets and not d.s.done
    assert not f.ran and not d.s.plans
    if change == "chat":
        assert d.chat is not original and d.chat["id"] not in {offer.chat, original["id"]}
        assert not d.chat["session"] and not d.chat["plans"] and not d.sure
        saved, = chats.every(d.home, f.data["path"])
        assert saved["id"] == offer.chat and saved["analysis_hold"] and saved["adjustment_pending"]
        assert not saved["plans"] and not saved["session"]
    else:
        assert d.s.analysis_hold


def capture_prepared(pilot, monkeypatch, choice, steps, question=QUESTION):
    """Capture a real, reviewed execution ticket before testing an invalid handoff."""
    d, f, _, _, _ = pilot
    handoff = []
    with monkeypatch.context() as patch:
        patch.setattr(d, "_run_reviewed", lambda q, actual, ready: handoff.append((q, actual, ready)))
        select_level(pilot, choice, steps, question)
    (original, actual, ready), = handoff
    assert original == question and actual == steps and not f.ran
    assert set(d.s._tool_tickets) == {ready["id"]} and not d.s.done
    return ready


@pytest.mark.parametrize("change", ["api", "step", "chat", "new-chat", "setup", "live", "saved-data"])
def test_authority_cannot_be_forwarded_or_reused(compiled, pilot, change, monkeypatch):
    d, f = compiled
    confirm_roles(pilot)
    ready = capture_prepared(pilot, monkeypatch, "参照组 大一", chosen())
    if change == "api":
        with pytest.raises(DataError):
            d.s._sidebar_run({"id": ready["id"], "revision": d.s._revision})
    else:
        if change == "step":
            d.s.plans[ready["id"]]["steps"][0]["reference"]["level"] = "大四"
        elif change == "chat":
            d.chat["id"] += "-new"
        elif change == "new-chat":
            d.s.new_chat()
        elif change == "setup":
            d.setup["missing"] = []
        elif change == "live":
            f.data = f.data | {"name": "Changed"}
        elif change == "saved-data":
            d.s.ds.frame.iloc[0, 1] = 1000
        with pytest.raises(DataError):
            d.s.run(ready)
    assert not f.ran and not d.s.done


def test_altered_record_or_old_chat_cannot_export_or_repeat(compiled, pilot, tmp_path):
    d, f = compiled
    confirm_roles(pilot)
    select_level(pilot, "参照组 大一", chosen())
    record, = d.s.done.values()
    record["steps"][0]["reference"]["level"] = "大二"
    assert d.s.review_issue(record)
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    with pytest.raises(DataError):
        package.make(d.s, d.setup, tmp_path)
    d.s.new_chat()
    assert d._history_issue()
    with pytest.raises(DataError):
        d.catch_up()
    assert len(f.ran) == 1
