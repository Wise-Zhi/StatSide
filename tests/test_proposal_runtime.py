"""The local SDK must see precisely one MCP tool. No request leaves this process."""
import io
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from statside import agent, ai, connect, desk, interpretation, tools


@pytest.mark.skipif(os.name != "nt", reason="Uses the pinned Windows SDK")
def test_private_mcp_runtime(tmp_path, monkeypatch):
    from deepseek_harness import client
    d = SimpleNamespace(brain=desk.Brain(tmp_path), stage=Mock(), listening=None, halt=False)
    house = connect.House("openai-completions","https://example.invalid/v1","example-model","synthetic-credential","other")
    box = tools.ProposalBox()
    args = dict(method="ttest", mode="split", field="site", levels=["A","B"], request_id=box.request_id,
                targets=["x"], group="arm", row="auto", order=[])
    sent = []
    def respond(req, timeout):
        payload = json.loads(req.data)
        sent.append(payload)
        if len(sent)>2:
            raise ValueError("extra model turn")
        delta = {"role":"assistant"}
        if len(sent)==1:
            name = payload["tools"][0]["function"]["name"]
            delta["tool_calls"] = [{"index":0,"id":"call1","type":"function","function":{
                "name":name,"arguments":json.dumps(args)}}]
        else:
            delta["content"] = "Received."
        chunk = {"id":"example","model":house.model,"object":"chat.completion.chunk","choices":[
            {"index":0,"delta":delta,"finish_reason":"tool_calls" if len(sent)==1 else "stop"}]}
        data = io.BytesIO(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())
        data.status, data.headers = 200, {"Content-Type":"text/event-stream"}
        return data

    monkeypatch.setattr(ai, "model_urlopen", respond)
    monkeypatch.setattr(agent, "LIMIT", 28)
    monkeypatch.setenv("DSH_RUNTIME_MODE","exe")
    monkeypatch.setattr(client, "subprocess", client.subprocess)
    try:
        interpretation.ask(d, house, "Submit one proposal.",
                           json.dumps({"question":"Compare within each site.", "request_id":box.request_id}), proposal=box)
    finally:
        assert len(sent)==2 and box.off and d.listening is None
        for body in sent:
            only, = body["tools"]
            assert only["function"]["name"].endswith("propose_analysis")
            assert box.request_id in json.dumps(body["messages"])
            assert "quote" not in only["function"]["parameters"]["properties"]
    assert box.take()==args and d.brain.live is None
    assert "executed" in json.dumps(sent[-1]["messages"][-1])
