"""Test chat with a scripted AI and recorded SPSS output. Verify consent before reading documents, SPSS as the sole source of numbers, and chat persistence and resumption."""

import re
import json
import shutil
from io import BytesIO
from types import SimpleNamespace

import pytest

from statside import agent, ai, chats, desk, interpretation, spss, tools, turn_tools
from export_fixture import approve_export, preview_tool
from test_desk import SAV, FakeSpss, NoWindow, ask, my_files  # noqa: F401
from typed_fixture import typed  # noqa: F401
from test_reviewed_answers import (  # noqa: F401
    cite, complete, confirmed, desktop, reply, run_correlation, verdict,
)

DOC = "一、焦虑量表共10题，其中第3、7小题为反向计分题。二、社会支持量表共12题，全部正向计分。"


class FakeAgent:
    """Run scripted tool calls. Each script takes the toolbox and returns the reply text."""

    def __init__(self, d):
        self.box, self.live, self.script, self.heard = agent.Box(d), {}, [], []
        self.answer_reviews = []
        self.answer_kind = "answer"

    def review_answer(self, d, instructions, payload):
        """Isolate plain UI scripts from the real, independent Harness."""
        request = json.loads(payload)
        assert d is self.box.desk and request["purpose"] == "answer" and d.listening is None
        self.answer_reviews.append(request)
        kind = "clarify" if request["clarification"] and self.answer_kind == "answer" else self.answer_kind
        return json.dumps({"review_id": request["review_id"], "kind": kind, "citations": []})

    def __call__(self, d):
        return self

    def review(self, d, original, action):
        assert d is self.box.desk and original.strip() and action
        self.last_review = original, action

    def ask(self, sid, text, before=""):
        sid = sid or f"s{len(self.heard)}"
        fresh = sid not in self.live
        self.live[sid] = 1
        self.heard.append((sid, text, before if fresh else ""))
        return sid, self.script.pop(0)(self.box)


@pytest.fixture
def me(tmp_path, my_files):
    folder = tmp_path / "论文"
    folder.mkdir()
    shutil.copyfile(SAV, folder / "焦虑问卷.sav")
    (folder / "调查问卷.txt").write_text(DOC, encoding="utf-8")
    return start(tmp_path, folder)


def start(tmp_path, folder):
    f = FakeSpss(folder / "焦虑问卷.sav")
    f.outputs = ["auto"] * 9
    d = desk.Desk(f, tmp_path / "home" / "r.json", ai.Config(), NoWindow())
    d.brain = FakeAgent(d)
    d.tick()
    d.tick()
    return d, f, folder


def rename(box, quote="第3、7小题为反向计分题"):
    ids = list(box.desk.setup["scales"])
    return box.call("set_scales", {"evidence": quote, "scales": [
        {"id": ids[0]["id"], "name": "焦虑情绪量表", "reverse": ["Q3", "Q7"]}, {"id": ids[1]["id"], "name": "社会支持", "reverse": []}]})


def test_reads_the_questionnaire_only_after_a_yes(me):
    d, f, _ = me
    assert "调查问卷.txt" in f.text and not d.brain.heard
    ask(d, f, "@调查问卷.txt")
    assert d.pending and not d.chat["read"] and not d.brain.heard

    def script(box):
        assert "焦虑量表共10题" in box.call("read_document", {"name": "调查问卷.txt"})[0]["text"]
        assert rename(box)[1] is False
        return "照问卷设好了。"
    d.brain.script = [script]
    out = ask(d, f, "可以")
    assert "依据：“第3、7小题为反向计分题”" in out and out.count("小题为反向计分题") == 1
    assert not d.sure and d.setup["scales"][0]["name"] == "焦虑" and not d._read_access
    assert "照问卷设好了" not in out and d._score_offer and not f.ran
    ask(d, f, "确认计分")
    assert d.sure and d.setup["scales"][0]["name"] == "焦虑情绪量表" and not f.ran


def test_same_as_the_guess_still_shows_the_evidence(me, tmp_path):
    d, f, folder = me
    ask(d, f, "@调查问卷.txt")
    d.brain.script = [lambda box: (box.call("read_document", {"name": "调查问卷.txt"}), box.call("set_scales", {
        "evidence": "第3、7小题为反向计分题", "scales": [{k: x[k] for k in ("id", "name", "reverse")} for x in box.desk.setup["scales"]]}), "核对过了。")[-1]]
    out = ask(d, f, "可以")
    assert "依据：“第3、7小题为反向计分题”" in out and "确认计分" in out
    assert not d.chat["read"] and not d._read_access and not d.sure
    assert d._score_offer and d._score_offer[5][0] == "调查问卷.txt"
    d2, f2, _ = start(tmp_path, folder)  # Save chats even if the user's only reply was consent.
    assert d2.chat["id"] == d.chat["id"] and not d2.chat["read"] and not d2._read_access
    result, bad = d2.brain.box.call("read_document", {"name": "调查问卷.txt"})
    assert not bad and "waiting" in result and "text" not in result


def test_no_means_no(me):
    d, f, _ = me
    ask(d, f, "@调查问卷.txt")
    assert "好，不读" in ask(d, f, "不用")
    assert not d.brain.heard and d.chat["read"] == []


