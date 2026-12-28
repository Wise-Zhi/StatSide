"""Protect the published SPSS installer and keep it out of candidate setup."""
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
# SHA-256 of the exact v0.1.2 files at b70076f6a6310e74529fc0fc964e9c01fbb4a931.
# A source archive or shallow checkout may not have the tag available.
BLOCK_SHA256 = "5f88591584a09b9cf99b0f0e25e44766b834a22e2bd341196d9b823914e194ec"
INSTALLER_SHA256 = "74e5a65b6a64b4d738c2db3b2de70d4b6f9b4dc5d70224610673e54492f8dc45"
INSTALLER_URL = "https://raw.githubusercontent.com/Wise-Zhi/StatSide/v0.1.2/docs/install-0.1.2.py"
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
    installer = (DOCS / "install-0.1.2.py").read_bytes()
    assert hashlib.sha256(installer).hexdigest() == INSTALLER_SHA256
    code = installer.decode("utf-8")
    ast.parse(code, feature_version=(3, 8))
    assert f'pin = "{INSTALLER_SHA256}"' in published_program
    assert f'url = "{INSTALLER_URL}"' in published_program
    assert 'SOURCE_URL = "https://codeload.github.com/Wise-Zhi/StatSide/zip/refs/tags/v0.1.2"' in code
    assert 'SOURCE_SHA256 = "12b8af22990c21528fb48c75730940c5e1e660f95097046f40fd53e12dd107c1"' in code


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
def test_candidate_setup_does_not_send_users_to_the_old_release(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    assert SOURCE_SETUP in text
    # The version can appear in a warning, but setup must not link to the tag or live manuals.
    decoded = unquote(html.unescape(text)).lower()
    for old in (
        "begin program python3.", "install.sps", "install-0.1.2.py", "v0.1.2.zip", "/v0.1.2",
        "/archive/", "/releases", "/refs/tags/", "codeload.github.com", "/blob/main/readme",
        "/blob/main/docs/installation.md", "wise-zhi.github.io/statside/",
    ):
        assert old not in decoded


@pytest.mark.parametrize("name,status,model,error", [
    ("index.html", "Unreleased", "online model",
     "Network error. This analysis did not finish. Check your connection and try again."),
    ("zh.html", "尚未发布", "在线模型", "网络异常，未完成本次分析。请检查网络后重试。"),
], ids=["en", "zh"])
def test_candidate_pages_describe_and_copy_source_setup(name, status, model, error):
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
    assert re.findall(r'<code id="snippet">(.*?)</code>', page, re.S) == [SOURCE_SETUP]
    assert 'class="download" href="#install"' in hero and 'id="install"' in page
    [data] = re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)
    app = json.loads(data)
    assert not {"softwareVersion", "downloadUrl", "releaseNotes"} & app.keys()
    assert status in app["description"] and model in app["softwareRequirements"]
    for attr in ('name="description"', 'property="og:description"'):
        assert f'<meta {attr} content="{html.escape(app["description"])}">' in page
