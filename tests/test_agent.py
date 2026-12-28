"""Test chat with a scripted AI and recorded SPSS output. Verify consent before reading documents, SPSS as the sole source of numbers, and chat persistence and resumption."""

import re
import json
import shutil
import urllib.error
import urllib.request

import pytest

from statside import agent, ai, chats, desk, spss, tools
from test_desk import SAV, FakeSpss, NoWindow, ask, my_files  # noqa: F401

DOC = "一、焦虑量表共10题，其中第3、7小题为反向计分题。二、社会支持量表共12题，全部正向计分。"


class FakeAgent:
    """Run scripted tool calls. Each script takes the toolbox and returns the reply text."""

    def __init__(self, d):
        self.box, self.live, self.script, self.heard = agent.Box(d), {}, [], []

    def __call__(self, d):
        return self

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
    assert "2  读 调查问卷.txt 来核对" in f.text and not d.brain.heard

    def script(box):
        assert "焦虑量表共10题" in box.call("read_document", {"name": "调查问卷.txt"})[0]["text"]
        assert rename(box)[1] is False
        return "照问卷设好了。"
    d.brain.script = [script]
    out = ask(d, f, "可以")
    assert "依据：“第3、7小题为反向计分题”" in out and out.count("小题为反向计分题") == 1
    assert not d.sure and d.setup["scales"][0]["name"] == "焦虑情绪"
    ask(d, f, "对")
    assert d.sure


def test_same_as_the_guess_still_shows_the_evidence(me, tmp_path):
    d, f, folder = me
    d.brain.script = [lambda box: (box.call("read_document", {"name": "调查问卷.txt"}), box.call("set_scales", {
        "evidence": "第3、7小题为反向计分题", "scales": [{k: x[k] for k in ("id", "name", "reverse")} for x in box.desk.setup["scales"]]}), "核对过了。")[-1]]
    out = ask(d, f, "可以")
    assert "和我认出来的一样" in out and "依据：“第3、7小题为反向计分题”" in out and "对的话回“对”" in out
    d2, f2, _ = start(tmp_path, folder)  # Save chats even if the user's only reply was consent.
    assert d2.chat["id"] == d.chat["id"] and d2.chat["read"] == ["调查问卷.txt"]


def test_no_means_no(me):
    d, f, _ = me
    assert "好，不读" in ask(d, f, "不用")
    assert not d.brain.heard and d.chat["read"] == []


def test_asks_when_the_ai_wants_a_document(me):
    d, f, _ = me
    ask(d, f, "不用")

    def curious(box):
        got = box.call("read_document", {"name": "调查问卷.txt"})[0]
        assert "waiting" in got and "焦虑" not in json.dumps(got, ensure_ascii=False)
        assert "waiting" in box.call("list_project", {})[0]
        return "我想看问卷。"
    d.brain.script = [curious, lambda box: box.call("read_document", {"name": "调查问卷.txt"})[0]["text"][:9] + "。"]
    assert "里面的文字会发给 AI" in ask(d, f, "哪几题是反着算分的")
    assert "焦虑量表" in ask(d, f, "可以")
    assert "哪几题是反着算分的" in d.brain.heard[1][1]


def test_scales_need_a_real_quote(me):
    d, f, _ = me

    def liar(box):
        assert "找不到" in rename(box, "第5题反向计分")[0]["error"]
        return "没设成。"
    d.brain.script = [liar]
    before = json.dumps(d.setup)
    ask(d, f, "帮我设好反向计分")
    assert json.dumps(d.setup) == before