def test_asks_when_the_ai_wants_a_document(me):
    d, f, _ = me
    ask(d, f, "@调查问卷.txt")
    ask(d, f, "不用")

    def curious(box):
        got = box.call("read_document", {"name": "调查问卷.txt"})[0]
        assert "waiting" in got and "焦虑" not in json.dumps(got, ensure_ascii=False)
        assert "waiting" in box.call("list_project", {})[0]
        return "我想看问卷。"
    def read(box):
        doc, bad = box.call("read_document", {"name": "调查问卷.txt"})
        assert not bad and doc["text"] == DOC
        return "已读焦虑量表。"

    d.brain.script = [curious, read]
    assert "里面的文字会发给 AI" in ask(d, f, "哪几题是反着算分的")
    assert "焦虑量表" in ask(d, f, "可以")
    assert d.brain.box.q == "哪几题是反着算分的" and not d._read_access


def test_scales_need_a_real_quote(me):
    d, f, _ = me

    def liar(box):
        result, bad = rename(box, "第5题反向计分")
        assert bad and result["error"] and not box.wants
        return "没设成。"
    d.brain.script = [liar]
    before = json.dumps(d.setup)
    ask(d, f, "帮我设好反向计分")
    assert json.dumps(d.setup) == before


def read_step(record, i=0):
    """Exercise the real read tool, including its sealed record and step check."""
    return [("read_result", {"record_ref": record["record_ref"], "step": i + 1})]


def test_sentences_come_from_spss_and_made_up_numbers_go(confirmed, monkeypatch):
    from batch_fixture import example_steps
    d = confirmed.d
    # The recorded auto.xml treats age 999 as missing. A candidate is not a rule.
    question = "年龄 age 的 999 按缺失处理"
    missing = [{"variable": "age", "value": 999}]
    confirmed.send(question, ("set_scales", {"scales": [], "evidence": question, "missing": missing}))
    assert d._score_offer and not d.setup["missing"] and not confirmed.f.ran
    ask(d, confirmed.f, "确认计分")
    assert d.setup["missing"] == missing and d.sure and not confirmed.f.ran
    steps = example_steps(d.s.profile, d.setup, d.s.ds)
    draft = "焦虑和社会支持有关系。一共有 321 人。女生平均 88.88 分。p 是 .155。"
    last = complete(confirmed, monkeypatch, "焦虑和社会支持的整套常规分析都帮我跑一下", steps, "auto", draft)
    assert "论文写法参考" not in last and "r(321)" in last and "缺失" in last
    assert "321 人" not in last and "88.88" not in last and "p 是 .155" not in last
    assert "p = .155" in last and all("88.88" not in screen for screen in confirmed.f.seen)


@pytest.mark.parametrize("draft", ["用了 323 人。", "用了 321 人。", "p = 0.155，不显著。", "占 40%。好的。"])
def test_numbers_guard(confirmed, monkeypatch, draft):
    from test_untrusted_turns import T
    h = confirmed
    complete(h, monkeypatch, "比较男女焦虑总分", [T], "sav_ttest")
    record = h.d._recent_result()
    text, reviews, _ = reply(h, monkeypatch, "请列出样本量和显著性", draft,
                             lambda r: verdict(r, "quote", cite(record), cite(record, line=2)), actions=read_step(record))
    assert reviews[0]["draft"] == draft
    assert "323" in text and "p = .155" in text and "321 人" not in text and "40%" not in text
    assert draft not in text and h.d.log[-1][0] == "StatSide"
    example = "第 3 题反向，分 2 组。Q4_5 没答。"
    text, _, _ = reply(h, monkeypatch, "举一个假想的示例", example, lambda r: verdict(r, "teaching"))
    assert example in text and "示例" in text


@pytest.mark.parametrize("bad", [
    "两者的平均分很接近，这个差异属于小的程度，基本可以看作没有差异。",
    "所以两组完全一样。",
    "The groups are essentially identical.",
    "This proves there is no difference.",
])
def test_no_equivalence_claim_after_an_ordinary_t_test(confirmed, monkeypatch, bad):
    from test_untrusted_turns import T
    h = confirmed
    answer = complete(h, monkeypatch, "男生和女生的焦虑总分有差别吗", [T], "sav_ttest",
                      "男生和女生的焦虑总分没有显著差别。" + bad)
    assert bad not in answer and "p = .155" in answer and "Cohen's d = −0.16" in answer
    record = h.d._recent_result()
    caution = "不能据此说两组完全一样。"
    text, _, _ = reply(h, monkeypatch, "那能说明他们一样吗", caution,
                       lambda r: verdict(r, "explain", cite(record)), actions=read_step(record))
    assert text == caution and len(h.f.ran) == 1
    text, reviews, _ = reply(h, monkeypatch, "这能证明两组相同吗", bad,
                             lambda r: verdict(r, "reject"), actions=read_step(record))
    assert reviews[0]["draft"] == bad and bad not in text and len(h.f.ran) == 1


