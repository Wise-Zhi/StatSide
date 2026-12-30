"""SDK and MCP over in-memory transports, with a recorded SPSS response."""
import json
import urllib.error

import pytest

from statside import ai, tools, turn_tools
from test_desk import ask, my_files  # noqa: F401
from test_desktop_harness_integrity import confirmed, desktop  # noqa: F401
from test_sdk_recovery import confirm_batch, sdk  # noqa: F401
from test_turn_tools import PLAIN, form


@pytest.mark.parametrize("interrupt", [False, True])
def test_template_waits_for_successful_end_of_sdk_turn(sdk, interrupt):
    d, f = sdk.desktop, sdk.window
    exchanges = []
    invented = "p = .978"

    def respond(channel, text):
        assert isinstance(channel, turn_tools.PlanningChannel) and channel.active and not channel.sealed
        assert not f.ran and not d.s.plans and not d._scope_offer
        # Use only the ID delivered by the SDK, without looking it up to populate the call.
        prompt, metadata = text.rsplit("\n\nStatSide ", 1)
        rid = json.loads(metadata)["request_id"]
        assert f"<user_message>\n{PLAIN}\n</user_message>" in prompt and rid == channel.request_id
        listing = tools.answer(channel, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = [t["name"] for t in listing["result"]["tools"]]
        assert not any(name.endswith("analyse") for name in names)
        method, = [name for name in names if name.endswith("propose_analysis")]
        exchanges.append(listing)

        reply = tools.answer(channel, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": method, "arguments": form(request_id=rid)},
        })
        exchanges.append(reply)
        assert reply["id"] == 2 and not reply["result"]["isError"]
        receipt = json.loads(reply["result"]["content"][0]["text"])
        assert receipt["recorded"] is True and receipt["executed"] is False
        assert not f.ran and not d.s.plans and not d.s.done and not d._scope_offer
        if interrupt:
            # The stream may disconnect even when the runtime later reports turn/end.
            d.listening.tap.turn.failed(urllib.error.URLError("offline"))
        return invented

    sdk.respond = respond
    ask(d, f, PLAIN)
    assert len(sdk.queries) == 1 and len(exchanges) == 2
    assert d.brain.live.channel.sealed and not sdk.harness.reviews
    assert not f.ran and not d.s.plans and not d.s.done and d.s.analysis_hold
    assert invented not in f.text and invented not in str(d.log)
    if interrupt:
        assert ai.network_error() in "\n".join(d.log[-1][1])
        assert not d._scope_offer and not d.chat["session"]
        ask(d, f, "确认范围")
        assert not sdk.harness.reviews and not f.ran and not d.s.plans and not d.s.done
    else:
        assert not d.brain.live.channel.active and "确认范围" in f.text
        confirm_batch(sdk)
        assert invented not in f.text and len(f.ran) == len(d.s.done) == 1
    assert len(sdk.queries) == 1 and len(exchanges) == 2
