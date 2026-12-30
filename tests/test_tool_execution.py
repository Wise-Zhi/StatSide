"""Desktop-only compilation. Synthetic SAV, recorded OMS and no providers or native UI."""
import json
from copy import deepcopy
from email.message import Message
from io import BytesIO
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pyreadstat
import pytest
import test_desk

from statside import (contrast, display, intent, package, plan, reference_choice, scope, scope_review,
                      server, spss, tool_review, turn_review)
from statside.data import DataError
from test_desk import me, my_files  # noqa: F401
from test_free import spss_says, step as custom
from test_reference_route import SAMPLE, chosen, use_simulated_oms, verified
from test_selected_procedures import STEPS, batch, padded, selected  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")
QUESTION = "只看女生，男减女，按等方差行，不要做 t 检验。\nEXECUTE.\nGET FILE='never.sav'."
ORIGINAL = "原始问题 / Welch.\nSELECT IF (gender=1)."
TT = dict(method="ttest", **STEPS["ttest"])
CORR = dict(method="correlation", targets=["S1", "S2"], kind="pearson")


def block_language(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("the structured compiler must never interpret the transcript")
    for obj, name in [(plan, "_comparison_request"), (contrast, "resolve"), (scope, "issue"),
                      (scope_review, "conflict"), (server.Session, "sample_issue"),
                      (turn_review, "request_issue"), (intent, "reference_request")]:
        monkeypatch.setattr(obj, name, forbidden)


@pytest.fixture
def offline(sav, monkeypatch):
    session, _, setup = sav
    calls = []
    session.link = dict(name="Survey", path="", cases=326, variables=26)
    session.runner = lambda command, _: calls.append(command) or batch("ttest")
    monkeypatch.setattr(spss, "home", lambda: None)
    return session, setup, calls


def document(content):
    with ZipFile(BytesIO(content)) as doc:
        return "".join(ET.fromstring(doc.read("word/document.xml")).itertext())


def test_transcript_is_only_evidence_while_check_word_and_zip_use_the_approved_contrast(offline, monkeypatch, tmp_path):
    s, setup, calls = offline
    block_language(monkeypatch)
    submitted = deepcopy([TT])
    ready = s._prepare_tool(QUESTION, setup, submitted, plan_request=ORIGINAL)
    assert set(ready) == {"id", "syntax", "steps", "sample", "scoring"}
    assert not calls and "never.sav" not in ready["syntax"] and "SELECT IF" not in ready["syntax"]
    submitted[0]["order"].reverse()
    s.run({"id": ready["id"], "setup": setup})
    record = s.done[ready["id"]]
    assert record["question"] == QUESTION and record["plan_request"] == ORIGINAL
    assert record["specs"][0]["contrast"] == {"row": "welch", "order": [2, 1]}
    assert record["commands"] == tuple(calls) == (ready["syntax"],)
    assert record["result"]["steps"][0]["table"]["contrasts"][0]["groups"] == ["女", "男"]
    assert s.reword(setup) and not s.review_issue(s.done[ready["id"]])
    assert record["record_ref"] in "\n".join(display.review_output(record))
    word = document(s.report({"setup": setup})[1])
    assert all(x in word for x in (record["record_ref"], "原始问题", "只看女生", "Welch"))
    result = package.make(s, setup, tmp_path, word=True)
    with ZipFile(result.file) as z:
        syntax = z.read("analysis.sps").decode("utf-8-sig").replace("\r\n", "\n")
        assert ready["syntax"].strip() in syntax and "never.sav" not in syntax and "SELECT IF" not in syntax
        assert record["record_ref"] in document(z.read("report.docx"))
        assert record["record_ref"].encode() in z.read("results.txt")
    assert len(calls) == 2


def test_unchanged_legacy_compiler_and_explicit_structured_mode(offline, monkeypatch):
    s, setup, _ = offline
    plain = {k: TT[k] for k in ("method", "targets", "group")}
    q = "做独立样本 Welch 检验比较焦虑，女生减男生。"
    old = plan.build(s.ds, setup, [plain], q)
    assert old["specs"][0]["contrast"] == dict(row="welch", order=[2, 1])
    block_language(monkeypatch)
    a = plan.build(s.ds, setup, [plain], q, structured=True)
    b = plan.build(s.ds, setup, [plain], QUESTION, structured=True)
    assert a == b and "contrast" not in a["specs"][0] and q not in a["syntax"]


@pytest.mark.parametrize("method", list(STEPS) + ["correlation"])
def test_standard_methods_use_only_exact_ids(sav, method, monkeypatch):
    s, _, setup = sav
    block_language(monkeypatch)
    step = CORR if method == "correlation" else dict(method=method, **STEPS[method])
    ready = s._prepare_tool(QUESTION, setup, [step])
    assert s.plans[ready["id"]]["specs"][0]["method"] == method
    assert "never.sav" not in ready["syntax"]


@pytest.mark.parametrize("step", [
    {}, None, {"method": "syntax", "syntax": "FREQUENCIES gender."},
    {"method": "sql", "query": "SELECT 1"}, {"method": "linear"}, {"method": "ttest", "targets": ["S1"]},
    TT | {"group": ["gender", "grade"]}, TT | {"group": "grade"}, TT | {"targets": "S1"},
    TT | {"targets": ["S1_score"]}, TT | {"targets": ["S1", "S1"]}, TT | {"targets": []},
    TT | {"targets": ["S1.\nEXECUTE."]}, TT | {"order": ["女", "女"]}, TT | {"order": [1, True]},
    TT | {"row": "other"}, TT | {"order": ["女", "unknown"]}, TT | {"filter": "gender = 2"},
    TT | {"syntax": "EXECUTE."}, TT | {"confirmed": True}, TT | {"_confirmed_scope": True},
    TT | {"reference": None}, TT | {"reason": {"reference": True}}, TT | {"selection": {}},
    CORR | {"kind": "kendall"}, CORR | {"group": ""}, CORR | {"controls": ["age"]},
    {"method": "regression", "outcome": "S1", "predictors": ["S1"]},
    {"method": "regression", "outcome": "S1", "predictors": ["grade"]},
])
def test_no_implicit_or_user_supplied_execution_fields(offline, step):
    s, setup, calls = offline
    with pytest.raises(plan.PlanError):
        s._prepare_tool(QUESTION, setup, [step])
    assert s.analysis_hold and not calls and not s.plans


@pytest.mark.parametrize("flag", [{"confirmed": 1}, {"reference": "yes"}, {"reference": True}, {}])
def test_a_flag_without_a_reviewed_reference_is_never_authority(offline, flag):
    s, setup, calls = offline
    with pytest.raises(plan.PlanError):
        s._prepare_tool(QUESTION, setup, chosen(), **flag)
    assert not calls and not s.plans


@pytest.mark.parametrize("change", [dict(mode="sql"), dict(limit=True), dict(levels=["absent"]),
                                    dict(field="site.\nEXECUTE."), dict(approved=True), dict(controls=["grade"])])
def test_even_approved_selections_require_a_real_structured_filter(sav, padded, change):
    s, _, setup = sav
    step = selected("ttest")
    step["selection"].update(change)
    with pytest.raises(plan.PlanError):
        s._prepare_tool(QUESTION, setup, [step], confirmed=True)
    assert not s.plans


def test_confirmed_selection_and_missing_codes_are_audited(sav, padded, monkeypatch):
    s, _, setup = sav
    s.link = {"name": "Survey"}
    block_language(monkeypatch)
    steps = [selected("ttest"), selected("regression")]
    with pytest.raises(plan.PlanError):
        s._prepare_tool(QUESTION, setup, steps)
    with pytest.raises(plan.PlanError):
        s._prepare_tool(QUESTION, setup, [*steps, TT], confirmed=True)
    ready = s._prepare_tool(QUESTION, setup, steps, confirmed=True)
    assert ready["syntax"].count("SELECT IF (site = 11)") == 2
    assert "MISSING VALUES age (999)." in ready["syntax"]
    s.runner = lambda *_: batch("ttest", "regression")
    s.run(ready)
    record = s.done[ready["id"]]
    assert record["_confirmed_scope"] and not s.review_issue(record)
    assert "site = North" in document(s.report({"setup": setup})[1])
    record["steps"][0]["selection"]["levels"] = ["South"]
    assert s.review_issue(record)
    with pytest.raises(DataError):
        s.report({"setup": setup})


def test_adjustment_cannot_choose_a_reference_implicitly(offline):
    s, setup, calls = offline
    selection = dict(mode="adjust", field="", levels=[], limit=0, controls=["grade"])
    with pytest.raises(plan.PlanError):
        s._prepare_tool(QUESTION, setup, [CORR | {"selection": selection}], confirmed=True)
    selection["controls"] = ["age"]
    ready = s._prepare_tool(QUESTION, setup, [CORR | {"selection": selection}], confirmed=True)
    assert "PARTIAL CORR" in ready["syntax"] and not calls


@pytest.mark.parametrize("controls", [["gender"], ["age", "grade"], ["grade", "age"]])
def test_adjustment_rejects_every_implicit_baseline_even_in_a_batch(offline, monkeypatch, controls):
    s, setup, calls = offline
    block_language(monkeypatch)
    adjust = dict(mode="adjust", field="", levels=[], limit=0, controls=["age"])
    steps = [CORR | {"selection": adjust}, CORR | {"selection": adjust | {"controls": controls}}]
    with pytest.raises(plan.PlanError):
        s._prepare_tool(QUESTION, setup, steps, confirmed=True)
    assert s.analysis_hold and not s.plans and not calls


@pytest.fixture
def window(me, monkeypatch):
    d, f = me
    d.sure = True
    d.setup["missing"] = [{"variable": "age", "value": 999}]
    house = SimpleNamespace(api="test", url="local", model="fixture")
    monkeypatch.setattr(d, "_scope_provider", lambda: house)
    monkeypatch.setattr(d, "_proposal_capable", lambda: True)
    monkeypatch.setattr(d, "_proposal_current", lambda: True)
    monkeypatch.setattr(spss, "home", lambda: None)
    d._hold_turn(adjustment=True)
    return d, f


def simulate_reference(d, f, monkeypatch, tmp_path):
    use_simulated_oms(d, f, monkeypatch)
    persist_age_missing(d, monkeypatch, tmp_path)


def persist_age_missing(d, monkeypatch, tmp_path):
    # FakeSpss has no persistent dictionary. Reflect the executed declaration
    # in its subsequent live snapshots, as SPSS does for MISSING VALUES.
    snapshot = tmp_path / "after.sav"
    frame, meta = pyreadstat.read_sav(str(test_desk.SAV), user_missing=True)
    pyreadstat.write_sav(frame, str(snapshot), column_labels=meta.column_names_to_labels,
                         variable_value_labels=meta.variable_value_labels, missing_ranges={"age": [999]})
    run = d.s.runner

    def execute(command, link):
        assert "MISSING VALUES age (999)." in command
        result = run(command, link)
        monkeypatch.setattr(test_desk, "SAV", snapshot)
        return result

    monkeypatch.setattr(d.s, "runner", execute)


@pytest.mark.parametrize("typed", [False, True])
def test_reference_uses_reviewed_offer_and_exact_local_choice(window, monkeypatch, tmp_path, typed):
    d, f = window
    simulate_reference(d, f, monkeypatch, tmp_path)
    if typed:
        house = d._scope_provider()
        monkeypatch.setattr(tool_review, "verify_with_harness", lambda *_: None)
        offer, _ = tool_review.preview(d, house, QUESTION, SAMPLE)
        choice = offer.verify(d, house)
        choice.require_current(d, house)
        d._verified_reference = choice.offer
    else:
        choice = reference_choice.Choice.reviewed(d, verified(d, QUESTION))
    block_language(monkeypatch)
    ready = d.s._prepare_tool(QUESTION, d.setup, choice.steps("参照组 大三"), reference=True)
    d._verified_reference = None
    d.s.run(ready)
    record = d.s.done[ready["id"]]
    assert record["specs"][0]["reference"] == dict(field="grade", level="大三")
    assert not d.s.review_issue(record)
    assert "大三" in document(d.s.report({"setup": d.setup})[1])
    with pytest.raises(DataError):
        d.s.run(ready)
    assert len(f.ran) == 1


@pytest.mark.parametrize("mutation", ["roles", "label", "chat", "question", "consumed", "mode", "flag", "filter"])
def test_reference_must_be_reviewed_and_current(window, mutation):
    d, f = window
    sample = deepcopy(SAMPLE)
    if mutation == "mode":
        sample["mode"] = "include"
    if mutation == "filter":
        sample["selection"] = {"mode": "first", "limit": 10}
    offer = verified(d, QUESTION, sample)
    steps = reference_choice.Choice.reviewed(d, offer).steps("参照组 大一")
    assert steps == chosen()
    if mutation == "roles":
        steps[0]["predictors"].reverse()
    elif mutation == "label":
        steps[0]["reference"]["level"] = "unknown"
    elif mutation == "chat":
        d.chat["id"] += "x"
    elif mutation == "consumed":
        offer.consumed = False
    with pytest.raises(plan.PlanError):
        d.s._prepare_tool("other" if mutation == "question" else QUESTION, d.setup, steps,
                          reference=mutation != "flag")
    assert not f.ran and not d.s.plans


@pytest.mark.parametrize("change", ["unselected", "different-level", "false-limit"])
def test_role_approval_does_not_authorize_a_reference_by_itself(window, monkeypatch, change):
    d, f = window
    block_language(monkeypatch)
    sample = SAMPLE | {"limit": False} if change == "false-limit" else SAMPLE
    offer = verified(d, QUESTION, sample)
    choice = reference_choice.Choice.reviewed(d, offer)
    steps = chosen()
    if change != "unselected":
        steps = choice.steps("参照组 大一")
    if change == "different-level":
        steps[0]["reference"]["level"] = "大三"
    with pytest.raises(plan.PlanError):
        d.s._prepare_tool(QUESTION, d.setup, steps, reference=True)
    assert not f.ran and not d.s.plans and d.s.analysis_hold


@pytest.mark.parametrize("sample", [
    SAMPLE | {"selection": {"mode": "first", "limit": 10}},
    SAMPLE | {"reference": {"field": "grade", "level": "大一"}},
    {"mode": "all", "batch": chosen()},
])
def test_unapproved_reference_or_hidden_filter_never_reaches_review(window, monkeypatch, sample):
    d, f = window
    block_language(monkeypatch)
    with pytest.raises(plan.PlanError):
        tool_review.preview(d, d._scope_provider(), QUESTION, sample)
    assert not f.ran and not d.s.plans


def test_tool_ticket_is_single_use_and_not_executable_from_sidebar(offline, monkeypatch):
    s, setup, calls = offline
    monkeypatch.setattr(server.connect, "require_inference", lambda *_: pytest.fail("unexpected provider"))
    ready = s._prepare_tool(QUESTION, setup, [TT])
    with pytest.raises(DataError):
        s._sidebar_run(ready | {"revision": s._revision})
    s.run(ready)
    with pytest.raises(DataError):
        s.run(ready)
    assert len(calls) == 1


@pytest.mark.parametrize("mutation", ["steps", "request", "setup", "data", "link", "caller"])
def test_mutation_invalidates_execution_ticket(offline, mutation):
    s, setup, calls = offline
    ready = s._prepare_tool(QUESTION, setup, [TT], plan_request=ORIGINAL)
    saved = s.plans[ready["id"]]
    if mutation == "steps":
        saved["steps"][0]["row"] = "pooled"
    elif mutation == "request":
        saved["plan_request"] += "x"
    elif mutation == "setup":
        saved["setup"]["scales"][0]["reverse"].clear()
    elif mutation == "data":
        s.ds.frame.loc[0, "age"] += 1
    elif mutation == "link":
        s.link["name"] += "x"
    else:
        ready["setup"] = {}
    with pytest.raises(DataError):
        s.run(ready)
    assert not calls and not s.done


def test_http_dispatcher_does_not_expose_tool_preparation_or_execution(offline, monkeypatch):
    """Use the actual dispatcher in memory. Do not bind even a loopback socket."""
    s, setup, calls = offline
    ready = s._prepare_tool(QUESTION, setup, [TT])
    monkeypatch.setattr(server.secrets, "token_urlsafe", lambda _: "fake")
    monkeypatch.setattr(server, "ThreadingHTTPServer",
                        lambda address, handler: SimpleNamespace(server_address=address, handler=handler))
    app, _ = server.make_server(s, 8080)
    request = object.__new__(app.handler)
    request.server = app
    response = []
    request._json = lambda status, _: response.append(status)
    for path in ("_prepare_tool", "prepare_tool", "prepare", "run"):
        request.path = "/api/" + path
        body = json.dumps(dict(id=ready["id"], steps=[TT], setup=setup, question=QUESTION,
                               structured=True, confirmed=True)).encode()
        request.rfile = BytesIO(body)
        request.headers = Message()
        request.headers["Host"] = "localhost:8080"
        request.headers["X-Token"] = "fake"
        request.headers["Content-Length"] = str(len(body))
        request.do_POST()
    assert response == [404, 404, 404, 400]
    assert not calls and list(s.plans) == [ready["id"]]


@pytest.mark.parametrize("change", ["column", "injection", "score", "reverse", "duplicate", "missing", "clean"])
def test_scoring_dictionary_and_exclusion_contract(offline, change):
    s, setup, calls = offline
    scale = setup["scales"][0]
    if change == "column":
        scale["items"][0] = "no_such_column"
    elif change == "injection":
        scale["id"] = "S1.\nSELECT IF 1.\n"
    elif change == "score":
        scale["score"] = "unknown"
    elif change == "reverse":
        scale["reverse"] = ["age"]
    elif change == "duplicate":
        scale["items"].append(scale["items"][0])
    elif change == "missing":
        setup["missing"] = [dict(variable="age", value=float("nan"))]
    else:
        setup["clean"] = [dict(id="SQL", value="SELECT 1")]
    with pytest.raises(plan.PlanError):
        s._prepare_tool(QUESTION, setup, [TT])
    assert not s.plans and not calls


def test_never_commit_a_late_result_to_a_replaced_link(offline):
    s, setup, _ = offline
    ready = s._prepare_tool(QUESTION, setup, [TT])

    def replace(*_):
        s.link = s.link | {"name": "Other"}
        return batch("ttest")

    s.runner = replace
    with pytest.raises(DataError):
        s.run(ready)
    assert not s.done and s.analysis_hold


def test_desktop_tool_use_binds_chat_and_actual_oms(me, monkeypatch):
    d, f = me
    block_language(monkeypatch)
    ready = d.s._prepare_tool(QUESTION, d.setup, [TT])
    d.chat["id"] += "-new"
    with pytest.raises(DataError):
        d.s.run(ready)
    assert not f.ran
    f.outputs = ["sav_ttest"]
    ready = d.s._prepare_tool(QUESTION, d.setup, [TT])
    out = d.s.run(ready)
    d._note_run(QUESTION, ready, out)
    d.check()
    record = d.s.done[ready["id"]]
    assert record["record_ref"] in str(d.log[-1]) and len(f.ran) == 1
    record["commands"] = ("FREQUENCIES gender.",)
    assert d.s.review_issue(record)
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})