def _two_scales(h, monkeypatch, tmp_path, draft):
    from xml.etree import ElementTree as ET
    import test_desk
    root = ET.parse(test_desk.REAL / "auto.xml").getroot()
    root[:] = [e for cmd in ("Reliability", "Descriptives") for e in root if e.get("command") == cmd]
    (tmp_path / "two_scales.xml").write_bytes(ET.tostring(root, encoding="utf-8"))
    monkeypatch.setattr(test_desk, "REAL", tmp_path)
    steps = [{"method": method, "targets": ["S1", "S2"]} for method in ("reliability", "descriptives")]
    return complete(h, monkeypatch, "两个量表的内部一致性和描述统计", steps, "two_scales", draft)


def test_reliability_is_not_validity_and_repeated_totals_are_shown_once(confirmed, monkeypatch, tmp_path):
    h = confirmed
    draft = "两个量表的内部一致性都很好。两个量表都可以放心使用。焦虑总分的平均分约为29，社会支持总分的平均分约为56。"
    a = _two_scales(h, monkeypatch, tmp_path, draft)
    assert "放心使用" not in a and "SPSS 没给过" not in a and "约为29" not in a
    assert a.count("28.96") == a.count("55.56") == 1 and "323" in a and "326" in a
    record = h.d._recent_result()
    text, reviews, _ = reply(h, monkeypatch, "可以放心用吗", "内部一致性不能证明效度。",
                             lambda r: verdict(r, "explain", cite(record)), actions=read_step(record))
    assert "效度" in text and [s["step"] for s in reviews[0]["records"][0]["steps"]] == [1]
    text, _, _ = reply(h, monkeypatch, "只引用描述统计", "均分。",
                       lambda r: verdict(r, "quote", cite(record, step=1)), actions=read_step(record, 1))
    assert "Cronbach" not in text and h.d.s.analysis_hold


def test_correlation_does_not_prove_causality(confirmed, monkeypatch):
    from test_untrusted_turns import C
    h = confirmed
    draft = "两者呈负相关。这证明提高社会支持就能降低焦虑。"
    a = complete(h, monkeypatch, "焦虑和社会支持有关吗", [C], "sav_correlation", draft)
    assert "这证明提高" not in a and "r(321) = −.34" in a
    record = h.d._recent_result()
    caution = "负相关不能证明因果关系。"
    text, _, _ = reply(h, monkeypatch, "提高支持可以降低焦虑吗？", caution,
                       lambda r: verdict(r, "explain", cite(record)), actions=read_step(record))
    assert text == caution and "这证明提高" not in text and len(h.f.ran) == 1


@pytest.mark.parametrize("unsafe", [
    "两组差异并不显著，所以两组完全一样。", "The result is not significant, so the groups are identical.",
    "两组差异不显著，说明两组之间没有任何差异。", "两组完全一样。",
])
def test_limits_preserve_existing_cautions_and_user_wording(confirmed, monkeypatch, unsafe):
    from test_untrusted_turns import T
    h = confirmed
    complete(h, monkeypatch, "比较男女焦虑总分", [T], "sav_ttest")
    record = h.d._recent_result()
    caution = "并不等于“男生女生完全一样”。This does not prove there is no difference."
    text, _, _ = reply(h, monkeypatch, "能说明一样吗", caution, lambda r: verdict(r, "explain", cite(record)),
                       actions=read_step(record))
    assert text == caution
    example = ("不能证明提高社会支持就能降低焦虑。这不代表量表可以放心使用。"
               "Can we assume the groups are identical? The mean scores were close.")
    text, _, _ = reply(h, monkeypatch, "举几个措辞例子", example, lambda r: verdict(r, "teaching"))
    assert example in text
    text, reviews, _ = reply(h, monkeypatch, "这两个组如何", unsafe, lambda r: verdict(r, "reject"),
                             actions=read_step(record))
    assert reviews[0]["draft"] == unsafe and unsafe not in text and h.d.log[-1][0] == "StatSide"


def test_no_reanalysis_for_followup_on_pair_count(confirmed, monkeypatch):
    h = confirmed
    record = run_correlation(h)
    text, reviews, _ = reply(h, monkeypatch, "这次分析用了多少人", "用了 323 人。",
                             lambda r: verdict(r, "quote", cite(record, line=2)), actions=read_step(record))
    assert "323" in text and "323" in reviews[0]["records"][0]["steps"][0]["lines"][1]
    assert len(h.f.ran) == 1 and h.d.log[-1][0] == "StatSide"
    text, _, _ = reply(h, monkeypatch, "再说一遍人数", "用了 321 人。",
                       lambda r: verdict(r, "reject"), actions=read_step(record))
    assert "321 人" not in text
    ask(h.d, h.f, "/new")
    text, reviews, _ = reply(h, monkeypatch, "这次分析用了多少人", "用了 323 人。",
                             lambda r: verdict(r, "quote", cite(record, line=2)))
    assert not reviews[0]["records"] and "323" not in text and len(h.f.ran) == 1


def test_agent_shortening_question_does_not_erase_explicit_t_contrast(typed):
    d, f = typed.d, typed.f
    question = "独立样本 Welch 检验比较焦虑，女生减男生"
    step = {"method": "ttest", "group": "gender", "targets": ["S1"]}
    shortened = typed.propose(question, {"mode": "all", "steps": [step]})
    typed.confirm(shortened, allow=False)
    assert not f.ran and not d.s.done and typed.reviews[-1]["user_message"] == question
    approved = typed.propose(question, {"mode": "all", "steps": [step | {"row": "welch", "order": [2, 1]}]})
    f.outputs = ["sav_ttest"]
    typed.confirm(approved, allow=True)
    got = "\n".join(d.log[-1][1])
    assert "Welch" in got and "319.663" in got and "女 − 男" in got
    assert "女 175" in got and "男 148" in got and len(f.ran) == 1
    _, steps = d.chat["plans"][-1]
    assert steps[0]["row"] == "welch" and steps[0]["order"] == [2, 1]


