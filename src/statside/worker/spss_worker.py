"""Run under the Python bundled with SPSS. Support Python 3.4 (SPSS 24) and do not import other project modules.

Usage: python spss_worker.py request.json reply.json
Use only when SPSS is already open. Otherwise, StartClient launches a second, hidden instance.
"""

import io
import json
import os
import re
import shutil
import sys
import time


def info(doc):
    return {"path": doc.GetDocumentPath() or "", "name": doc.GetDatasetName() or "",
            "cases": doc.GetCaseCount(), "variables": doc.GetVariableCount(), "modified": bool(doc.IsModified())}


def opened(client):
    docs = client.GetDataDocuments()
    return [info(docs.GetItemAt(i)) for i in range(docs.Size())]


def activate(name):
    """Clicking another window can change the active dataset, so select the dataset explicitly before each syntax block."""
    return "DATASET ACTIVATE %s.\n" % name if re.match(r"^[^\W\d][\w.]*$", name) else ""


def find(docs, req):
    """Without a path, match by dataset name alone. Names are unique within an SPSS instance."""
    return [d for d in docs if d["name"] == req.get("name") and req.get("path") in (None, d["path"])]


def snapshot(client, doc, target):
    """Copy unmodified files directly from disk to leave the user's Viewer untouched."""
    if not doc["modified"] and doc["path"].lower().endswith((".sav", ".zsav")):
        try:
            shutil.copyfile(doc["path"], target)
            return
        except OSError:
            pass
    # XSAVE includes unsaved changes without changing the original file's name or location.
    client.RunSyntax("%sXSAVE OUTFILE='%s'.\nEXECUTE." % (activate(doc["name"]), quoted(target)))


def quoted(path):
    return path.replace("'", "''")


def handle(client, req):
    out = {}
    if req["op"] == "open":
        utf8()
        plain = lambda x: os.path.normcase(os.path.normpath(x or "?"))
        docs = client.GetDataDocuments()
        same = [d for d in (docs.GetItemAt(i) for i in range(docs.Size())) if plain(d.GetDocumentPath()) == plain(req["file"])]
        doc = same[0] if same else client.OpenDataDoc(req["file"])  # Reuse the open dataset or SPSS will open another, unnamed copy.
        try:
            doc.SetAsActiveDataDoc()
        except Exception:  # A newly opened dataset is already active.
            pass
        return info(doc)
    if req["op"] == "learn":
        note = req["file"][:-4] + ".oms"  # SPSS may only warn in the Viewer about syntax errors, so retrieve and check the output.
        client.RunSyntax("OMS /SELECT ALL /DESTINATION FORMAT=OXML OUTFILE='%s' VIEWER=NO /TAG='statside'.\nEXTENSION ACTION=ADD /SPECIFICATION COMMAND='%s'.\nOMSEND TAG=['statside']."
                         % (quoted(note), quoted(req["file"])))
        try:
            with io.open(note, encoding="utf-8") as f:
                said = f.read()
            os.remove(note)
        except (IOError, OSError):
            return {"done": False}
        return {"done": "EXTENSION" in said and 'subType="Warnings"' not in said and not re.search(r"<line>\s*(&gt;|>)", said)}
    if req["op"] == "snapshot":
        docs = opened(client)
        want = find(docs, req)
        out = dict(want[0] if want else info(client.GetActiveDataDoc()), open=docs)
        if out["variables"]:
            snapshot(client, out, req["file"])
    elif req["op"] == "run":
        docs = opened(client)
        same = find(docs, req)
        # An unnamed dataset cannot be targeted explicitly, so it is safe only when it is the sole dataset.
        if not same or not (activate(req["name"]) or len(docs) == 1):
            out["gone"] = True
        elif [same[0]["cases"], same[0]["variables"]] != [req["cases"], req["variables"]]:
            out["changed"] = True
        else:
            hide, back = ("PRESERVE.\nSET PRINTBACK=NONE.\n", "\nRESTORE.") if req.get("quiet") else ("", "")
            client.RunSyntax(
                "%s%sOMS /SELECT ALL /DESTINATION FORMAT=OXML OUTFILE='%s' VIEWER=%s /TAG='statside'.\n%s\nOMSEND TAG=['statside'].%s"
                % (hide, activate(req["name"]), quoted(req["file"]), "NO" if req.get("hidden") else "YES", req["syntax"].rstrip(), back))
            if hide:
                tidy_log(client)
            out.update(find(opened(client), req)[0])  # Include the score columns we added to avoid false alarms on the next check.
    out["done"] = os.path.exists(req["file"])
    return out


