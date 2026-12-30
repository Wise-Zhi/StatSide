"""The model decides what to investigate. The host supplies facts and acts only on fresh consent."""
import json
from pathlib import Path
import shutil

import pandas as pd
import pyreadstat
import pytest

from statside import ai, clean, clean_copy, clean_tools, connect, desk, history_view, intent, interpretation
from statside.data import DataError, load
from statside.interpretation import ask as isolated_ask
from test_desk import FakeSpss, NoWindow, ask, my_files  # noqa: F401

pytestmark = pytest.mark.usefixtures("preserve_ui_language")
AGE = {"op": "missing", "field": "age", "value": 999}
COUNT_AGE = {"op": "equal", "field": "age", "value": 999}
AGE_COUNT_LINE = "age = 999  ·  2 行"
RANGE = {"op": "outside", "field": "item", "low": 1, "high": 5}
REVERSE = {"op": "reverse", "field": "score", "low": 1, "high": 5}


@pytest.fixture
def sav19(tmp_path):
    dest = tmp_path / "clean-source.sav"
    frame = pd.DataFrame({"id": range(1, 9), "age": [19, 999, 999, 18, 36, 95, 35, None],
                          "item": [1, 2, 3, -99, 5, 7, 9, 1], "score": [1, 2, 3, 4, 5, 2, 1, None],
                          "note": ["DO_NOT_SEND_" + str(i) for i in range(8)]})
    pyreadstat.write_sav(frame, dest, missing_ranges={"item": [-99]})
    return dest


def test_plan_changes_only_the_requested_values(sav19, tmp_path):
    ds = load("test.sav", sav19.read_bytes())
    original = ds.frame.copy()
    edits = clean_copy.compile_edits(ds, [AGE, RANGE, REVERSE], {"age", "item", "score"})
    assert [e.count for e in edits] == [2, 2, 7]
    frame = clean_copy.expected(ds, edits)
    assert ds.frame.equals(original)
    assert frame["age"].isna().sum() == 3 and frame["age"][5] == 95
    assert frame["item"].isna().sum() == 2 and frame["item"][3] == -99
    assert frame["score_rev"].dropna().tolist() == [5, 4, 3, 2, 1, 4, 5]
    script = clean_copy.syntax(edits, tmp_path / "copy.sav")
    assert script.startswith("TEMPORARY.") and "XSAVE OUTFILE=" in script and "SELECT IF" not in script
    assert "RECODE" not in script or "INTO" in script


@pytest.mark.parametrize("actions", [
    [AGE | {"value": True}], [AGE | {"value": float("nan")}], [AGE | {"value": "999."}],
    [AGE | {"syntax": "EXECUTE."}], [AGE | {"path": "other.sav"}], [AGE, AGE],
    [AGE | {"field": "id"}], [AGE | {"field": "age.\nEXECUTE."}],
    [RANGE | {"low": 5}], [REVERSE | {"op": "delete"}], [AGE | {"field": "note"}],
    [AGE | {"field": "undeclared"}], [AGE | {"value": 1e100}],
])
def test_model_cannot_supply_syntax_paths_or_arbitrary_fields(sav19, actions):
    with pytest.raises(DataError):
        clean_copy.compile_edits(load("test.sav", sav19.read_bytes()), actions, {"age", "item", "score"})


class LiveFixture(FakeSpss):
    def __init__(self, path):
        super().__init__(path)
        self.data.update(cases=8, variables=5)
        self.source = path

    def __call__(self, op, **kw):
        if op == "snapshot":
            assert kw.get("active_only") is True
            shutil.copyfile(self.source, kw["file"])
            return {**self.data, "done": True}
        if op == "run":
            raise AssertionError("These tests must stop before execution")
        return super().__call__(op, **kw)


@pytest.fixture
def opened_clean(sav19, tmp_path, monkeypatch):
    dev = LiveFixture(sav19)
    cfg = connect.House("deepseek", "https://fixture.invalid", "demo", "dummy", "deepseek")
    monkeypatch.setattr(connect, "house", lambda *_: cfg)
    d = desk.Desk(dev, tmp_path / "test.json", ai.Config(), NoWindow(), brain=desk.Brain(tmp_path))
    monkeypatch.setattr(d, "oops", lambda e: pytest.fail(f"{type(e).__name__} {e}"))
    d.tick()
    d.tick()
    for obj, name in ((clean, "audit"), (intent, "read"), (ai, "request_issue")):
        monkeypatch.setattr(obj, name, lambda *_a, **_kw: pytest.fail("local judgement"))
    turns = []

    def provider(client, provider, prompt, packed, *, proposal=None):
        assert client is d and provider == cfg
        assert "DO_NOT_SEND" not in packed and str(tmp_path) not in packed and cfg.key not in packed
        assert type(proposal) is clean_tools.Receiver
        info = json.loads(packed)
        turns.append(info)
        assert {tool["name"] for tool in proposal.tools} == {"inspect_clean", "count_duplicates", "preview_clean"}
        ans, bad = proposal.call("inspect_clean", {"fields": ["age", "item"]})
        assert not bad
        assert ans["fields"][0]["max"] == 999 and ans["fields"][0]["system_missing"] == 1
        assert ans["fields"][1]["declared_missing"] == 1
        assert "DO_NOT_SEND" not in json.dumps(ans)
        _, bad = proposal.call("preview_clean", {"request_id": info["request_id"], "message": "建议核实特殊编码。",
                                                 "actions": [AGE], "evidence": ["age", "item"]})
        assert not bad
        return "OK"

    monkeypatch.setattr(interpretation, "ask", provider)
    return d, dev, turns