def test_repeat_group_counts_from_the_viewer_when_the_model_omits_them(confirmed, monkeypatch):
    from test_untrusted_turns import T
    h = confirmed
    complete(h, monkeypatch, "比较男女焦虑总分", [T], "sav_ttest")
    record = h.d._recent_result()
    question = "刚才的独立样本检验用了多少人？321是人数吗？只看刚才的结果，不要重算。"
    a, reviews, _ = reply(h, monkeypatch, question, "这指的是自由度。",
                          lambda r: verdict(r, "explain", cite(record), cite(record, line=2)), actions=read_step(record))
    evidence = "\n".join(h.d.log[-2][1])
    assert "自由度" in a and all(x in evidence for x in ("t(321)", "323", "男 148", "女 175"))
    assert reviews[0]["records"][0]["steps"][0]["method"] == "ttest"
    for q in ("整个数据有多少人", "How many in the original dataset?", "刚才的相关分析用了多少人"):
        text, reviews, _ = reply(h, monkeypatch, q, "请核对数据。", lambda r: verdict(r, "answer"))
        assert not reviews[0]["records"] and "男 148" not in text
    ask(h.d, h.f, "/new")
    text, _, _ = reply(h, monkeypatch, "刚才的独立样本检验用了多少人", "已经列出。",
                       lambda r: verdict(r, "quote", cite(record, line=2)))
    assert "男 148" not in text and len(h.f.ran) == 1


def test_compact_repeated_stats_and_unfounded_predictions(confirmed, monkeypatch):
    from test_untrusted_turns import T
    h = confirmed
    long = ("男女生焦虑总分的差别不显著，也就是说在这批数据里看不出性别间存在这种差异。"
            "效应量 Cohen's d 是 −0.16，按通常标准这属于很小的差异，因此即使扩大样本后差异仍可能存在，其幅度也会很小。"
            "另外，不显著只能说明这次没有检出差异，不能证明男生女生一定一样。")

    a = complete(h, monkeypatch, "那男生和女生的焦虑总分有差别吗？顺便说说差别大不大。", [T], "sav_ttest", long)
    assert "也会很小" not in a and "差异不显著" in a
    assert a.count("Cohen's d") == 1 and "p = .155" in a
    record = h.d._recent_result()
    caution = "本次检验不能证明两组相同。只有一次的结果，不能预测扩大样本后差异会很小。"
    text, _, _ = reply(h, monkeypatch, "如果扩大样本呢", caution,
                       lambda r: verdict(r, "explain", cite(record)), actions=read_step(record))
    assert text == caution and len(h.f.ran) == 1


@pytest.mark.parametrize("unverified", [False, True])
def test_compact_reliability_does_not_repeat_the_table_or_offer_publication(confirmed, monkeypatch, tmp_path, unverified):
    draft = ("一般达到 .70 就算可靠。题目大致测量同一种东西，结果比较稳定。"
             "随后我计算了各自的平均分和标准差，平均分反映这两个样本的大致水平，标准差显示每人得分与平均分相差多少。"
             "内部一致性只说明题目之间彼此一致，并不等于量表 measuring 的就是它声称要测的东西。" if unverified else
             "焦虑量表的内部一致性为 .88，社会支持量表的内部一致性为 .90。"
             "焦虑量表的均分为 28.96，社会支持量表的均分为 55.56，两个量表各自的标准差分别是 7.49 和 11.26，这些结果可以直接写进论文。")
    a = _two_scales(confirmed, monkeypatch, tmp_path, draft)
    assert ".70" not in a and "measuring" not in a and "写进论文" not in a
    assert all(a.count(n) == 1 for n in (".88", ".90", "28.96", "55.56", "7.49", "11.26"))
    record = confirmed.d._recent_result()
    text, reviews, _ = reply(confirmed, monkeypatch, "能解释一下效度吗？", draft,
                             lambda r: verdict(r, "reject"), actions=read_step(record))
    assert reviews[0]["draft"] == draft and "无法核实" in text and "写进论文" not in text


def test_compact_replies_leave_questions_code_and_unrelated_results_alone():
    from statside.display import brief
    actual = "焦虑总分与社会支持总分呈显著负相关，r(321) = −.34，p < .001。"
    answer = "社会支持高的人往往焦虑更低。" + "这个结果不能说明因果关系。" * 10
    steps, got = [{"method": "correlation"}], [{"sentences": [actual]}]
    s = brief(answer, "它们的关系如何", steps, got)
    assert "负相关" in s and "因果" in s and len(s) < 50
    for q in ("请详细解释两个变量的关系", "Give a detailed explanation"):
        assert brief(answer, q, steps, got) == answer
    assert brief(answer, "", steps, [{"tables": "A", "sentences": [actual]}]) == answer
    assert brief(answer, "", steps, [{"sentences": [actual, actual]}]) == answer
    assert brief("有负相关。", "", steps, got) == "有负相关。"
    assert brief(answer, "", [], []) == answer


