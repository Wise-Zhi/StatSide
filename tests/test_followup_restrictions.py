"""A fresh population in a follow-up must survive a rejected tool call."""

import pytest

from conftest import opened
from statside import cohorts, scope, scope_review
from statside.data import DataError
from test_desk import ask, my_files  # noqa: F401
from test_pooled_guard import blocked_access, survey_window  # noqa: F401
from typed_fixture import typed  # noqa: F401


pytestmark = pytest.mark.usefixtures("preserve_ui_language")
T = {"method": "ttest", "group": "gender", "targets": ["S1"]}
A = {"method": "anova", "group": "grade", "targets": ["S1", "S2"]}
COMPARE = "比较男女的焦虑总分，做独立样本 t 检验。"
ANOVA = "用单因素方差分析比较不同年级的焦虑和社会支持总分。"
AFTER_FULL = "刚才是全样本，现在想知道大一的结果。" + COMPARE
ENGLISH = "Compare anxiety by gender with an independent samples t-test."


@pytest.fixture(scope="module")
def metadata():
    _, profile, setup = opened(".sav")
    return profile, setup


@pytest.mark.parametrize("question", [
    AFTER_FULL, "那女生的结果呢？", "那男生的呢？", "大二的结果怎么样？", "大一新生呢？",
    "上次看了全体。大一的呢？" + COMPARE, "刚才是全样本，那大一呢？",
    "刚才是全样本，这次想知道大二的结果，" + COMPARE,
    "之前是全体，现在想看大三学生的结果" + COMPARE,
    COMPARE + "刚才是全体，这次换大一。", "现在改看女生的结果，" + ANOVA,
    "刚才是全样本，现在按年级分别出结果。" + COMPARE,
    "上次结果是全体的，现在只要大一和大二的结果。" + COMPARE,
    "先前用所有人，这次只想看寄宿生的结果。" + COMPARE,
    "那寄宿生呢？", "那20岁的学生呢？", "上一份是全样本，想看大一女生的结果。",
    "那去掉大四的结果呢？", "上次看全体，今天不要大四的学生。" + COMPARE,
    "大四除外呢？", "现在不包括寄宿生，" + COMPARE,
    "What about the women's results?", "And the results for women?", "How about female students?",
    "What about first-year students' results?", "Freshmen instead?", "And freshmen's results?",
    "The previous results used the full sample. Now I want the freshmen's results. " + ENGLISH,
    "Earlier we used everyone. What about first-year students? " + ENGLISH,
    "Last time it was the whole sample, now show results for the women. " + ANOVA,
    "Previously we used the full sample. Results by grade this time. " + ENGLISH,
    "What about boarding students?", "This time leave out the boarding students. " + ENGLISH,
    "How about without freshmen?", "Everyone except the seniors this time. " + ENGLISH,
    "刚才是全样本，now show the results for freshmen. " + COMPARE,
    "Previously we used the full sample. 那女生的结果呢？" + ANOVA,
    "给我大一的结果。", "麻烦再给我看看大三的结果。", "现在我只想看女生这组的结果。",
    "刚才是全样本但我想知道大一的结果。" + COMPARE,
    "刚才针对全样本做了分析，这次想单独了解大一学生的情况。" + COMPARE,
    "先前是所有人。现在我想看女生的统计结果。" + ANOVA,
    "刚才的结果我看到了，接下来给我大二的结果。" + COMPARE,
    "之前是全体，我想看看大一和大二的结果。", "给我按年级分别出的结果。" + COMPARE,
    "请把大一学生排除在外。", "改成不带大四的结果。", "大四先不算呢？",
    "What about first-years?", "Could I see the first-year results?", "Show me the women's results.",
    "Now I'd like to see results for female students.", "Can we leave the seniors out this time?",
    "Let's exclude the first-years. " + ENGLISH, "Don't include the seniors this time. " + ENGLISH,
    "The earlier analysis used everyone but I want the freshmen's results. " + ENGLISH,
    "This time, just the women please.", "What about the men this time?", "Women?", "那大一？",
    "现在按年级分别看男女差异。", "那去掉寄宿生以后呢？",
    "刚才是全体，能不能给我大一的结果？" + COMPARE, "这次看看大三的吧。" + COMPARE,
    "上次是全样本，我想再看看大一的结果。" + COMPARE, "那就女生吧。", "大一的分析呢？",
    "请单独给我女生的结果。", "如果只有男生呢？", "给我大一的结果。刚才是全样本。",
    "What about the female subgroup?", "How about the first year cohort?", "How about just women?",
    "Could you show me the female results?", "Show me the boarders’ results. " + ENGLISH,
    "Exclude boarders and rerun. " + ENGLISH, "Without boarders? " + ENGLISH,
    "All but first years. " + ENGLISH, "What about students from the first year?",
    "上次结果看过了，给我大一的结果。" + COMPARE, "刚才的结果没问题。我想看看女生的结果。",
    "上次的分析没问题，我想看大一的结果。", "上次结果没问题。大一呢？",
    "I have seen the previous results. Show me the women’s results.",
    "I have seen the previous results. Show me results for freshmen. " + ENGLISH,
    "Give me the women’s results. The previous analysis was OK.",
    "Last 50 participants, now use the full sample. " + ENGLISH,
])
def test_no_ordinary_retry_for_a_new_population(metadata, question):
    assert scope.issue(question, *metadata), question


