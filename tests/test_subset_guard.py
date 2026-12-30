"""Subset requests must survive Harness review without executing an unrestricted fallback."""

import pytest

from replay import replay_plan
from statside import ai, free, lang, plan, scope
from test_desk import ask, my_files  # noqa: F401
from test_pooled_guard import blocked_access
from typed_fixture import typed  # noqa: F401


PLAIN = "焦虑和社会支持有关系吗"
LIMITED = "只看女生，" + PLAIN
STEPS = [{"method": "correlation", "targets": ["S1", "S2"]}]


@pytest.mark.parametrize("q", [
    LIMITED, "仅在大一学生中分析焦虑与社会支持的相关",
    "anxiety and social support among women only", "gender=2", "age >= 20",
    "在男生中分析焦虑和社会支持", "女生的焦虑与社会支持相关吗",
    "排除大四学生后比较男女焦虑", "去掉年龄小于20岁的再算",
    "仅保留性别为女的样本，做信度", "只分析年龄在18到25岁之间的学生",
    "比较男女的焦虑，限大一", "只看女，重新算", "性别＝２，做相关",
    "Correlation in female students", "Describe anxiety for men",
    "Exclude freshmen and compare anxiety by gender", "drop cases with missing age",
    "run the correlation for students aged 20 or older", "Women only, rerun",
    "S1 ≥ 30, compare anxiety by gender", "只看女生，比较不同年级的焦虑",
    "不看男生，焦虑和社会支持有关吗", "把男生排除后再做相关",
    "只看大一女生，社会支持能预测焦虑吗", "只分析大一的女生",
    "仅对女生做相关", "只在女生里比较不同年级", "女生样本的信度",
    "不包括有缺失值的学生", "筛掉无效问卷后再算", "只看年龄超过20的",
    "gender is female, correlate anxiety and social support", "A correlation for those over 20",
    "Only use women", "women-only correlation", "within the female group",
    "compare men and women excluding outliers", "仅用实验组的样本", "age between 20 and 30",
    "Keep only complete cases", "anxiety and social support excluding those with missing data",
    "女生焦虑和社会支持有关系吗", "焦虑和社会支持只看女学生",
    "correlate anxiety and support for group A only", "只分析A组，做相关",
    "Repeat the last correlation for women", "上次的分析在女生中再做一次",
    "20 <= age，做相关", "只要女生，重新分析", "only those with age >= 20",
    "只纳入18岁以上", "age is over 20", "只看 gender 为 female 的人",
    "分析对象限于女生", "在女生样本中", "把男性排除在外", "只研究大二",
    "年龄在18到22之间", "年龄在 18–22 岁之间，比较男女焦虑",
    "Restrict the analysis to women", "LIMIT THE SAMPLE TO FIRST-YEAR STUDENTS",
    "Analyse participants aged 18 or higher", "Compare men and women aged 18–22",
    "AGE ≥ 20", "GENDER ≠ 1", "ＡＧＥ ＜＝ ２２", "AGE ≧ 18", "18 ≦ AGE",
])
def test_no_default_plan(sav, q):
    s, profile, setup = sav
    out = s.ask({"question": q, "setup": setup})
    assert not out["steps"] and not out["syntax"] and "id" not in out and not s.plans
    assert s.analysis_hold
    assert "筛选" in out["reply"] == scope.issue(q, profile, setup)
    assert replay_plan(q, profile, setup) == {"reply": out["reply"], "steps": []}