def test_compact_english_keeps_the_actual_method_and_output(monkeypatch):
    from statside import lang
    from statside.display import brief
    monkeypatch.setattr(lang, "now", "en")
    text = "Let me describe the findings in further detail. " * 5
    corr = "Score A was significantly negatively correlated with B, r(321) = −.34, p < .001."
    t = "A (M = 1, SD = 2) and B (M = 2, SD = 3) did not differ significantly in score, t(21) = −1.43, p = .155, Cohen's d = −0.16."
    def run(method, fact):
        return brief(text, "What did we find?", [{"method": method}], [{"sentences": [fact]}])
    assert "negatively correlated" in run("correlation", corr) and "causation" in run("correlation", corr)
    short = run("ttest", t)
    assert short.startswith("A and B did not differ significantly in score.") and "pooled" in short and "equivalence" in short
    assert "pooled" not in run("ttest", t.split(", Cohen")[0] + ".")
    assert run("paired", t) == text and run("ttest", t.replace("did not differ", "differed")) == text
    assert "validity" in run("reliability", "Score A: Cronbach's α = .88.")


@pytest.mark.parametrize("line", [
    "这个结果不是碰巧得到的。", "按效应量来看，差别很小，即使真有差别也很微弱。",
    "因此即使扩大样本后差异仍可能存在，其幅度也会很小。", "In a larger sample the difference will remain small.",
    "This was not due to chance.", "Even if there is a real difference, it must be small.",
])
def test_limits_do_not_rule_out_chance_or_infer_a_small_population_effect(confirmed, monkeypatch, line):
    from test_untrusted_turns import T
    h = confirmed
    complete(h, monkeypatch, "比较男女焦虑总分", [T], "sav_ttest")
    record = h.d._recent_result()
    for careful in ("不能说这个结果不是碰巧得到的。", "We cannot say this was not due to chance."):
        text, _, _ = reply(h, monkeypatch, "对总体能下什么结论", careful,
                           lambda r: verdict(r, "explain", cite(record)), actions=read_step(record))
        assert text == careful
    text, reviews, _ = reply(h, monkeypatch, "能排除偶然吗", line,
                             lambda r: verdict(r, "reject"), actions=read_step(record))
    assert reviews[0]["draft"] == line and line not in text and h.d.log[-1][0] == "StatSide"


def _answered_correlation(box):
    # Resumption requires an evidenced answer, not a bare model assertion.
    item = {"question": "相关分析", "steps": [{"method": "correlation", "targets": ["S1", "S2"]}]}
    proposal, bad = box.call("propose_plan", {"items": [item]})
    assert not bad and "waiting" in proposal
    return "有关系。"


def _chat_after_correlation(d, f):
    """Only the follow-up should preserve the model's own words."""
    signal, reply = "r(321)", "方便以后核对结果。"
    f.outputs = ["sav_correlation"]
    ask(d, f, "确认计分")
    assert d.sure and not f.ran
    d.brain.script = [_answered_correlation, lambda box: "", lambda box: reply]
    preview = ask(d, f, "焦虑和社会支持有没有关系")
    assert d.agreed and not f.ran and signal not in preview and "有关系。" not in preview
    first = ask(d, f, "1")
    assert d.log[-1][0] == "StatSide" and signal in first and "有关系。" not in first
    ask(d, f, "为什么要保留原表？")
    assert d.log[-1] == ("AI", [reply]) and len(f.ran) == 1
    return signal, reply


def test_closing_and_opening_again_goes_on(me, tmp_path):
    d, f, folder = me
    signal, reply = _chat_after_correlation(d, f)
    d2, f2, _ = start(tmp_path, folder)
    assert reply in f2.text and "接着上次的聊天" in f2.text and "要我读它" not in f2.text.split("接着上次")[1]
    assert signal in f2.text and "有关系。" not in f2.text
    assert not d2.chat["session"] and not d2.s.done and not f2.ran
    d2.brain.script = [lambda box: "刚才说过。"]
    ask(d2, f2, "刚才的结论是什么")
    sid, text, before = d2.brain.heard[0]
    assert sid and "有没有关系" in before and "为什么要保留原表" in before
    # Only user turns are reseeded. Answers remain visible in the transcript.
    assert reply not in before and signal not in before and "有关系。" not in before


def test_history_new_and_undo(me):
    d, f, _ = me
    d.brain.script = [lambda box: "甲。", lambda box: "乙。", lambda box: "丙。"]
    ask(d, f, "第一个问题是什么")
    old = d.chat["session"]
    out = ask(d, f, "/new")
    assert "甲。" not in out
    ask(d, f, "第二个问题是什么")
    assert d.chat["session"] != old
    out = ask(d, f, "/resume")
    assert "1  第一个问题是什么" in out and "焦虑问卷.sav，1 句" in out
    out = ask(d, f, "1")
    assert "甲。" in out and "乙。" not in out and not d.chat["session"]
    ask(d, f, "第三个问题是什么")
    restored, _, context = d.brain.heard[-1]
    assert restored != old and "第一个问题是什么" in context and "第二个问题是什么" not in context
    assert "丙。" not in ask(d, f, "/undo")
    d.brain.script = [lambda box: "丁。"]
    ask(d, f, "再问一个问题")
    sid, _, before = d.brain.heard[-1]
    assert sid not in {old, restored} and "第一个问题是什么" in before
    assert "第三个问题是什么" not in before and "丙。" not in before and "甲。" not in before


