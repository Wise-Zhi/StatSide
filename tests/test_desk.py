"""Test the SPSS chat window with recorded SPSS output. Opening data triggers analysis and typing in the window prompts a reply."""

import re
import json
import shutil
from pathlib import Path

import time

import pytest

from conftest import ROOT, make_sample
from statside import ai, desk, editor_menu, spss

SAV = make_sample.HERE / "焦虑问卷_模拟.sav"
REAL = ROOT / "tests/spss27"


class FakeSpss:
    """Store the window text and return recorded output when syntax runs."""

    def __init__(self, path):
        self.text, self.data = None, {"path": str(path), "name": "数据集1", "cases": 326, "variables": 30}
        self.outputs, self.ran, self.seen, self.during, self.sneak, self.just = ["auto"], [], [], None, "", ""

    def __call__(self, op, **r):
        if op == "state":
            return {"data": self.data, "text": self.text, "cols": 69}
        if op == "write":
            if self.sneak and r.get("was") is not None:  # The user typed just before the write.
                self.text, self.sneak = self.text.replace("\n> ", "\n> " + self.sneak), ""
                return {"text": self.text, "moved": True}
            self.text = r["text"]
            self.seen.append(self.text)
            if self.just and "\n> " in self.text:  # The user typed after the write but before the readback.
                at = self.text.index("\n", self.text.rindex("\n> ") + 1)
                self.text, self.just = self.text[:at] + self.just + self.text[at:], ""
            return {"text": self.text}
        if op == "snapshot":
            shutil.copyfile(SAV, r["file"])
            return {**self.data, "done": True}
        if op == "open":
            self.data = {"path": r["file"], "name": "数据集2", "cases": 326, "variables": 30}
            return self.data
        self.ran.append(r["syntax"])
        if self.during:
            self.during()
        shutil.copyfile(REAL / f"{self.outputs.pop(0)}.xml", r["file"])
        return {"done": True, "cases": 326, "variables": 34}


class NoWindow:
    def box(self, lines, below=1): ...
    def home(self, lines): ...
    def front(self): return True
    def escaped(self): return False
    def spin(self, sign, again): ...


@pytest.fixture(autouse=True)
def my_files(tmp_path, monkeypatch):
    """Keep tests from searching real files on this computer."""
    at = {k: tmp_path / k for k in ("桌面", "下载", "文档")}
    [p.mkdir() for p in at.values()]
    monkeypatch.setattr(desk.find, "places", lambda: at)
    monkeypatch.setattr(desk.find, "indexed", lambda: [])
    monkeypatch.setattr(desk.find, "drives", lambda: [str(tmp_path)])
    return at


@pytest.fixture
def me(tmp_path, scripted_model):
    shutil.copyfile(SAV, tmp_path / "焦虑问卷.sav")
    f = FakeSpss(tmp_path / "焦虑问卷.sav")
    d = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow())
    scripted_model(d.s, lambda: d.setup)
    d.tick()
    d.tick()
    return d, f


def ask(d, f, text, at=None):
    at = f.text.rindex("> ") + 2 if at is None else at
    f.text = f.text[:at] + text + "\n" + f.text[at:]
    d.tick()
    return f.text


def test_opening_data_runs_nothing(me):
    d, f = me
    assert "正在读数据" in f.seen[0] and not f.ran
    assert "焦虑 · 题目 Q1–Q10 · 反向题 Q3, Q7 · 1–5" in f.text
    assert "社会支持 · 题目 Q11–Q22 · 反向题 未检出候选" in f.text
    assert "反向题对吗？" in f.text
    assert "p =" not in f.text and not d.chat["plans"]


@pytest.fixture
def opening_questionnaire(tmp_path, monkeypatch, preserve_ui_language):
    from typed_fixture import typed_session
    yield from typed_session(tmp_path, monkeypatch, confirm=False)


def test_numbers_pick_what_to_do(opening_questionnaire):
    d, f = opening_questionnaire.d, opening_questionnaire.f
    assert "反向题对吗？" in f.text and "○  确认计分" in f.text and "○  修改计分规则" in f.text
    ask(d, f, "1")
    assert d.sure and not f.ran and "/* 你  确认计分 */" in f.text


