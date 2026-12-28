"""Keep both languages and the SPSS installer on the same reviewed release."""
import ast
import hashlib
import html
import json
from pathlib import Path
import re
from unittest.mock import Mock
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
BLOCK_SHA256 = "501a38cd51e946fb7e55fab2854b0f42a38ffb0a6f01e80ffdff1e8e3fc6e883"
INSTALLER_SHA256 = "34948f2bcf8da2a72210813acc8857d004c4fb8565c3a838c153ff630c49c75d"
INSTALLER_URL = "https://raw.githubusercontent.com/Wise-Zhi/StatSide/v0.2.1/docs/install-0.2.1.py"
DOWNLOAD_URL = "https://github.com/Wise-Zhi/StatSide/archive/refs/tags/v0.2.1.zip"
RELEASE_URL = "https://github.com/Wise-Zhi/StatSide/releases/tag/v0.2.1"
SOURCE_SETUP = """uv sync --locked --python 3.12
uv run --locked statside --self-test
uv run --locked statside --register"""


@pytest.fixture
def published_program():
    # Check the wrapper before any test executes it, even when run in isolation.
    raw = (DOCS / "install.sps").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == BLOCK_SHA256
    lines = raw.decode("utf-8").splitlines()
    assert lines[0] == "BEGIN PROGRAM Python3." and lines[-1] == "END PROGRAM."
    return "\n".join(lines[1:-1])


def test_bootstrap_is_pinned_and_spss_python_38_compatible(published_program):
    ast.parse(published_program, feature_version=(3, 8))
    installer = (DOCS / "install-0.2.1.py").read_bytes()
    assert hashlib.sha256(installer).hexdigest() == INSTALLER_SHA256
    code = installer.decode("utf-8")
    ast.parse(code, feature_version=(3, 8))
    assert f'pin = "{INSTALLER_SHA256}"' in published_program
    assert f'url = "{INSTALLER_URL}"' in published_program
    assert 'SOURCE_URL = "https://codeload.github.com/Wise-Zhi/StatSide/zip/refs/tags/v0.2.1"' in code
    assert 'SOURCE_SHA256 = "a0453109fe08cb4f4f28a1d7fa3f85f2f27421f53e077596fc01e8eb6ff62dab"' in code


def test_old_versioned_bootstrap_is_unchanged():
    # Existing copies of the old block must still match their own archived pin.
    previous = (DOCS / "install-0.2.0.py").read_bytes()
    assert hashlib.sha256(previous).hexdigest() == "9363f98ca99087a134d31e75815270e6b3e34258a1a9eb44ad6b9b57827e1c02"
    old = (DOCS / "install-0.1.2.py").read_bytes()
    assert hashlib.sha256(old).hexdigest() == "74e5a65b6a64b4d738c2db3b2de70d4b6f9b4dc5d70224610673e54492f8dc45"


def test_changed_download_stops_before_execution(monkeypatch, published_program):
    import urllib.request

    response = Mock()
    response.read.return_value = b'raise AssertionError("unverified code ran")'
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    download = Mock(return_value=response)
    monkeypatch.setattr(urllib.request, "urlopen", download)
    with pytest.raises(RuntimeError, match="could not be verified"):
        exec(published_program, {})
    download.assert_called_once_with(INSTALLER_URL, timeout=60)
    response.read.assert_called_once_with(65537)


@pytest.mark.parametrize("name", ["README.md", "README.zh-CN.md", "docs/index.html", "docs/zh.html"])
def test_setup_uses_the_exact_new_block(name, published_program):
    text = (ROOT / name).read_text(encoding="utf-8")
    block = "BEGIN PROGRAM Python3.\n" + published_program + "\nEND PROGRAM."
    assert html.unescape(text).count(block) == 1
    assert text.count("BEGIN PROGRAM Python3.\nimport hashlib") == 1
    if name.endswith(".md"):
        assert SOURCE_SETUP in text
    decoded = unquote(html.unescape(text)).lower()
    for old in ("install-0.2.0.py", "v0.2.0.zip", "/releases/tag/v0.2.0",
                "install-0.1.2.py", "v0.1.2.zip", "/releases/tag/v0.1.2", "0.2.1.dev0", "{{statside_install_block}}"):
        assert old not in decoded


@pytest.mark.parametrize("name,status,model,error", [
    ("index.html", "pre-release", "online model",
     "Network error. This analysis did not finish. Check your connection and try again."),
    ("zh.html", "预发布版", "在线模型", "网络异常，未完成本次分析。请检查网络后重试。"),
], ids=["en", "zh"])
def test_pages_describe_and_copy_spss_setup(name, status, model, error, published_program):
    page = (DOCS / name).read_text(encoding="utf-8")
    body = page.split("<body>", 1)[1]
    hero = body.split('<section class="wrap hero"', 1)[1].split("</section>", 1)[0]
    assert status in hero and model in hero and "api key" in hero.lower()
    assert "/model" in body and error in body
    assert not any(hint in body for hint in (
        "Choose <strong>Skip</strong>", "compatible local endpoint", "work offline",
        "跳过模型设置", "兼容的本地接口", "可离线使用",
    ))
    assert page.count('id="snippet"') == 1 and 'src="install-copy.js"' in page
    assert page.count('id="copy"') == 1
    [snippet] = re.findall(r'<code id="snippet">(.*?)</code>', page, re.S)
    assert html.unescape(snippet) == "BEGIN PROGRAM Python3.\n" + published_program + "\nEND PROGRAM."
    assert 'class="download" href="#install"' in hero and 'id="install"' in page
    [data] = re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)
    app = json.loads(data)
    assert app["softwareVersion"] == "0.2.1"
    assert app["downloadUrl"] == DOWNLOAD_URL and DOWNLOAD_URL in hero
    assert app["releaseNotes"] == RELEASE_URL and RELEASE_URL in body
    assert status in app["description"] and model in app["softwareRequirements"]
    for attr in ('name="description"', 'property="og:description"'):
        assert f'<meta {attr} content="{html.escape(app["description"])}">' in page