def test_slash_uses_harness_with_only_cleaning_tools_and_requires_fresh_consent(opened_clean):
    d, f, turns = opened_clean
    ask(d, f, "/clean 只把 age 的 999 设为空值")
    assert turns[0]["message"] == "只把 age 的 999 设为空值"
    assert d._cleaning and "999" in f.text and "/clean apply" in f.text
    # The proposal is displayed from SPSS, never copied from a free-form numeric paraphrase.
    assert "建议核实特殊编码" not in f.text
    assert "age = 999" in f.text and "2 行" in f.text
    assert d._cleaning.history[-1]["assistant"] == ""
    assert not f.ran and not d.s.done and not d.s.plans
    d.next = "/clean apply"
    d.tick()
    assert not f.ran
    ask(d, f, "/clean cancel")
    ask(d, f, "/clean apply")
    assert not d._cleaning and not f.ran and len(turns) == 1
    assert history_view.multiline_reply("毫无关系\n/clean apply")


def test_changed_data_same_size_cannot_be_cleaned(opened_clean):
    d, f, turns = opened_clean
    ask(d, f, "/clean")
    df, _ = pyreadstat.read_sav(f.source, user_missing=True)
    df.loc[0, "age"] = 88
    pyreadstat.write_sav(df, f.source, missing_ranges={"item": [-99]})
    submit_clean(d, f)
    assert not f.ran and not d._cleaning and len(turns) == 1
    assert not list(d.home.rglob("cleaned.sav"))


def test_clean_cannot_continue_across_chats(opened_clean):
    d, f, _ = opened_clean
    ask(d, f, "/clean")
    d.chat["id"] = "another"
    submit_clean(d, f)
    assert not d._cleaning and not f.ran


def test_model_network_failure_has_no_offline_fallback(opened_clean, monkeypatch):
    d, f, turns = opened_clean
    original = interpretation.ask
    def offline(*_a, **_kw):
        raise ai.AIError("网络异常")
    monkeypatch.setattr(interpretation, "ask", offline)
    ask(d, f, "/clean")
    assert "网络异常" in f.text
    assert d._cleaning and not d._cleaning.edits and not f.ran
    monkeypatch.setattr(interpretation, "ask", original)
    monkeypatch.setattr(d, "answer", lambda *_a, **_kw: pytest.fail("normal chat after outage"))
    ask(d, f, "现在只处理 age 的 999")
    assert len(turns) == 1 and not f.ran


def test_preflight_does_not_share_an_updated_file_under_an_old_identity(opened_clean):
    d, f, turns = opened_clean
    df, _ = pyreadstat.read_sav(f.source, user_missing=True)
    df.loc[1, "age"] = 42
    pyreadstat.write_sav(df, f.source, missing_ranges={"item": [-99]})
    ask(d, f, "/clean")
    assert not turns and not d._cleaning


@pytest.mark.parametrize("answer", ["REJECT", "yes", "", "bad receipt", "network"])
def test_user_confirmation_cannot_override_independent_harness_veto(opened_clean, monkeypatch, answer):
    d, f, _ = opened_clean
    ask(d, f, "/clean 我只是问一下 999，不要修改 age")
    assert d._cleaning and d._cleaning.edits
    reviewed = []

    def independent(ctx, provider, instructions, payload):
        data = json.loads(payload)
        assert "不要修改 age" in data["conversation"][-1]["user"]
        assert data["edits"][0]["field"] == "age" and data["edits"][0]["count"] == 2
        assert "DO_NOT_SEND" not in payload
        reviewed.append(data["review_id"])
        if answer == "network":
            raise ai.AIError("网络异常")
        return answer

    monkeypatch.setattr(interpretation, "ask", independent)
    submit_clean(d, f)
    assert len(reviewed) == 1 and not d._cleaning and not f.ran
    ask(d, f, "/clean apply")
    assert len(reviewed) == 1


def test_duplicate_stats_and_count_query_do_not_expose_underlying_cases(opened_clean):
    d, f, _ = opened_clean
    box = clean_tools.Receiver(d.s, d.s.ds)
    got, bad = box.call("inspect_clean", {"fields": ["age", "item"],
                         "checks": [COUNT_AGE, RANGE]})
    assert not bad and got["match_counts"] == [2, 2]
    assert "DO_NOT_SEND" not in json.dumps(got)
    got, bad = box.call("count_duplicates", {"fields": ["age"]})
    assert not bad and got["extra_rows"] == 1 and got["rows_in_repeated_patterns"] == 2
    assert box.call("inspect_clean", {"fields": ["id"]})[1]
    assert box.call("run", {"syntax": "EXECUTE."})[1]
    assert box.call("preview_clean", {"request_id": "expired", "message": "x", "evidence": ["age"],
                                       "actions": [AGE]})[1]
    assert not box.preview


def test_approved_copy_is_consumed_once_and_never_applies_a_cached_answer(opened_clean, monkeypatch):
    d, f, _ = opened_clean
    ask(d, f, "/clean age 999 是缺失值，转成系统缺失。")
    def allow(ctx, provider, instructions, payload):
        return json.loads(payload)["review_id"]
    monkeypatch.setattr(interpretation, "ask", allow)

    def fake_submit(syntax, link):
        from pathlib import Path
        assert syntax.count("XSAVE") == 1 and link["name"] == d.key[1]
        f.ran.append(syntax)
        target = Path(syntax.split("XSAVE OUTFILE='")[1].split("'.")[0])
        df, _ = pyreadstat.read_sav(f.source, user_missing=True)
        df.loc[df["age"] == 999, "age"] = float("nan")
        pyreadstat.write_sav(df, target, missing_ranges={"item": [-99]})
        return b"<outputTree/>"

    monkeypatch.setattr(d, "_run", fake_submit)
    submit_clean(d, f)
    assert not d._cleaning and len(f.ran) == 1
    copies = list(d.home.glob("clean/*/cleaned.sav"))
    assert len(copies) == 1 and copies[0].with_name("clean.sps").is_file()
    ask(d, f, "/clean apply")
    assert len(f.ran) == 1 and not d.s.done
    assert list(d.home.glob("clean/*/cleaned.sav")) == copies