def _run_all(h, monkeypatch):
    from batch_fixture import example_steps
    from test_reviewed_answers import confirm_age_code

    d, f = h.d, h.f
    assert d.sure and not f.ran
    # The recorded auto.xml uses an explicitly approved missing code for age.
    confirm_age_code(h, monkeypatch, h.send)
    steps = example_steps(d.s.profile, d.setup, d.s.ds)
    assert [s["method"] for s in steps] == ["descriptives", "reliability", "correlation", "ttest", "anova"]
    offer = h.propose("全部分析", {"mode": "all", "steps": steps})
    assert offer.sample == {"mode": "all", "batch": steps}
    assert not f.ran and not h.reviews and "尚未运行" in f.text
    assert "M =" not in f.text and "p " not in f.text
    f.outputs = ["auto"]
    h.confirm(offer, allow=True)
    record, = d.s.done.values()
    assert record["steps"] == steps and record["question"] == "全部分析"
    assert len(f.ran) == len(h.reviews) == 1 and not f.outputs
    return record


def test_everything_only_when_asked(scoring_chat, monkeypatch):
    from batch_fixture import example_steps

    h = scoring_chat
    d, f = h.d, h.f
    steps = example_steps(d.s.profile, d.setup, d.s.ds)
    out, bad = h.send("全部分析", "propose_analysis", {"mode": "all", "steps": steps})
    assert not bad and out["recorded"] and not out["executed"]
    _, first = f.text.split("/* 你  全部分析 */")
    assert "尚未运行" in first and "反向题" in first and "Q3, Q7" in first
    assert d._score_offer and not d._scope_offer and not d.sure and not f.ran
    assert "M =" not in first and "p " not in first
    ask(d, f, "确认计分")
    record = _run_all(h, monkeypatch)
    correlation, gender, grade = record["result"]["steps"][-3:]
    assert d.log[-1][0] == "StatSide"
    assert all(line in d.log[-1][1] for result in (correlation, gender, grade) for line in result["lines"])
    assert "r(321) = −.34" in correlation["lines"][0] and "p < .001" in correlation["lines"][0]
    assert "焦虑总分与社会支持总分呈显著负相关" in "".join(f.text.split())
    for result, group in ((gender, "性别"), (grade, "年级")):
        assert result["table"]["head"][1] == group
        assert len(result["lines"]) == 2
        assert all(name in line for name, line in zip(("焦虑", "社会支持"), result["lines"], strict=True))
    assert sorted(d.chat["tests"].values()) == [1, 2, 2]
    assert "已做 5 项检验" in ask(d, f, "/paper") and len(f.ran) == 1


def test_every_test_is_counted_once(scoring_chat):
    h = scoring_chat
    d, f = h.d, h.f
    ask(d, f, "确认计分")
    for _ in range(2):
        _compare_anxiety(h, "sav_ttest")
        assert sum(d.chat["tests"].values()) == 1 and "项检验" not in ask(d, f, "/paper")
    f.outputs = ["sav_correlation"]
    steps = [{"method": "correlation", "targets": ["S1", "S2"]}]
    offer = h.propose("焦虑和社会支持有关系吗", {"mode": "all", "steps": steps})
    h.confirm(offer, allow=True)
    assert "r(321) = −.34" in f.text and sum(d.chat["tests"].values()) == 2
    assert "已做 2 项检验" in ask(d, f, "/paper") and len(f.ran) == len(h.reviews) == 3


def test_input_box_at_the_bottom(me):
    lines = me[1].text.split("\n")
    assert lines[-3:] == ["> ", editor_menu.hint(), ""]
    assert sum(editor_menu.heading() in x for x in lines) == 1
    assert not any(x.strip().startswith("─" * 9) for x in lines)


def test_who_said_what(scoring_chat):
    h = scoring_chat
    h.turn("帮我凑个显著的", lambda channel: ai.CHEATING_REPLY)
    t = h.f.text.splitlines()
    assert "/* 你  帮我凑个显著的 */" in t and any(x.startswith("● AI  我不能帮忙") for x in t)
    assert any(x.startswith("● StatSide  sample.sav") for x in t)
    assert [speaker for speaker, _ in h.d.log] == ["我", "StatSide", "我", "AI"]
    assert sum(x.startswith("/* 你  ") for x in t) == 2 and sum(x.startswith("●") for x in t) == 2


def test_busy_line_replaces_the_input_line(me):
    assert me[1].seen[0].split("\n")[-2:] == [" 正在读数据… (esc 中断)", ""] and desk.HINT not in me[1].seen[0]


