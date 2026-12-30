"""Exercise the real desktop and SDK with a synthetic wire, SAV and bridge."""
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from statside import ai, chats, connect, interpretation, spss
from statside.data import DataError, to_sav_bytes
from statside.server import Session
from test_desk import ask, my_files  # noqa: F401
from test_desktop_harness_integrity import FEMALE, FILTER, confirmed, desktop  # noqa: F401
from test_live_guard import pair  # noqa: F401
from test_sdk_recovery import EXPLAIN, PLAIN, confirm_batch, sdk  # noqa: F401


def assert_no_history(text, record=None):
    """An ordinary turn may carry a question, never automatic result evidence."""
    for name in ("sample_sizes", "tables_so_far", "results_so_far", "completed_this_turn"):
        assert f'"{name}"' not in text
    if record is not None:
        assert record["record_ref"] not in text
        assert record["result"]["steps"][0]["lines"][0] not in text


def answer_review(sdk, monkeypatch, *, kind, citations=()):
    """Script the independent review response, leaving host validation and reads intact."""
    reviews = []
    original = interpretation.ask

    def review(owner, house, instructions, payload):
        request = json.loads(payload)
        if request.get("purpose") != "answer":
            return original(owner, house, instructions, payload)
        assert owner is sdk.desktop and owner.listening is None
        assert request["review_id"] not in {rid for _, _, rid in sdk.queries}
        reviews.append(request)
        return json.dumps({"review_id": request["review_id"], "kind": kind, "citations": citations})

    monkeypatch.setattr(interpretation, "ask", review)
    return reviews


def read_verified(sdk, monkeypatch):
    """Exercise list, read, review and display using a real sealed record."""
    d, f = sdk.desktop, sdk.window
    record, = d.s.done.values()
    ref = record["record_ref"]
    line = record["result"]["steps"][0]["lines"][0]
    calls = []

    def read(channel, text):
        assert not d.brain.live.box.seen_results
        catalog, bad = channel.call("list_results", {})
        assert not bad and not d.brain.live.box.seen_results
        entry, = catalog["records"]
        assert entry["record_ref"] == ref and "statements" not in entry["steps"][0]
        calls.append(channel.call("read_result", {"record_ref": entry["record_ref"], "step": 1}))
        return "下面引用原记录。"

    with monkeypatch.context() as wire:
        reviews = answer_review(sdk, wire, kind="quote", citations=[{"record_ref": ref, "step": 1, "line": 1}])
        wire.setattr(sdk, "respond", read)
        ask(d, f, "请引用上一次相关分析的第一项结果。")
    (result, bad), = calls
    assert not bad and result["record_ref"] == ref
    assert result["steps"][0]["statements"][0] == line
    assert result["steps"][0]["sample"]
    review, = reviews
    evidence, = review["records"]
    assert evidence["record_ref"] == ref and evidence["request"] == PLAIN
    assert evidence["steps"][0]["lines"][0] == line
    assert d.log[-1][0] == "StatSide" and line in d.log[-1][1] and ref in str(d.log[-1])
    assert len(f.ran) == 1
    for _, text, _ in sdk.queries:
        assert_no_history(text, record)
    return record


def replace_snapshot(d, monkeypatch, change):
    """Keep all entries in the bridge's state response identical."""
    live = deepcopy(d.s.ds)
    if change == "label":
        live.var("gender").value_labels[2] = "changed label"
    else:
        gender = live.frame["gender"]
        live.frame.loc[gender[gender == 2].index[0], "gender"] = 1
        assert (live.frame["gender"] == 2).sum() == 174
    content = to_sav_bytes(live)
    bridge, info = d.bridge, dict(d.data)

    def edited(op, **kw):
        if op == "snapshot":
            assert kw["active_only"]
            Path(kw["file"]).write_bytes(content)
            return dict(info, done=True)
        return bridge(op, **kw)

    monkeypatch.setattr(d, "bridge", edited)


