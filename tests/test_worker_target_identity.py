"""Worker identity checks with in-memory SpssClient doubles. No SPSS or data files."""
import ast
import io
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from statside.worker import spss_worker as worker


class Doc:
    def __init__(self, name, path, cases=4, variables=2, modified=True):
        self.name, self.path = name, path
        self.cases, self.variables, self.modified = cases, variables, modified

    def GetDocumentPath(self):
        return self.path

    def GetDatasetName(self):
        return self.name

    def GetCaseCount(self):
        return self.cases

    def GetVariableCount(self):
        return self.variables

    def IsModified(self):
        return self.modified

    def SetAsActiveDataDoc(self):
        self.client.activations.append(self.name)
        self.client.activate(self)


class Client:
    def __init__(self, *docs):
        self.docs = []
        self.active = docs[0] if docs else None
        self.activations, self.opens, self.syntax = [], [], []
        for doc in docs:
            self.add(doc)

    def add(self, doc):
        doc.client = self
        self.docs.append(doc)
        return doc

    def GetDataDocuments(self):
        return SimpleNamespace(Size=lambda: len(self.docs), GetItemAt=self.docs.__getitem__)

    def GetActiveDataDoc(self):
        return self.active

    def activate(self, doc):
        self.active = doc

    def OpenDataDoc(self, path):
        self.opens.append(path)
        self.active = self.add(Doc("New", path))
        return self.active

    def RunSyntax(self, text):
        self.syntax.append(text)


A = {"name": "A", "path": "C:/surveys/a.sav"}
B = {"name": "B", "path": "C:/surveys/b.sav"}


@pytest.fixture(autouse=True)
def no_io(monkeypatch):
    # A pre-existing output must never turn a rejected request into a success.
    path = SimpleNamespace(normpath=os.path.normpath, normcase=os.path.normcase, exists=lambda _: True)
    monkeypatch.setattr(worker, "os", SimpleNamespace(path=path))
    monkeypatch.setattr(worker, "shutil", SimpleNamespace(copyfile=lambda *_: pytest.fail("unexpected copy")))
    monkeypatch.setattr(worker, "utf8", lambda: None)


def snapshot(c, **target):
    return worker.handle(c, dict(op="snapshot", file="memory.sav", **target))


def history(c, expected, path=B["path"]):
    return worker.handle(c, dict(op="open", history=True, file=path, expected=expected))


def untouched(c):
    assert not c.syntax and not c.activations and not c.opens


@pytest.mark.parametrize("target", [
    {"name": "A"}, {"path": A["path"]}, A, {"name": "B", "path": A["path"]},
    {"name": "B", "path": ""}, {"path": ""},
])
def test_missing_snapshot_target_never_falls_back_to_active(target):
    c = Client(Doc(**B))
    out = snapshot(c, **target)
    assert out["done"] is False
    assert not out["variables"] and not out["cases"]  # spss.read_active reads both before done.
    untouched(c)


@pytest.mark.parametrize("target", [{"name": "A"}, {"path": A["path"]}, A, {"path": ""}])
def test_ambiguous_snapshot_never_uses_the_first_match(target):
    path = target.get("path", A["path"])
    c = Client(Doc(**B), Doc("A", path), Doc("A", path))
    assert snapshot(c, **target)["done"] is False
    untouched(c)


@pytest.mark.parametrize("target", [{}, {"name": ""}])
def test_no_target_uses_active_even_if_another_document_is_unnamed(target):
    c = Client(Doc(**B), Doc("", ""))
    out = snapshot(c, **target)
    assert out["done"] and out["name"] == "B" and len(out["open"]) == 2
    assert c.syntax[0].startswith("DATASET ACTIVATE B.\nXSAVE")


@pytest.mark.parametrize("target", [{"name": "A"}, {"path": A["path"]}, A, {"path": ""}])
def test_unique_snapshot_selects_only_the_requested_document(target):
    c = Client(Doc(**B), Doc("A", target.get("path", A["path"])))
    out = snapshot(c, **target)
    assert out["done"] and out["name"] == "A"
    assert c.syntax[0].startswith("DATASET ACTIVATE A.\nXSAVE")


def test_unnamed_inactive_target_cannot_xsave_the_active_document():
    c = Client(Doc(**B), Doc("", ""))
    assert snapshot(c, name="", path="")["done"] is False
    untouched(c)


def test_duplicate_dataset_name_cannot_address_a_specific_path_with_xsave():
    c = Client(Doc(**B), Doc(**A), Doc("A", "C:/other/a.sav"))
    assert snapshot(c, **A)["done"] is False
    untouched(c)


def test_saved_target_copies_only_the_requested_path(monkeypatch):
    c = Client(Doc(**B), Doc(**A, modified=False))
    copies = []
    monkeypatch.setattr(worker.shutil, "copyfile", lambda src, dst: copies.append((src, dst)))
    assert snapshot(c, name="A", path="C:/surveys/./a.sav")["done"]
    assert copies == [(A["path"], "memory.sav")]
    untouched(c)