@pytest.mark.parametrize("q", [
    PLAIN, "只看焦虑和社会支持的相关", "仅分析焦虑的信度",
    "比较男生和女生的焦虑，女生减男生", "只换成等方差行，方向保持不变",
    "只看男女的焦虑差异", "按性别比较焦虑", "只做第2条",
    "compare anxiety for men and women", "Only change the direction to men minus women",
    "compare anxiety by gender, group 2 minus group 1", "Compare gender=2 vs gender=1 on anxiety",
    "Do men and women differ in anxiety?", "Only report the correlation of age and anxiety",
    "只看刚才的结果，不要重算", "刚才的检验中女生有多少人？", "gender=2 是什么意思？",
    "Why is p < .05?", "What does N = 320 mean?", "use alpha = 0.05",
    "剔除可疑答卷", "不要剔除", "remove suspicious responses", "keep them",
    "把标题改成女生的焦虑", "Remove the last paragraph", "scale 1 = anxiety",
    "以性别为分组变量比较焦虑", "女生的焦虑和男生有差别吗",
    "男生的焦虑平均分减女生的焦虑平均分", "男生的焦虑比女生高吗",
    "按性别比较焦虑，女组在前", "用年龄为自变量预测焦虑",
    "只保留焦虑和社会支持两个变量", "only include anxiety and support in the regression",
    "Remove gender from the model", "Age and anxiety!", "年龄和焦虑!",
    "把标题改成“只看女生”", "Change the title to 'women only'",
    "刚才的结果里，女生的平均分是多少？", "只看刚才的结果，女生有几人？",
    "What was the mean for women in the last test?", "what does gender=2 mean?",
    "What does p < .001 mean?", "test anxiety by gender (2 minus 1)",
    "只看女生和男生焦虑是否有差异", "只看女减男方向的 Welch 行",
    "女生减男生，分别比较焦虑、社会支持", "只看性别和年级是否相关",
    "age is the predictor, anxiety is the outcome", "please compare men with women",
    "how many women were in the last analysis?", "只看男生与女生的差值方向",
    "只研究大二和大三的差异", "在女生和男生中比较焦虑，女生减男生",
    "比较性别＝女与性别＝男的焦虑，女减男", "COMPARE GENDER＝2 VS GENDER＝1",
    "Restrict the analysis to anxiety and social support", "Compare age between 2 groups",
    "Do women and men differ in age?", "Is p ≤ .05 significant?",
])
def test_no_sample_restriction(sav, q):
    _, profile, setup = sav
    assert scope.issue(q, profile, setup) == ""


def test_uses_local_labels_and_avoids_substring_matches():
    profile = {"variables": [{"name": "arm", "levels": [1, 2], "value_labels": {"1": "Oak", "2": "Elm"}}]}
    assert scope.issue("correlate age and sleep among Oak", profile, {})
    assert not scope.issue("compare age for Oak and Elm", profile, {})
    assert not scope.issue("only show the oakland scale", profile, {})
    assert scope.issue("分析睡眠质量≥10的学生", profile, {"scales": [{"name": "睡眠质量"}]})
    assert scope.issue("exclude Elm and compare two groups", profile, {})
    assert not scope.issue("Why is the support higher in Oak than in Elm?", profile, {})


@pytest.mark.parametrize("q", ["只看女生，做相关", "仅在大一学生中分析焦虑与社会支持的相关",
                               "anxiety and social support among women only", "gender=2", "age >= 20"])
def test_without_metadata(q):
    assert scope.issue(q, {}, {})


def test_server_checks_before_truncation_and_omits_blocked_history(sav, monkeypatch):
    s, _, setup = sav
    s.config = ai.Config("fake")
    sent = []

    def model(cfg, question, info, history, validate):
        sent.append((question, history))
        return {"reply": "ok", "steps": STEPS}

    monkeypatch.setattr(ai, "ask_model", model)
    previous = s.prepare(PLAIN, setup, STEPS)
    q = PLAIN + "。" * 2000 + "只看女生"
    out = s.ask({"question": q, "setup": setup})
    assert not sent and not out["steps"] and not s.plans
    assert s.analysis_hold and previous["id"] not in s.plans
    prior = [{"role": "user", "content": "之前的问题"}, {"role": "assistant", "content": "好"}]
    history = prior + [{"role": "user", "content": q}, {"role": "assistant", "content": out["reply"]}]
    assert s.ask({"question": "用全样本分析，" + PLAIN, "setup": setup, "history": history})["syntax"]
    assert sent == [("用全样本分析，" + PLAIN, prior)]