@pytest.mark.parametrize("change", ["value", "label"])
@pytest.mark.parametrize("when", ["before", "inspect", "return"])
def test_same_size_edit_invalidates_context(sdk, monkeypatch, change, when):
    d, f = sdk.desktop, sdk.window
    calls = []

    def respond(channel, text):
        if when == "inspect":
            replace_snapshot(d, monkeypatch, change)
        calls.append(channel.call("inspect_variables", {"fields": ["gender"]}))
        if when == "return":
            replace_snapshot(d, monkeypatch, change)
        return "STALE_ANSWER"

    sdk.respond = respond
    if when == "before":
        replace_snapshot(d, monkeypatch, change)
    ask(d, f, "列出当前性别变量的各组人数。")
    if when == "before":
        assert not sdk.queries and not calls
    else:
        assert len(sdk.queries) == len(calls) == 1
        result, bad = calls[0]
        if when == "inspect":
            assert bad and "error" in result and "fields" not in result
        else:
            assert not bad and result["fields"][0]["coded_levels"][1]["nonmissing_n"] == 175
    assert "STALE_ANSWER" not in str(d.log) and "STALE_ANSWER" not in f.text
    assert "数据" in str(d.log[-1]) and d.s.analysis_hold and not d.chat["session"]
    assert not f.ran and not d.s.plans and not d._scope_offer


def test_retry_refreshes_facts_and_does_not_replay(sdk, monkeypatch):
    d, f = sdk.desktop, sdk.window
    original = d.stamp
    ask(d, f, "OLD_QUESTION 说明编码")
    replace_snapshot(d, monkeypatch, "value")
    ask(d, f, "FAILED_QUESTION 再查一次")
    assert "/retry" in f.text and d._failed_key and not d.key
    ask(d, f, "/retry")
    d.tick()
    assert len(sdk.queries) == 1 and d.key and d.stamp != original
    observations = []

    def respond(channel, text):
        observations.append(channel.call("inspect_variables", {"fields": ["gender"]}))
        return "已核对。"

    sdk.respond = respond
    ask(d, f, "核对新数据。")
    old, new = sdk.queries
    assert old[0] != new[0] and not sdk.resumes and d.stamp in new[1]
    assert "OLD_QUESTION" not in new[1] and "FAILED_QUESTION" not in new[1]
    facts, bad = observations[0]
    assert not bad and facts["snapshot_id"] == d.stamp
    assert facts["fields"][0]["coded_levels"][1]["nonmissing_n"] == 174
    assert not f.ran


def test_hold_can_clarify_without_past_evidence_or_old_approval(sdk, monkeypatch):
    d, f = sdk.desktop, sdk.window
    ask(d, f, PLAIN)
    confirm_batch(sdk)
    record = read_verified(sdk, monkeypatch)
    attempts = []

    def respond(channel, text):
        if channel.question == FILTER:
            sdk.proposals.append(channel.call("propose_scope", dict(FEMALE, request_id=channel.request_id)))
        else:
            attempts.append(channel.call("read_result", {"record_ref": record["record_ref"]}))
        return "PAST_AI_ANSWER"

    sdk.respond = respond
    ask(d, f, FILTER)
    offer = d._scope_offer
    assert offer and d.s.analysis_hold
    ask(d, f, "换成男生，其他保持不变。")
    previous, current = sdk.queries[-2:]
    assert current[0] != previous[0] and current[2] != previous[2]
    assert FILTER in current[1] and previous[2] not in current[1]
    assert "PAST_AI_ANSWER" not in current[1] and '"analysis_paused": true' in current[1]
    assert_no_history(current[1], record)
    assert not d._scope_offer and d.s.analysis_hold
    ask(d, f, "再解释前面的条件。")
    assert sdk.queries[-1][0] == current[0]
    assert len(attempts) == 2 and all(bad and "error" in out and "steps" not in out for out, bad in attempts)
    assert len(sdk.harness.answer_reviews) == 2
    assert all(not review["records"] for review in sdk.harness.answer_reviews)
    assert not d.brain.live.box.seen_results
    ask(d, f, "确认范围")
    assert len(f.ran) == len(sdk.harness.reviews) == 1 and not d.s.plans


