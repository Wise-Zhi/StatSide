"""SPSS 29 到 31.0.1 从外面连不上（IBM 确认过的毛病，31.0.2 修好了），就从 SPSS 里面启动。

SPSS 运行这个脚本时会把连接端口放进环境变量，这里再放一个脱开的进程带着它去连，自己马上结束，不占着 SPSS。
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
