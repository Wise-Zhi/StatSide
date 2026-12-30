"""Answer publication with the desktop's actual planning and confirmation flow."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from statside import answers, inference, interpretation  # noqa: F401  Preload SciPy before isolation.
from statside.interpretation import ask as isolated_ask
from test_desk import ask, my_files  # noqa: F401
from test_desktop_harness_integrity import BATCH, FULL, confirmed, desktop  # noqa: F401
from typed_fixture import typed  # noqa: F401


def run_correlation(h):
    h.propose(FULL, "propose_analysis", BATCH)
    h.review = lambda r: r["review_id"]
    h.f.outputs = ["sav_correlation"]
    ask(h.d, h.f, "确认范围")
    assert len(h.f.ran) == len(h.d.s.done) == 1
    return next(iter(h.d.s.done.values()))


def confirm_age_code(h, monkeypatch, send):
    """Match the recorded OMS input by obtaining a separate missing-code approval."""
    import pyreadstat
    import test_desk
    d, f = h.d, h.f
    q = "将 age 的 999 设为缺失，其他字段不变。"
    rules = [{"variable": "age", "value": 999}]
    assert not d.setup["missing"] and not f.ran
    send(q, "set_scales", {"scales": [], "missing": rules, "evidence": q})
    assert d._score_offer and not d.setup["missing"] and not f.ran
    ask(d, f, "确认计分")
    assert d.setup["missing"] == rules and d.sure and not f.ran
    # Persist only the dictionary change made by the submitted SPSS command.
    def snapshot():
        if "MISSING VALUES age (999)." in f.ran[-1]:
            frame, meta = pyreadstat.read_sav(str(test_desk.SAV), user_missing=True)
            data = d.file.parent / "after.sav"
            pyreadstat.write_sav(frame, str(data), column_labels=meta.column_names_to_labels,
                                 variable_value_labels=meta.variable_value_labels, missing_ranges={"age": [999]})
            monkeypatch.setattr(test_desk, "SAV", data)
    monkeypatch.setattr(f, "during", snapshot)


def verdict(request, kind, *citations):
    return json.dumps({"review_id": request["review_id"], "kind": kind, "citations": list(citations)})


def cite(record, step=1, line=1):
    return {"record_ref": record["record_ref"], "step": step, "line": line}


def read_step(record, i=0, *, seal=None):
    """Use the live SDK tool channel. Only the stale-receipt case mutates its output."""
    def read(client):
        box = client.box
        ref = record["record_ref"]
        catalog, bad = client.channel.call("list_results", {})
        assert not bad and ref in {row["record_ref"] for row in catalog["records"]}, catalog
        assert (ref, i, record["_record_id"]) not in box.seen_results
        evidence, bad = client.channel.call("read_result", {"record_ref": ref, "step": i + 1})
        assert not bad and evidence["record_ref"] == ref, evidence
        step, = evidence["steps"]
        assert step["step"] == i + 1 and json.loads(box.facts[-1]) == evidence
        assert (ref, i, record["_record_id"]) in box.seen_results
        if step["viewer_only"]:
            assert "statements" not in step and "table" not in step
        else:
            assert step["statements"] == record["result"]["steps"][i]["lines"]
        if seal is not None:
            box.seen_results.remove((ref, i, record["_record_id"]))
            box.seen_results.add((ref, i, seal))
        return step
    return read


def isolated_reviewer(d, monkeypatch, decide):
    """Keep the real interpretation.ask, tool-free _Turn, cancellation and Agent.ask."""
    def harness(house, instructions, root, relay, receiver=None):
        assert d.listening is None and house == d.brain.live.house
        assert instructions == answers.REVIEW and receiver is None
        assert root.is_dir()
        def start(sid):
            assert sid and sid != d.chat["session"]
            def run(payload):
                assert isinstance(d.listening, interpretation._Turn)
                assert not hasattr(d.listening, "channel") and not hasattr(d.listening, "box")
                data = json.loads(payload)
                assert data["purpose"] == "answer"
                assert data["review_id"] != d.brain.live.channel.request_id
                return SimpleNamespace(finish_reason="completed", events=[], final_response=decide(data))
            return SimpleNamespace(run=run)
        return SimpleNamespace(client=Mock(), start_session=start, close=Mock())
    monkeypatch.setattr(interpretation, "_harness", harness)
    monkeypatch.setattr(interpretation, "ask", isolated_ask)


def reply(h, monkeypatch, question, draft, review, *, actions=(), chunks=(), before=None, after=None):
    """Keep the real Agent.ask, PlanningChannel, Desk and SPSS bridge guards."""
    d, f = h.d, h.f
    with monkeypatch.context() as starting:
        starting.setattr(d, "stage", lambda *_: None)
        client = d.brain(d)
    prompts, reviews, screens = [], [], []

    def run(text):
        prompts.append(text)
        for chunk in chunks:
            d.hearing(chunk)
            screens.append(f.text)
        if before:
            before(client)
        for name, params in actions:
            if name.startswith("propose_"):
                params = {"request_id": client.channel.request_id, **params}
            result, bad = client.channel.call(name, params)
            assert not bad, result
        if after:
            after(client)
        return SimpleNamespace(finish_reason="completed", events=[], final_response=draft)

    def reviewer(data):
        assert data["question"] == question
        reviews.append(data)
        return review(data)

    session = SimpleNamespace(run=run)
    monkeypatch.setattr(client.h, "start_session", lambda sid: session)
    monkeypatch.setattr(client.h, "resume_session", lambda sid: session)
    for live in client.live.values():
        monkeypatch.setattr(live, "run", run)
    isolated_reviewer(d, monkeypatch, reviewer)
    ask(d, f, question)
    assert len(prompts) == 1
    return "\n".join(d.log[-1][1]), reviews, screens


def complete(h, monkeypatch, question, steps, output, draft="", *, after=None):
    """Review a real desktop proposal and replay the matching OMS exactly once."""
    d, f = h.d, h.f
    before = len(f.ran)
    action = "propose_analysis", {"mode": "all", "steps": steps}
    with monkeypatch.context() as mp:
        _, reviews, _ = reply(h, mp, question, draft, lambda _: pytest.fail("proposal prose was reviewed"),
                              actions=[action], chunks=[draft + " More."], after=after)
        assert not reviews and d._scope_offer and len(f.ran) == before
        def permit(owner, house, instructions, payload):
            request = json.loads(payload)
            assert request["user_message"] == question and owner is d
            return request["review_id"]
        mp.setattr(interpretation, "ask", permit)
        f.outputs = [output]
        ask(d, f, "确认范围")
    assert len(f.ran) == before + 1 and d.log[-1][0] == "StatSide"
    assert not d.s.analysis_hold and d._recent_result(), d.log[-1]
    return "\n".join(d.log[-1][1])


@pytest.mark.parametrize("draft", [
    "r(321) = .34，p < .001。", "r(321) = .001，p = .34。",
    "r(321) = −.38，p < .001。", "用了 321 人。", "这证明提高社会支持就能降低焦虑。",
])
def test_rejected_statistics_never_reach_the_screen_or_chat(confirmed, monkeypatch, draft):
    h = confirmed
    record = run_correlation(h)
    text, reviews, screens = reply(h, monkeypatch, "解释刚才的分析", draft,
                                   lambda r: verdict(r, "reject"), chunks=[draft + "下一句。"], after=read_step(record))
    assert len(reviews) == 1 and reviews[0]["draft"] == draft
    assert draft not in text and all(draft not in x for x in screens)
    assert h.d.log[-1][0] == "StatSide" and h.d.s.analysis_hold
    assert len(h.f.ran) == 1 and record in h.d.s.done.values()


def test_record_lines_come_from_the_sealed_record_even_if_draft_is_wrong(confirmed, monkeypatch):
    h = confirmed
    record = run_correlation(h)
    line = record["result"]["steps"][0]["lines"][0]
    draft = "r(321) = .001，p = .34。"
    text, reviews, _ = reply(h, monkeypatch, "原表怎么写的？", draft,
                             lambda r: verdict(r, "quote", cite(record)), after=read_step(record))
    assert len(reviews) == 1 and record["record_ref"] in text
    assert line in text and draft not in text and "−.34" in text
    assert h.d.log[-1][0] == "StatSide" and len(h.f.ran) == 1


def test_previous_result_is_not_a_receipt_for_a_different_pair(confirmed, monkeypatch):
    h = confirmed
    record = run_correlation(h)
    draft = "已计算年龄与焦虑的相关，r(321) = −.34，p < .001。"
    text, reviews, _ = reply(h, monkeypatch, "改算年龄和焦虑", draft, lambda r: verdict(r, "reject"),
                             after=read_step(record))
    assert len(reviews) == 1 and reviews[0]["records"][0]["request"] == FULL
    assert "年龄" not in text and "−.34" not in text
    assert h.d.s.analysis_hold and len(h.f.ran) == 1 and record in h.d.s.done.values()


@pytest.mark.parametrize("draft", ["已全部分析完毕。", "p = 7。", "相关系数为 0。", "已保存结果。"])
def test_no_execution_no_receipt(confirmed, monkeypatch, draft):
    h = confirmed
    text, reviews, screens = reply(h, monkeypatch, "请帮我分析", draft, lambda r: verdict(r, "reject"),
                                   chunks=[draft + "继续。"])
    assert len(reviews) == 1 and reviews[0]["records"] == []
    assert draft not in text and all(draft not in x for x in screens)
    assert h.d.log[-1][0] == "StatSide" and not h.f.ran and not h.d.s.done


def test_teaching_preserves_arithmetic_and_code_exactly(confirmed, monkeypatch):
    draft = "若以 0.05 为阈值，应先说明理由。\n  x*y + x**2 = z # 注释\n`a*b`"
    h = confirmed
    text, reviews, screens = reply(h, monkeypatch, "教我运算符和显著性水平", draft,
                                   lambda r: verdict(r, "teaching"), chunks=[draft])
    assert len(reviews) == 1 and draft in text
    assert "x*y" not in screens[0] and h.d.log[-1][0] == "AI"
    assert not h.f.ran and not h.d.s.done


def test_only_active_read_can_support_explanation_across_warm_turns(confirmed, monkeypatch):
    h = confirmed
    record = run_correlation(h)
    prose = "社会支持和焦虑呈负相关，无法据此判断因果。"
    def approve(r):
        return verdict(r, "explain", cite(record))
    text, reviews, _ = reply(h, monkeypatch, "解释相关", prose, approve, after=read_step(record))
    assert text == prose and h.d.log[-1][0] == "AI"
    assert reviews[0]["records"][0]["steps"][0]["step"] == 1
    assert h.d.log[-2][0] == "StatSide" and record["record_ref"] in "\n".join(h.d.log[-2][1])
    assert "引用" in "\n".join(h.d.log[-2][1])
    def just_text(client):
        client.box.facts.append(json.dumps(record["result"]["steps"][0]["lines"]))
    text, reviews, _ = reply(h, monkeypatch, "帮我另算年龄", prose, approve, after=just_text)
    assert reviews[0]["records"] == []
    assert prose not in text and h.d.log[-1][0] == "StatSide" and len(h.f.ran) == 1


def test_unread_record_is_not_a_fallback_for_a_read_record(confirmed, monkeypatch):
    h = confirmed
    first = run_correlation(h)
    from test_untrusted_turns import T, T_QUESTION
    complete(h, monkeypatch, T_QUESTION, [T], "sav_ttest")
    other = h.d._recent_result()
    assert first is not other
    text, reviews, _ = reply(h, monkeypatch, "解释之前的相关", "两组没有差异。",
                             lambda r: verdict(r, "quote", cite(other)), after=read_step(first))
    assert [e["record_ref"] for e in reviews[0]["records"]] == [first["record_ref"]]
    assert "t(321)" not in text and "两组" not in text and len(h.f.ran) == 2


def test_new_proposal_suppresses_even_a_previously_read_result(confirmed, monkeypatch):
    h = confirmed
    record = run_correlation(h)
    from test_untrusted_turns import T, T_QUESTION
    text, reviews, _ = reply(h, monkeypatch, T_QUESTION, "已算完，r = −.34。", lambda _: pytest.fail("unexpected"),
                             actions=[("propose_analysis", {"mode": "all", "steps": [T]})], before=read_step(record))
    assert not reviews and h.d._scope_offer and h.d.s.analysis_hold
    assert "−.34" not in text and "已算完" not in text and len(h.f.ran) == 1
    text, reviews, _ = reply(h, monkeypatch, "刚才的差异如何？", "原来的相关。",
                             lambda r: verdict(r, "quote", cite(record)))
    assert reviews[0]["records"] == [] and "−.34" not in text and len(h.f.ran) == 1


def test_stale_read_seal_never_reaches_the_reviewer(confirmed, monkeypatch):
    h = confirmed
    record = run_correlation(h)
    text, reviews, _ = reply(h, monkeypatch, "解释旧记录", "旧结论。", lambda r: verdict(r, "quote", cite(record)),
                             after=read_step(record, seal=b"stale"))
    assert not reviews and "−.34" not in text and h.d.s.analysis_hold


def test_a_real_custom_table_does_not_relax_the_next_ordinary_review(confirmed, monkeypatch):
    from statside import free
    from test_free import spss_says, step
    h = confirmed
    d, f = h.d, h.f
    monkeypatch.setattr(free, "_apa", lambda: None)
    d.bridge = spss_says(f)
    with monkeypatch.context() as mp:
        reply(h, mp, "做因子分析", "", lambda _: pytest.fail("premature review"),
              actions=[("propose_syntax", {"steps": [step()]})])
        assert d.asked and not f.hidden
        def permit(owner, house, instructions, payload):
            request = json.loads(payload)
            assert request.get("purpose") != "answer" and owner is d
            return request["review_id"]
        mp.setattr(interpretation, "ask", permit)
        def silent(text):
            return SimpleNamespace(finish_reason="completed", events=[], final_response="")
        client = d.brain.live
        for live in client.live.values():
            mp.setattr(live, "run", silent)
        mp.setattr(client.h, "start_session", lambda sid: SimpleNamespace(run=silent))
        ask(d, f, "同意")
    assert f.hidden == [True, False] and d.chat["tables"] and d._recent_result(), d.log[-1]
    previous = d._recent_result()
    assert previous["result"]["steps"][0]["tables"]
    complete(h, monkeypatch, FULL, BATCH["steps"], "sav_correlation")
    record = d._recent_result()
    assert record is not previous and d.chat["tables"]
    draft = "这证明了焦虑由社会支持引起。"
    text, reviews, _ = reply(h, monkeypatch, "能确定原因吗", draft, lambda r: verdict(r, "reject"),
                             chunks=[draft], after=read_step(record))
    assert [e["record_ref"] for e in reviews[0]["records"]] == [record["record_ref"]]
    assert draft not in text and d.s.analysis_hold and len(f.ran) == 1


def test_viewer_only_custom_rows_stay_out_of_plan_and_answer_review(typed, monkeypatch):
    from statside import free
    from test_free import spss_says, step
    h = typed
    d, f = h.d, h.f
    monkeypatch.setattr(free, "_apa", lambda: None)
    d.bridge = spss_says(f)
    item = {"question": "因子分析", "steps": [step()], "why": "检查结构"}
    result, bad = h.send("请给出因子分析方案", "propose_plan", {"items": [item]})
    assert not bad and d.agreed and not f.hidden, result
    ask(d, f, "1")
    assert d.asked and not f.hidden
    h.allow = True
    ask(d, f, "同意")
    record, = d.s.done.values()
    assert f.hidden == [True, False] and record["result"]["steps"][0]["tables"]
    assert not d.s.analysis_hold and h.answer_reviews
    text, reviews, _ = reply(h, monkeypatch, "解释原表", "原表给出的结论。",
                             lambda r: verdict(r, "quote", cite(record)), after=read_step(record))
    for data in (h.answer_reviews[0], reviews[0]):
        source, = data["records"][0]["steps"]
        assert source["viewer_only"] and source["lines"] == []
        assert not {"notes", "table", "tables", "texts", "syntax", "statements"} & source.keys()
    assert d.s.analysis_hold and "原表给出的结论" not in text and "引用记录" not in text


@pytest.mark.parametrize("kind", ["answer", "explain"])
def test_an_approved_numeric_claim_still_cannot_become_prose(confirmed, monkeypatch, kind):
    h = confirmed
    record = run_correlation(h)
    citations = [cite(record)] if kind == "explain" else []
    draft = "r = .001，p = .34。"
    text, _, _ = reply(h, monkeypatch, "请解释相关", draft, lambda r: verdict(r, kind, *citations),
                       after=read_step(record))
    assert draft not in text and h.d.s.analysis_hold and h.d.log[-1][0] == "StatSide"


def test_dictionary_reply_requires_active_inspection(confirmed, monkeypatch):
    h = confirmed
    draft = "变量名是 Q3。"
    text, reviews, _ = reply(h, monkeypatch, "第3题的变量名是什么？", draft, lambda r: verdict(r, "dictionary"),
                             actions=[("inspect_variables", {"fields": ["Q3"]})])
    assert reviews[0]["inspections"] and draft in text and "数据字典" in text
    text, reviews, _ = reply(h, monkeypatch, "再看一次", draft, lambda r: verdict(r, "dictionary"))
    assert not reviews[0]["inspections"] and draft not in text


def test_dictionary_evidence_must_remain_identical_during_review(confirmed, monkeypatch):
    h = confirmed
    def changed(request):
        assert request["inspections"]
        h.d._turn_box.inspections[0]["fields"][0]["nonmissing_n"] = 1
        return verdict(request, "dictionary")
    draft = "变量名是 Q3。"
    text, _, _ = reply(h, monkeypatch, "第3题的变量名是什么？", draft, changed,
                       actions=[("inspect_variables", {"fields": ["Q3"]})])
    assert draft not in text and h.d.s.analysis_hold and not h.f.ran


@pytest.mark.parametrize("fault", ["seal", "line", "read", "cancel", "index", "duplicate", "replay", "prompt"])
def test_bad_or_outdated_review_cannot_publish(confirmed, monkeypatch, fault):
    h = confirmed
    record = run_correlation(h)
    def verify(r):
        if fault == "seal":
            record["_record_id"] = b"changed during review"
        if fault == "line":
            record["result"]["steps"][0]["lines"][0] = "altered"
        if fault == "read":
            h.d._turn_box.seen_results.clear()
        if fault == "cancel":
            h.d._turn_box.off = True
        if fault == "replay":
            r["review_id"] = "earlier-id"
        if fault == "prompt":
            h.d._turn_box.q = "changed"
        if fault == "duplicate":
            return verdict(r, "quote", cite(record)).replace('"kind":', '"kind":"reject", "kind":')
        return verdict(r, "quote", cite(record, step=True if fault == "index" else 1))
    text, _, _ = reply(h, monkeypatch, "引用原结果", "旧结论。", verify, after=read_step(record))
    assert "−.34" not in text and "旧结论" not in text and h.d.s.analysis_hold
