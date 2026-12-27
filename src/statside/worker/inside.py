"""Start inside SPSS because versions 29 through 31.0.1 reject external connections. IBM confirmed the issue and fixed it in 31.0.2.

SPSS sets the connection port in an environment variable when running this script. Launch a detached process that inherits the port and connects, then exit immediately to free SPSS.
"""

import json
import os
import subprocess
import sys

here = os.path.dirname(os.path.abspath(sys.argv[0]))
with open(os.path.join(here, "call.json")) as f:
    call = json.load(f)
subprocess.Popen([os.path.join(sys.prefix, "python.exe"), os.path.join(here, "worker.py"), "dial", str(call["port"]), call["token"], call["path"], call["look"]],
                 cwd=here, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=0x08000000)