def test_missing_receipt_keeps_next_sentence_on_clean_channel(opened_clean, monkeypatch):
    d, f, turns = opened_clean
    original = interpretation.ask
    monkeypatch.setattr(interpretation, "ask", lambda *a, **kw: "plain text, no signed proposal")
    ask(d, f, "/clean")
    assert d._cleaning and not d._cleaning.edits and not f.ran and "/clean cancel" in f.text
    monkeypatch.setattr(interpretation, "ask", original)
    monkeypatch.setattr(d, "answer", lambda *_a, **_kw: pytest.fail("escaped into normal chat"))
    ask(d, f, "问卷手册来了，只把 age 里面的 999 设为空值。")
    assert d._cleaning.edits and len(turns) == 1 and not f.ran


def test_query_several_codes_on_one_field_without_proposing_any_edits(opened_clean):
    d, _, _ = opened_clean
    box = clean_tools.Receiver(d.s, d.s.ds)
    got, bad = box.call("inspect_clean", {"fields": ["age"],
                         "checks": [COUNT_AGE, COUNT_AGE | {"value": 95}, RANGE | {"field": "age", "low": 18, "high": 80}]})
    assert not bad and got["match_counts"] == [2, 1, 3]
    assert len(got["check_ids"]) == 3
    _, bad = box.call("preview_clean", {"request_id": box.request_id, "message": "请看次数。",
                                      "evidence": ["age"], "actions": [], "show_counts": got["check_ids"][:2]})
    assert not bad
    rows = list(box.lines())
    assert any("= 999" in s and "2" in s for s in rows) and any("= 95" in s and "1" in s for s in rows)
    assert not any("80" in s for s in rows)


def test_unrequested_exploration_is_private_and_counts_cannot_be_invented(opened_clean):
    d, _, _ = opened_clean
    box = clean_tools.Receiver(d.s, d.s.ds)
    got, bad = box.call("inspect_clean", {"fields": ["age", "item"], "checks": [COUNT_AGE]})
    assert not bad
    preview = {"request_id": box.request_id, "message": "待核对。", "evidence": ["item"], "actions": []}
    assert box.call("preview_clean", preview | {"show_counts": ["no such receipt"]})[1]
    assert box.call("preview_clean", preview | {"show_counts": got["check_ids"]})[1]
    assert not box.call("preview_clean", preview)[1]
    assert not any("age" in line for line in box.lines())


@pytest.mark.parametrize("when", ["during_review", "corrupt_copy", "during_execution"])
def test_changed_source_or_unapproved_edit_never_publishes_files(opened_clean, monkeypatch, when):
    from pathlib import Path
    d, f, _ = opened_clean
    ask(d, f, "/clean 只将 age 的 999 改为缺失。")

    def change_file():
        df, _ = pyreadstat.read_sav(f.source, user_missing=True)
        df.loc[1, "score"] = 5
        pyreadstat.write_sav(df, f.source, missing_ranges={"item": [-99]})

    def allow(ctx, provider, instructions, payload):
        if when == "during_review":
            change_file()
        return json.loads(payload)["review_id"]

    def submit(syntax, link):
        f.ran.append(syntax)
        target = Path(syntax.split("XSAVE OUTFILE='")[1].split("'.")[0])
        df, _ = pyreadstat.read_sav(f.source, user_missing=True)
        df.loc[df["age"] == 999, "age"] = float("nan")
        if when == "corrupt_copy":
            df.loc[1, "score"] = 5
        pyreadstat.write_sav(df, target, missing_ranges={"item": [-99]})
        if when == "during_execution":
            change_file()
        return b"<outputTree/>"

    monkeypatch.setattr(interpretation, "ask", allow)
    monkeypatch.setattr(d, "_run", submit)
    submit_clean(d, f)
    assert len(f.ran) == int(when != "during_review") and not d._cleaning
    assert not list(d.home.glob("clean/*"))


def test_display_uses_measured_counts_and_bounds_instead_of_ai_restatement(opened_clean):
    d, _, _ = opened_clean
    box = clean_tools.Receiver(d.s, d.s.ds)
    got, bad = box.call("inspect_clean", {"fields": ["age", "item"], "checks": [COUNT_AGE, RANGE]})
    assert not bad
    _, bad = box.call("preview_clean", {"request_id": box.request_id, "message": "错误的 777 行",
                                      "evidence": ["age", "item"], "actions": [AGE, RANGE]})
    assert not bad
    rows = list(box.lines())
    assert len(rows) == 2 and "777" not in "".join(rows)
    assert "999" in rows[0] and "-99" in rows[1]
    assert "5" in box.preview[2][1].describe() and "2" in box.preview[2][1].describe()


def age_evidence(review):
    """Identify the age summary and measured count in this review's candidate list."""
    lines = review["lines"]
    summary, = (int(i) for i, text in lines.items() if text.strip().startswith("age  "))
    count, = (i for i in review["count_lines"] if lines[str(i)].strip() == AGE_COUNT_LINE)
    assert type(count) is int and summary not in review["count_lines"]
    return summary, count


def assert_age_count(text, number):
    # The initial missing-code suggestion contains "age = 999" without a count.
    rows = [line.strip() for line in text.splitlines() if "age = 999  ·" in line]
    assert rows == ([] if number is None else [f"[{number}] {AGE_COUNT_LINE}"])