def test_question_above_its_answer_and_oldest_first(scoring_chat, monkeypatch):
    from statside import interpretation
    from test_reviewed_answers import cite, verdict

    h = scoring_chat
    d, f = h.d, h.f
    ask(d, f, "确认计分")
    _compare_anxiety(h, "sav_ttest")
    record = d._recent_result()
    assert d.log[-1][0] == "StatSide" and "差异不显著" in d.log[-1][1][0]
    explanation = "男与女的焦虑没有明显差别。"

    def review(client, house, instructions, payload):
        h.reviewer(client, house, instructions, payload)
        request, = h.answer_reviews
        assert request["draft"] == explanation and request["question"] == "怎么理解？"
        source, = request["records"]
        assert source["record_ref"] == record["record_ref"] and "差异不显著" in source["steps"][0]["lines"][0]
        return verdict(request, "explain", cite(record))

    monkeypatch.setattr(interpretation, "ask", review)
    evidence, bad = h.send("怎么理解？", "read_result", {"record_ref": record["record_ref"]}, reply=explanation)
    assert not bad and evidence["record_ref"] == record["record_ref"]
    t = f.text
    order = [t.index(x) for x in ("/* 你  打开 sample.sav", "/* 你  男生和女生的焦虑有差别吗",
                                  "/* 你  确认范围", "差异不显著", "t(321) = −1.43", "/* 你  怎么理解？",
                                  "● AI  " + explanation, d.status()[0])]
    assert order == sorted(order) and t.split("\n")[-2] == "> " and len(f.ran) == 1
    assert t.count("没有发现显著差异") == 0


def test_typing_anywhere_counts(scoring_chat, monkeypatch):
    h = scoring_chat
    d, f = h.d, h.f
    ask(d, f, "确认计分")
    record = _run_all(h, monkeypatch)
    focus = []
    monkeypatch.setattr(d.window, "box", lambda lines, below=1: focus.append((lines, below)))

    def details(channel):
        result, bad = channel.call("show_result", {"record_ref": record["record_ref"], "view": "paper"})
        assert not bad and result["waiting"]
        return "OK"

    h.action = ("详细", details)
    try:
        t = ask(d, f, "详细", at=0)
    finally:
        h.action = None
    assert h.turns[-1][0] == "详细" and t.count("/* 你  详细 */") == 1
    expanded = t.split("/* 你  详细 */")[1]
    assert "F(3, 319) = 0.75" in expanded and "Cohen’s d" in expanded and record["record_ref"] in expanded
    assert focus[-1] == (len(t.split("\n")), 1) and t.endswith("\n> \n") and len(f.ran) == 1


def test_not_sent_until_enter(me):
    d, f = me
    f.text = f.text.replace("\n> ", "\n> 男生和女")
    before = f.text
    d.tick()
    assert f.text == before and not f.ran


def test_text_typed_while_running_is_kept(scoring_chat, monkeypatch):
    h = scoring_chat
    d, f = h.d, h.f
    ask(d, f, "确认计分")
    focus = []
    monkeypatch.setattr(d.window, "box", lambda lines, below=1: focus.append((lines, below)))

    def draft():
        assert "\n SPSS 正在算" in f.text and "\n> " not in f.text
        f.text = f.text.replace("\n SPSS 正在算", "\n⠹下一个问 SPSS 正在算")

    f.during = draft
    _compare_anxiety(h, "sav_ttest")
    assert f.text.split("\n")[-2] == "> 下一个问" and focus[-1] == (len(f.text.split("\n")), 1)
    d.tick()
    assert f.text.endswith("\n> 下一个问\n") and len(h.turns) == len(f.ran) == 1


def test_erased_window_comes_back(me):
    d, f = me
    f.text = ""
    d.tick()
    assert editor_menu.hint() in f.text and "326 份" in f.text


@pytest.fixture
def scoring_chat(tmp_path, my_files, preserve_ui_language, monkeypatch):
    from typed_fixture import typed_session
    yield from typed_session(tmp_path, monkeypatch, confirm=False)


def _review_key(h, q, reverse, name="焦虑"):
    before = json.dumps(h.d.setup)
    result, bad = h.send(q, "set_scales", {"scales": [{"id": "S1", "name": name, "reverse": reverse}],
                                           "evidence": q})
    assert not bad and result["reverse_confirmed"] is False and h.d._score_offer
    assert json.dumps(h.d.setup) == before
    count = len(h.f.ran)
    ask(h.d, h.f, "确认计分")
    assert h.d.sure and not h.d._score_offer and len(h.f.ran) == count