@pytest.mark.parametrize("first", [True, False])
def test_undo_removes_long_text_from_saved_chat_and_sdk(sdk, first):
    d, f = sdk.desktop, sdk.window
    if not first:
        ask(d, f, "KEEP_THIS 早先说明。")
    marker = "WITHDRAWN_8231"
    question = marker + "用户自己填写的研究说明" * 50
    ask(d, f, question)
    sid, text, _ = sdk.queries[-1]
    runtime = d.brain.live
    assert text.count(marker) == 1
    ask(d, f, "/undo")
    assert not d.chat["session"] and not d.chat["background"]
    assert marker not in str(d.chat) and marker not in str(chats.latest(d.home, f.data["path"]))
    assert sid not in runtime.live
    ask(d, f, EXPLAIN)
    new, content, _ = sdk.queries[-1]
    assert new != sid and not sdk.resumes and marker not in content
    assert ("KEEP_THIS" in content) is (not first)


def test_history_restores_only_selected_dialog_across_many_turns(sdk):
    d, f = sdk.desktop, sdk.window
    sdk.respond = lambda channel, text: "RETIRED_ASSISTANT_TEXT"
    ask(d, f, "早先研究条件" * 65 + "FIRST_EARLY")
    first = d.chat["id"]
    for index in range(7):
        ask(d, f, f"后续澄清条件 {index}。")
    ask(d, f, "/new")
    ask(d, f, "SECOND_EARLY 第二个聊天。")
    second = d.chat["id"]
    for chat, included, omitted in ((first, "FIRST_EARLY", "SECOND_EARLY"),
                                    (second, "SECOND_EARLY", "FIRST_EARLY")):
        ask(d, f, "/history")
        ask(d, f, "1")
        assert d.chat["id"] == chat and not d.chat["session"]
        ask(d, f, EXPLAIN)
        sid, text, _ = sdk.queries[-1]
        assert included in text and omitted not in text and "RETIRED_ASSISTANT_TEXT" not in text
        assert sid != sdk.queries[-2][0] and not sdk.resumes and not f.ran


def test_change_of_model_expires_approval_and_never_resumes_previous_sdk(sdk, monkeypatch):
    d, f = sdk.desktop, sdk.window
    ask(d, f, PLAIN)
    assert d._scope_offer
    other = replace(d.brain.live.house, model="second-model")
    monkeypatch.setattr(connect, "house", lambda *_: other)
    d.brain_changed()
    ask(d, f, "确认范围")
    assert not d._scope_offer and not f.ran and not sdk.harness.reviews
    ask(d, f, EXPLAIN)
    first, second = sdk.queries
    assert first[0] != second[0] and not sdk.resumes
    assert PLAIN in second[1] and first[2] not in second[1]
    assert_no_history(second[1])
    assert '"analysis_paused": true' in second[1] and not sdk.harness.answer_reviews[-1]["records"]


def test_external_model_change_never_resumes_or_reuses_file_access(sdk, monkeypatch):
    d, f = sdk.desktop, sdk.window
    ask(d, f, "FIRST_MODEL 研究对象。")
    previous = d.brain.live
    d.chat["read"].append("previous.txt")
    other = replace(previous.house, model="replacement")
    monkeypatch.setattr(connect, "house", lambda *_: other)
    ask(d, f, EXPLAIN)
    old, new = sdk.queries
    assert new[0] != old[0] and not sdk.resumes and not d.chat["read"]
    assert "FIRST_MODEL" in new[1] and old[2] not in new[1] and not f.ran


@pytest.mark.parametrize("change", ["chat", "model"])
def test_late_plain_reply_cannot_cross_contexts(sdk, monkeypatch, change):
    d, f = sdk.desktop, sdk.window

    def switch(channel, text):
        if change == "chat":
            d.fresh()
        else:
            other = replace(d.brain.live.house, model="replacement")
            monkeypatch.setattr(connect, "house", lambda *_: other)
        return "LATE_RESPONSE"

    sdk.respond = switch
    ask(d, f, "ORIGINAL_TASK 请解释一下。")
    assert "LATE_RESPONSE" not in f.text and "LATE_RESPONSE" not in str(d.chat)
    assert not d.chat["session"] and not d._scope_offer and not f.ran
    if change == "chat":
        assert not d.s.analysis_hold and "ORIGINAL_TASK" not in str(d.log)
    sdk.respond = lambda *_: "新的答复。"
    ask(d, f, EXPLAIN)
    assert sdk.queries[0][0] != sdk.queries[1][0] and not sdk.resumes
    assert "ORIGINAL_TASK" not in sdk.queries[-1][1]