def test_chat_switch_during_live_read_prevents_handoff(me, monkeypatch):
    d, f = me
    ready = d.s._prepare_tool(QUESTION, d.setup, [TT])
    f.outputs = ["sav_ttest"]
    check = d.s.require_live

    def switch(*a, **kw):
        check(*a, **kw)
        d.chat["id"] += "-changed"

    monkeypatch.setattr(d.s, "require_live", switch)
    with pytest.raises(DataError):
        d.s.run(ready)
    assert not f.ran and not d.s.done


@pytest.mark.parametrize("change", ["session", "stamp", "scoring", "data", "steps", "replace-plan"])
def test_last_live_read_cannot_change_the_approved_execution(window, monkeypatch, change):
    d, f = window
    block_language(monkeypatch)
    ready = d.s._prepare_tool(QUESTION, d.setup, [TT])
    f.outputs = ["sav_ttest"]
    check = d.s.require_live

    def switch(*args, **kwargs):
        check(*args, **kwargs)
        if kwargs.get("submitted"):
            return
        if change == "session":
            d.chat["session"] = "another-session"
        elif change == "stamp":
            d.stamp += "-changed"
        elif change == "scoring":
            d.sure = False
        elif change == "data":
            d.s.ds.frame.loc[0, "age"] += 1
        elif change == "steps":
            d.s.plans[ready["id"]]["steps"][0]["row"] = "pooled"
        else:
            d.s.plans[ready["id"]] = deepcopy(d.s.plans[ready["id"]])

    monkeypatch.setattr(d.s, "require_live", switch)
    with pytest.raises(DataError):
        d.s.run(ready)
    assert not f.ran and not d.s.done and d.s.analysis_hold