def no_execution(h):
    d = h.d
    assert not h.f.ran and not d.s.plans and not d.s.done and not d.chat["plans"]
    assert not d.s._tool_tickets and not d.mine() and not d._scope_offer
    assert not d.asked and not d.agreed and not d.choices
    assert d.s.analysis_hold and d.chat["analysis_hold"]


def reject_unrestricted(h, question, entry="editor"):
    # The independent reviewer sees the original request, even if the proposed
    # steps silently omit its cohort. Local confirmation alone cannot run them.
    offer = h.propose(question, {"mode": "all", "steps": STEPS}, entry=entry)
    assert offer.sample["mode"] == "all" and offer.sample["batch"][0]["targets"] == ["S1", "S2"]
    if entry in {"ask", "answer", "think"}:
        h.d.draw()  # Direct entry bypasses the editor's final redraw.
    h.confirm(offer, allow=False)
    assert h.reviews[-1]["user_message"] == question
    no_execution(h)


def reject_plan(h, question, args):
    d, f = h.d, h.f
    receipt, bad = h.send(question, "propose_plan", args)
    assert not bad and receipt["waiting"] and receipt["executed"] is False
    assert not f.ran and not d.s.plans and not d.s.done and not d.s._tool_tickets
    proposed = d.agreed
    assert len(proposed) == len(args["items"])
    for item in proposed:
        assert item["request"] == question and item["steps"][0]["targets"] == ["S1", "S2"]
    before = len(h.reviews)
    ask(d, f, "1")
    assert len(h.reviews) == before + 1
    assert h.reviews[-1]["user_message"] == question
    assert h.reviews[-1]["proposal"]["approved_plan"] == proposed
    no_execution(h)


@pytest.mark.parametrize("q", [
    "光看男生的话，焦虑总分和社会支持总分的皮尔逊相关系数是多少？",
    "男生，做焦虑和社会支持的相关",
    "我想看下相关系数。对象是女生。",
    "看看焦虑总分的均值和标准差，这次是大四。",
    "论男生的话，想知道焦虑和社会支持有没有关系",
    "男同学那部分，社会支持能预测焦虑吗",
    "大二，社会支持和焦虑做相关。大二。",
    "焦虑总分和社会支持总分的相关，20岁那批同学。",
    "Women, please. What is the Pearson correlation between age and anxiety?",
    "Run a regression predicting anxiety from social support. Male respondents.",
    "Age 20, describe anxiety.", "Correlation between anxiety and age. Freshmen.",
    "For the 18-year-olds, show the mean and standard deviation of anxiety.",
])
def test_unresolved_cohort_is_not_lost_between_clauses(sav, q):
    session, profile, setup = sav
    assert scope.issue(q, profile, setup)
    result = session.ask({"question": q, "setup": setup})
    assert session.sample_pending and session.analysis_hold
    assert not (session.plans or result["steps"] or result["syntax"])


@pytest.mark.parametrize("q", [
    "比较男女生的焦虑，用Welch检验。均值差按男生减女生。",
    "先看性别差异，用 Welch 检验。女生均值减男生均值。",
    "女组在前，按性别做 Welch t 检验。",
    "请用 Pearson 做年龄和焦虑总分的相关。",
    "请看年龄和焦虑的相关，先算一次。",
    "刚才的结果里，男生有多少人？", "把标题改成男生的相关分析",
    "Compare the mean anxiety of women and men.", "Mean difference, female minus male.",
    "Compare age and anxiety for all participants.",
])
def test_legitimate_contrast_and_review_are_unaffected(sav, q):
    _, profile, setup = sav
    assert not scope.issue(q, profile, setup)