@pytest.mark.parametrize("question", [
    COMPARE, ANOVA, "那全样本的结果呢？", "全体的呢？", "这次用全部样本，" + COMPARE,
    "刚才是全样本，现在想知道男女的焦虑总分有无差异。" + COMPARE,
    "刚才只看女生，现在用全样本。" + ANOVA,
    "上次只看大一，这次改成全样本，" + COMPARE,
    "刚才的结果里，女生的平均分是多少？", "上次分析中大一有多少人？",
    "解释刚才的男女差异。", "刚才按年级分别计算的结果是多少？",
    "那女生减男生的结果呢？", "那男女的焦虑差异呢？", "这次不分男女，用全样本做回归。",
    "What about the full sample?", "Show the overall results for everyone.",
    "Previously we used only women. Now use the full sample. " + ANOVA,
    "Last time we used freshmen, now use all participants. " + ENGLISH,
    "What were the results for women in the previous analysis?",
    "How many women were in the last analysis?", "What about women versus men?",
    "Now compare men and women in the full sample.", "What about gender as a predictor?",
    "Only include anxiety and support in the regression.", "Exclude gender from the predictors.",
    "Change the title to 'Results for women'", "把标题改成女生的结果",
    "上次只算了女生，这次看全体学生。", "之前是不含大四的结果，现在用全部样本。",
    "上次是大一的结果，改成所有人一起。" + COMPARE,
    "我想知道女生和男生的结果有无差异。", "请给我女生减男生的结果。",
    "Which group had the higher mean, women or men?", "Now show the results for men and women combined.",
    "Use the full sample. Don't exclude the women.", "这次不要排除女生，用全样本。",
    "Use all students, not just the women.", "这次不要只看女生，用全样本做回归。",
    "Last time only freshmen, use everyone now. " + ENGLISH,
    "What were the women’s results from the previous analysis?",
])
def test_current_full_sample_reviews_and_comparisons_remain_available(metadata, question):
    assert scope.issue(question, *metadata) == ""
    assert cohorts.parse(question, *metadata) == (None, question)


@pytest.mark.parametrize("question,field,label", [
    (AFTER_FULL, "grade", "大一"),
    ("刚才是全样本，现在想知道女生的结果。" + ANOVA, "gender", "女"),
    ("The previous results used all participants. Now show results for freshmen. " + ENGLISH, "grade", "大一"),
])
def test_complete_request_can_offer_only_the_new_scope(metadata, question, field, label):
    sample = scope_review.match(question, *metadata)
    assert sample and (sample["mode"], sample["field"], sample["levels"]) == ("include", field, [label])
    assert sample["method"] == ("ttest" if field == "grade" else "anova")


def test_followup_uses_dictionary_levels_without_guessing(metadata):
    profile, setup = metadata
    profile = dict(profile, variables=[*profile["variables"], {
        "name": "campus", "label": "校区", "role": "demographic", "kind": "numeric",
        "levels": [1, 2], "unique": 2, "value_labels": {"1": "Maple", "2": "Oak"},
    }])
    for question in ("What about Maple's results?", "那 Oak 的结果呢？", "Now Maple instead. " + ENGLISH):
        assert scope.issue(question, profile, setup)
    assert not scope.issue("What about the Oakland scale?", profile, setup)


@pytest.mark.parametrize("question", [
    "刚才是全体，现在想看大一女生的结果。" + COMPARE,
    "那寄宿生的结果呢？只看大一，" + COMPARE,
    "现在想看看大一的结果，还要排除寄宿生。" + COMPARE,
    "Now show the freshmen's results. Leave out the boarding students. " + ENGLISH,
    "这次不带大四的学生，只纳入大一。" + COMPARE,
    "This time leave the seniors out. Show the freshmen’s results. " + ENGLISH,
])
def test_unresolved_conditions_cannot_leave_a_partial_offer(metadata, question):
    assert scope.issue(question, *metadata)
    assert scope_review.match(question, *metadata) is None