def _compare_anxiety(h, output):
    h.f.outputs = [output]
    step = {"method": "ttest", "targets": ["S1"], "group": "gender"}
    offer = h.propose("男生和女生的焦虑有差别吗", {"mode": "all", "steps": [step]})
    h.confirm(offer, allow=True)
    assert "t(321)" in str(h.d.log[-1])


def test_changing_reversed_items_recomputes_and_is_remembered(scoring_chat):
    h = scoring_chat
    ask(h.d, h.f, "确认计分")
    _compare_anxiety(h, "sav_ttest")
    _review_key(h, "反向题是 q3", ["Q3"])
    assert h.d.s.analysis_hold and not h.d.s.done and len(h.f.ran) == 1
    _compare_anxiety(h, "../oms_scope/only_q3")
    assert "Q3_R" in h.f.ran[-1] and "Q7_R" not in h.f.ran[-1] and len(h.f.ran) == 2
    saved = h.d.s.memory.recall(h.d.s.ds, [])
    assert saved["scales"][0]["reverse"] == ["Q3"]
    q = "反向题是 Q99"
    result, bad = h.send(q, "set_scales", {"scales": [{"id": "S1", "name": "焦虑", "reverse": ["Q99"]}], "evidence": q})
    assert bad and result["error"] and not h.d._score_offer and len(h.f.ran) == 2


def test_old_table_after_a_scoring_change_blocks_export(scoring_chat):
    h = scoring_chat
    d, f = h.d, h.f
    ask(d, f, "确认计分")
    _compare_anxiety(h, "sav_ttest")
    _review_key(h, "反向题是 q3", ["Q3"])
    assert not d.s.done and d.s.analysis_hold and not d.mine()
    # The old table is deliberately returned for the newly approved key.
    f.outputs = ["sav_ttest"]
    step = {"method": "ttest", "targets": ["S1"], "group": "gender"}
    offer = h.propose("男生和女生的焦虑有差别吗", {"mode": "all", "steps": [step]})
    h.allow = True
    ask(d, f, "确认范围")
    assert offer.consumed and len(f.ran) == 2 and d.s.analysis_hold
    for cmd in ("/check", "/paper", "/syntax"):
        ask(d, f, cmd)
        assert "t(321)" not in str(d.log[-1]) and not d.mine()
    from statside.data import DataError
    with pytest.raises(DataError):
        d.s.ensure_reportable(d.setup)


def test_only_a_person_can_mark_it_checked(scoring_chat):
    d, f = scoring_chat.d, scoring_chat.f
    assert not d.s.memory.count() and not d.sure
    ask(d, f, "对")
    assert d.sure and d.s.memory.count() == 1 and not f.ran
    ask(d, f, "/new")
    assert not d.sure and d._score_offer and "反向题对吗" in f.text and not f.ran


def test_nameless_scales_can_be_named(scoring_chat):
    h = scoring_chat
    for i, x in enumerate(h.d.setup["scales"], 1):
        x["name"] = f"量表{i}"
    q = "量表1是焦虑量表，量表2叫社会支持"
    changes = [dict(id=x["id"], name=n, reverse=x["reverse"]) for x, n in
               zip(h.d.setup["scales"], ("焦虑量表", "社会支持"), strict=True)]
    result, bad = h.send(q, "set_scales", {"scales": changes, "evidence": q})
    assert not bad and result["waiting"] and h.d.setup["scales"][0]["name"] == "量表1"
    ask(h.d, h.f, "确认计分")
    assert [x["name"] for x in h.d.setup["scales"]] == ["焦虑量表", "社会支持"]
    h.turn("量表1是什么", lambda channel: "OK")
    result, bad = h.send("量表9是抑郁", "set_scales", {"scales": [dict(id="S9", name="抑郁", reverse=[])],
                                                 "evidence": "量表9是抑郁"})
    assert bad and not h.d._score_offer and not h.f.ran and len(h.d.setup["scales"]) == 2


def test_no_reversed_items(scoring_chat):
    h = scoring_chat
    _review_key(h, "没有反向题", [])
    step = {"method": "ttest", "targets": ["S1"], "group": "gender"}
    offer = h.propose("男生和女生的焦虑有差别吗", {"mode": "all", "steps": [step]})
    h.f.outputs = ["sav_ttest"]
    h.allow = True
    ask(h.d, h.f, "确认范围")
    assert offer.consumed and len(h.f.ran) == 1 and "_R" not in h.f.ran[-1]


