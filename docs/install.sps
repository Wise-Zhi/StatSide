BEGIN PROGRAM Python3.
import hashlib, urllib.request
url = "https://raw.githubusercontent.com/Wise-Zhi/StatSide/v0.1.2/docs/install-0.1.2.py"
pin = "74e5a65b6a64b4d738c2db3b2de70d4b6f9b4dc5d70224610673e54492f8dc45"
with urllib.request.urlopen(url, timeout=60) as response:
    code = response.read(65537)
if hashlib.sha256(code).hexdigest() != pin:
    raise RuntimeError("StatSide download could not be verified")
setup = {"__name__": "statside_setup"}
exec(compile(code, "StatSide setup", "exec"), setup)
setup["main"]("install")
END PROGRAM.