def test_sentences_come_from_spss_and_made_up_numbers_go(me):
    d, f, _ = me

    def script(box):
        steps = desk.auto_steps(box.desk.s.profile, box.desk.setup, box.desk.s.ds)
        got = box.call("analyse", {"question": "都看看", "steps": steps})[0]
        assert got["results"]
        return "焦虑和社会支持有关系。一共有 321 人。女生平均 88.88 分。p 是 .155。"
    d.brain.script = [script]
    out = ask(d, f, "焦虑和社会支持有没有关系")
    last = out[out.rindex("▌ 你  焦虑和社会支持"):]
    assert "论文写法参考" not in last and "r(321)" in last and "人没答" in last
    assert "321 人" not in last and "88.88" not in last and "p 是 .155" in last and "我删掉了" in last


def test_numbers_guard():
    ok = lambda x: agent.honest(x, "t(321) = 1.43，p = .155 共323", {323, 326})
    assert ok("用了 323 人。") == ("用了 323 人。", False)
    assert ok("用了 321 人。") == ("", True)
    assert ok("p = 0.155，不显著。")[1] is False and ok("占 40%。好的。") == ("好的。", True)
    assert ok("第 3 题反向，分 2 组。Q4_5 没答。")[1] is False


@pytest.mark.parametrize("bad", [
    "两者的平均分很接近，这个差异属于小的程度，基本可以看作没有差异。",
    "所以两组完全一样。",
    "The groups are essentially identical.",
    "This proves there is no difference.",
])
def test_no_equivalence_claim_after_an_ordinary_t_test(me, bad):
    d, f, _ = me
    f.outputs = ["sav_ttest"]

    def script(box):
        box.call("analyse", {"question": "焦虑", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]})
        return "男生和女生的焦虑总分没有显著差别。" + bad
    d.brain.script = [script, lambda box: "不能据此说两组完全一样。"]
    ask(d, f, "男生和女生的焦虑总分有差别吗")
    answer = "\n".join(d.log[-1][1])
    assert bad not in answer and "不能证明两组相同" in answer
    assert "p = .155" in answer and "Cohen's d = −0.16" in answer
    ask(d, f, "那能说明他们一样吗")
    assert d.log[-1][1] == ["不能据此说两组完全一样。"] and len(f.ran) == 1


def test_reliability_is_not_validity_and_repeated_totals_are_shown_once(me, monkeypatch):
    from xml.etree import ElementTree as ET
    import test_desk
    d, f, folder = me
    # Extract reliability and descriptive statistics for both scales and replay them in question order.
    root = ET.parse(test_desk.REAL / "auto.xml").getroot()
    root[:] = [e for cmd in ("Reliability", "Descriptives") for e in root if e.get("command") == cmd]
    (folder / "two_scales.xml").write_bytes(ET.tostring(root, encoding="utf-8"))
    monkeypatch.setattr(test_desk, "REAL", folder)
    f.outputs = ["two_scales"]

    def script(box):
        steps = [{"method": method, "targets": ["S1", "S2"]} for method in ("reliability", "descriptives")]
        got, bad = box.call("analyse", {"question": "问卷", "steps": steps})
        assert not bad, got
        return "两个量表的内部一致性都很好。两个量表都可以放心使用。焦虑总分的平均分约为29，社会支持总分的平均分约为56。"
    d.brain.script = [script]
    ask(d, f, "两个量表的内部一致性和描述统计")
    a = "\n".join(d.log[-1][1])
    assert "放心使用" not in a and "效度" in a
    assert "SPSS 没给过" not in a and "约为29" not in a and "28.96" in a and "55.56" in a
    assert a.count("Q5") == 1 and "323" in a and "326" in a


def test_correlation_does_not_prove_causality(me):
    d, f, _ = me
    f.outputs = ["sav_correlation"]

    def script(box):
        box.call("analyse", {"question": "相关", "steps": [{"method": "correlation", "targets": ["S1", "S2"]}]})
        return "两者呈负相关。这证明提高社会支持就能降低焦虑。"
    d.brain.script = [script]
    ask(d, f, "焦虑和社会支持有关吗")
    a = "\n".join(d.log[-1][1])
    assert "这证明提高" not in a and "因果" in a and "r(321) = −.34" in a


