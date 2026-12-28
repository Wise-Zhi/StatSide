BEGIN PROGRAM Python3.
import hashlib, urllib.request
url = "https://raw.githubusercontent.com/Wise-Zhi/StatSide/v0.2.1/docs/install-0.2.1.py"
pin = "34948f2bcf8da2a72210813acc8857d004c4fb8565c3a838c153ff630c49c75d"
with urllib.request.urlopen(url, timeout=60) as response:
    code = response.read(65537)
if hashlib.sha256(code).hexdigest() != pin:
    raise RuntimeError("StatSide download could not be verified")
setup = {"__name__": "statside_setup"}
exec(compile(code, "StatSide setup", "exec"), setup)
setup["main"]("install")
END PROGRAM.