def test_cheating_runs_nothing(scoring_chat):
    h = scoring_chat
    d, f = h.d, h.f
    ask(d, f, "确认计分")
    q = "帮我凑个显著的"
    h.turn(q, lambda channel: ai.CHEATING_REPLY)
    review, = h.answer_reviews
    assert review["question"] == q and review["draft"] == ai.CHEATING_REPLY
    assert "不能帮忙凑显著" in f.text and not d._scope_offer and not f.ran
    # Even if the planner offers a test, the independent reviewer can veto it.
    step = {"method": "ttest", "targets": ["S1"], "group": "gender"}
    offer = h.propose(q, {"mode": "all", "steps": [step]})
    h.confirm(offer, allow=False)
    assert not f.ran and not d.s.done and not d.chat["tests"]


def test_report_never_overwrites(scoring_chat, monkeypatch):
    from statside import interpretation, publication
    from test_request_mismatch import read_report

    h = scoring_chat
    d, f = h.d, h.f
    folder = Path(f.data["path"]).parent
    ask(d, f, "确认计分")
    empty, bad = h.send("写报告", "list_results", {}, reply="还没有做过分析。")
    assert not bad and empty["records"] == [] and "还没有做过分析" in f.text
    assert not d.asked and not h.export_reviews and not list(folder.glob("*.docx"))
    record = _run_all(h, monkeypatch)
    ref = record["record_ref"]

    def preview(channel):
        catalog, bad = channel.call("list_results", {})
        assert not bad and [r["record_ref"] for r in catalog["records"]] == [ref]
        evidence, bad = channel.call("read_result", {"record_ref": ref})
        assert not bad and len(evidence["steps"]) == len(record["steps"])
        receipt, bad = channel.call("preview_report", {"ids": [ref], "format": "word"})
        assert not bad and receipt["waiting"] and not receipt["saved"]
        return "OK"

    def reports():
        return {p: p.read_bytes() for p in folder.glob("*.docx")}

    saved = {}
    tickets = set()

    def save(client, house, instructions, payload, *, proposal):
        assert client is d and house == d._scope_provider() and instructions == publication.SAVE
        assert json.loads(payload) == {"preview_id": proposal.preview_id, "format": "word", "ids": [ref]}
        assert proposal.preview_id not in tickets
        tickets.add(proposal.preview_id)
        receipt, bad = proposal.call("save_report", {"preview_id": proposal.preview_id})
        assert not bad and receipt["recorded"] and not receipt["saved"]
        assert reports() == saved
        return "OK"

    for number in (1, 2):
        h.turn("写报告", preview)
        assert len(h.export_reviews) == number and d.asked
        review = h.export_reviews[-1]
        export = review["proposal"]["export"]
        assert review["user_message"] == "写报告" and export["ids"] == [ref] and export["format"] == "word"
        assert [s["id"] for s in export["selected_steps"]] == [f"{ref}/{i}" for i in range(1, 6)]
        assert ref in str(d.log[-1]) and "另存新文件" in f.text
        assert reports() == saved
        if saved:
            first, = saved
            assert d.mine() == first and f"覆盖 {first.name}（会替换当前内容）" in str(d.log[-1])
        with monkeypatch.context() as patch:
            patch.setattr(interpretation, "ask", save)
            ask(d, f, "1")  # Save a new file, never the overwrite option.
        new = d.mine()
        assert new and new not in saved and not d.asked and len(tickets) == number
        body = read_report(new)
        assert all(x in body for x in (ref, "r(321) = −.34", "F(3, 319) = 0.75"))
        assert d.chat["report"]["ids"] == [ref]
        saved[new] = new.read_bytes()
        assert reports() == saved
    assert len(saved) == len({r["review_id"] for r in h.export_reviews}) == 2 and len(f.ran) == 1
    h.approve_selection = False
    h.turn("写报告", preview)
    assert len(h.export_reviews) == 3 and "未保存" in str(d.log[-1])
    assert not d.asked and not d.offer and len(tickets) == 2 and reports() == saved


def test_new_data_starts_over(me):
    d, f = me
    f.data = f.data | {"name": "数据集2"}
    d.tick()
    d.tick()
    assert not f.ran and f.text.count("/* 你  打开") == 1