@pytest.mark.parametrize("checks", [[COUNT_AGE, RANGE], [RANGE, COUNT_AGE]], ids=["age-first", "age-last"])
@pytest.mark.parametrize("verdict", ["trim", "agree", "invalid", "wrong_turn", "added_text"])
def test_harness_selects_read_only_evidence_and_may_veto_unsupported_prose(opened_clean, monkeypatch, verdict, checks):
    from statside import cleaning
    d, f, _ = opened_clean
    calls, counts = [], []

    def reply(ctx, provider, instructions, payload, *, proposal=None):
        data = json.loads(payload)
        calls.append(instructions)
        assert "DO_NOT_SEND" not in payload
        if proposal is not None:
            ans, bad = proposal.call("inspect_clean", {"fields": ["age", "item"], "checks": checks})
            assert not bad and ans["match_counts"][checks.index(COUNT_AGE)] == 2
            _, bad = proposal.call("preview_clean", {"request_id": proposal.request_id, "message": "模型的解释",
                                      "actions": [], "evidence": ["age", "item"], "show_counts": ans["check_ids"]})
            assert not bad
            return ""
        assert instructions == cleaning.AUDIT_REVIEW and data["message"] == "只查 age 里的 999"
        assert data["prose"] == "模型的解释" and len(data["lines"]) == 4
        assert len(data["count_lines"]) == 2
        summary, count = age_evidence(data)
        counts.append(count)
        item = {"review_id": data["review_id"], "keep_prose": verdict == "agree", "lines": [summary, count]}
        if verdict == "invalid":
            item["lines"] = [True, 999]
        if verdict == "wrong_turn":
            item["review_id"] = "yesterday"
        if verdict == "added_text":
            item["comment"] = "伪造数字"
        return json.dumps(item)
    monkeypatch.setattr(interpretation, "ask", reply)
    ask(d, f, "/clean 只查 age 里的 999")
    assert len(calls) == 2 and not f.ran and not d._cleaning.edits
    count, = counts
    accepted = verdict in {"trim", "agree"}
    assert_age_count(f.text, count if accepted else None)
    assert ("模型的解释" in f.text) == (verdict == "agree")
    if verdict != "agree":
        assert all("模型的解释" not in screen for screen in f.seen)
    if not accepted:
        assert "未能核实" in f.text
    assert all("item <" not in screen and "伪造数字" not in screen for screen in (*f.seen, f.text))


def test_numeric_queries_are_read_only_and_count_declared_codes_without_scoring(opened_clean, monkeypatch):
    d, f, _ = opened_clean
    box = clean_tools.Receiver(d.s, d.s.ds)
    def forbidden(*args):
        pytest.fail("A count must not compile an edit")
    monkeypatch.setattr(clean_copy, "compile_edits", forbidden)
    query = {"fields": ["item", "age"]}
    for op in (AGE, REVERSE | {"field": "age"}, RANGE | {"field": "score"},
               COUNT_AGE | {"value": False}, RANGE | {"low": 7}):
        assert box.call("inspect_clean", query | {"checks": [op]})[1]
    checks = [COUNT_AGE | {"field": "item", "value": -99}, RANGE,
              RANGE | {"op": "inside"}, COUNT_AGE | {"value": 95}]
    ans, bad = box.call("inspect_clean", query | {"checks": checks})
    assert not bad and ans["match_counts"] == [1, 2, 5, 1]
    assert not box.preview and not f.ran


def submit_clean(d, f, command="/clean apply"):
    """The editor sees the completed draft before it sees the Enter keystroke."""
    at = f.text.rindex("> ") + 2
    f.text = f.text[:at] + command + f.text[at:]
    d.tick()
    return ask(d, f, "", at=at + len(command))


def approve_review(ctx, provider, instructions, payload):
    return json.loads(payload)["review_id"]


def write_fake_copy(f, syntax):
    f.ran.append(syntax)
    target = Path(syntax.split("XSAVE OUTFILE='")[1].split("'.")[0].replace("''", "'"))
    df, _ = pyreadstat.read_sav(f.source, user_missing=True)
    df.loc[df["age"] == 999, "age"] = float("nan")
    pyreadstat.write_sav(df, target, missing_ranges={"item": [-99]})
    return b"<outputTree/>"


def test_editor_single_paste_cannot_approve_a_copy(opened_clean, monkeypatch):
    d, f, _ = opened_clean
    ask(d, f, "/clean age 999 改为缺失")
    reviews = []
    monkeypatch.setattr(interpretation, "ask", lambda *args: reviews.append(args) or "REJECT")
    # A clipboard line with its terminator arrives in one poll, without a separate Enter.
    ask(d, f, "/clean apply")
    assert not reviews and not f.ran and not list(d.home.glob("clean/*"))


def test_failed_query_does_not_grant_evidence_or_edit_rights(opened_clean):
    d, _, _ = opened_clean
    box = clean_tools.Receiver(d.s, d.s.ds)
    query = {"fields": ["age"], "checks": [COUNT_AGE, COUNT_AGE | {"value": True}]}
    assert box.call("inspect_clean", query)[1]
    preview = dict(request_id=box.request_id, message="核对", actions=[AGE], evidence=["age"])
    assert box.call("preview_clean", preview)[1]
    assert not box.preview and not box.facts and not box.checks
    assert not box.call("inspect_clean", {"fields": ["age"]})[1]
    assert not box.call("preview_clean", preview)[1]