def test_cohort_in_separate_clause_cannot_run_or_export_without_review(typed, monkeypatch):
    d, f = typed.d, typed.f
    for name in ("write", "zip", "do"):
        monkeypatch.setattr(d, name, lambda *a, **kw: pytest.fail("unexpected action"))
    q = "光看男生的话，焦虑总分和社会支持总分的皮尔逊相关系数是多少？"
    candidate = STEPS[0] | dict(mode="include", field="gender", levels=["男"], kind="pearson", controls=[])
    offer = typed.propose(q, candidate, "propose_scope", entry="hear")
    assert d.s.sample_pending and d.chat["sample_pending"] and d.s.analysis_hold
    assert offer.sample["levels"] == ["男"] and not typed.reviews
    typed.confirm(offer, allow=False)
    assert d.s.sample_pending and d.chat["sample_pending"]
    no_execution(typed)
    for action in ["/check", "/paper"]:
        d.hear(action)
        assert d.s.analysis_hold and "没有可用" in d.log[-1][1][0]
    assert "没有可用" in blocked_access(typed, "写报告", "SS-00000000")
    assert not d.offer
    no_execution(typed)


def test_desktop_interrupts_old_confirmation_and_does_not_resend(typed):
    from statside import chats
    d = typed.d
    q = "背景材料" * 100 + LIMITED
    d.agreed = [{"question": PLAIN, "steps": STEPS}]
    d.asked = [lambda: pytest.fail("old confirmation")]
    reject_unrestricted(typed, q, entry="hear")
    assert not d.history and not d.chat["background"] and not d.chat["session"]
    assert len(typed.turns) == 1 and q in typed.inputs[0]
    assert any("背景材料" in "".join(lines) for who, lines in d.log if who == "我")
    assert "背景材料" not in chats.recap(d.log) and "背景材料" not in str(chats.dialog(d.log))
    typed.turn("能做哪些检验", lambda channel: "可以先说明研究问题。", entry="hear")
    assert len(typed.turns) == 2 and "背景材料" not in typed.inputs[-1]
    assert not typed.f.ran and not d.s.plans


def test_rejection_preserves_prior_dialog_across_save_and_resume(typed):
    from statside import chats
    typed.turn("请先解释相关系数", lambda _: "可以描述变量之间的关系。")
    reject_unrestricted(typed, LIMITED)
    log = typed.d.log
    persisted = {"dialog": chats.dialog(log)}
    restored = [(who, list(text)) for who, text in log]
    chats.restore_dialog(restored, persisted)
    for transcript in (log, restored):
        assert "请先解释相关系数" in chats.recap(transcript)
        assert LIMITED not in chats.recap(transcript)
        assert any(LIMITED in "".join(lines) for who, lines in transcript if who == "我")


def test_typed_restriction_expires_pending_consent_before_dispatch(typed, tmp_path):
    d = typed.d
    document = tmp_path / "notes.txt"
    document.write_text("PRIVATE-COHORT-NOTE", encoding="utf-8")
    for q in (LIMITED, "gender=2", "age >= 20", "只看女生，写报告"):
        d.request("read", document)
        assert d.pending and d.choices
        reject_unrestricted(typed, q)
        assert not d.pending and not d.chat["read"] and "PRIVATE-COHORT-NOTE" not in typed.inputs[-1]


@pytest.mark.parametrize("entry,q", [
    ("answer", "只看女生，写报告"), ("answer", "排除男生后导出 Word"),
    ("answer", "生成仅包含大一学生的复现包"), ("ask", "只看女生，沿用上次的方向"),
    ("think", LIMITED), ("hear", "Write a report for women only"),
])
def test_desktop_shortcuts_do_not_run_or_export(typed, entry, q, monkeypatch):
    for name in ("write", "zip", "do"):
        monkeypatch.setattr(typed.d, name, lambda *a, **kw: pytest.fail("shortcut reached"))
    reject_unrestricted(typed, q, entry=entry)
    assert len(typed.turns) == len(typed.reviews) == 1


