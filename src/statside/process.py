"""The PROCESS macro provides bootstrap tests for mediation and moderation. Download it locally
from the author's official site only when the user requests it and consents.

Andrew F. Hayes prohibits redistribution. Provide download instructions only and exclude the
macro from the installer, reproduction packages, and GitHub.
"""

from __future__ import annotations

import io
import json
import re
import time
import urllib.error
import urllib.request
import zipfile
from http.client import HTTPResponse
from pathlib import Path
from urllib.parse import urlsplit

from . import lang
from .data import DataError
from .lang import L

PAGE = "https://www.afhayes.com/download.html"
KNOWN = "https://www.afhayes.com/public/processv51.zip"  # Fallback when the web page cannot be read
AT_MOST = 60 * 2 ** 20
HOME = lang.HOME


def ready() -> Path | None:
    f = HOME / "process" / "process.sps"
    return f if f.is_file() else None


def version() -> str:
    try:
        return json.loads((HOME / "process" / "about.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return ""


def _check_url(url: str) -> None:
    try:
        target = urlsplit(url)
    except ValueError:
        target = None
    # Match the full host exactly. Reject user information, nondefault ports, and other subdomains.
    if not target or target.scheme != "https" or target.netloc.lower().removesuffix(":443") not in {"afhayes.com", "www.afhayes.com"}:
        raise DataError(L("PROCESS 官网把下载转到了别的网站，我没有下载。", "The PROCESS site redirected the download to another website, so I did not download it."))


class _OfficialRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            _check_url(newurl)
        except DataError:
            fp.close()
            raise
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(req: urllib.request.Request, timeout: int) -> HTTPResponse:
    return urllib.request.build_opener(_OfficialRedirect()).open(req, timeout=timeout)


def _get(url: str, seconds: int = 30):
    _check_url(url)
    r = _open(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=seconds)
    try:
        _check_url(r.url)
    except DataError:
        r.close()
        raise
    return r


def newest() -> str:
    """Select the highest version number listed on the official site."""
    try:
        with _get(PAGE, 15) as r:
            got = re.findall(r"""href=["']([^"']*processv(\d+)\w*\.zip)["']""", r.read(2 ** 21).decode("utf-8", "replace"), re.I)
    except (OSError, urllib.error.URLError):
        return KNOWN
    if not got:
        return KNOWN
    return urllib.request.urljoin(PAGE, max(got, key=lambda x: float(x[1][0] + "." + x[1][1:] if len(x[1]) > 1 else x[1]))[0])


def _macro(body: bytes) -> bytes:
    """Extract only the SPSS syntax file from the archive, which also contains SAS and R files."""
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            names = [n for n in z.namelist() if n.rsplit("/", 1)[-1].lower() == "process.sps" and not n.startswith("__MACOSX")]
            text = z.read(names[0]) if names else b""
    except zipfile.BadZipFile:
        text = b""
    if not re.search(rb"define\s+!?process", text, re.I):
        raise DataError(L("下载下来的文件里没有 SPSS 能用的 PROCESS，可能官网改版了。可以自己去 afhayes.com 下载。", "The download does not contain PROCESS for SPSS. The site may have changed. You can get it yourself from afhayes.com."))
    return text


def fetch(told=lambda percent: None) -> Path:
    url = newest()
    try:
        with _get(url) as r:
            size, body = int(r.headers.get("Content-Length") or 0), io.BytesIO()
            while part := r.read(2 ** 18):
                body.write(part)
                if body.tell() > AT_MOST:
                    raise DataError(L("文件大得不正常，我没有下载。", "The file is unusually large, so I did not download it."))
                if size:
                    told(100 * body.tell() // size)
    except (OSError, urllib.error.URLError):
        raise DataError(L("连不上 PROCESS 的官网，看看网络，过一会儿再试。", "I cannot reach the PROCESS website. Check your network and try again later.")) from None
    text = _macro(body.getvalue())
    to = HOME / "process"
    to.mkdir(parents=True, exist_ok=True)
    v = re.search(r"processv(\d)(\d*)", url, re.I)
    (to / "about.json").write_text(json.dumps({"version": f"{v[1]}.{v[2] or 0}" if v else "", "url": url, "date": time.strftime("%Y-%m-%d")}), encoding="utf-8")
    (to / "process.sps").write_bytes(text)
    return to / "process.sps"
