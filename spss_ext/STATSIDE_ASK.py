# -*- coding: utf-8 -*-
"""SPSS 命令 STATSIDE ASK。由 SPSS 自带的 Python 执行，不能导入本项目的其他模块。

只做三件事：把当前数据交给本机的分析程序，运行它给的语法，把回答写进查看器。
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
    """在查看器里写一段字。标题是粗体，也会出现在左边的大纲里。

    不用脚本接口换成带格式的文字：试过，查看器会进入编辑状态，SPSS 卡住。
    """
    spss.StartProcedure(title, "STATSIDE")
    try:
        spss.TextBlock(title, u"\n".join(lines))
    finally:
        spss.EndProcedure()


def quiet(syntax):
    """准备工作用的语法，不在输出里留记录。"""
    spss.Submit("PRESERVE.\nSET PRINTBACK=NONE.")
    try:
        spss.Submit(syntax)
    finally:
        spss.Submit("RESTORE.")


class Engine(object):
    def __init__(self):
        env = dict((k, v) for k, v in os.environ.items() if not k.upper().startswith("PYTHON"))  # SPSS 的 Python 设置不能带过去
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