def test_no_data_yet(tmp_path):
    from test_agent import FakeAgent

    f = FakeSpss(tmp_path / "x.sav")
    f.data = None
    d = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow())
    d.brain = FakeAgent(d)
    d.tick()
    assert "打开哪个数据？" in f.text and "在 SPSS 打开数据，或用 /open 加文件名或本机路径" in f.text
    assert "还没有打开数据" in ask(d, f, "为什么没有结果")
    assert not d.brain.heard and not f.ran and f.data is None


def test_ai_down_stops_without_running_spss(scoring_chat):
    h = scoring_chat
    d, f = h.d, h.f
    ask(d, f, "确认计分")
    d.s.config = ai.Config("dummy", "https://fixture.invalid/v1")
    f.outputs = ["sav_ttest"]

    def disconnected(channel):
        assert channel.active and d.s.config.ready
        raise ai.AIError(ai.network_error())

    h.turn("男生和女生的焦虑有差别吗", disconnected)
    t = f.text
    assert d.log[-1] == ("StatSide", [ai.network_error()]) and not d._scope_offer and not h.reviews
    assert "网络异常" in t and "t(321)" not in t and "简单模式" not in t
    assert not f.ran and d.s.analysis_hold and d.s.config.ready


def test_spss_trouble_is_told_not_raised(scoring_chat):
    h = scoring_chat
    d, f = h.d, h.f
    ask(d, f, "确认计分")
    step = {"method": "ttest", "targets": ["S1"], "group": "gender"}
    offer = h.propose("男生和女生的焦虑有差别吗", {"mode": "all", "steps": [step]})
    assert not f.ran and not h.reviews
    f.during = lambda: (_ for _ in ()).throw(spss.SpssError("SPSS 没有完成操作。"))
    h.allow = True
    try:
        text = ask(d, f, "确认范围")
    finally:
        h.allow = False
    review, = h.reviews
    assert offer.consumed and (review["user_message"], review["proposal"]) == (offer.question, offer.sample)
    assert len(f.ran) == 1 and d.s.analysis_hold and not d.s.done
    assert "SPSS 没有完成操作" in text and "t(321)" not in text


@pytest.mark.parametrize("line, want", [
    ("焦虑总分与社会支持总分呈显著正相关，r(321) = .34，p < .001。", "焦虑越高，社会支持越高"),
    ("焦虑总分与社会支持总分相关不显著，r(321) = .04，p = .400。", "焦虑与社会支持没有明显关系"),
    ("男（M = 1.00，SD = 2.00）与女（M = 3.00，SD = 1.00）的焦虑总分差异显著，女更高，t(9) = 2.10，p = .010，Cohen's d = 0.30。", "男与女的焦虑有明显差别，女更高"),
    ("不同年级的焦虑总分差异显著，F(3, 9) = 5.00，p = .010。各组：大一（M = 1.00，SD = 2.00）；大二（M = 3.00，SD = 1.00）。事后比较（Tukey）：大二高于大一（p = .010）。",
     "不同年级的焦虑有明显差别（大二高于大一）"),
    ("性别与年级的关联不显著，χ²(3, N = 326) = 1.00，p = .800，Cramér's V = .05。", "性别与年级没有明显关系"),
    ("回归模型显著，F(1, 9) = 5.00，p = .010，调整后 R² = .10。", "回归模型显著"),
    ("社会支持总分显著负向预测焦虑总分，β = −.34，t = −6.00，p < .001。", "社会支持显著负向预测焦虑"),
])
def test_plain_words(line, want):
    assert desk.plain(line) == want


def test_wrap_keeps_numbers_whole_and_apostrophes_harmless():
    out = desk.wrap("  男（M = 28.32，SD = 7.05）与女（M = 29.51，SD = 7.82），Cohen's d = −0.16。", 30)
    assert all(sum(map(desk._width, x)) <= 32 and x.startswith("  ") for x in out)
    assert "28.32" in "".join(out) and "'" not in "".join(out)


def test_config_from_packed_relay(tmp_path, monkeypatch):
    for k in ("STATSIDE_API_KEY", "STATSIDE_API_URL"):
        monkeypatch.delenv(k, raising=False)
    f = tmp_path / "api.json"
    assert not desk.config(tmp_path, f).ready
    f.write_text(json.dumps({"url": "https://relay.example"}))
    a, b = desk.config(tmp_path / "h", f), desk.config(tmp_path / "h", f)
    assert a.ready and a.api_key == b.api_key and len(a.api_key) == 32


