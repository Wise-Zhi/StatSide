"""Local endpoints accept only bodies of known length. Avoid Windows connection resets when rejecting short requests."""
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
    """Drain only a small, bounded amount of input to avoid long waits or large allocations for invalid requests."""
    handler.close_connection = True
    if size:
        try:
            handler.connection.settimeout(1.0)
            handler.rfile.read(min(size, 65536))
        except OSError:
            pass