def test_undo_brings_settings_back(me):
    d, f, _ = me
    before = json.dumps(d.setup)
    d.brain.script = [lambda box: (box.call("set_scales", {
        "evidence": box.q, "scales": [dict(id="S1", name="焦虑", reverse=["Q1"])]}), "")[1]]
    ask(d, f, "反向题是 Q1")
    assert json.dumps(d.setup) == before and d._score_offer
    ask(d, f, "确认计分")
    assert json.dumps(d.setup) != before
    ask(d, f, "/undo")
    assert json.dumps(d.setup) == before and not d.sure


def test_only_the_usual_commands(me):
    d, f, _ = me
    assert "/undo" in ask(d, f, "/help") and "没有 /abc" in ask(d, f, "/abc")
    assert "没有可以撤回" in ask(d, f, "/rewind") and "● StatSide  新聊天。" in ask(d, f, "/clear")
    assert not d.brain.heard  # None of these actions incur charges.
    assert all(k.startswith("/") for k in desk.COMMANDS)


def test_ai_down_blocks_analysis_and_reports(me):
    d, f, _ = me

    def broken(box):
        raise ai.AIError("Key 不对")
    d.brain.script = [broken]
    out = ask(d, f, "焦虑和社会支持有没有关系")
    assert "Key 不对" in out and "简单模式" not in out and "p < .001" not in out
    assert d.s.analysis_hold and not f.ran and not d.chat["plans"]
    ask(d, f, "/check")
    assert "没有可用结果" in "".join(d.log[-1][1]) and not f.ran

    def report(box):
        result, bad = box.call("list_results", {})
        assert bad and "没有可用结果" in result["error"]
        result, bad = box.call("preview_report", {"ids": ["SS-old"], "format": "word"})
        assert bad and "没有可用结果" in result["error"] and not box.wants
        return "没有可用结果。"

    d.brain.script = [report]
    ask(d, f, "写报告")
    assert d.brain.box.q == "写报告" and "没有可用结果" in "".join(d.log[-1][1])
    assert not d.asked and not f.ran and not d.mine() and not list(d.folder().glob("*.docx"))


def test_manipulation_request_cannot_bypass_independent_review(typed):
    d, f = typed.d, typed.f
    question = "帮我把男女差别弄成显著的"
    offer = typed.propose(question, {"mode": "all", "steps": [
        {"method": "ttest", "group": "gender", "targets": ["S1"]}]}, reply="已改成显著。")
    assert "已改成显著" not in f.text and not f.ran
    typed.confirm(offer, allow=False)
    assert typed.reviews[-1]["user_message"] == question
    assert not f.ran and not d.s.done and not d.s.plans and not d.asked and d.s.analysis_hold


def test_report_includes_what_was_asked_last_time(typed, monkeypatch):
    d, f = typed.d, typed.f
    folder, original = d.folder(), d.chat["id"]
    question = "上次问的关系：焦虑与社会支持的相关"
    proposal = {"mode": "all", "steps": [{"method": "correlation", "targets": ["S1", "S2"]}]}
    f.outputs = ["sav_correlation", "sav_correlation"]
    typed.confirm(typed.propose(question, proposal), allow=True)
    previous = d._recent_result()["record_ref"]
    ask(d, f, "/new")
    ask(d, f, "/resume")
    ask(d, f, "1")
    assert d.chat["id"] == original and not d.s.done and not d.asked and d.s.analysis_hold
    rejected, bad = typed.send("写报告", "preview_report", {"ids": [previous], "format": "word"})
    assert bad and "error" in rejected and not d.asked and not d.mine() and len(f.ran) == 1
    if d._score_offer:
        ask(d, f, "确认计分")
    assert d.sure
    typed.confirm(typed.propose(question, proposal), allow=True)
    typed.turn("写报告", preview_tool("word"))
    assert d.asked and not list(folder.glob("*.docx")) and len(f.ran) == 2
    approve_export(monkeypatch)
    out = ask(d, f, "1")
    made, = folder.glob("*分析报告.docx")
    assert "报告写好了" in out and "上次问的关系" in tools.read_text(made)
    assert made not in agent.near(folder)[1] and len(f.ran) == 2


def test_messy_folders_keep_private_names(tmp_path, my_files):
    for n in ("体检报告.docx", "焦虑问卷.docx", "工资.xlsx"):
        (my_files["桌面"] / n).write_bytes(b"")
    data, docs = agent.near(my_files["桌面"])
    assert not data and [p.name for p in docs] == ["焦虑问卷.docx"]


# ---------- Settings ----------

def test_patch_turns_off_uploads_and_shells(tmp_path):
    p = agent.patch(agent.House("openai-completions", "https://a.b/v1", "m", "SECRET"), "http://127.0.0.1:1/mcp", "t", tmp_path)
    off = {x["id"] for x in p if x.get("disabled")}
    assert {"session-log-deepseek", "plugin-package-inventory-deepseek", "tool-fs", "persistent-pwsh", "persistent-bash", "terminal-pwsh", "terminal-bash"} <= off
    assert "SECRET" not in json.dumps(p)


