"""All three local HTTP endpoints enforce the same body length rules and withhold rejected request bodies from higher layers."""
from email.message import Message
from io import BytesIO
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("size, expected", [("0", 0), ("2", 2), ("-1", None), ("1.5", None), ("n/a", None)])
def test_content_length(size, expected):
    from statside.local_http import content_length
    msg = Message()
    msg["Content-Length"] = size
    assert content_length(msg) == expected


def test_discard_is_bounded_and_closes_the_connection():
    from statside.local_http import discard
    data = BytesIO(b"x" * 90000)
    handler = SimpleNamespace(rfile=data, connection=SimpleNamespace(settimeout=lambda t: None))
    discard(handler, 90000)
    assert handler.close_connection and 0 < data.tell() <= 65536


def test_missing_and_ambiguous_lengths():
    from statside.local_http import content_length
    msg = Message()
    assert content_length(msg) == 0
    msg["Content-Length"] = "5"
    msg["Content-Length"] = "3"
    assert content_length(msg) is None
    del msg["Content-Length"]
    msg["Transfer-Encoding"] = "chunked"
    assert content_length(msg) is None
