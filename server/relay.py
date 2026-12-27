"""AI 中转：学生的电脑连它，它拿着我们的 Key 去连 DeepSeek。Key 不出这台服务器。

只用标准库，一台最小的云服务器就够：
    DEEPSEEK_API_KEY=... python relay.py          监听 127.0.0.1:8787，前面用 Caddy 或 nginx 加 https

防滥用：系统提示词由这里写死，所以别人拿去也只能问统计；每台电脑、每个网址、全部加起来都有每天的上限。
不保存、不打印任何问题内容，只记次数。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

URL = "https://api.deepseek.com/chat/completions"
BIGGEST = 60_000  # 一次提问最多这么多字节
SYSTEM = (Path(__file__).parent / "system.txt")


class Limits:
    """每天的次数。重启会清零，够用了。"""

    def __init__(self, device: int = 40, address: int = 400, total: int = 5000, today=lambda: time.strftime("%Y-%m-%d")):
        self.most, self.today = {"device": device, "address": address, "total": total}, today
        self.day, self.used, self.lock = "", {}, threading.Lock()

    def take(self, device: str, address: str) -> bool:
        with self.lock:
            if self.day != self.today():
                self.day, self.used = self.today(), {}
            keys = [("device", device), ("address", address), ("total", "")]
            if any(self.used.get(k, 0) >= self.most[k[0]] for k in keys):
                return False
            for k in keys:
                self.used[k] = self.used.get(k, 0) + 1
            return True


def clean(body: bytes, system: str) -> dict:
    """只认我们自己程序会发的样子，其余的一律不转。"""
    d = json.loads(body)
    said = [m for m in d["messages"] if m["role"] in {"user", "assistant"}][-12:]
    if not said or not all(isinstance(m["content"], str) for m in said):
        raise ValueError("messages")
    return {"model": os.environ.get("RELAY_MODEL", "deepseek-flash"), "max_tokens": 2000, "stream": False,
            "response_format": {"type": "json_object"}, "thinking": {"type": "disabled"},
            "messages": [{"role": "system", "content": system}, *({"role": m["role"], "content": m["content"]} for m in said)]}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fp.close()
        raise urllib.error.URLError("Unexpected upstream redirect")


def forward(body: dict) -> bytes:
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    req.add_unredirected_header("Authorization", f"Bearer {os.environ['DEEPSEEK_API_KEY']}")
    with urllib.request.build_opener(_NoRedirect()).open(req, timeout=60) as r:
        return r.read()


def make(port: int, limits: Limits, system: str, send=forward) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        timeout = 20

        def reply(self, code: int, body: bytes = b"{}") -> None:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0) if (self.headers.get("Content-Length") or "0").isdigit() else 0
            device = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            raw = self.rfile.read(min(size, BIGGEST * 2))  # 要拒绝也先收完，不然对方看到的是断线
            if self.path != "/chat/completions" or not re.fullmatch(r"[0-9a-f]{32}", device):
                return self.reply(404)
            if not 0 < size <= BIGGEST:
                return self.reply(413)
            # 只有本机的反向代理能连进来，所以它写的来源地址可信；取最后一个，前面的可以伪造
            came = (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[-1].strip()
            try:
                body = clean(raw, system)
            except (ValueError, KeyError, TypeError):
                return self.reply(400)
            if not limits.take(device, hashlib.sha256(came.encode()).hexdigest()):
                return self.reply(429)
            try:
                self.reply(200, send(body))
            except urllib.error.HTTPError as e:
                print("upstream", e.code, file=sys.stderr, flush=True)
                self.reply(502)
            except OSError:
                self.reply(502)

        def log_message(self, *_) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    if not os.environ.get("DEEPSEEK_API_KEY"):
        sys.exit("DEEPSEEK_API_KEY is not set")
    make(int(os.environ.get("PORT", "8787")), Limits(), SYSTEM.read_text(encoding="utf-8")).serve_forever()
