import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest

from replay import replay_plan
from statside import ai
from statside.server import Session, make_server


@pytest.mark.parametrize("q,method", [
    ("男生和女生的焦虑有差别吗？", "ttest"), ("不同年级的社会支持一样吗", "anova"), ("社会支持会影响焦虑吗", "regression"),
    ("焦虑和社会支持的关系", "correlation"), ("焦虑的信度怎么样", "reliability"), ("性别和年级有关系吗", "chisq"), ("描述一下样本", "descriptives"),
])
def test_scripted_questions(survey, q, method, scripted_model):
    scripted_model(survey[0])
    s, _, setup = survey
    r = s.ask({"question": q, "setup": setup})
    assert [x["method"] for x in r["steps"]] == [method] and r["syntax"]


def test_scripted_regression_direction(sav, scripted_model):
    scripted_model(sav[0])
    s, _, setup = sav
    assert "/DEPENDENT S1_score" in s.ask({"question": "社会支持对焦虑的影响", "setup": setup})["syntax"]
    assert "/DEPENDENT S2_score" in s.ask({"question": "焦虑对社会支持的影响", "setup": setup})["syntax"]


@pytest.mark.parametrize("question,method,keys", [
    ("Are anxiety and social support related?", "correlation", ["S1", "S2"]),
    ("焦虑和社会支持有关系吗", "correlation", ["S1", "S2"]),
    ("Is 社会支持 related to anxiety?", "correlation", ["S2", "S1"]),
    ("Do men and women differ in anxiety?", "ttest", ["S1"]),
    ("男生和女生的焦虑有差别吗", "ttest", ["S1"]),
    ("性别和年级有关系吗", "chisq", ["gender", "grade"]),
    ("Does social support predict anxiety?", "regression", ["S2", "S1"]),
    ("S2 可以预测 S1 吗", "regression", ["S2", "S1"]),
])
@pytest.mark.parametrize("filename", ["sample/焦虑问卷_模拟.sav", "src/statside/sample/en/practice_data.sav"])
def test_scripted_questions_across_label_languages(question, method, keys, filename, scripted_model):
    file = Path(__file__).parents[1] / filename
    session = Session()
    scripted_model(session)
    profile = session.open(file.name, file.read_bytes())
    setup = {"scales": profile["scales"], "missing": profile["missing_codes"]}
    before = json.dumps([profile, setup], ensure_ascii=False)
    result = session.ask({"question": question, "setup": setup})
    assert result["by"] == "ai" and result["syntax"]
    step, = session.plans[result["id"]]["steps"]
    assert step["method"] == method
    if method == "regression":
        assert step["predictors"] + [step["outcome"]] == keys
    else:
        assert step["targets"] == keys
    if method == "ttest":
        assert step["group"] == "gender"
    assert json.dumps([profile, setup], ensure_ascii=False) == before


def test_scripted_cross_language_group_order(survey, scripted_model):
    s, p, setup = survey
    scripted_model(s, setup)
    step, = replay_plan("Do men and women differ in anxiety?", p, setup)["steps"]
    assert step["group"] == p["variables"][1]["name"]
    assert step["targets"] == ["S1"]
    def commands(q):
        syntax = s.ask({"question": q, "setup": setup})["syntax"]
        assert "T-TEST" in syntax
        return [line for line in syntax.splitlines() if not line.startswith("*")]
    assert commands("Do men and women differ in anxiety?") == commands("男生和女生的焦虑有差别吗")


def test_overlapping_translations_and_unknown_constructs(sav):
    _, p, setup = sav
    setup["scales"][0]["name"] = "考试焦虑"
    assert not replay_plan("Is anxiety related to social support?", p, setup)["steps"]
    setup["scales"][0]["name"] = "焦虑"
    setup["scales"][1]["name"] = "社交焦虑"
    assert not replay_plan("social anxiety", p, setup)["steps"]
    assert not replay_plan("社交焦虑", p, setup)["steps"]
    assert not replay_plan("social_support and anxiety_extra", p, setup)["steps"]


def test_ambiguous_bilingual_labels_need_an_explicit_key(sav):
    _, p, setup = sav
    setup["scales"][1]["name"] = "Anxiety"
    for q in ("焦虑和年龄的关系", "Reliability of anxiety", "不同年级的焦虑一样吗"):
        reply = replay_plan(q, p, setup)
        assert not reply["steps"] and "S1" in reply["reply"] and "S2" in reply["reply"]
    step, = replay_plan("S2 与年龄相关吗", p, setup)["steps"]
    assert step == {"method": "correlation", "targets": ["S2", "age"]}


def test_bilingual_scale_names_supplied_by_the_user(sav):
    _, p, setup = sav
    setup["scales"][0]["name"] = "远程协作（Remote collaboration）"
    setup["scales"][1]["name"] = "Team cohesion / 团队凝聚力"
    for q in ("Is remote collaboration related to team cohesion?", "远程协作和团队凝聚力相关吗"):
        assert replay_plan(q, p, setup)["steps"] == [{"method": "correlation", "targets": ["S1", "S2"]}]


def test_unmatched_construct_does_not_expand_to_all_scales(sav):
    _, p, setup = sav
    for question in ("社交焦虑的信度", "Reliability of test anxiety", "描述睡眠质量"):
        assert replay_plan(question, p, setup)["steps"] == []
    assert replay_plan("所有量表的信度", p, setup)["steps"][0]["targets"] == ["S1", "S2"]


