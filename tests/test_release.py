"""Verify release files on standard Windows using only temporary directories and a local HTTP server."""

import hashlib
import importlib.util
import os
import subprocess
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import ROOT
from statside import desk, server


def test_uninstall_leaves_data_reports_and_macros_intact(tmp_path):
    keep = ["data/survey/edited.sav", "data/survey/from.txt", "word/backup.docx", "process/process.sps"]
    remove = ["chats/a/test.json", "ai/work/settings", "ai.json", "errors.txt", "remembered.json"]
    for name in keep + remove:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("test")
    desk.clear_history(tmp_path)
    assert all((tmp_path / name).read_text() == "test" for name in keep)
    assert not any((tmp_path / name).exists() for name in remove)


def test_sidebar_uses_packaged_sample():
    assert server.SAMPLE.is_relative_to(Path(server.__file__).parent) and server.SAMPLE.is_file()


def test_manual_spss_check_never_forces_the_application_to_exit(monkeypatch):
    import check_spss
    from types import SimpleNamespace

    seen, opened = [], iter([None, Path("SPSS")])
    monkeypatch.setattr(check_spss.spss, "home", lambda: next(opened))
    monkeypatch.setattr(check_spss, "make", lambda f: None)
    monkeypatch.setattr(check_spss, "subprocess", SimpleNamespace(
        Popen=lambda *a, **k: SimpleNamespace(pid=199, poll=lambda: None),
        run=lambda args, **k: seen.append(args)))
    monkeypatch.setattr(check_spss, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setattr(check_spss, "run_all", lambda _: pytest.fail("simulated check failure"))
    with pytest.raises(pytest.fail.Exception, match="simulated check failure"):
        check_spss.main()
    assert not seen


def test_offline_self_test_uses_no_spss_or_user_data(tmp_path, monkeypatch):
    monkeypatch.setenv("STATSIDE_HOME", str(tmp_path))
    monkeypatch.setattr(desk, "find_spss", lambda: pytest.fail("must not start SPSS"))
    monkeypatch.setattr(desk.calling, "put", lambda: pytest.fail("must not register extensions"))
    monkeypatch.setattr(sys, "argv", ["statside", "--self-test"])
    desk.main()
    assert not list(tmp_path.iterdir())


def test_release_notices(tmp_path):
    spec = importlib.util.spec_from_file_location("builder", ROOT / "build_exe.py")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    builder.notices(tmp_path)
    for name in ("python", "pyreadstat", "pandas", "openpyxl", "deepseek-harness-sdk", "numpy"):
        assert any(p.is_file() and p.stat().st_size for p in (tmp_path / name).rglob("*")), name
    assert (tmp_path / "deepseek-harness-runtime-bin" / "THIRD_PARTY_NOTICES.md").is_file()
    assert (tmp_path / "et-xmlfile" / "AUTHORS.txt").stat().st_size > 0


def test_spss_connection_never_invokes_process_tree_kill():
    for name in ("spss.py", "desk.py", "worker/spss_worker.py", "single.py"):
        source = (ROOT / "src/statside" / name).read_text(encoding="utf-8").lower()
        assert "taskkill" not in source and "terminateprocess" not in source


def test_sidebar_batch_runs_the_real_sidebar(tmp_path):
    # Capture only the uv arguments to avoid opening windows or syncing the user's environment.
    (tmp_path / "uv.cmd").write_text('@echo off\necho %*\n', encoding="ascii")
    env = os.environ | {"PATH": str(tmp_path) + os.pathsep + os.environ["PATH"]}
    p = subprocess.run([str(ROOT / "start.bat"), "--browser", "--no-open"],
                       env=env, capture_output=True, timeout=20, stdin=subprocess.DEVNULL)
    assert p.returncode == 0
    assert b"statside.app --browser --no-open" in p.stdout and b"--extra sidebar" in p.stdout


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_): pass


@pytest.mark.parametrize("valid", [True, False])
def test_installer_verifies_without_running_any_payload(tmp_path, valid):
    assert "$VerifyOnly" in (ROOT / "install.ps1").read_text(encoding="utf-8-sig")
    f = tmp_path / "statside-setup.exe"
    f.write_bytes(b"test payload, not executable")
    expected = hashlib.sha256(f.read_bytes() if valid else b"old version").hexdigest()
    f.with_suffix(".exe.sha256").write_text(f"{expected}  {f.name}\n", encoding="ascii")
    serve = lambda *a: QuietHandler(*a, directory=str(tmp_path))
    with ThreadingHTTPServer(("127.0.0.1", 0), serve) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            env = os.environ | {"STATSIDE_QUIET": "1", "TEMP": str(tmp_path), "STATSIDE_FROM": f"http://127.0.0.1:{http.server_port}"}
            p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned",
                                "-File", str(ROOT / "install.ps1"), "-VerifyOnly"],
                               env=env, cwd=tmp_path, capture_output=True, timeout=30)
        finally:
            http.shutdown()
    assert (p.returncode == 0) is valid, (p.stdout[-300:], p.stderr[-300:])
    assert not list(tmp_path.glob("statside-setup-*.exe"))
    if valid:
        assert expected.encode() in p.stdout.lower()