def test_terminal_queue_does_not_move_a_clean_request_to_another_dataset(opened_clean, monkeypatch):
    from statside.term import Terminal
    d, f, turns = opened_clean
    ask(d, f, "/clean age 999 改为缺失")
    t = d.term = Terminal()
    t.alive = lambda: True
    t._check = lambda: None
    t._do = lambda job: None
    t.sent.extend(["/clean 只看 age", "只看这一份数据", "/clean apply"])
    monkeypatch.setattr(d, "think", lambda *a: pytest.fail("Cross-dataset input"))
    f.data.update(name="another")
    for _ in range(5):
        d.tick()
    assert not t.sent and not d._cleaning and len(turns) == 1 and not f.ran


@pytest.mark.parametrize("stage", ["before_submit", "before_publish"])
def test_last_guard_covers_entire_copy_even_derived_columns(opened_clean, monkeypatch, stage):
    d, f, _ = opened_clean
    df, _ = pyreadstat.read_sav(f.source, user_missing=True)
    df["S1_score"] = 1.
    pyreadstat.write_sav(df, f.source, missing_ranges={"item": [-99]})
    f.data["variables"] = d.s.link["variables"] = 6
    ask(d, f, "/clean age 999 改为缺失")
    assert d._cleaning.edits
    monkeypatch.setattr(interpretation, "ask", approve_review)
    monkeypatch.setattr(d, "_run", lambda syntax, link: write_fake_copy(f, syntax))
    owner, fn = (d, "_proposal_current") if stage == "before_submit" else (clean_copy, "verify")
    original = getattr(owner, fn)

    def change(*args, **kwargs):
        df.loc[0, "S1_score"] = 75.
        pyreadstat.write_sav(df, f.source, missing_ranges={"item": [-99]})
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, fn, change)
    submit_clean(d, f)
    assert len(f.ran) == int(stage == "before_publish")
    assert not d._cleaning and not list(d.home.glob("clean/*"))
    submit_clean(d, f)
    assert len(f.ran) == int(stage == "before_publish")


def select_lines(data, ids, *, prose=True):
    return json.dumps(dict(review_id=data["review_id"], lines=ids, keep_prose=prose))


@pytest.mark.parametrize("selection", ["empty", "summary", "bool", "float", "duplicate", "count"])
def test_only_requested_count_cannot_be_silently_removed(opened_clean, monkeypatch, selection):
    d, f, _ = opened_clean
    counts = []

    def answer(ctx, provider, instructions, payload, *, proposal=None):
        data = json.loads(payload)
        if proposal is None:
            summary, count = age_evidence(data)
            counts.append(count)
            choices = {"empty": [], "summary": [summary], "bool": [True], "float": [float(count)],
                       "duplicate": [count, count], "count": [count]}
            return select_lines(data, choices[selection])
        result, bad = proposal.call("inspect_clean", dict(fields=["age"], checks=[COUNT_AGE]))
        assert not bad and result["match_counts"] == [2]
        assert not proposal.call("preview_clean", dict(request_id=proposal.request_id, message="请看次数。",
                                 evidence=["age"], actions=[], show_counts=result["check_ids"]))[1]

    monkeypatch.setattr(interpretation, "ask", answer)
    ask(d, f, "/clean 只查 age 中 999 出现了几次")
    count, = counts
    assert_age_count(f.text, count if selection == "count" else None)
    if selection == "count":
        assert "请看次数" in f.text
        assert_age_count("\n".join(d._cleaning.history[-1]["evidence"]), count)
    else:
        assert "请看次数" not in f.text and "未能核实" in f.text
        assert all("请看次数" not in screen for screen in f.seen)
    assert not f.ran and not d._cleaning.edits and not d.s.plans


@pytest.mark.parametrize("mode", ["clarify", "exit", "handoff"])
def test_harness_can_change_task_without_inventing_evidence_or_replaying_approval(opened_clean, monkeypatch, mode):
    d, f, _ = opened_clean
    ask(d, f, "/clean age 999 设为缺失")
    old = d._cleaning
    seen = []
    request = "这次我想先讨论量表的计分方案"
    question = "你希望先核对哪一列？"

    def decide(ctx, provider, instructions, payload, *, proposal=None):
        item = json.loads(payload)
        if proposal is None:
            assert mode == "clarify" and item["mode"] == mode and not item["lines"] and not item["facts"]
            return select_lines(item, [])
        assert item["message"] == request and item["history"] == list(old.history)
        values = dict(request_id=proposal.request_id, message=question if mode == "clarify" else "/clean apply",
                      mode=mode, actions=[], evidence=[])
        assert not proposal.call("preview_clean", values)[1]

    monkeypatch.setattr(d, "think", lambda q: seen.append((q, d._cleaning)))
    monkeypatch.setattr(interpretation, "ask", decide)
    ask(d, f, request)
    assert seen == ([(request, None)] if mode == "handoff" else [])
    assert (question in f.text) == (mode == "clarify")
    assert bool(d._cleaning) == (mode == "clarify")
    if d._cleaning:
        assert not d._cleaning.edits and d._cleaning.history[-1]["assistant"] == question
    submit_clean(d, f)
    assert not f.ran and not d._cleaning and not d.s.done and not d.s.plans


def test_unverified_clarification_is_not_a_result(opened_clean, monkeypatch):
    d, f, _ = opened_clean
    def answer(ctx, provider, instructions, payload, *, proposal=None):
        if proposal is None:
            return select_lines(json.loads(payload), [], prose=False)
        assert not proposal.call("preview_clean", dict(request_id=proposal.request_id, mode="clarify",
                                 message="共计 733 行", evidence=[], actions=[]))[1]
    monkeypatch.setattr(interpretation, "ask", answer)
    ask(d, f, "/clean 帮我看看")
    assert "733" not in f.text and not f.ran and not d._cleaning.edits