@pytest.mark.parametrize("replacement", [None, Doc("A", "C:/other/a.sav"), Doc("Other", A["path"])])
def test_target_disappearing_during_xsave_cannot_publish_a_snapshot(replacement):
    c = Client(Doc(**A), Doc(**B))

    def during_xsave(text):
        c.syntax.append(text)
        c.docs.pop(0)
        c.active = c.docs[0]
        if replacement:
            c.add(replacement)

    c.RunSyntax = during_xsave
    assert snapshot(c, name="A")["done"] is False
    assert len(c.syntax) == 1 and "ACTIVATE B." not in c.syntax[0]


def test_history_reuses_unique_target_and_returns_actual_active_info():
    a, b = Doc(**A), Doc("B", "C:/surveys/./b.sav")
    c = Client(a, b)
    # SPSS may return a different proxy for the activated data document.
    c.activate = lambda _: setattr(c, "active", Doc(**B, cases=8))
    assert history(c, A) == worker.info(c.active)
    assert c.active.name == "B" and c.activations == ["B"]
    assert not c.opens and c.docs == [a, b]


@pytest.mark.parametrize("expected", [None, {"name": "B", "path": A["path"]},
                                      {"name": "A", "path": ""}, {"name": "A"}, {}, "A"])
@pytest.mark.parametrize("target_open", [False, True])
def test_history_rejects_stale_or_invalid_source_before_any_action(expected, target_open):
    c = Client(Doc(**A))
    if target_open:
        c.add(Doc(**B))
    assert history(c, expected) == {"done": False}
    untouched(c)


def test_history_missing_expected_is_not_permission_to_open():
    c = Client()
    assert worker.handle(c, dict(op="open", file=B["path"], history=True)) == {"done": False}
    untouched(c)


@pytest.mark.parametrize("empty", [None, Doc("", "", cases=0), Doc("", "", variables=0)])
def test_history_no_valid_source_can_open_requested_file_once(empty):
    c = Client(empty) if empty else Client()
    assert history(c, None) == worker.info(c.active)
    assert c.opens == [B["path"]] and c.active.path == B["path"]


def test_history_requires_valid_cases_and_variables_for_expected_source():
    c = Client(Doc(**A, cases=0), Doc(**B))
    assert history(c, A) == {"done": False}
    untouched(c)


def test_history_rejects_duplicate_paths_even_with_different_names():
    c = Client(Doc(**A), Doc(**B), Doc("Copy", "C:/surveys/./b.sav"))
    assert history(c, A) == {"done": False}
    untouched(c)


def test_history_rejects_a_second_copy_appearing_during_activation():
    c = Client(Doc(**A), Doc(**B))

    def duplicate(doc):
        c.active = doc
        c.add(Doc("Copy", doc.path))

    c.activate = duplicate
    assert history(c, A) == {"done": False}
    assert c.activations == ["B"] and not c.opens


def failed(*args):
    raise RuntimeError("unavailable document")


@pytest.mark.parametrize("activate", [
    failed, lambda c: None,
    lambda c: setattr(c, "active", Doc("Other", B["path"])),
    lambda c: setattr(c, "active", Doc("B", A["path"])),
    lambda c: setattr(c, "active", Doc(**B, cases=0)),
    lambda c: setattr(c, "active", None),
])
def test_history_failed_activation_never_opens_another_copy(activate):
    a, b = Doc(**A), Doc(**B)
    c = Client(a, b)
    c.activate = lambda _: activate(c)
    assert history(c, A) == {"done": False}
    assert c.activations == ["B"] and not c.opens and c.docs == [a, b]


def test_history_unreadable_source_is_not_an_empty_source():
    c = Client(Doc(**A))
    c.GetActiveDataDoc = failed
    assert history(c, None) == {"done": False}
    untouched(c)


def test_history_does_not_trust_open_return_value_over_active_document():
    c = Client(Doc(**A))

    def open_in_background(path):
        c.opens.append(path)
        return c.add(Doc(**B))

    c.OpenDataDoc = open_in_background
    assert history(c, A) == {"done": False}
    assert c.opens == [B["path"]] and c.active.name == "A"


def test_plain_open_rejects_ambiguous_documents_without_changing_active():
    c = Client(Doc(**A), Doc(**B), Doc("Copy", B["path"]))
    assert worker.handle(c, dict(op="open", file=B["path"])) == {"done": False}
    untouched(c)
    assert c.active.name == "A" and len(c.docs) == 3


def test_worker_channel_distinguishes_null_source_from_missing_confirmation(monkeypatch):
    c = Client()
    c.StartClient = c.StopClient = lambda: None
    monkeypatch.setitem(sys.modules, "SpssClient", c)
    request = dict(op="open", history=True, file=B["path"])
    requests = [request, dict(request, expected=None), dict(request, expected=None)]
    wire = io.StringIO("".join(json.dumps(r) + "\n" for r in requests))
    replies = io.StringIO()
    worker.serve("unused", False, asks=wire, out=replies)
    assert [json.loads(line.removeprefix("@@")) for line in replies.getvalue().splitlines()] == [
        {"done": False}, worker.info(c.active), {"done": False},
    ]
    assert c.opens == [B["path"]] and not c.activations


def test_worker_still_parses_as_python_34():
    ast.parse(Path(worker.__file__).read_text(encoding="utf-8"), feature_version=(3, 4))