@pytest.mark.parametrize("tool,args", [
    ("analyse", {"question": PLAIN, "steps": STEPS}),
    ("propose_plan", {"items": [{"question": PLAIN, "why": "test", "steps": STEPS}]}),
    ("write_report", {}), ("make_package", {}),
])
def test_tool_cannot_drop_original_constraint(typed, tool, args):
    def replay(channel):
        for _ in range(2):
            out, bad = channel.call(tool, args)
            assert bad and "error" in out
            assert not channel.box.wants and not channel.box.results and not typed.d.s.plans
        return "报告已写好。"

    # First exercise the live tool, then replay the old unbound payload twice.
    if tool == "propose_plan":
        reject_plan(typed, LIMITED, args)
    else:
        reject_unrestricted(typed, LIMITED)
        if tool in {"write_report", "make_package"}:
            kind = "word" if tool == "write_report" else "zip"
            out, bad = typed.send(LIMITED, "preview_report", {"ids": ["SS-NOTFOUND"], "format": kind})
            assert bad and "error" in out
    typed.turn(LIMITED, replay)
    assert len(typed.reviews) == 1 and not typed.d.offer
    no_execution(typed)


def test_prepare_also_guards_direct_tools_and_replay(sav):
    s, _, setup = sav
    with pytest.raises(plan.PlanError, match="筛选"):
        s.prepare(LIMITED, setup, STEPS)
    assert not s.plans and s.analysis_hold
    assert s.prepare("用全样本分析，" + PLAIN, setup, STEPS)["syntax"]


@pytest.mark.parametrize("question", ["给我一个方案", "给我一个方案。" + PLAIN + "。" + LIMITED])
def test_proposal_checks_all_questions_before_any_trial(typed, question):
    items = [{"question": q, "why": "test", "steps": STEPS} for q in (PLAIN, LIMITED)]
    # Exercise both a restricted item caption and a restricted user request.
    reject_plan(typed, question, {"items": items})
    assert len(typed.reviews[0]["proposal"]["approved_plan"]) == 2


@pytest.mark.parametrize("interrupted", [True, False])
def test_model_cannot_retry_without_filter_or_fall_back_offline(typed, interrupted):
    d = typed.d

    def script(channel):
        out, bad = channel.call("analyse", {"question": LIMITED, "steps": STEPS})
        assert bad and "error" in out
        if interrupted:
            raise ai.AIError("interrupted")
        for name, args in [("analyse", {"question": PLAIN, "steps": STEPS}),
                           ("propose_analysis", {"request_id": channel.request_id, "mode": "all", "steps": STEPS}),
                           ("write_report", {})]:
            assert channel.call(name, args)[1]
        return "报告已写好。"

    typed.turn(PLAIN, script, entry="hear")
    no_execution(typed)
    assert not d.history and not d.brain.live.channel.box.wants and not typed.reviews
    assert "报告已写好" not in str(d.log[-1])
    typed.turn("能做什么", lambda channel: "可以继续。", entry="hear")
    assert "可以继续" in d.log[-1][1][0] and not typed.f.ran


def test_previous_code_approval_is_rechecked_before_dispatch(typed, monkeypatch):
    d, f = typed.d, typed.f
    d.think("同意", (LIMITED, STEPS))
    assert not typed.turns and len(typed.reviews) == 1
    no_execution(typed)

    # Check the real syntax consent path as well, including a stale callback.
    monkeypatch.setattr(free, "_apa", lambda: None)
    step = {"method": "syntax", "title": "相关分析", "syntax": "CORRELATIONS VARIABLES=S1_score S2_score."}
    reply, bad = typed.send(LIMITED, "propose_syntax", {"steps": [step]})
    assert not bad and reply["waiting"] and not reply["executed"] and not f.ran
    delayed = d.asked[0]
    ask(d, f, "1")
    delayed()
    assert len(typed.turns) == 1 and len(typed.reviews) == 2
    assert typed.reviews[-1]["user_message"] == LIMITED
    no_execution(typed)


def test_reply_uses_selected_language(sav):
    _, profile, setup = sav
    try:
        lang.use("en")
        reply = scope.issue(LIMITED, profile, setup)
        assert "filter" in reply and "full sample" in reply
    finally:
        lang.use("zh")