def test_unverified_evidence_cannot_seed_the_next_sdk_turn(sdk, monkeypatch):
    d, f = sdk.desktop, sdk.window
    ask(d, f, PLAIN)
    confirm_batch(sdk)
    record = read_verified(sdk, monkeypatch)
    ref = record["record_ref"]
    record["result"]["steps"][0]["lines"][0] = "CORRUPT_RESULT"
    d.chat["tables"] = {"noise": "UNBOUND_TABLE"}
    count = len(sdk.queries)
    attempts = []

    def read(channel, text):
        attempts.append(channel.call("read_result", {"record_ref": ref}))
        return "UNVERIFIED_DRAFT"

    with monkeypatch.context() as wire:
        reviews = answer_review(sdk, wire, kind="quote", citations=[{"record_ref": ref, "step": 1, "line": 1}])
        wire.setattr(sdk, "respond", read)
        ask(d, f, "复核上次的结果。")
    # Only a question reaches the SDK. No corrupted content reaches either model.
    assert len(sdk.queries) == count + 1 and len(attempts) == 1
    result, bad = attempts[0]
    assert bad and "error" in result and "steps" not in result and not d.brain.live.box.seen_results
    assert_no_history(sdk.queries[-1][1], record)
    assert all(marker not in str((result, reviews, sdk.queries[-1])) for marker in ("CORRUPT_RESULT", "UNBOUND_TABLE"))
    # The failed integrity check invalidates the binding before review.
    assert not reviews and not d.s.plans
    assert d.s.analysis_hold and not d.chat["session"] and "UNVERIFIED_DRAFT" not in f.text
    ask(d, f, "我先问一个澄清问题。")
    previous, new = sdk.queries[-2:]
    assert previous[0] != new[0] and not sdk.resumes
    assert_no_history(new[1], record)
    assert "CORRUPT_RESULT" not in new[1] and "UNBOUND_TABLE" not in new[1]
    assert len(f.ran) == 1 and not sdk.harness.answer_reviews[-1]["records"]


def test_table_cache_alone_is_not_a_data_source(sdk):
    d, f = sdk.desktop, sdk.window
    d.chat["tables"] = {"untrusted": "CACHE_WITHOUT_RECORD"}
    ask(d, f, EXPLAIN)
    assert_no_history(sdk.queries[-1][1])
    assert not sdk.harness.answer_reviews[-1]["records"]
    assert "CACHE_WITHOUT_RECORD" not in sdk.queries[-1][1] and not f.ran


@pytest.mark.parametrize("operation", ["unread", "list_results", "wrong_step"])
def test_warm_session_cannot_reuse_yesterdays_read_receipt(sdk, monkeypatch, operation):
    d, f = sdk.desktop, sdk.window
    ask(d, f, PLAIN)
    confirm_batch(sdk)
    record = read_verified(sdk, monkeypatch)
    sid, _, old_request = sdk.queries[-1]
    ref = record["record_ref"]
    line = record["result"]["steps"][0]["lines"][0]
    before = len(d.log)
    calls = []

    def respond(channel, text):
        assert not d.brain.live.box.seen_results
        if operation == "list_results":
            calls.append(channel.call("list_results", {}))
        elif operation == "wrong_step":
            calls.append(channel.call("read_result", {"record_ref": ref, "step": True}))
        return "STALE_QUOTE_DRAFT"

    reviews = answer_review(sdk, monkeypatch, kind="quote", citations=[{"record_ref": ref, "step": 1, "line": 1}])
    sdk.respond = respond
    ask(d, f, "再谈一个不同的问题。")
    new_sid, prompt, request = sdk.queries[-1]
    assert new_sid == sid and request != old_request and not sdk.resumes
    assert_no_history(prompt, record)
    if operation == "list_results":
        (reply, bad), = calls
        assert not bad and reply["records"][0]["record_ref"] == ref and line not in str(reply)
    if operation == "wrong_step":
        (reply, bad), = calls
        assert bad and "error" in reply and "steps" not in reply
    assert len(reviews) == 1 and not reviews[0]["records"] and not d.brain.live.box.seen_results
    assert "STALE_QUOTE_DRAFT" not in str(d.log[before:]) and line not in str(d.log[before:])
    assert d.s.analysis_hold and not d.chat["session"] and not d._scope_offer and len(f.ran) == 1


