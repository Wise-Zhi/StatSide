"""Keep the SPSS block, both manuals and both site languages on one reviewed pin."""
import ast
import hashlib
import html
from pathlib import Path
import re
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
BLOCK = (DOCS / "install.sps").read_text(encoding="utf-8").strip()
PROGRAM = "\n".join(BLOCK.splitlines()[1:-1])


def test_documents_supply_the_same_block():
    assert BLOCK.startswith("BEGIN PROGRAM Python3.\n") and BLOCK.endswith("\nEND PROGRAM.")
    for name in ("README.md", "README.zh-CN.md"):
        assert (ROOT / name).read_text(encoding="utf-8").count(BLOCK) == 1
    for name in ("index.html", "zh.html"):
        page = (DOCS / name).read_text(encoding="utf-8")
        assert html.unescape(page).count(BLOCK) == 1
        assert page.count('id="snippet"') == 1 and 'src="install-copy.js"' in page
        assert "archive/refs/tags/v0.1.2.zip" in page


def test_bootstrap_is_pinned_and_spss_python_38_compatible():
    ast.parse(PROGRAM, feature_version=(3, 8))
    installer = DOCS / "install-0.1.2.py"
    code = installer.read_text(encoding="utf-8")
    ast.parse(code, feature_version=(3, 8))
    assert f'pin = "{hashlib.sha256(code.encode()).hexdigest()}"' in PROGRAM
    assert "https://raw.githubusercontent.com/Wise-Zhi/StatSide/v0.1.2/docs/install-0.1.2.py" in PROGRAM
    assert re.search(r'SOURCE_SHA256 = "[0-9a-f]{64}"', code)


def test_changed_download_stops_before_execution(monkeypatch):
    import urllib.request

    response = Mock()
    response.read.return_value = b'raise AssertionError("unverified code ran")'
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(urllib.request, "urlopen", lambda *args, **kwargs: response)
    with pytest.raises(RuntimeError, match="could not be verified"):
        exec(PROGRAM, {})
    response.read.assert_called_once_with(65537)
