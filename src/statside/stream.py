"""Show AI responses as they arrive.

Harness returns only complete responses, so route it through a local relay that forwards requests unchanged to the provider and reads the response stream in transit.
The relay retains no request or response content, listens only locally, and includes a secret in the path.
"""

from __future__ import annotations

import json
import secrets
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from . import ai
from .local_http import MAX_JSON, content_length, discard

SKIP = {"host", "content-length", "connection", "accept-encoding", "transfer-encoding", "proxy-connection", "expect"}


def words(line: bytes) -> str:
    """Extract response text from one SSE line in any of three formats, excluding reasoning."""
    if not line.startswith(b"data:"):
        return ""
    try:
        d = json.loads(line[5:])
        if d.get("error") or d.get("type") == "error":
            return ""
        if d.get("type") == "content_block_delta":
            return d["delta"].get("text") or ""
        if d.get("choices"):
            return (d["choices"][0].get("delta") or {}).get("content") or ""
        if d.get("candidates"):
            return "".join(p.get("text") or "" for p in d["candidates"][0]["content"]["parts"] if not p.get("thought"))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    return ""


@dataclass
class Turn:
    """Keep a confirmed disconnect until the user submits another turn."""
    http_error: int = 0
    disconnected: bool = False

    def failed(self, error: Exception) -> None:
        # Never retain an exception or its request details across the thread boundary.
        if isinstance(error, ai.AIError) and str(error) != ai.network_error():
            self.http_error = 400
        else:
            self.disconnected = True


class Tap:
    def begin(self) -> Turn:
        # A late reader can only update its own turn.
        self.turn = turn = Turn()
        return turn

    def __init__(self, to: str, tell: Callable[[str], None], *, blocked: Callable[[], bool] | None = None):
        """Pass all response text received so far to tell. Start each request with an empty buffer."""
        tap = self
        self.begin()
        secret, base = "/" + secrets.token_urlsafe(16), to.rstrip("/")

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): ...

            def disconnected(self) -> None:
                # Only the SDK sees this non-retryable response. A synthetic 502
                # makes Harness retry six times and hides the original failure.
                body = b'{"error":{"message":"STATSIDE_NETWORK_ERROR"}}'
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def pass_on(self) -> None:
                try:
                    self.forward()
                except OSError:
                    # The SDK can close its side of the relay when the user stops.
                    self.close_connection = True

            def forward(self) -> None:
                size = content_length(self.headers)
                if not self.path.startswith(secret + "/"):
                    discard(self, size)
                    return self.send_error(404)
                if size is None or size > MAX_JSON:
                    discard(self, size)
                    return self.send_error(400 if size is None else 413)
                turn = tap.turn
                body = self.rfile.read(size)
                if blocked and blocked():
                    # A tool can invalidate the turn after the last provider reply.
                    # Never forward another paid request for that failed turn.
                    return self.send_error(400, "Analysis paused")
                if turn.disconnected:
                    # A retry after response headers have already been sent stops here.
                    return self.disconnected()
                heads = {k: v for k, v in self.headers.items() if k.lower() not in SKIP} | {"Accept-Encoding": "identity"}
                req = urllib.request.Request(base + self.path[len(secret):], body or None, heads, method=self.command)
                try:
                    r = ai.model_urlopen(req, timeout=120)
                except urllib.error.HTTPError as e:
                    r = e
                except (*ai.PROVIDER_IO_ERRORS, ai.AIError) as error:
                    turn.failed(error)
                    return self.disconnected() if turn.disconnected else self.send_error(400)
                with r:
                    turn.http_error = r.status if r.status >= 400 else 0
                    self.send_response(r.status)
                    for k, v in (r.headers or {}).items():
                        if k.lower() not in SKIP | {"content-encoding"}:
                            self.send_header(k, v)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.flow(r, turn)

            def flow(self, r, turn: Turn) -> None:
                said, rest = "", b""
                while True:
                    try:
                        chunk = r.read1(65536)
                    except (*ai.PROVIDER_IO_ERRORS, ai.AIError) as error:
                        # Headers are already on the wire. Preserve any explicit HTTP error.
                        if r.status < 400:
                            turn.failed(error)
                        return
                    if not chunk:
                        # HTTPResponse.read1 can return EOF with bytes still outstanding.
                        remaining = getattr(r, "length", None)
                        if r.status < 400 and isinstance(remaining, int) and remaining > 0:
                            turn.disconnected = True
                        return
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    if r.status >= 400 or turn is not tap.turn or turn.disconnected:
                        continue
                    *lines, rest = (rest + chunk).split(b"\n")
                    new = "".join(map(words, lines))
                    if new:
                        said += new
                        try:
                            tell(said)
                        except Exception:  # Preview availability must never delay the response.
                            pass

            do_POST = do_GET = pass_on

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.srv.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}{secret}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