@pytest.mark.parametrize("when", ["before_read", "after_read", "during_review"])
def test_in_place_edit_blocks_historical_citation_at_each_boundary(sdk, monkeypatch, when):
    d, f = sdk.desktop, sdk.window
    ask(d, f, PLAIN)
    confirm_batch(sdk)
    record, = d.s.done.values()
    ref = record["record_ref"]
    before = len(d.log)
    calls, reviews = [], []

    def respond(channel, text):
        if when == "before_read":
            replace_snapshot(d, monkeypatch, "value")
        calls.append(channel.call("read_result", {"record_ref": ref, "step": 1}))
        if when == "after_read":
            replace_snapshot(d, monkeypatch, "value")
        return "STALE_INTERPRETATION"

    def review(owner, house, instructions, payload):
        data = json.loads(payload)
        assert data["purpose"] == "answer"
        reviews.append(data)
        replace_snapshot(d, monkeypatch, "label")
        return json.dumps({"review_id": data["review_id"], "kind": "explain",
                           "citations": [{"record_ref": ref, "step": 1, "line": 1}]})

    sdk.respond = respond
    monkeypatch.setattr(interpretation, "ask", review)
    ask(d, f, "请核对之前的分析记录。")
    (reply, bad), = calls
    if when == "before_read":
        assert bad and "error" in reply and "steps" not in reply
    else:
        assert not bad and reply["record_ref"] == ref
    assert len(reviews) == (when == "during_review")
    assert_no_history(sdk.queries[-1][1], record)
    assert "STALE_INTERPRETATION" not in f.text and ref not in str(d.log[before:])
    assert d.s.analysis_hold and not d.chat["session"] and not d.s.plans
    assert len(sdk.queries) == 2 and len(f.ran) == 1 and not sdk.resumes


def test_undo_result_does_not_reveal_the_original_request(sdk):
    d, f = sdk.desktop, sdk.window
    ask(d, f, PLAIN)
    confirm_batch(sdk)
    ask(d, f, "/undo")
    assert PLAIN not in str(d.chat) and PLAIN not in chats.recap(d.log)
    assert not d.s.done and not d.s.plans and d.s.analysis_hold
    ask(d, f, EXPLAIN)
    assert PLAIN not in sdk.queries[-1][1]
    assert_no_history(sdk.queries[-1][1])
    assert not sdk.resumes and len(f.ran) == 1


@pytest.mark.parametrize("when", ["dictionary", "question", "reply"])
def test_sidebar_active_snapshot_must_still_match(pair, monkeypatch, when):
    d, f = pair
    calls = []

    def client(req, folder):
        assert req["active_only"] and req["op"] == "snapshot"
        return f(**req)

    def respond(*_):
        calls.append(when)
        f.live = f.b
        return {"reply": "OBSOLETE", "steps": []}

    monkeypatch.setattr(spss, "read_active", lambda _: (dict(f.data, open=[f.data]), f.a))
    monkeypatch.setattr(spss, "_call", client)
    monkeypatch.setattr(ai, "ask_model", respond)
    s = Session(config=ai.Config("dummy"), runner=lambda *_: pytest.fail("unexpected submit"))
    s.open_from_spss({})
    if when != "reply":
        f.live = f.b
    with pytest.raises(spss.DataChanged):
        (s.sent if when == "dictionary" else s.ask)({"setup": d.setup, "question": EXPLAIN})
    assert len(calls) == (when == "reply") and s.analysis_hold and not s.plans and not f.ran


def test_restored_legacy_transcript_excludes_guessed_background_and_output(sdk):
    d, f = sdk.desktop, sdk.window
    saved = deepcopy(d.chat)
    saved.pop("dialog", None)
    saved.update(background="WITHDRAWN_BACKGROUND", session="legacy-id",
                 log=[["我", ["EARLY_CONDITION"]], ["AI", ["UNVERIFIED_OLD_OUTPUT"]]]
                     + [["StatSide", ["OLD_PERMISSION"]]] * 16)
    d.log = []
    assert d._restore(saved)
    ask(d, f, EXPLAIN)
    sid, text, _ = sdk.queries[-1]
    assert sid != "legacy-id" and not sdk.resumes and "EARLY_CONDITION" in text
    assert not any(token in text for token in ("WITHDRAWN_BACKGROUND", "UNVERIFIED_OLD_OUTPUT", "OLD_PERMISSION"))
    assert not d.chat["background"] and not f.ran