def test_scale_id_and_raw_field_collision_is_not_silent(sav):
    _, p, setup = sav
    p["variables"].append(dict(p["variables"][3], name="S1", label="School year"))
    assert not replay_plan("S1 和 S2 有关系吗", p, setup)["steps"]


@pytest.mark.parametrize("name", ["焦虑（Brief", "焦虑 / ", "焦虑（后测）", "Pain / Score"])
def test_unpaired_label_does_not_create_a_new_alias(sav, name):
    _, p, setup = sav
    setup["scales"][0]["name"] = name
    assert not replay_plan("Are brief and score related to social support?", p, setup)["steps"]


@pytest.mark.parametrize("q", ["帮我调到显著", "把结果做成显著的", "帮我编一些数据", "p-hacking 一下"])
def test_refuses_to_fake(sav, q):
    s, _, setup = sav
    r = s.ask({"question": q, "setup": setup})
    assert r["reply"] == ai.CHEATING_REPLY and not r["steps"]


def test_normal_questions_are_not_refused():
    for q in ["结果显著吗", "为什么不显著", "怎么做显著性检验", "调节效应显著吗", "改善显著吗", "数据怎么录入"]:
        assert not ai.CHEATING.search(q), q


def test_only_metadata_leaves_the_machine(sav):
    s, p, setup = sav
    info = ai.describe(p, setup)
    text = json.dumps(info, ensure_ascii=False)
    assert "ID" not in [v["name"] for v in info["variables"]]
    assert len(text) < 2000 and "Q1\"" not in text


def test_names_of_people_are_not_sent(sav):
    _, p, setup = sav
    p["variables"].append({"name": "nick", "label": "昵称", "kind": "string", "role": "other", "unique": 5,
                           "levels": ["张三", "李四"], "value_labels": {}, "valid": 6, "missing": 0})
    p["rows"] = 6
    assert "张三" not in json.dumps(ai.describe(p, setup), ensure_ascii=False)


class FakeModel:
    """A local mock endpoint for DeepSeek."""

    def __init__(self, replies, status=200):
        self.replies, self.seen = list(replies), []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                outer.seen.append((dict(self.headers), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                body = json.dumps({"choices": [{"message": {"content": outer.replies.pop(0)}}]}).encode() if status == 200 else b"{}"
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


GOOD = json.dumps({"reply": "比较两组。", "steps": [{"method": "ttest", "group": "gender", "targets": ["S1"]}]})
BAD = json.dumps({"reply": "比较。", "steps": [{"method": "ttest", "group": "grade", "targets": ["S1"]}]})


def ask(sav, replies, status=200):
    s, _, setup = sav
    m = FakeModel(replies, status)
    def transport(request, timeout):
        assert request.full_url == "https://testing.invalid/chat/completions"
        test_request = urllib.request.Request(m.url + "/chat/completions", request.data, dict(request.header_items()))
        return urllib.request.urlopen(test_request, timeout=timeout)

    try:
        s.configure({"api_key": "test-key", "base_url": "https://testing.invalid", "model": "m"})
        with patch.object(ai, "model_urlopen", transport):
            return m, s.ask({"question": "男女焦虑", "setup": setup})
    finally:
        m.server.shutdown()
        m.server.server_close()


def test_model_plan_is_used(sav):
    m, r = ask(sav, [GOOD])
    assert r["by"] == "ai" and "T-TEST" in r["syntax"]
    headers, body = m.seen[0]
    assert headers["Authorization"] == "Bearer test-key" and body["response_format"] == {"type": "json_object"}


def test_wrong_plan_is_sent_back_once(sav):
    m, r = ask(sav, [BAD, GOOD])
    assert r["steps"] and "4 个取值" in m.seen[1][1]["messages"][-1]["content"]


def test_two_wrong_plans_give_no_syntax(sav):
    _, r = ask(sav, [BAD, "   "])
    assert r["syntax"] == "" and not r["steps"]


def test_bad_key_message(sav):
    with pytest.raises(ai.AIError, match="API Key 不对"):
        ask(sav, [], 401)


def test_key_is_not_reused_for_another_host(sav):
    s, *_ = sav
    s.configure({"api_key": "secret"})
    assert "secret" not in json.dumps(s.status())
    assert not s.configure({"base_url": "https://example.com/v1", "model": "x"})["has_key"]
    with pytest.raises(ai.AIError, match="https"):
        s.configure({"base_url": "http://example.com"})


def test_server_rejects_strangers(sav):
    server, url = make_server(sav[0])
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def code(path, headers, data=b"{}"):
        try:
            return urllib.request.urlopen(urllib.request.Request(url + path, data, headers), timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code

    try:
        html = urllib.request.urlopen(url, timeout=5).read().decode()
        token = html.split('TOKEN="')[1].split('"')[0]
        for _ in range(5):
            assert code("api/status", {"X-Token": token}) == 200
            assert code("api/status", {}) == 403
            assert code("api/status", {"X-Token": token, "Host": "evil.example"}) == 403
        assert code("", {"Host": "evil.example"}, None) == 403
    finally:
        server.shutdown()
        server.server_close()