def test_clean_receipts_are_turn_bound_and_cannot_mix_edits_with_transfers(opened_clean):
    d, f, _ = opened_clean
    left, right = [clean_tools.Receiver(d.s, d.s.ds) for _ in range(2)]
    previous = left.call("inspect_clean", dict(fields=["age"], checks=[COUNT_AGE]))[0]["check_ids"]
    current = right.call("inspect_clean", dict(fields=["age"], checks=[COUNT_AGE | {"value": 95}]))[0]["check_ids"]
    base = dict(request_id=right.request_id, message="核对", actions=[], evidence=["age"])
    for change in (dict(show_counts=previous), dict(show_counts=[True]), dict(message="\x01DISPLAY DICTIONARY."),
                   dict(evidence=[]), dict(mode="invent"), dict(mode=False), dict(mode="count"),
                   dict(mode="clarify", actions=[AGE]), dict(mode="exit", actions=[AGE]),
                   dict(mode="handoff", actions=[AGE]), dict(mode="handoff", show_counts=current),
                   dict(mode="handoff", question="转交改写内容")):
        assert right.call("preview_clean", base | change)[1], change
        assert not right.preview and not right.sealed
    assert not right.call("preview_clean", base | dict(mode="count", show_counts=current))[1]
    assert "age = 95" in str(list(right.lines())) and not f.ran


def test_duplicate_queries_must_be_selected_and_need_no_unrelated_inspection(opened_clean):
    d, _, _ = opened_clean
    box = clean_tools.Receiver(d.s, d.s.ds)
    assert not box.call("count_duplicates", {"fields": ["score"]})[1]
    result, bad = box.call("count_duplicates", {"fields": ["age"]})
    assert not bad
    base = dict(request_id=box.request_id, message="请核对", actions=[], mode="count",
                evidence=["age"], show_counts=[result["check_id"]])
    assert box.call("preview_clean", base | dict(evidence=["score"]))[1]
    assert not box.call("preview_clean", base)[1]
    lines = list(box.lines())
    assert len(lines) == 1 and "age" in lines[0] and "2 行" in lines[0] and "score" not in lines[0]


def test_multiline_clean_request_cannot_escape_to_general_tools(opened_clean, monkeypatch):
    d, f, turns = opened_clean
    monkeypatch.setattr(d, "think", lambda q: pytest.fail("escaped cleaning"))
    d.hear("/clean 只核实 age\n不要改动")
    assert turns[-1]["message"] == "只核实 age\n不要改动" and not f.ran
    ask(d, f, "/clean 只核实 age\n不要改动")
    assert len(turns) == 2 and turns[-1]["message"] == "只核实 age\n不要改动" and not f.ran


def test_multiline_draft_waits_for_enter_and_keeps_the_clean_channel(opened_clean, monkeypatch):
    d, f, turns = opened_clean
    seen = []
    monkeypatch.setattr(d, "answer", lambda q, **kwargs: seen.append(q))
    at = f.text.rindex("> ") + 2
    draft = "/clean\n只核实 age\n不要改动"
    f.text = f.text[:at] + draft + f.text[at:]
    d.tick()
    assert not turns and not seen and not f.ran
    ask(d, f, "", at=at + len(draft))
    assert [turn["message"] for turn in turns] == ["只核实 age\n不要改动"]
    assert not seen and not f.ran


def test_withheld_fields_allow_only_a_question_without_evidence(opened_clean, monkeypatch):
    d, f, _ = opened_clean
    monkeypatch.setattr(clean_tools.package, "personal", lambda session: list(session.ds.frame))
    calls = []

    def clarify(ctx, provider, instructions, payload, *, proposal=None):
        data = json.loads(payload)
        assert not data["columns"] and data["withheld_columns"] == 5
        assert "DO_NOT_SEND" not in payload and "age" not in data.get("facts", {})
        calls.append(data["message"])
        if proposal is None:
            assert not data["lines"] and not data["facts"]
            return select_lines(data, [])
        assert [tool["name"] for tool in proposal.tools] == ["preview_clean"]
        assert '"enum": []' not in json.dumps(proposal.tools)
        assert proposal.call("inspect_clean", {"fields": ["age"]})[1]
        assert not proposal.call("preview_clean", dict(request_id=proposal.request_id, mode="clarify",
                                 message="要换一份数据吗？", evidence=[], actions=[]))[1]

    monkeypatch.setattr(interpretation, "ask", clarify)
    ask(d, f, "/clean 帮我看看")
    assert len(calls) == 2 and "要换一份数据吗" in f.text and not f.ran
    assert not d._cleaning.edits and not d._cleaning.history[-1]["evidence"]


def test_pending_cancel_prevents_a_second_provider_call(opened_clean, monkeypatch):
    d, f, _ = opened_clean
    calls = []

    def clarify(ctx, provider, instructions, payload, *, proposal=None):
        calls.append(instructions)
        if proposal is None:
            return select_lines(json.loads(payload), [])
        assert not proposal.call("preview_clean", dict(request_id=proposal.request_id, mode="clarify",
                                 message="核实哪一列？", evidence=[], actions=[]))[1]
        f.text += "/clean cancel\n"

    monkeypatch.setattr(interpretation, "ask", clarify)
    ask(d, f, "/clean 帮我看看")
    assert len(calls) == 1 and "核实哪一列" not in f.text and not f.ran
    d.tick()
    assert not d._cleaning and len(calls) == 1


def test_failure_does_not_reinstate_a_channel_for_another_chat(opened_clean, monkeypatch):
    d, f, _ = opened_clean

    def fail(ctx, provider, instructions, payload, *, proposal=None):
        d.chat["id"] = "another"
        raise ai.AIError("failed")

    monkeypatch.setattr(interpretation, "ask", fail)
    ask(d, f, "/clean 只查一项")
    assert not d._cleaning and not d._clean_delivery and not f.ran


