"""由 SPSS 自带的 Python 运行（要兼容到 3.4，也就是 SPSS 24；不能导入本项目其他模块）。

用法： python spss_worker.py 请求.json 回复.json
只在已有打开的 SPSS 时使用，否则 StartClient 会另开一个看不见的 SPSS。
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
    """“当前数据”会随用户点窗口而变，所以每段语法都先指定数据集，不靠运气。"""
    return "DATASET ACTIVATE %s.\n" % name if re.match(r"^[^\W\d][\w.]*$", name) else ""


def find(docs, req):
    """没给路径时只按数据集名找，名字在一个 SPSS 里不会重复。"""
    return [d for d in docs if d["name"] == req.get("name") and req.get("path") in (None, d["path"])]


def snapshot(client, doc, target):
    """没改动过的文件直接从磁盘复制，不在用户的输出窗口里留下任何东西。"""
    if not doc["modified"] and doc["path"].lower().endswith((".sav", ".zsav")):
        try:
            shutil.copyfile(doc["path"], target)
            return
        except OSError:
            pass
    # XSAVE 写出当前数据（含未保存的修改），不会改变用户文件的位置和名字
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
        doc = same[0] if same else client.OpenDataDoc(req["file"])  # 开着就用开着的，不然 SPSS 会再开一份没名字的
        try:
            doc.SetAsActiveDataDoc()
        except Exception:  # 新打开的本来就是当前数据
            pass
        return info(doc)
    if req["op"] == "learn":
        note = req["file"][:-4] + ".oms"  # 写错了 SPSS 只会在查看器里警告一句，所以要把输出拿回来看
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
        # 没有名字的数据集无法指定，只有它是唯一一份时才安全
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
            out.update(find(opened(client), req)[0])  # 我们自己加的得分列也算进去，下次才不会误报
    out["done"] = os.path.exists(req["file"])
    return out


def tidy_log(client):
    """删掉查看器里我们自己留下的“PRESERVE. SET PRINTBACK=NONE.”，别的日志不动。"""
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
    except Exception:  # 只是好看，删不掉就算了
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


# ---------- 常驻：把一个语法窗口当作对话窗 ----------

class Chat(object):
    """SPSS 里的“AI助手”窗口。它是普通的语法窗口，只是内容由我们写。"""

    def __init__(self, client, path):
        self.client, self.path, self.doc = client, path, None
        self.text, self.at = "", 0.0  # 最后写进去的字，什么时候写的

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
        if new:  # 新建再另存；直接打开文件会带出一块空的错误窗格
            self.doc = self.called() or self.client.NewSyntaxDoc()
            utf8()
            self.doc.SaveAs(self.path.replace("\\", "/"))
        for wait in (0.05, 0.15, 0.4):
            utf8()
            self.doc.SetSyntax(text)
            if self.doc.GetSyntax() or not text.strip():
                break
            time.sleep(wait)  # SPSS 是先清空再填字，正忙的时候会停在清空那一步
        self.text, self.at = text, time.time()
        self.doc.SetPromptToSave(False)  # 关窗口时不问要不要保存
        self.doc.SetModified(False)

    def settle(self):
        """马上要叫 SPSS 算东西了：等刚写的字真的画到窗口上，不然它会一直白着，到算完才出来。"""
        left = 0.25 - (time.time() - self.at)
        if self.at and left > 0:
            time.sleep(left)
        self.mend()

    def mend(self):
        """我们写过字，窗口却是全空的，就再写一遍。"""
        if self.text.strip() and self.read() == "":
            self.write(self.text)

    def clear(self):
        """改在终端里聊：关掉我们自己的窗口，和只打了 STATSIDE. 的语法窗口。有别的内容的一律不碰。"""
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
        """用户在哪个语法窗口里打的 STATSIDE，就在哪个窗口里出来，和终端一样。窗口里还有别的内容就不占它的。"""
        docs = self.client.GetSyntaxDocuments()
        some = [docs.GetItemAt(i) for i in range(docs.Size())]
        try:  # 好几个窗口都打过的话，先看正在用的那个
            some.insert(0, self.client.GetDesignatedSyntaxDoc())
        except Exception:
            pass
        for d in some:
            if d and not d.GetDocumentPath() and re.match(r"^\s*STATSIDE(\s+(?:EDITOR|TERMINAL))?\s*\.?\s*$", d.GetSyntax() or "", re.I):
                return d
        return None


def utf8():
    """接口按系统编码理解写进去的文字，不改成 UTF-8 中文会变乱码。SPSS 会改回去，所以每次写之前都设。"""
    import locale
    for name in (".UTF8", ""):  # 24 到 26 带的 Python 3.4 不认识前一个
        try:
            locale.setlocale(locale.LC_ALL, name)
            return
        except locale.Error:
            pass


def dial(port, token, path, tidy):
    """从 SPSS 里面启动时，反过来去连助手：先报暗号，后面和 serve 一样。"""
    import socket
    s = socket.create_connection(("127.0.0.1", port), 20)
    s.settimeout(None)
    s.sendall((token + "\n").encode("ascii"))
    serve(path, tidy, s.makefile("r", encoding="utf-8", newline="\n"), s.makefile("w", encoding="ascii", newline="\n"))


def serve(path, tidy, asks=None, out=None):
    """一行请求，一行回复。SPSS 关掉后这里会出错退出，由外面决定要不要重连。"""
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
                    if req.get("chat") is False:  # 在终端里聊，不看语法窗口
                        chat.doc = None
                    else:
                        ans["text"] = chat.read()
                    if chat.doc is not None:  # 减去左边的导航栏、行号和右边的滚动条，换成能放几个半角字
                        ans["cols"] = max(30, int((chat.doc.GetSyntaxUI().GetWidth() - (80 if tidy else 310)) / 6.7))
                elif req["op"] == "write":
                    now = chat.read() if req.get("was") is not None else None
                    if now is not None and now != req["was"]:  # 刚刚又打了字，先别盖掉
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
                    except Exception:  # 算完了的结果不能因为这个丢掉
                        pass
            except Exception as e:
                ans["error"] = "%s: %s" % (type(e).__name__, e)
            out.write("@@" + json.dumps(ans) + "\n")  # 前缀用来和 SPSS 自己打印的东西区分
            out.flush()
    finally:
        client.StopClient()


def manage_external_worker():
    """只在外部 .bat 拉起的独立 Python 助手内使用。临时目录清理后让助手自行退出。"""
    import threading
    ticket = os.path.join(os.path.dirname(os.path.abspath(__file__)), "worker.pid")
    with io.open(ticket, "x", encoding="ascii") as f:
        f.write(str(os.getpid()))

    def watch():
        while os.path.isfile(ticket):
            time.sleep(0.5)
        os._exit(1)  # 只退出本 Python 进程，绝不按 PID 结束其他程序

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