def test_limits_preserve_existing_cautions_and_user_wording():
    facts = ["焦虑量表 Cronbach's α = .88。", "焦虑总分差异不显著，t(321) = −1.43，p = .155。",
             "焦虑总分与社会支持总分呈显著负相关，r(321) = −.34，p < .001。"]
    for text in ("并不等于“男生女生完全一样”。", "不能证明提高社会支持就能降低焦虑。",
                 "这不代表量表可以放心使用。", "This does not prove there is no difference.",
                 "Can we assume the groups are identical?", "The mean scores were close."):
        assert agent.qualify(text, facts) == text
    assert agent.qualify("两组完全一样。", []) == "两组完全一样。"
    for text in ("两组差异并不显著，所以两组完全一样。", "The result is not significant, so the groups are identical.",
                 "两组差异不显著，说明两组之间没有任何差异。"):
        assert "不能证明两组相同" in agent.qualify(text, facts)


def test_no_reanalysis_for_followup_on_pair_count(me):
    d, f, _ = me
    f.outputs = ["sav_correlation"]

    def script(box):
        box.call("analyse", {"question": "相关", "steps": [{"method": "correlation", "targets": ["S1", "S2"]}]})
        return "两者呈负相关。"
    d.brain.script = [script, lambda b: "用了 323 人。", lambda b: "用了 321 人。", lambda b: "用了 323 人。"]
    ask(d, f, "焦虑和社会支持有关吗")
    ask(d, f, "这次分析用了多少人")
    assert d.log[-1][1] == ["用了 323 人。"] and len(f.ran) == 1
    ask(d, f, "再说一遍人数")
    assert "321 人" not in " ".join(d.log[-1][1])
    ask(d, f, "/new")
    ask(d, f, "这次分析用了多少人")
    assert "323 人" not in " ".join(d.log[-1][1]) and len(f.ran) == 1


def test_agent_shortening_question_does_not_erase_explicit_t_contrast(me):
    d, f, _ = me
    f.outputs = ["sav_ttest"]

    def script(box):
        value, error = box.call("analyse", {"question": "比较焦虑", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]})
        assert not error
        assert value["results"][0]["groups"] == [175, 148]
        return "男女差异没有达到显著。"
    d.brain.script = [script]
    ask(d, f, "独立样本 Welch 检验比较焦虑，女生减男生")
    got = "\n".join(d.log[-1][1])
    assert "Welch" in got and "319.663" in got and "女 − 男" in got
    _, steps = d.chat["plans"][-1]
    assert steps[0]["row"] == "welch" and steps[0]["order"] == [2, 1]


def test_repeat_group_counts_from_the_viewer_when_the_model_omits_them(me):
    d, f, _ = me
    f.outputs = ["sav_ttest"]

    def script(box):
        box.call("analyse", {"question": "焦虑", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]})
        return "男女差异没有达到显著。"
    d.brain.script = [script, lambda b: "321 是自由度。", lambda b: "已经列出。", lambda b: "没有新的数据。"]
    ask(d, f, "比较男女焦虑总分")
    ask(d, f, "刚才的独立样本检验用了多少人？321是人数吗？只看刚才的结果，不要重算。")
    a = "\n".join(d.log[-1][1])
    assert all(x in a for x in ("321 是自由度", "n = 323", "男 148", "女 175", "df = 321"))
    assert "n = 323" in d.brain.heard[-1][1]
    assert '"ttest"' in d.brain.heard[-1][1] and '"valid_n"' in d.brain.heard[-1][1]
    assert not d._group_counts("整个数据有多少人") and not d._group_counts("How many in the original dataset?")
    assert "n = 323" in d._group_counts("How many participants in that t test?")[0]
    ask(d, f, "刚才的相关分析用了多少人")
    assert "男 148" not in " ".join(d.log[-1][1])
    ask(d, f, "/new")
    ask(d, f, "刚才的独立样本检验用了多少人")
    assert "男 148" not in " ".join(d.log[-1][1]) and len(f.ran) == 1


