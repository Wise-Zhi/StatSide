"""本地端点只处理已知长度的正文。短请求被拒绝时，避免 Windows 复位连接。"""
from email.message import Message
from http.server import BaseHTTPRequestHandler

MAX_JSON = 16 * 1024 * 1024


def content_length(headers: Message) -> int | None:
    values = headers.get_all("Content-Length", [])
    if "Transfer-Encoding" in headers or len(values) > 1:
        return None
    value = values[0].strip() if values else "0"
    if len(value) > 18 or not value.isascii() or not value.isdigit():
        return None
    return int(value)


def discard(handler: BaseHTTPRequestHandler, size: int | None) -> None:
    """只清掉有界的少量输入，避免为错误请求长时间等待或分配大块内存。"""
    handler.close_connection = True
    if size:
        try:
            handler.connection.settimeout(1.0)
            handler.rfile.read(min(size, 65536))
        except OSError:
            pass