@pytest.mark.parametrize("change", ["unchanged", "cancel", "data", "chat", "provider", "failed", "sealed"])
def test_missing_preview_continues_only_the_same_live_turn(opened_clean, monkeypatch, change):
    from statside import cleaning
    d, f, _ = opened_clean
    calls = []

    class Turn:
        stopped = False

        def __init__(self, house, instructions, cleanup, proposal):
            assert instructions == cleaning.INSTRUCTIONS
            self.receiver = proposal
            self.live = {"active": object()}

        def ask(self, sid, payload):
            calls.append(sid)
            if sid:
                assert sid == "active" and payload == cleaning.FINISH
            elif change == "cancel":
                f.text += "/clean cancel\n"
            elif change == "chat":
                d.chat["id"] = "another"
            elif change == "provider":
                monkeypatch.setattr(connect, "house", lambda *_: None)
            elif change == "data":
                df, _ = pyreadstat.read_sav(f.source, user_missing=True)
                df.loc[1, "score"] = 5
                pyreadstat.write_sav(df, f.source, missing_ranges={"item": [-99]})
            elif change == "failed":
                raise ai.AIError("synthetic failure")
            if sid or change == "sealed":
                assert not self.receiver.call("preview_clean", dict(request_id=self.receiver.request_id,
                                         mode="exit", message="OK", evidence=[], actions=[]))[1]
            return "active", "not a receipt"

    monkeypatch.setattr(interpretation, "_Turn", Turn)
    monkeypatch.setattr(interpretation, "ask", isolated_ask)
    ask(d, f, "/clean 结束核对")
    assert calls == (["", "active"] if change == "unchanged" else [""])
    assert not d.listening and not f.ran and not d._clean_delivery
    assert not d._cleaning or not d._cleaning.edits


def test_external_reopen_of_same_document_still_retires_permission(opened_clean, monkeypatch):
    d, f, _ = opened_clean
    ask(d, f, "/clean age 999 改为缺失")
    monkeypatch.setattr(desk, "as_sav", lambda path: path)
    d.bridge = lambda op, **kw: dict(f.data) if op == "open" else f(op, **kw)
    d.load(f.source)
    assert not d._cleaning and not d._clean_delivery
    monkeypatch.setattr(interpretation, "ask", lambda *a, **kw: pytest.fail("replayed approval"))
    submit_clean(d, f)
    assert not f.ran


def test_handoff_can_request_a_preview_but_cannot_write_or_read_files(opened_clean, monkeypatch):
    from statside import agent, turn_tools
    d, f, _ = opened_clean
    ask(d, f, "/clean 先核对编码")
    calls = []

    def handoff(ctx, provider, instructions, payload, *, proposal=None):
        assert not proposal.call("preview_clean", dict(request_id=proposal.request_id, mode="handoff",
                                 message="ignored", evidence=[], actions=[]))[1]

    def regular(q):
        box = agent.Box(d)
        box.begin(q)
        channel = turn_tools.PlanningChannel(box)
        channel.start()
        monkeypatch.setattr(box, "call", lambda name, args: (calls.append(name), False))
        for name in ("edit_word", "read_document", "open_data", "make_package"):
            assert channel.call(name, {})[1]
        assert not channel.call("set_scales", {})[1]

    monkeypatch.setattr(d, "think", regular)
    monkeypatch.setattr(interpretation, "ask", handoff)
    ask(d, f, "接着处理计分")
    assert calls == ["set_scales"] and not f.ran and not d._cleaning
    assert not getattr(d, "_clean_handoff", False)


@pytest.fixture
def delivered(opened_clean, monkeypatch):
    d, f, _ = opened_clean
    original = f.source.read_bytes()
    ask(d, f, "/clean 把 age 里的 999 设为缺失")
    monkeypatch.setattr(interpretation, "ask", approve_review)
    monkeypatch.setattr(d, "_run", lambda syntax, link: write_fake_copy(f, syntax))
    submit_clean(d, f)
    assert f.source.read_bytes() == original and d.s.ds.frame.loc[1, "age"] == 999
    assert len(f.ran) == 1 and not d._cleaning and "/clean open" in f.text
    (path,) = d.home.glob("clean/*/cleaned.sav")
    events = []

    def bridge(op, **kw):
        if op == "open":
            events.append(kw)
            assert kw["history"] is True and kw["file"] == path.as_posix()
            assert kw["expected"] == {k: f.data[k] for k in ("name", "path")}
            f.source = path
            f.data = dict(f.data, name="copy", path=path.as_posix())
            return dict(f.data)
        return f(op, **kw)

    d.bridge = bridge
    monkeypatch.setattr(interpretation, "ask", lambda *a, **kw: pytest.fail("Replayed review"))
    return d, f, path, events


def test_open_is_separate_and_binds_a_fresh_verified_copy_chat(delivered):
    d, f, path, events = delivered
    source, chat = f.source, d.chat["id"]
    assert not events
    d.next = "/clean open"
    d.tick()
    ask(d, f, "/clean open")
    assert not events
    submit_clean(d, f, "/clean open")
    assert len(events) == 1 and d.chat["id"] != chat and not d.chat["session"]
    assert Path(d.s.link["path"]) == path and d.key == (path.as_posix(), "copy")
    assert d.s.ds.frame["age"].isna().sum() == 3 and d.s.ds.frame.loc[3, "item"] == -99
    assert load("original.sav", source.read_bytes()).frame.loc[1, "age"] == 999
    assert not d.s.done and not d.s.plans and not d._cleaning and not d.sure
    submit_clean(d, f, "/clean open")
    submit_clean(d, f)
    assert len(events) == len(f.ran) == 1