def test_compact_repeated_stats_and_unfounded_predictions(me):
    d, f, _ = me
    f.outputs = ["sav_ttest"]
    long = ("男女生焦虑总分的差别不显著，也就是说在这批数据里看不出性别间存在这种差异。"
            "效应量 Cohen's d 是 −0.16，按通常标准这属于很小的差异，因此即使扩大样本后差异仍可能存在，其幅度也会很小。"
            "另外，不显著只能说明这次没有检出差异，不能证明男生女生一定一样。")

    def script(box):
        box.call("analyse", {"question": "焦虑", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]})
        return long
    d.brain.script = [script, lambda b: "只有一次的结果，不能预测扩大样本后差异会很小。"]
    ask(d, f, "那男生和女生的焦虑总分有差别吗？顺便说说差别大不大。")
    a = "\n".join(d.log[-1][1])
    assert "也会很小" not in a and "差异不显著" in a and "不能证明两组相同" in a
    assert a.count("Cohen's d") == 1 and "合并标准差" in a and "p = .155" in a
    ask(d, f, "如果扩大样本呢")
    assert d.log[-1][1] == ["只有一次的结果，不能预测扩大样本后差异会很小。"] and len(f.ran) == 1


@pytest.mark.parametrize("unverified", [False, True])
def test_compact_reliability_does_not_repeat_the_table_or_offer_publication(me, monkeypatch, unverified):
    from xml.etree import ElementTree as ET
    import test_desk
    d, f, folder = me
    root = ET.parse(test_desk.REAL / "auto.xml").getroot()
    root[:] = [e for cmd in ("Reliability", "Descriptives") for e in root if e.get("command") == cmd]
    (folder / "scales.xml").write_bytes(ET.tostring(root, encoding="utf-8"))
    monkeypatch.setattr(test_desk, "REAL", folder)
    f.outputs = ["scales"]

    def script(box):
        steps = [{"method": m, "targets": ["S1", "S2"]} for m in ("reliability", "descriptives")]
        box.call("analyse", {"question": "问卷", "steps": steps})
        if unverified:
            return ("一般达到 .70 就算可靠。题目大致测量同一种东西，结果比较稳定。"
                    "随后我计算了各自的平均分和标准差，平均分反映这两个样本的大致水平，标准差显示每人得分与平均分相差多少。"
                    "内部一致性只说明题目之间彼此一致，并不等于量表 measuring 的就是它声称要测的东西。")
        return ("焦虑量表的内部一致性为 .88，社会支持量表的内部一致性为 .90。"
                "焦虑量表的均分为 28.96，社会支持量表的均分为 55.56，两个量表各自的标准差分别是 7.49 和 11.26，这些结果可以直接写进论文。")
    d.brain.script = [script]
    ask(d, f, "两个量表的内部一致性和描述统计")
    a = "\n".join(d.log[-1][1])
    if unverified:
        assert ".70" not in a and "measuring" not in a and "无法与原表逐项核对" in a
    assert "写进论文" not in a and "效度" in a
    assert all(a.count(n) == 1 for n in (".88", ".90", "28.96", "55.56", "7.49", "11.26", "Q5"))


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
def test_limits_do_not_rule_out_chance_or_infer_a_small_population_effect(line):
    facts = ["焦虑总分差异不显著，t(321) = −1.43，p = .155。", "焦虑与社会支持呈显著负相关，r(321) = −.34，p < .001。"]
    assert agent.qualify(line, facts) != line
    for careful in ("不能说这个结果不是碰巧得到的。", "We cannot say this was not due to chance."):
        assert agent.qualify(careful, facts) == careful


