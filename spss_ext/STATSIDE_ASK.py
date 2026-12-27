# -*- coding: utf-8 -*-
"""SPSS command STATSIDE ASK. Runs under the Python interpreter bundled with SPSS and cannot import other project modules.

Pass the active dataset to the local analysis program, run the returned syntax and write the reply to the Viewer.
"""

import io
import json
import os
import shutil
import subprocess
import tempfile

import spss
from extension import Syntax, Template, processcmd

ENGINE = os.path.join(os.path.expanduser("~"), ".statside", "venv", "Scripts", "python.exe")


def say(title, lines):
    """Write text to the Viewer. The bold title also appears in the outline on the left.

    Replacing the text with formatted text through the scripting API puts the Viewer in edit mode and hangs SPSS.
    """
    spss.StartProcedure(title, "STATSIDE")
    try:
        spss.TextBlock(title, u"\n".join(lines))
    finally:
        spss.EndProcedure()


def quiet(syntax):
    """Run setup syntax without logging it in the output."""
    spss.Submit("PRESERVE.\nSET PRINTBACK=NONE.")
    try:
        spss.Submit(syntax)
    finally:
        spss.Submit("RESTORE.")


class Engine(object):
    def __init__(self):
        env = dict((k, v) for k, v in os.environ.items() if not k.upper().startswith("PYTHON"))  # Do not propagate SPSS Python settings.
        self.p = subprocess.Popen([ENGINE, "-X", "utf8", "-m", "statside.inside"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=env, creationflags=0x08000000)

    def __call__(self, **request):
        self.p.stdin.write((json.dumps(request) + "\n").encode("ascii"))
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError(u"分析程序没有回应。请先双击一次 start.bat，再试。")
        return json.loads(line.decode("utf-8"))

    def close(self):
        self.p.stdin.close()
        self.p.wait()


def ask(question="", confirm=False, reversed_items=None):
    if not os.path.exists(ENGINE):
        return say(u"没有完成", [u"还没有装好分析程序。请先双击一次 start.bat，再试。"])
    if not question.strip():
        return say(u"没有完成", [u"请先写下想分析什么。"])
    folder = tempfile.mkdtemp(prefix="statside-")
    path = lambda n: os.path.join(folder, n).replace("\\", "/").replace("'", "''")
    engine = None
    try:
        quiet("XSAVE OUTFILE='%s'.\nEXECUTE." % path("data.sav"))
        engine = Engine()
        out = engine(op="ask", file=os.path.join(folder, "data.sav"), question=question, confirm=confirm, reversed=reversed_items)
        for part in out["parts"]:
            say(part["title"], part["text"])
        if not out.get("syntax"):
            return
        quiet("OMS /SELECT ALL /DESTINATION FORMAT=OXML OUTFILE='%s' VIEWER=YES /TAG='statside_ask'." % path("out.xml"))
        try:
            spss.Submit(out["syntax"])
        finally:
            quiet("OMSEND TAG=['statside_ask'].")
        for part in engine(op="read", file=os.path.join(folder, "out.xml"))["parts"]:
            say(part["title"], part["text"])
    except Exception as e:
        say(u"没有完成", [u"%s: %s" % (type(e).__name__, e)])
    finally:
        if engine:
            engine.close()
        shutil.rmtree(folder, ignore_errors=True)


def Run(args):
    args = args[list(args.keys())[0]]
    processcmd(Syntax([
        Template("QUESTION", subc="", ktype="literal", var="question"),
        Template("CONFIRM", subc="", ktype="bool", var="confirm"),
        Template("REVERSED", subc="", ktype="existingvarlist", var="reversed_items", islist=True),
    ]), args, ask)
