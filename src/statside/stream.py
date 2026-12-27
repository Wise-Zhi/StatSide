"""AI 的回答边写边看。

Harness 只在整段写完后才交回来，所以让它连到本机的这个小中转：请求原样转给那一家，回来的字流过时顺便看一眼。
什么都不存、不改；中转只在本机听，路径里带暗号。
"""

from __future__ import annotations

import json
import secrets
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from . import ai
from .local_http import MAX_JSON, content_length, discard

SKIP = {"host", "content-length", "connection", "accept-encoding", "transfer-encoding", "proxy-connection", "expect"}


def words(line: bytes) -> str:
    """一行 SSE 里的正文。三种格式都认，思考过程不算。"""
    if not line.startswith(b"data:"):
        return ""
    try:
        d = json.loads(line[5:])
        if d.get("type") == "content_block_delta":
            return d["delta"].get("text") or ""
        if d.get("choices"):
            return (d["choices"][0].get("delta") or {}).get("content") or ""
        if d.get("candidates"):
            return "".join(p.get("text") or "" for p in d["candidates"][0]["content"]["parts"] if not p.get("thought"))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    return ""


class Tap:
    def __init__(self, to: str, tell: Callable[[str], None]):
        """tell 收到的是这一段到现在为止的全部正文；每次新的请求从空的开始。"""
        secret, base = "/" + secrets.token_urlsafe(16), to.rstrip("/")

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): ...

            def pass_on(self) -> None:
                size = content_length(self.headers)
                if not self.path.startswith(secret + "/"):
                    discard(self, size)
                    return self.send_error(404)
                if size is None or size > MAX_JSON:
                    discard(self, size)
                    return self.send_error(400 if size is None else 413)
                body = self.rfile.read(size)
                heads = {k: v for k, v in self.headers.items() if k.lower() not in SKIP} | {"Accept-Encoding": "identity"}
                req = urllib.request.Request(base + self.path[len(secret):], body or None, heads, method=self.command)
                try:
                    r = ai.model_urlopen(req, timeout=120)
                except urllib.error.HTTPError as e:
                    r = e
                except OSError:
                    return self.send_error(502, "ECONNREFUSED")
                with r:
                    self.send_response(r.status)
                    for k, v in r.headers.items():
                        if k.lower() not in SKIP | {"content-encoding"}:
                            self.send_header(k, v)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.flow(r)

            def flow(self, r) -> None:
                said, rest = "", b""
                while chunk := r.read1(65536):
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    *lines, rest = (rest + chunk).split(b"\n")
                    new = "".join(map(words, lines))
                    if new:
                        said += new
                        try:
                            tell(said)
                        except Exception:  # 看不看得见都不能耽误回答
                            pass

            do_POST = do_GET = pass_on

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.srv.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}{secret}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