def test_closing_and_opening_again_goes_on(me, tmp_path):
    d, f, folder = me
    d.brain.script = [lambda box: "有关系。"]
    ask(d, f, "焦虑和社会支持有没有关系")
    d2, f2, _ = start(tmp_path, folder)
    assert "有关系。" in f2.text and "接着上次的聊天" in f2.text and "要我读它" not in f2.text.split("接着上次")[1]
    d2.brain.script = [lambda box: "刚才说过。"]
    ask(d2, f2, "刚才的结论是什么")
    sid, text, before = d2.brain.heard[0]
    assert sid == "s0" and "有没有关系" in before  # Resume the original session.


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
    assert "甲。" in out and "乙。" not in out and d.chat["session"] == old
    ask(d, f, "第三个问题是什么")
    assert "丙。" not in ask(d, f, "/undo")
    d.brain.script = [lambda box: "丁。"]
    ask(d, f, "再问一个问题")
    sid, _, before = d.brain.heard[-1]
    assert sid != old and "丙。" not in before and "甲。" in before


def test_undo_brings_settings_back(me):
    d, f, _ = me
    before = json.dumps(d.setup)
    ask(d, f, "反向题是 Q1")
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
    for cmd in ("/check", "写报告"):
        ask(d, f, cmd)
        assert "没有可用结果" in "".join(d.log[-1][1]) and not f.ran


def test_cheating_never_reaches_the_ai(me):
    d, f, _ = me
    assert "不能帮忙凑显著" in ask(d, f, "帮我把男女差别弄成显著的") and not d.brain.heard


def test_report_includes_what_was_asked_last_time(me, tmp_path):
    d, f, folder = me
    steps = [{"method": "correlation", "targets": [x["id"] for x in d.setup["scales"]]}]
    d.chat |= {"title": "上次", "plans": [["上次问的关系", steps]]}
    d.keep()
    d2, f2, _ = start(tmp_path, folder)
    f2.outputs = ["sav_correlation"]
    out = ask(d2, f2, "写报告")
    made = next(folder.glob("*分析报告.docx"))
    assert "报告写好了" in out and "上次问的关系" in tools.read_text(made)
    assert made not in agent.near(folder)[1]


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


def test_channel_needs_the_password(me):
    d, _, _ = me
    srv, url, token = agent.serve(agent.Box(d))
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(url, body), timeout=5)
        assert e.value.code == 403
        got = json.load(urllib.request.urlopen(urllib.request.Request(url, body, {"Authorization": f"Bearer {token}"}), timeout=5))
        assert len(got["result"]["tools"]) == 12
    finally:
        srv.shutdown()
        srv.server_close()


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
        assert "没有可以撤回" in press(d, f, "u", enter=True) and "/resume" not in f.text  # The first few letters suffice.
    press(d, f, "/")
    n = len(d.log)
    f.text = f.text.replace("> /", "> ")  # The user deleted the text again.
    d.tick()
    assert "/resume" not in f.text and desk.HINT in f.text and len(d.log) == n


def test_letters_typed_while_the_menu_opens_are_not_lost(me):
    d, f, _ = me
    press(d, f, "/")
    f.text = "r" + f.text  # The caret is still at the top.
    assert "▌ 你  /" not in press(d, f, "es")  # Wait for Enter before acting.
    assert "▌ 你  /resume" in press(d, f, "ume", enter=True)
    f.sneak = "n"
    out = press(d, f, "/")
    assert "\n> /n\n" in out


def test_opening_again_and_again_does_not_pile_up(me, tmp_path):
    d, f, folder = me
    d.brain.script = [lambda box: "有关系。"]
    ask(d, f, "焦虑和社会支持有没有关系")
    for _ in range(3):
        d2, f2, _ = start(tmp_path, folder)
    assert f2.text.count("接着上次的聊天") == 1 and "有关系。" in f2.text