@pytest.fixture(params=[(COMPARE, T, AFTER_FULL), (ANOVA, A, "那女生的结果呢？")], ids=["grade", "gender"])
def previous_run(survey_window, request):
    h = survey_window
    first, step, question = request.param
    h.f.outputs = ["sav_" + step["method"]] * 2
    offer = h.propose(first, {"mode": "all", "steps": [step]})
    assert not h.f.ran and not h.d.s.done
    h.confirm(offer, allow=True)
    assert len(h.f.ran) == len(h.d.s.done) == 1 and not h.d.s.analysis_hold
    record, = h.d.s.done.values()
    assert record["question"] == first and record["steps"] == [step]
    result, = record["result"]["steps"]
    if step == T:
        assert "t(321) = −1.43" in result["lines"][0] and "第一行" in result["notes"][0]
    else:
        assert "F(3, 319) = 0.75" in result["lines"][0] and "F(3, 322) = 1.28" in result["lines"][1]
    assert not h.d.s.review_issue(record)
    h.f.during = lambda: pytest.fail("A rejected follow-up reached the execution adapter")
    return h, step, question, record


def assert_previous_result_blocked(h, record):
    d, f = h.d, h.f
    assert len(f.ran) == len(d.s.done) == 1 and len(f.outputs) == 1
    previous, = d.s.done.values()
    assert previous["record_ref"] == record["record_ref"]
    assert d.chat["plans"] == [[record["question"], record["steps"]]]
    assert d.s.analysis_hold and not d.s.plans and not d.mine()
    assert not d._scope_offer and not d.agreed and not d.asked and not d.pending
    with pytest.raises(DataError):
        d.s.report({"setup": d.setup})
    ask(d, f, "/check")
    assert "t(321)" not in str(d.log[-1]) and "F(3," not in str(d.log[-1])
    assert record["record_ref"] not in str(d.log[-1])
    denied = blocked_access(h, "写报告", record["record_ref"])
    assert "t(321)" not in denied and "F(3," not in denied
    assert not d.asked and not d.mine()
    assert len(f.ran) == len(d.s.done) == 1 and not d.s.plans


@pytest.mark.parametrize("entry", ["editor", "think"])
@pytest.mark.parametrize("old_caption", [True, False], ids=["rejected-syntax", "unapproved-syntax"])
def test_rejected_syntax_then_unrestricted_typed_retry_cannot_publish(previous_run, entry, old_caption):
    h, step, question, record = previous_run
    calls = []

    def retry(channel):
        tools = {tool["name"] for tool in channel.tools}
        if not {"propose_syntax", "propose_analysis"} <= tools or "analyse" in tools:
            pytest.fail("Unexpected Harness tools for a follow-up")
        raw = {"request_id": channel.request_id,
               "steps": [{"method": "syntax", "title": "Custom", "syntax": "FREQUENCIES gender."}]}
        if old_caption:
            # The SDK may not substitute the earlier full-sample question for this turn.
            raw["question"] = record["question"]
        calls.append(channel.call("propose_syntax", raw))
        calls.append(channel.call("propose_analysis", {"request_id": channel.request_id,
                                                        "mode": "all", "steps": [step]}))
        return "Stopped."

    h.turn(question, retry, entry=entry)
    (syntax, rejected), (again, bad) = calls
    if old_caption:
        assert rejected and syntax.get("error")
    else:
        assert not rejected and syntax["waiting"] and syntax["executed"] is False
    assert bad and again.get("error")
    channel = h.d.brain.live.channel
    assert channel.failed and not channel.pending and not channel.review
    assert not channel.box.results and not channel.box.retry_template and not channel.box.wants
    assert h.turns[0][1] != h.turns[1][1] and len(h.reviews) == 1
    assert_previous_result_blocked(h, record)


def test_confirming_an_unrestricted_followup_cannot_override_the_reviewer(previous_run):
    h, step, question, record = previous_run
    offer = h.propose(question, {"mode": "all", "steps": [step]})
    assert offer.sample == {"mode": "all", "batch": [step]}
    assert len(h.f.ran) == len(h.reviews) == 1
    h.confirm(offer, allow=False)
    first, followup = h.reviews
    assert first["user_message"] == record["question"] and followup["user_message"] == question
    assert first["proposal"] == followup["proposal"] == offer.sample
    assert first["review_id"] != followup["review_id"]
    assert_previous_result_blocked(h, record)
    ask(h.d, h.f, "确认范围")
    assert len(h.reviews) == 2 and len(h.f.ran) == 1 and h.d.s.analysis_hold


def test_current_full_sample_is_an_explicit_change(sav):
    session, *_ = sav
    session.hold_analysis(sample=True)
    for q in ("Use everyone.", "Use everybody.", "Last time only women, use everyone now."):
        assert not session.sample_issue(q)
    for q in ("Do not use everyone.", "Exclude everybody.", "Previously we used everyone. Repeat.",
              "Previously we used the full sample. Repeat.", "上次用全样本。再算一次。"):
        assert session.sample_issue(q)
