"""Scripted Harness actions for approval/race tests, without a network or an arbitrary file path."""
import json

from statside import interpretation, publication, records


def only_result(desk):
    record, = desk.s.done.values()
    return records.Selection.choose(desk, [record["record_ref"]])


def preview_tool(kind):
    def propose(box):
        listed, error = box.call("list_results", {})
        assert not error
        current, = listed["records"]
        ref = current["record_ref"]
        read, error = box.call("read_result", {"record_ref": ref})
        assert not error and read["steps"]
        reply, error = box.call("preview_report", {"ids": [ref], "format": kind})
        assert not error and reply["waiting"] and not reply["saved"]
        return ""
    return propose


def approve_export(monkeypatch):
    def confirm(desk, house, instructions, payload, *, proposal):
        assert instructions == publication.SAVE and type(proposal) is publication.Save
        data = json.loads(payload)
        assert tuple(data["ids"]) == only_result(desk).ids
        reply, error = proposal.call("save_report", {"preview_id": data["preview_id"]})
        assert not error and reply["recorded"] and not reply["saved"]
        return ""
    monkeypatch.setattr(interpretation, "ask", confirm)