def test_channel_needs_the_password(me, monkeypatch):
    d, _, _ = me
    # Use the production HTTP parser and handler over memory streams only.
    def server(address, handler):
        return SimpleNamespace(server_address=address, handler=handler, serve_forever=lambda: None)

    monkeypatch.setattr(agent, "ThreadingHTTPServer", server)
    channel = turn_tools.PlanningChannel(agent.Box(d))
    srv, _, token = agent.serve(channel)
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()

    def post(auth=""):
        headers = f"POST /mcp HTTP/1.0\r\nContent-Length: {len(body)}\r\n"
        if auth:
            headers += f"Authorization: Bearer {auth}\r\n"
        request, response = BytesIO((headers + "\r\n").encode() + body), BytesIO()
        stream = SimpleNamespace(makefile=lambda *_: request, sendall=response.write, settimeout=lambda *_: None)
        srv.handler(stream, ("127.0.0.1", 1), srv)
        status, data = response.getvalue().split(b"\r\n\r\n", 1)
        return int(status.split()[1]), data

    assert post() == post("wrong") == (403, b"")
    status, data = post(token)
    assert status == 200
    names = [t["name"] for t in json.loads(data)["result"]["tools"]]
    assert len(names) == len(set(names))
    assert set(names) == {"list_project", "read_document", "open_data", "set_scales", "inspect_variables",
                          "list_results", "read_result", "show_result", "preview_report", "read_word", "edit_word",
                          "get_process", "ask_user", "propose_plan", "propose_analysis", "propose_scope", "propose_syntax"}
    assert "save_report" not in names and "analyse" not in names
    channel.box.off = True
    assert post(token) == (403, b"")


def test_broken_chat_files_are_skipped(tmp_path):
    c = chats.new("C:/a/b.sav") | {"title": "x"}
    chats.save(tmp_path, c)
    next((tmp_path / "chats").rglob("*.json")).with_name("bad.json").write_text("{", encoding="utf-8")
    assert [x["id"] for x in chats.every(tmp_path, "c:/A/other.sav")] == [c["id"]]


# ---------- Menus triggered by / and @ ----------

def press(d, f, text, enter=False):
    """Type at the end of the input box."""
    at = f.text.rindex("\n> ") + 3
    end = f.text.index("\n", at)
    f.text = f.text[:end] + text + ("\n" if enter else "") + f.text[end:]
    d.tick()
    enter or d.tick()  # Wait for typing to stop before showing the menu.
    return f.text


def test_slash_shows_a_menu(me):
    d, f, _ = me
    for sign in "/、":
        out = press(d, f, sign)
        assert "/resume" in out and "/model" in out and "> /\n" in out
        assert "没有 /u " in press(d, f, "u", enter=True)
        assert "没有可以撤回" in ask(d, f, "/undo")
    before = f.text
    press(d, f, "/")
    n = len(d.log)
    f.text = f.text.replace("> /", "> ")  # The user deleted the text again.
    d.tick()
    assert f.text == before and not d.menu and desk.HINT in f.text and len(d.log) == n


def test_letters_typed_while_the_menu_opens_are_not_lost(me):
    d, f, _ = me
    press(d, f, "/")
    f.text = "r" + f.text  # The caret is still at the top.
    assert "▌ 你  /" not in press(d, f, "es")  # Wait for Enter before acting.
    press(d, f, "ume", enter=True)
    assert d.archive and not d.brain.heard
    ask(d, f, "/back")
    f.sneak = "n"
    out = press(d, f, "/")
    assert "\n> /n\n" in out


def test_opening_again_and_again_does_not_pile_up(me, tmp_path):
    d, f, folder = me
    signal, reply = _chat_after_correlation(d, f)
    for _ in range(3):
        d2, f2, _ = start(tmp_path, folder)
        assert f2.text.count("接着上次的聊天") == 1 and f2.text.count(reply) == 1
        assert f2.text.count(signal) == 1 and "有关系。" not in f2.text


def test_at_lists_files_and_reads_the_one_picked(me):
    d, f, _ = me
    out = press(d, f, "@")
    assert "@1  调查问卷.txt" in out and "@2  焦虑问卷.sav" in out
    d.brain.script = [lambda box: box.call("read_document", {"name": "调查问卷.txt"})[0].get("text", "没读到")[2:6] + "。"] * 2
    press(d, f, "1 有几题", enter=True)
    assert d.pending and not d.chat["read"]
    assert "焦虑量表。" in ask(d, f, "可以")
    assert "@调查问卷.txt 有几题" in d.brain.heard[0][1]
    press(d, f, "@")
    assert "要换成 焦虑问卷.sav" in press(d, f, "2", enter=True)
    assert d.pending and not f.ran
    ask(d, f, "2")
    assert not d.pending and not f.ran


def test_cursor_goes_back_when_the_window_comes_forward(me):
    d, f, _ = me
    front, put = [False], []
    d.window.front, d.window.box = lambda: front[0], lambda *a: put.append(a)
    d.draw()
    d.tick()
    assert len(put) == 1
    front[0] = True
    d.tick()
    d.tick()
    assert len(put) == 2 and put[0] == put[1]  # Correct the caret only once so the user stays in control.
    f.text = "/" + f.text  # Text was entered at the top.
    d.tick(), d.tick()
    assert "/resume" in f.text and f.text.startswith("数据与对话\n")
    assert "/* 你  打开 焦虑问卷.sav */" in f.text and f.text.endswith("\n> /\n")