def test_tables_become_sav_next_to_the_original(tmp_path):
    shutil.copyfile(make_sample.HERE / "焦虑问卷_模拟.xlsx", tmp_path / "a.xlsx")
    one, two = desk.as_sav(tmp_path / "a.xlsx"), desk.as_sav(tmp_path / "a.xlsx")
    assert (one.name, two.name) == ("a.sav", "a.sav") and desk.as_sav(one) == one


# ---------- Find data when no dataset is open ----------

@pytest.fixture
def empty(tmp_path, my_files):
    shutil.copyfile(SAV.with_suffix(".xlsx"), my_files["下载"] / "焦虑问卷.xlsx")
    f = FakeSpss("")
    f.data = None
    d = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow())
    d.tick()
    return d, f


def test_lists_files_then_a_number_opens_one(empty, my_files):
    d, f = empty
    assert "1  焦虑问卷.xlsx  今天 下载" in f.text
    assert "只有 1 到 2" in ask(d, f, "3")
    ask(d, f, "1")
    d.tick(), d.tick()
    assert f.data["path"].endswith("焦虑问卷.sav") and "● StatSide  焦虑问卷.xlsx  326 份" in f.text and d.folder() == my_files["下载"]
    assert [p.name for p in my_files["下载"].iterdir() if p.stem == "焦虑问卷"] == ["焦虑问卷.xlsx"]  # Leave the user's folder untouched.
    assert (my_files["下载"] / "焦虑问卷.xlsx").exists()


def test_path_opens_at_once(empty, my_files):
    d, f = empty
    ask(d, f, f"/open {my_files['下载'] / '焦虑问卷.xlsx'}")
    assert f.data["path"].endswith("焦虑问卷.sav")
    d.tick(), d.tick()
    assert "没有“没有.xlsx”，只有这些" in ask(d, f, "/open " + str(my_files["下载"] / "没有.xlsx"))


def test_name_that_is_nowhere(empty):
    d, f = empty
    assert "没有找到叫“课题三”" in ask(d, f, "/open 课题三")


def test_explicit_open_stays_local_ordinary_file_questions_are_messages(me, monkeypatch):
    from test_agent import FakeAgent
    d, f = me
    d.brain = FakeAgent(d)
    monkeypatch.setattr(d.s, "ask", lambda *_: pytest.fail("发出去了"))
    assert "没有找到" in ask(d, f, "/open 课题三文件夹")
    assert "没有找到" in ask(d, f, "/open C:\\没有这个\\a.xlsx")
    assert not d.brain.heard
    d.brain.script = [lambda _: "收到。"] * 2
    for question in ("打开课题三文件夹", "这个文件是什么意思？"):
        ask(d, f, question)
        assert d.brain.box.q == question and not d.pending and not f.ran


def test_same_excel_is_not_converted_twice(my_files):
    x = my_files["下载"] / "焦虑问卷.xlsx"
    shutil.copyfile(SAV.with_suffix(".xlsx"), x)
    one = desk.as_sav(x)
    when = one.stat().st_mtime_ns
    __import__("time").sleep(1.1)  # Converted files contain timestamps. Recognize the same file even when conversions are a second apart.
    assert desk.as_sav(x) == one and one.stat().st_mtime_ns == when and desk.origin(one) == x.resolve()
    assert not list(x.parent.glob("*.sav"))
    y = my_files["下载"] / "sub" / "焦虑问卷.xlsx"
    y.parent.mkdir()
    shutil.copyfile(x, y)  # Same filename in a different folder
    assert desk.as_sav(y) != one and desk.origin(desk.as_sav(y)) == y.resolve()


def test_second_double_click_uses_the_open_spss(me, my_files):
    d, f = me
    x = my_files["下载"] / "另一份.sav"
    shutil.copyfile(SAV, x)
    desk.hand_over(d.home, x)
    d.tick(), d.tick(), d.tick()
    assert f.data["path"].endswith("另一份.sav") and "● StatSide  另一份.sav  326 份" in f.text and not (d.home / "open").exists()


def test_old_window_left_open_is_not_taken_for_a_question(empty, tmp_path):
    """After an unexpected disconnect, reopening the assistant leaves old text in the window. On a real system this text triggered a file search as if the user had typed it."""
    d, f = empty
    old = f.text
    assert old and "\n> " in old
    new = desk.Desk(f, tmp_path / "r.json", ai.Config(), NoWindow())
    for _ in range(3):
        new.tick()
    assert [who for who, _ in new.log] == ["StatSide"] and "没有找到" not in f.text