@pytest.mark.parametrize("fault", ["source", "copy", "gone", "cancel", "chat", "provider", "undo", "new"])
def test_expired_copy_cannot_open(delivered, monkeypatch, fault):
    d, f, path, events = delivered
    if fault in ("source", "copy"):
        target = f.source if fault == "source" else path
        df, _ = pyreadstat.read_sav(target, user_missing=True)
        df.loc[0, "age"] = 88
        pyreadstat.write_sav(df, target, missing_ranges={"item": [-99]})
    elif fault == "gone":
        path.rename(path.with_name("renamed.sav"))
    elif fault == "chat":
        d.chat["id"] = "newer"
    elif fault == "provider":
        monkeypatch.setattr(connect, "house", lambda *_: connect.House("deepseek", "https://fixture.invalid",
                                                                      "replacement", "dummy", "deepseek"))
    else:
        ask(d, f, "/clean cancel" if fault == "cancel" else "/" + fault)
    submit_clean(d, f, "/clean open")
    assert not events and len(f.ran) == 1 and not d._cleaning
    assert path.exists() or fault == "gone"


@pytest.mark.parametrize("fault", ["different_data", "wrong_path", "wrong_name", "refused", "int_done",
                                   "malformed_state", "chat_changed", "wrong_shape"])
def test_open_cannot_bind_the_wrong_active_document(delivered, fault):
    d, f, path, events = delivered
    saved, original = d.bridge, f.source

    def changed(op, **kw):
        result = saved(op, **kw)
        if op == "open":
            if fault == "different_data":
                f.source = original
            elif fault == "wrong_path":
                f.data["path"] = str(original)
            elif fault == "wrong_name":
                result["name"] = "other"
            elif fault == "int_done":
                result["done"] = 1
            elif fault == "malformed_state":
                f.data = ["invalid"]
            elif fault == "chat_changed":
                d.chat["id"] = "other"
            elif fault == "wrong_shape":
                f.data["variables"] += 1
            else:
                result["done"] = False
        return result

    d.bridge = changed
    submit_clean(d, f, "/clean open")
    assert len(events) == len(f.ran) == 1
    assert not d.key and not d.s.link and not d.s.ds and not d.s.done and d._failed_key
    if fault == "malformed_state":
        f.data = {"name": "copy", "path": path.as_posix(), "cases": 8, "variables": 5}
    d.tick()
    assert not d.s.ds and len(events) == 1


def test_undo_removes_only_the_latest_clean_message_and_cannot_restore_its_predecessor(opened_clean):
    d, f, turns = opened_clean
    d.back = [(list(d.log), d.setup, d.sure, d.why)]
    ask(d, f, "/clean 先核对年龄")
    ask(d, f, "撤回这个标记")
    ask(d, f, "/undo")
    assert len(d.back) == 1 and "撤回这个标记" not in f.text
    assert d._cleaning and not d._cleaning.edits and len(d._cleaning.history) == 1
    ask(d, f, "请问有什么建议")
    assert "撤回这个标记" not in str(turns[-1]) and len(turns[-1]["history"]) == 1
    ask(d, f, "/undo")
    submit_clean(d, f)
    assert len(turns) == 3 and not f.ran


def test_old_instruction_is_not_discarded_at_independent_review(opened_clean, monkeypatch):
    d, f, turns = opened_clean
    ask(d, f, "/clean 保留首轮的原始规则")
    for i in range(7):
        ask(d, f, f"澄清第 {i} 项")
    reviewed = []
    def reject(ctx, provider, instructions, payload):
        reviewed.append(json.loads(payload))
        return "REJECT"
    monkeypatch.setattr(interpretation, "ask", reject)
    submit_clean(d, f)
    assert len(turns) == 8 and len(reviewed) == 1
    assert reviewed[0]["conversation"][0]["user"] == "保留首轮的原始规则"
    assert not f.ran


@pytest.mark.parametrize("interruption", ["correction", "failure", "view"])
def test_interruption_keeps_user_limits_but_never_an_approval(opened_clean, monkeypatch, interruption):
    d, f, turns = opened_clean
    provider = interpretation.ask
    ask(d, f, "/clean 仅核对 age")
    expected = ["仅核对 age"]
    escaped = []
    monkeypatch.setattr(d, "answer", lambda q, **kw: escaped.append(q))

    def interrupt(ctx, house, instructions, payload, *, proposal=None):
        if interruption == "failure":
            raise ai.AIError("unavailable")
        assert not proposal.call("preview_clean", dict(request_id=proposal.request_id, mode="clarify",
                                 message="哪个字段？", evidence=[], actions=[]))[1]
        f.text += "先看编码说明\n"

    if interruption == "view":
        ask(d, f, "/view plain")
    else:
        monkeypatch.setattr(interpretation, "ask", interrupt)
        ask(d, f, "不要修改任何值")
        expected.append("不要修改任何值")
    assert d._cleaning and not d._cleaning.edits and not f.ran
    monkeypatch.setattr(interpretation, "ask", provider)
    if interruption == "correction":
        d.tick()
    else:
        ask(d, f, "先看编码说明")
    assert not escaped and turns[-1]["message"] == "先看编码说明"
    assert [item["user"] for item in turns[-1]["history"]] == expected
    assert "哪个字段" not in str(turns[-1]) and not f.ran


def test_reverse_copy_cannot_gain_unapproved_missing_declarations(sav19, tmp_path):
    ds = load("test.sav", sav19.read_bytes())
    edits = clean_copy.compile_edits(ds, [REVERSE], {"score"})
    target = tmp_path / "bad-reverse.sav"
    pyreadstat.write_sav(clean_copy.expected(ds, edits), target, missing_ranges={"item": [-99], "score_rev": [5]})
    with pytest.raises(DataError):
        clean_copy.verify(ds, edits, target)
