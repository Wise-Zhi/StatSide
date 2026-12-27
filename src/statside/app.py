"""Start the sidebar in a small desktop window by default or in a browser with --browser."""

from __future__ import annotations

import argparse
import os
import threading
import time
import webbrowser

from .ai import Config
from .dock import DEFAULT_TARGET
from .memory import DEFAULT
from .server import Session, make_server


def main() -> None:
    ap = argparse.ArgumentParser(prog="statside")
    ap.add_argument("--browser", action="store_true", help="在浏览器里打开，不吸附")
    ap.add_argument("--no-open", action="store_true", help="配合 --browser：只启动服务，不自动打开")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--target", default=DEFAULT_TARGET, help="要贴着的窗口标题（正则）")
    ap.add_argument("--env-key", action="store_true", help="使用环境变量 DEEPSEEK_API_KEY（会产生费用）")
    args = ap.parse_args()

    session = Session(Config(api_key=os.environ.get("DEEPSEEK_API_KEY", "") if args.env_key else ""), DEFAULT)
    server, url = make_server(session, args.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    if args.browser:
        print(url, flush=True)
        if not args.no_open:
            webbrowser.open(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return

    from . import dock
    dock.use_real_pixels()
    import webview

    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window("统计侧边栏", url, width=400, height=760, min_size=dock.MIN_SIZE)

    def attach() -> None:
        session.dock = dock.Dock(int(window.native.Handle.ToInt64()), args.target)
        session.dock.start()

    window.events.shown += attach
    window.events.closing += lambda: session.dock and session.dock.stop()
    webview.start()


if __name__ == "__main__":
    main()
