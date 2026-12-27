# -*- coding: utf-8 -*-
"""Choose an interface in SPSS or open one directly with EDITOR or TERMINAL. Compatible with Python 3.4 bundled with SPSS."""

import os
import subprocess

EXE = r"@EXE@"


def Run(args):
    if not os.path.exists(EXE):
        print("statside is not installed any more. Run the install line again.")
        return
    # Inheriting variables SPSS sets for its own Python can prevent other Python interpreters from starting.
    env = dict((k, v) for k, v in os.environ.items() if not k.upper().startswith("PYTHON"))
    supplied = repr(args).upper()
    modes = [word for word in ("EDITOR", "TERMINAL") if word in supplied]
    view = modes[0].lower() if len(modes) == 1 else "choose"
    subprocess.Popen([EXE, "--" + view], cwd=os.path.dirname(EXE), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, creationflags=0x00000008)