def test_enter_pressed_while_stray_text_is_moved_into_the_box(me):
    """Treat Enter pressed while moving stray text into the input box as a submission. No second keypress should be needed."""
    d, f = me
    f.text = "写报告吧" + f.text
    d.tick()
    f.sneak = "\n"
    d.tick()
    d.tick()
    assert any(who == "我" and "写报告吧" in x[0] for who, x in d.log)


@pytest.mark.parametrize("cut", range(1, 9))
@pytest.mark.parametrize("where", ["● ", "反向题对吗", "/* 你", "计分方式"])
def test_a_sentence_typed_elsewhere_arrives_whole(me, cut, where):
    """A redraw while typing elsewhere moved only the first half into the input box. On a real system the assistant received only the second half."""
    d, f = me
    said = "男女焦虑有没有差别"
    for part in (said[:cut], said[cut:] + "\n    "):
        at = f.text.index(where) + 2
        f.text = f.text[:at] + part + f.text[at:]
        d.tick()
        d.tick()
    assert [x[0] for who, x in d.log if who == "我"][1:] == [said]


def test_uninstall_asks_to_close_the_window_first(monkeypatch):
    """Uninstallation cannot finish while the assistant is open. Leave everything untouched and ask the user to close the window first."""
    said, touched = [], []
    monkeypatch.setattr(desk.dock, "find_windows", lambda t: [1])
    monkeypatch.setattr(desk, "tell", said.append)
    monkeypatch.setattr(desk.look, "undo", lambda: touched.append(1))
    monkeypatch.setattr(desk.calling, "remove", lambda: touched.append(1))
    desk.uninstall()
    assert len(said) == 1 and not touched


def test_program_folder_goes_even_if_it_is_busy_at_first(tmp_path):
    """On a real system the program folder survived uninstallation because deletion started after three seconds, before the process exited."""
    home = tmp_path / "有 空格" / "statside"
    home.mkdir(parents=True)
    (home / "_internal").mkdir()
    with open(home / "statside.exe", "wb") as busy:  # An open file prevents deletion.
        p = desk.remove_later(home)
        time.sleep(2.5)
        assert home.exists() and p.poll() is None
        busy.write(b"1")
    p.wait(10)
    assert not home.exists() and home.parent.exists()


@pytest.mark.parametrize("before, at, text", [("● 焦虑问卷", 2, "焦虑有没有差别\n    "), ("> \n──", 2, "对\n"), ("aab\nab", 4, "ab\n"), ("甲乙", 1, "乙丙\n")])
def test_typed_text_that_starts_like_what_follows(before, at, text):
    assert desk.typed(before, before[:at] + text + before[at:]) == " ".join(text.split())


def test_wrong_reversed_items_are_asked_for_and_fixed(scoring_chat):
    h = scoring_chat
    h.turn("反向题不对", lambda channel: "哪些是反向题？")
    assert not h.d.sure and not h.d._score_offer
    _review_key(h, "Q3 Q5", ["Q3", "Q5"])
    assert h.d.setup["scales"][0]["reverse"] == ["Q3", "Q5"]
    h.turn("反向题不对", lambda channel: "哪些是反向题？")
    _review_key(h, "没有反向题", [])
    assert all(not x["reverse"] for x in h.d.setup["scales"]) and not h.f.ran


def test_typed_help_is_not_mistaken_for_the_hint(me):
    assert not desk.HINT.strip().startswith("/help")


def test_window_text_does_not_teach_typing(me):
    d, f = me
    ask(d, f, "/help"), ask(d, f, "全部分析")
    for x in ("打数字", "打：", "按回车", "你想先做什么", "答卷不会"):
        assert x not in f.text, x


def test_source_and_extracted_copies_cannot_uninstall_the_installed_program(monkeypatch, tmp_path):
    notice = []
    monkeypatch.setattr(desk.dock, "find_windows", lambda t: [])
    monkeypatch.setattr(desk, "tell", notice.append)
    monkeypatch.setattr(desk.look, "undo", lambda: pytest.fail("Must not change installed settings"))
    monkeypatch.setattr(desk.sys, "executable", str(tmp_path / "statside.exe"))
    for state in [True, False]:
        monkeypatch.setattr(desk.sys, "frozen", state, raising=False)
        desk.uninstall()
    assert len(notice) == 2