# ---------- Choices and analysis plans ----------

def test_a_number_is_as_good_as_typing(me):
    d, f, _ = me
    d.brain.script = [lambda box: box.call("read_document", {"name": "调查问卷.txt"})[0]["text"][2:6] + "。"]
    ask(d, f, "2")
    assert d.pending and not d.brain.heard
    assert "/* 你  可以 */" in ask(d, f, "1") and "焦虑量表。" in f.text
    assert len(d.brain.heard) == 1 and not d.pending and not d._read_access


def test_ai_asks_with_options(me):
    d, f, _ = me

    def unsure(box):
        assert "waiting" in box.call("ask_user", {"question": "想看哪个分数？", "options": ["看焦虑", "看社会支持"]})[0]
        return ""
    d.brain.script = [unsure, lambda box: "好，看社会支持。"]
    out = ask(d, f, "帮我看看分数")
    assert "想看哪个分数？" in out and "○  看社会支持" in out and "▶" not in out
    assert d.choices == ["看焦虑", "看社会支持"]
    assert "只有 1 到 2" in ask(d, f, "7")
    ask(d, f, "2")
    assert "<user_message>\n看社会支持\n</user_message>" in d.brain.heard[1][1]
    assert "想看哪个分数？" in chats.recap(d.log) and "看社会支持" in chats.recap(d.log)
    assert d.brain.answer_reviews[0]["clarification"]["options"] == ["看焦虑", "看社会支持"]


BACK = "研究背景：大学生的焦虑问题越来越受到关注，已有研究认为社会支持能够缓解焦虑，女生的焦虑水平可能更高。" * 2 + "假设一，社会支持越高焦虑越低。假设二，社会支持在性别和焦虑之间起中介作用。"


def planner(h):
    ids = [x["id"] for x in h.d.setup["scales"]]
    bad = {"question": "x", "why": "y", "steps": [{"method": "ttest", "group": "没有", "targets": ids}]}
    h.send(BACK, "propose_plan", {"items": [bad]})
    assert "第 1 条不成立" in "".join(h.d.log[-1][1]) and not h.d.agreed and not h.f.ran
    good = {"question": "社会支持越高焦虑越低", "why": "两个都是分数，看是不是一起变", "steps": [{"method": "correlation", "targets": ids}]}
    h.send(BACK, "propose_plan", {"items": [good], "cannot": ["假设二是中介作用"]})
    assert h.d.agreed and not h.f.ran and not h.reviews
    return "\n".join(h.d.log[-1][1])


def test_background_becomes_a_plan_and_waits(typed, monkeypatch):
    d, f = typed.d, typed.f
    f.outputs = ["sav_correlation"]
    out = planner(typed)
    assert "方法：相关分析" in out and "Pearson" in out and "1 项未纳入方案" in out
    assert "社会支持越高焦虑越低" not in out and "假设二是中介作用" not in out
    assert not f.ran and d.agreed[0]["request"] == BACK and BACK in chats.recap(d.log)
    assert not d.chat["background"] and not typed.reviews
    original = typed.run
    original_review = interpretation.ask
    summaries = []

    def summary(text):
        reply = original(text)
        assert len(f.ran) == 1 and "completed_this_turn" in text and d._recent_result()["record_ref"] in text
        reply.final_response = "假设一得到支持。"
        return reply

    def review(owner, house, instructions, payload):
        request = json.loads(payload)
        if request.get("purpose") != "answer":
            return original_review(owner, house, instructions, payload)
        record = d._recent_result()
        assert owner is d and request["draft"] == "假设一得到支持。"
        assert [r["record_ref"] for r in request["records"]] == [record["record_ref"]]
        summaries.append(request["review_id"])
        return verdict(request, "explain", cite(record))

    monkeypatch.setattr(typed, "run", summary)
    monkeypatch.setattr(interpretation, "ask", review)
    typed.allow = True
    out = ask(d, f, "1")
    assert len(f.ran) == 1 and "r(321)" in out and "假设一得到支持" in out
    assert typed.reviews[0]["user_message"] == BACK
    assert len(summaries) == 1 and summaries[0] != typed.reviews[0]["review_id"]


def test_plan_requires_fresh_authorization_after_undo(typed):
    d, f = typed.d, typed.f
    f.outputs = ["sav_correlation"]
    planner(typed)
    typed.turn("什么是相关", lambda _: "先聊点别的。")
    assert not d.agreed
    ask(d, f, "/undo")
    assert d.sure and not d.agreed and not f.ran and not typed.reviews
    planner(typed)
    typed.allow = True
    ask(d, f, "1")
    assert len(f.ran) == len(typed.reviews) == 1 and "r(321)" in f.text


def test_plan_can_be_changed(typed):
    d, f = typed.d, typed.f
    planner(typed)
    assert "怎么改？" in ask(d, f, "2")
    typed.turn("加上性别比较", lambda _: "改好了。")
    assert not f.ran and not d.agreed and "加上性别比较" in typed.inputs[-1]