def test_lost_reply_never_becomes_a_recovery_instruction(sdk):
    d, f = sdk.desktop, sdk.window
    ask(d, f, "VALID_CONTEXT 研究对象。")
    sdk.fail = "query"
    ask(d, f, "LOST_PROMPT " + "新的分析条件" * 60)
    assert not d.chat["session"] and not d._scope_offer
    sdk.fail = ""
    ask(d, f, EXPLAIN)
    assert len(sdk.queries) == 3 and "VALID_CONTEXT" in sdk.queries[-1][1]
    assert "LOST_PROMPT" not in sdk.queries[-1][1] and not f.ran


def test_edit_after_proposal_before_reply_also_offers_safe_reload(sdk, monkeypatch):
    d, f = sdk.desktop, sdk.window
    original = sdk.respond

    def edit_on_return(channel, text):
        reply = original(channel, text)
        replace_snapshot(d, monkeypatch, "value")
        return reply

    sdk.respond = edit_on_return
    ask(d, f, PLAIN)
    assert d.s.analysis_hold and not d._scope_offer and not d.chat["session"]
    assert d._failed_key and "/retry" in f.text
    ask(d, f, "/retry")
    d.tick()
    ask(d, f, "确认范围")
    assert len(sdk.queries) == 1 and not f.ran and not sdk.harness.reviews


@pytest.mark.parametrize("revision", [True, 1.0, "1", None, 0])
def test_wrong_or_untyped_chat_revision_cannot_read_a_dictionary(sav, revision):
    session, _, setup = sav
    assert session._revision == 1
    for read in (session.sent, session.ask):
        with pytest.raises(DataError, match="对话"):
            read({"revision": revision, "setup": setup, "question": EXPLAIN})


def test_restored_clarification_retains_options_without_rearming_buttons(sdk, monkeypatch):
    d, f = sdk.desktop, sdk.window
    question = "要先核对哪一组？"
    options = ["核对组 ALPHA", "核对组 BETA"]

    def clarify(channel, text):
        reply, bad = channel.call("ask_user", {"question": question, "options": options})
        assert not bad and "waiting" in reply
        return ""

    with monkeypatch.context() as wire:
        reviews = answer_review(sdk, wire, kind="clarify")
        wire.setattr(sdk, "respond", clarify)
        ask(d, f, "帮我核对分组。")
    review, = reviews
    assert review["clarification"] == {"question": question, "options": options}
    assert not review["records"] and not review["draft"]
    assert d.choices == options
    ask(d, f, "/new")
    ask(d, f, "/history")
    ask(d, f, "1")
    assert not d.choices and not d.pending and not d._scope_offer and not d.chat["session"]
    sdk.respond = lambda *_: "好的。"
    ask(d, f, "刚才第二个，请说明。")
    first, current = sdk.queries
    assert first[0] != current[0] and not sdk.resumes and not f.ran
    assert all(part in current[1] for part in (question, *options))
    assert first[2] not in current[1] and not sdk.harness.reviews


def test_external_switch_before_a_choice_invalidates_the_menu(sdk, monkeypatch):
    d, f = sdk.desktop, sdk.window

    def clarify(channel, text):
        channel.call("ask_user", {"question": "想看什么？", "options": ["OLD_CHOICE", "其他选项"]})
        return ""

    with monkeypatch.context() as wire:
        reviews = answer_review(sdk, wire, kind="clarify")
        wire.setattr(sdk, "respond", clarify)
        ask(d, f, "请先让我选一项。")
    assert reviews[0]["clarification"]["options"] == ["OLD_CHOICE", "其他选项"]
    assert d.choices
    other = replace(d.brain.live.house, model="replacement")
    monkeypatch.setattr(connect, "house", lambda *_: other)
    sdk.respond = lambda *_: "新的答复。"
    ask(d, f, "1")
    assert len(sdk.queries) == 1 and not d.choices and not d.pending
    assert not d.chat["session"] and not f.ran