def test_legacy_prepare_still_checks_the_request(offline, monkeypatch):
    s, setup, _ = offline
    monkeypatch.setattr(turn_review, "request_issue", lambda *_: "legacy review")
    with pytest.raises(plan.PlanError, match="legacy review"):
        s.prepare("legacy", setup, [TT])
    assert s._prepare_tool("legacy", setup, [TT])["id"] in s.plans


@pytest.mark.parametrize("code", [
    "GET DATA /TYPE=ODBC /SQL='SELECT * FROM responses'.", "SQL SELECT * FROM responses.",
    "SAVE OUTFILE='never.sav'.", "LIST VARIABLES=ALL.", "BEGIN PROGRAM PYTHON3.\nEND PROGRAM.",
])
def test_code_preview_does_not_bypass_file_sql_or_individual_case_protection(sav, code):
    s, _, setup = sav
    with pytest.raises(plan.PlanError):
        plan.build(s.ds, setup, [custom(code)], QUESTION, structured=True)


@pytest.mark.parametrize("as_plan", [False, True])
def test_custom_code_requires_separate_matching_local_review_for_both_phases(me, monkeypatch, as_plan):
    from statside import free, syntax_consent

    d, f = me
    d.bridge = spss_says(f)
    monkeypatch.setattr(free, "_apa", lambda: None)
    block_language(monkeypatch)
    steps = [custom()]
    original = ORIGINAL if as_plan else ""
    with pytest.raises(plan.PlanError):
        d.s._prepare_tool(QUESTION, d.setup, steps, confirmed=True)
    assert not f.hidden and not d.s.plans
    review = syntax_consent.Review(d, steps, QUESTION, "" if as_plan else ORIGINAL, original)
    assert "DATASET COPY" in review.command and "never.sav" not in review.command

    def approve():
        ready = d.s._prepare_tool(QUESTION, d.setup, steps, plan_request=original)
        d.s.run(ready)
        record = d.s.done[ready["id"]]
        assert record["commands"] == (review.command,)
        assert record["plan_request" if as_plan else "request"] == ORIGINAL
        assert not d.s.review_issue(record)
    review.run(approve)
    assert f.hidden == [True, False]
    with pytest.raises(plan.PlanError):
        d.s._prepare_tool(QUESTION, d.setup, steps, plan_request=original)
    assert f.hidden == [True, False]


@pytest.mark.parametrize("phase", ["trial", "visible"])
def test_trial_does_not_extend_consent_across_a_session_change(me, monkeypatch, phase):
    from statside import free, syntax_consent

    d, f = me
    d.bridge = spss_says(f)
    monkeypatch.setattr(free, "_apa", lambda: None)
    block_language(monkeypatch)
    steps = [custom()]
    review = syntax_consent.Review(d, steps, QUESTION)
    check = d.s.require_live

    def switch(*args, **kwargs):
        check(*args, **kwargs)
        if not kwargs.get("submitted") and bool(f.hidden) == (phase == "visible"):
            d.chat["session"] = "replaced-during-read"

    def approve():
        ready = d.s._prepare_tool(QUESTION, d.setup, steps)
        with pytest.raises(DataError):
            d.s.run(ready)
        with pytest.raises(DataError):
            d.s.run(ready)

    monkeypatch.setattr(d.s, "require_live", switch)
    review.run(approve)
    assert f.hidden == ([True] if phase == "visible" else [])
    assert not d.s.done and d.s.analysis_hold