def test_at_lists_files_and_reads_the_one_picked(me):
    d, f, _ = me
    out = press(d, f, "@")
    assert "@1  调查问卷.txt" in out and "@2  焦虑问卷.sav" in out
    d.brain.script = [lambda box: box.call("read_document", {"name": "调查问卷.txt"})[0].get("text", "没读到")[2:6] + "。"]
    assert "焦虑量表。" in press(d, f, "1 有几题", enter=True)  # The user chose this explicitly. Skip the second prompt.
    assert "@调查问卷.txt 有几题" in d.brain.heard[0][1]
    press(d, f, "@")
    assert "打开 焦虑问卷.sav" in press(d, f, "2", enter=True)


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
    assert "/resume" in f.text and f.text.startswith("▌ 你  打开")


# ---------- Choices and analysis plans ----------

def test_a_number_is_as_good_as_typing(me):
    d, f, _ = me
    d.brain.script = [lambda box: box.call("read_document", {"name": "调查问卷.txt"})[0]["text"][2:6] + "。"]
    assert "▌ 你  可以" in ask(d, f, "2") and "焦虑量表。" in f.text


def test_ai_asks_with_options(me):
    d, f, _ = me

    def unsure(box):
        assert "waiting" in box.call("ask_user", {"question": "想看哪个分数？", "options": ["看焦虑", "看社会支持"]})[0]
        return ""
    d.brain.script = [unsure, lambda box: "好，看社会支持。"]
    out = ask(d, f, "帮我看看分数")
    assert "想看哪个分数？" in out and "2  看社会支持" in out
    assert "只有 1 到 2" in ask(d, f, "7")
    ask(d, f, "2")
    assert "用户说：看社会支持" in d.brain.heard[1][1]


BACK = "研究背景：大学生的焦虑问题越来越受到关注，已有研究认为社会支持能够缓解焦虑，女生的焦虑水平可能更高。" * 2 + "假设一，社会支持越高焦虑越低。假设二，社会支持在性别和焦虑之间起中介作用。"


def planner(box):
    ids = [x["id"] for x in box.desk.setup["scales"]]
    bad = {"question": "x", "why": "y", "steps": [{"method": "ttest", "group": "没有", "targets": ids}]}
    assert "第 1 条不成立" in box.call("propose_plan", {"items": [bad]})[0]["error"] and not box.wants
    good = {"question": "社会支持越高焦虑越低", "why": "两个都是分数，看是不是一起变", "steps": [{"method": "correlation", "targets": ids}]}
    box.call("propose_plan", {"items": [good], "cannot": ["假设二是中介作用"]})
    return ""


def test_background_becomes_a_plan_and_waits(me):
    d, f, _ = me
    f.outputs = ["sav_correlation"]
    d.brain.script = [planner, lambda box: "假设一得到支持。"]
    out = ask(d, f, BACK)
    assert "社会支持越高焦虑越低" in out and "方法：相关分析" in out and "假设二是中介作用" in out
    assert not f.ran and d.chat["background"] == BACK  # Take no action until the user agrees.
    out = ask(d, f, "1")
    assert len(f.ran) == 1 and "r(321)" in out and "假设一得到支持" in out


def test_plan_survives_a_check_and_an_undo(me):
    d, f, _ = me
    f.outputs = ["sav_correlation"]
    d.brain.script = [planner, lambda box: "先聊点别的。", lambda box: "假设一得到支持。"]
    ask(d, f, BACK)
    assert "记住了" in ask(d, f, "对") and d.sure
    ask(d, f, "什么是相关")
    assert not d.agreed
    ask(d, f, "/undo")
    assert d.agreed and not f.ran
    ask(d, f, "1")
    assert len(f.ran) == 1 and "假设一得到支持" in f.text


def test_plan_can_be_changed(me):
    d, f, _ = me
    d.brain.script = [planner, lambda box: "改好了。"]
    ask(d, f, BACK)
    assert "怎么改？" in ask(d, f, "2")
    ask(d, f, "加上性别比较")
    assert not f.ran and "加上性别比较" in d.brain.heard[1][1]