def tidy_log(client):
    """Remove only our "PRESERVE. SET PRINTBACK=NONE." entry from the Viewer log."""
    try:
        doc = client.GetDesignatedOutputDoc()
        items = doc.GetOutputItems()
        n = items.Size()
        for i in range(n - 1, max(-1, n - 80), -1):
            x = items.GetItemAt(i)
            if x.GetType() == client.OutputItemType.LOG:
                text = " ".join(x.GetSpecificType().GetTextContents().split())
                if text == "PRESERVE. SET PRINTBACK=NONE.":
                    doc.ClearSelection()
                    x.SetSelected(True)
                    doc.Delete()
                    break
    except Exception:  # Cleanup is cosmetic. Ignore failures.
        pass


def main(request, reply):
    with io.open(request, encoding="utf-8") as f:
        req = json.load(f)
    out = {}
    import SpssClient as client
    client.StartClient()
    try:
        out = handle(client, req)
    except Exception as e:
        out["error"] = "%s: %s" % (type(e).__name__, e)
    finally:
        client.StopClient()
    with io.open(reply, "w", encoding="utf-8") as f:
        f.write(json.dumps(out, ensure_ascii=False))


# ---------- Persistent session: use a syntax window for chat ----------

class Chat(object):
    """The AI assistant window is a standard SPSS syntax window whose contents we supply."""

    def __init__(self, client, path):
        self.client, self.path, self.doc = client, path, None
        self.text, self.at = "", 0.0  # Last text written and time of the write

    def find(self):
        docs = self.client.GetSyntaxDocuments()
        wanted = os.path.normcase(os.path.abspath(self.path))
        for i in range(docs.Size()):
            d = docs.GetItemAt(i)
            path = d.GetDocumentPath()
            if path and os.path.normcase(os.path.abspath(path)) == wanted:
                return d
        return None

    def read(self):
        self.doc = self.find()
        return None if self.doc is None else self.doc.GetSyntax()

    def write(self, text):
        self.doc = self.find()
        new = self.doc is None
        if new:  # Create a window and use Save As. Opening the file directly adds an empty error pane.
            self.doc = self.called() or self.client.NewSyntaxDoc()
            utf8()
            self.doc.SaveAs(self.path.replace("\\", "/"))
        for wait in (0.05, 0.15, 0.4):
            utf8()
            self.doc.SetSyntax(text)
            if self.doc.GetSyntax() or not text.strip():
                break
            time.sleep(wait)  # SPSS clears the window before inserting text and may pause after clearing it when busy.
        self.text, self.at = text, time.time()
        self.doc.SetPromptToSave(False)  # Suppress the save prompt when closing the window.
        self.doc.SetModified(False)

    def settle(self):
        """Wait for SPSS to render the text before starting a calculation or the window may stay blank until it finishes."""
        left = 0.25 - (time.time() - self.at)
        if self.at and left > 0:
            time.sleep(left)
        self.mend()

    def mend(self):
        """Rewrite the last text if the window is unexpectedly empty."""
        if self.text.strip() and self.read() == "":
            self.write(self.text)

    def clear(self):
        """Switch to terminal chat. Close our window and syntax windows containing only STATSIDE. Leave all others open."""
        n = 0
        for n in range(20):
            d = self.find() or self.called()
            if d is None:
                break
            d.SetPromptToSave(False)
            d.SetModified(False)
            d.CloseDocument()
        self.doc, self.text = None, ""
        return n

    def called(self):
        """Show the chat where the user typed STATSIDE, as in a terminal. Reuse the syntax window only if it contains nothing else."""
        docs = self.client.GetSyntaxDocuments()
        some = [docs.GetItemAt(i) for i in range(docs.Size())]
        try:  # If several windows contain the command, check the active one first.
            some.insert(0, self.client.GetDesignatedSyntaxDoc())
        except Exception:
            pass
        for d in some:
            if d and not d.GetDocumentPath() and re.match(r"^\s*STATSIDE(\s+(?:EDITOR|TERMINAL))?\s*\.?\s*$", d.GetSyntax() or "", re.I):
                return d
        return None


