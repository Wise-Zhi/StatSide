# -*- coding: utf-8 -*-
"""在 SPSS 内选界面，EDITOR 和 TERMINAL 可直达。兼容 SPSS 自带的 Python 3.4。"""

import os
import subprocess

EXE = r"@EXE@"


def Run(args):
    if not os.path.exists(EXE):
        print("statside is not installed any more. Run the install line again.")
        return
    # SPSS 会给自己的 Python 设环境变量，带过去会让别的 Python 起不来
    env = dict((k, v) for k, v in os.environ.items() if not k.upper().startswith("PYTHON"))
    supplied = repr(args).upper()
    modes = [word for word in ("EDITOR", "TERMINAL") if word in supplied]
    view = modes[0].lower() if len(modes) == 1 else "choose"
    subprocess.Popen([EXE, "--" + view], cwd=os.path.dirname(EXE), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, creationflags=0x00000008)
