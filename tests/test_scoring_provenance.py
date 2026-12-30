"""A legacy 'sure' bit could have been produced by a question. Never upgrade it to consent."""
from copy import deepcopy
import json

from test_agent import me, start  # noqa: F401
from test_desk import ask, my_files  # noqa: F401
from statside import chats, file_consent


def test_old_reverse_setting_and_deleted_permission_do_not_become_approval(me):
    d, f, _ = me
    old = deepcopy(d.chat)
    setup = deepcopy(d.setup)
    setup["scales"][0]["reverse"] = ["Q3"]
    old.update(setup=setup, sure=True, why="Q3是反向题吗？", full=[], choices=["对"], agreed=[{}],
               session="old", read=["调查问卷.txt"], lang="zh")
    assert d._restore(old)
    assert not d.sure
    assert d.setup["scales"][0]["reverse"] == ["Q3"]
    assert not d.chat["read"] and not d.chat["session"]
    assert not d.choices and not d.agreed and not f.ran
    assert old["sure"] and old["session"] == "old" and old["read"]
    assert not d._read_access and not d.pending and not d._score_offer
    ask(d, f, "@调查问卷.txt")
    assert isinstance(d.pending, file_consent.Request) and d.pending.kind == "read"
    assert d.pending.path.name == old["read"][0] and not d._read_access and not d.brain.heard
    ask(d, f, "不用")
    assert not d.pending and not d._read_access and not d.chat["read"] and not d.brain.heard


def test_legacy_memory_is_only_a_suggestion(me, tmp_path):
    d, f, folder = me
    old = deepcopy(d.setup)
    old["scales"][0]["reverse"] = ["Q3"]
    d.s.remember({"setup": old})
    reopened, channel, _ = start(tmp_path, folder)
    assert not reopened.sure and not channel.ran
    assert reopened.setup["scales"][0]["reverse"] == ["Q3"]
    assert reopened._score_offer is not None


def test_proposal_cannot_auto_change_or_replay_and_confirmation_binds_exact_setup(me):
    d, f, _ = me
    ask(d, f, "对")
    before = deepcopy(d.setup)
    def propose(box):
        res, bad = box.call("set_scales", {"evidence":"反向题是 Q3", "scales":[
            {"id":"S1","name":"焦虑","reverse":["Q3"]}]})
        assert not bad and "waiting" in res
        return "已设置。"
    d.brain.script = [propose, propose]
    ask(d, f, "反向题是 Q3")
    assert d.sure and d.setup == before and not f.ran
    ask(d, f, "对")
    ask(d, f, "确认计分")
    assert d.setup == before and not f.ran
    ask(d, f, "反向题是 Q3")
    ask(d, f, "确认计分")
    assert d.sure and d.setup["scales"][0]["reverse"] == ["Q3"] and not f.ran
    saved = json.loads(json.dumps(chats.latest(d.home, str(d.file))))
    assert d._restore(saved) and d.sure
    assert d.why == "反向题是 Q3" and not d._score_offer and not d._read_access
    forged = deepcopy(saved)
    forged["why"] = "不同的依据"
    assert d._restore(forged) and not d.sure and not d.why
    changed = deepcopy(saved)
    changed["setup"]["scales"][0]["reverse"] = ["Q7"]
    assert d._restore(changed) and not d.sure
    assert not f.ran