def utf8():
    """The API uses the system encoding, which can corrupt Chinese text. Set UTF-8 before each write because SPSS resets the locale."""
    import locale
    for name in (".UTF8", ""):  # Python 3.4 in SPSS 24-26 does not recognize ".UTF8".
        try:
            locale.setlocale(locale.LC_ALL, name)
            return
        except locale.Error:
            pass


def dial(port, token, path, tidy):
    """When launched inside SPSS, connect back to the assistant, send the handshake token, then proceed as in serve."""
    import socket
    s = socket.create_connection(("127.0.0.1", port), 20)
    s.settimeout(None)
    s.sendall((token + "\n").encode("ascii"))
    serve(path, tidy, s.makefile("r", encoding="utf-8", newline="\n"), s.makefile("w", encoding="ascii", newline="\n"))


def serve(path, tidy, asks=None, out=None):
    """Read one request and write one reply per line. Closing SPSS raises an error here. The caller decides whether to reconnect."""
    import SpssClient as client
    client.StartClient()
    utf8()
    chat = Chat(client, path)
    out = out or io.open(sys.stdout.fileno(), "w", encoding="ascii", newline="\n", closefd=False)
    try:
        for line in asks or io.open(sys.stdin.fileno(), "r", encoding="utf-8", closefd=False):
            req, ans = json.loads(line), {}
            try:
                if req["op"] == "state":
                    doc = client.GetActiveDataDoc() if req.get("data", True) else None
                    ans = {"data": info(doc) if doc else None}
                    if req.get("chat") is False:  # Terminal chat ignores the syntax window.
                        chat.doc = None
                    else:
                        ans["text"] = chat.read()
                    if chat.doc is not None:  # Subtract the navigation pane, line numbers, and right scrollbar, then convert the remaining width to half-width characters.
                        ans["cols"] = max(30, int((chat.doc.GetSyntaxUI().GetWidth() - (80 if tidy else 310)) / 6.7))
                elif req["op"] == "write":
                    now = chat.read() if req.get("was") is not None else None
                    if now is not None and now != req["was"]:  # The user just typed again. Do not overwrite the input yet.
                        ans = {"text": now, "moved": True}
                    else:
                        chat.write(req["text"])
                        ans["text"] = chat.doc.GetSyntax()
                elif req["op"] == "clear":
                    ans = {"closed": chat.clear()}
                else:
                    chat.settle()
                    ans = handle(client, req)
                    try:
                        chat.mend()
                    except Exception:  # Keep the completed result even if the user has typed again.
                        pass
            except Exception as e:
                ans["error"] = "%s: %s" % (type(e).__name__, e)
            out.write("@@" + json.dumps(ans) + "\n")  # Distinguish replies from SPSS output.
            out.flush()
    finally:
        client.StopClient()


def manage_external_worker():
    """Use only in the standalone Python helper launched by an external .bat file. Exit when the temporary directory is removed."""
    import threading
    ticket = os.path.join(os.path.dirname(os.path.abspath(__file__)), "worker.pid")
    with io.open(ticket, "x", encoding="ascii") as f:
        f.write(str(os.getpid()))

    def watch():
        while os.path.isfile(ticket):
            time.sleep(0.5)
        os._exit(1)  # Exit only this Python process. Never terminate other programs by PID.

    threading.Thread(target=watch, daemon=True).start()


if __name__ == "__main__":
    if sys.argv[1] == "--managed" and sys.argv[2] != "dial":
        del sys.argv[1]
        manage_external_worker()
    if sys.argv[1] == "serve":
        serve(sys.argv[2], sys.argv[3] == "tidy")
    elif sys.argv[1] == "dial":
        dial(int(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5] == "tidy")
    else:
        main(sys.argv[1], sys.argv[2])
