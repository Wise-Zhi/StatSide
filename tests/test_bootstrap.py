"""Offline bootstrap checks. No SPSS, downloads, or child processes."""
import ast
import hashlib
import io
import os
from pathlib import Path
import stat
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock
import zipfile

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "docs/install-0.2.0.py"
PREFIX = "StatSide-0.2.0/"
PAIR = ("STATSIDE.xml", "STATSIDE.py")
WORKER = "src/statside/worker/"
UV = "uv-0.11.29.data/scripts/uv.exe"
FILES = {name: (ROOT / name).read_bytes() for name in (
    "pyproject.toml", "uv.lock", "src/statside/__init__.py", "src/statside/desk.py",
    "src/statside/sample/zh/练习数据.sav", WORKER + PAIR[0], WORKER + PAIR[1],
    "spss_menu/StatSide.sps", "spss_menu/Editor.sps", "spss_menu/Terminal.sps",
)}
FILES["docs/install-0.2.0.py"] = b"raise AssertionError"
FILES["spss_menu/open_statside.py"] = b"raise AssertionError"


def archive(files, prefix=PREFIX):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(prefix + name, content)
    return data.getvalue()


@pytest.fixture
def boot(monkeypatch, tmp_path):
    local = tmp_path / "新 profile"
    ext = local / "IBM/SPSS/Statistics/27/extensions"
    ext.mkdir(parents=True)
    home = local / "StatSide/0.2.0"
    exe = home / ".venv/Scripts/statside.exe"
    spss = SimpleNamespace(__version__="27.0.1.0", Submit=Mock(return_value=None))
    monkeypatch.setitem(sys.modules, "spss", spss)
    monkeypatch.delitem(sys.modules, "STATSIDE", raising=False)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if Path(p).name.lower() != "extensions"])
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("SPSS_EXTENSIONS_PATH", raising=False)
    for key in ("PYTHONHOME", "PYTHONPATH", "UV_INDEX_URL", "VIRTUAL_ENV", "CONDA_PREFIX", "OPENAI_API_KEY"):
        monkeypatch.setenv(key, "secret")
    m = ModuleType("bootstrap")
    exec(compile(SCRIPT.read_bytes(), str(SCRIPT), "exec"), vars(m))
    download = m._download
    m.SOURCE_SHA256 = m.source_sha256(FILES)
    wheel = archive({UV: b"fake uv"}, "")
    m.UV_WHEEL_SHA256 = hashlib.sha256(wheel).hexdigest()
    m.UV_EXE_SHA256 = hashlib.sha256(b"fake uv").hexdigest()
    payloads = {m.SOURCE_URL: archive(FILES), m.UV_URL: wheel}
    m._download = Mock(side_effect=lambda url, limit: payloads[url])
    calls = []

    def run(args, **kw):
        calls.append((args, kw))
        if "sync" in args:
            assert Path(args[0]).read_bytes() == b"fake uv"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"fake launcher")
        else:
            assert args == [str(exe), "--self-test"]
            assert not (ext / PAIR[0]).exists()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(m.subprocess, "run", run)
    return SimpleNamespace(m=m, local=local, ext=ext, home=home, exe=exe, spss=spss,
                           payloads=payloads, calls=calls, download=download)


def test_python38_and_validated_entry_without_file(boot, capsys):
    code = SCRIPT.read_text(encoding="utf-8")
    ast.parse(code, feature_version=(3, 8))
    boot.spss.__version__ = "27/../../secret"
    exec(compile(code, "<validated>", "exec"), {"__name__": "__main__"})
    out = capsys.readouterr().out
    assert "SPSS" in out and "secret" not in out and not boot.home.exists()


def test_install_repeat_unregister_and_reuse(boot):
    b = boot
    other = b.local / "IBM/SPSS/Statistics/29"
    other.mkdir()
    history = b.local / "StatSide/history"
    history.parent.mkdir()
    history.write_bytes(b"keep")
    assert b.m.main()
    assert [call.args[0] for call in b.m._download.call_args_list] == [b.m.SOURCE_URL, b.m.UV_URL]
    assert len(b.calls) == 2
    sync, opts = b.calls[0]
    assert sync[1:7] == ["--no-config", "sync", "--locked", "--no-dev", "--python", "3.12"]
    assert "--managed-python" in sync
    assert Path(opts["env"]["UV_PYTHON_INSTALL_DIR"]).is_relative_to(b.home)
    assert opts["env"]["UV_PYTHON_INSTALL_REGISTRY"] == "0"
    assert opts["env"]["UV_PYTHON_INSTALL_BIN"] == "0"
    for args, kw in b.calls:
        assert kw["shell"] is False and kw["creationflags"] & 0x08000000 and kw["timeout"] > 0
        assert "secret" not in kw["env"].values()
        assert Path(kw["cwd"]) == b.home
    assert os.environ["PYTHONHOME"] == "secret"
    assert b.calls[1][1]["env"]["UV_OFFLINE"] == "1"
    for name, data in FILES.items():
        if name in ("docs/install-0.2.0.py", "spss_menu/open_statside.py"):
            assert not (b.home / name).exists()
        else:
            assert (b.home / name).read_bytes() == data
    for name in PAIR:
        expected = (ROOT / WORKER / name).read_text(encoding="utf-8").replace("@EXE@", str(b.exe))
        assert (b.ext / name).read_bytes() == expected.encode()
    b.spss.Submit.assert_called_once_with(
        'EXTENSION ACTION=ADD /SPECIFICATION COMMAND="{}".'.format(b.ext / PAIR[0]))
    stamps = [p.stat().st_mtime_ns for p in b.ext.iterdir()]
    assert b.m.main(action="install")
    assert [p.stat().st_mtime_ns for p in b.ext.iterdir()] == stamps
    assert b.m.main(action="unregister") and b.m.main(action="unregister")
    assert not list(b.ext.iterdir()) and b.exe.is_file()
    assert b.m.main() and (b.ext / PAIR[1]).is_file()
    assert b.m._download.call_count == len(b.calls) == 2
    assert not list(other.iterdir()) and history.read_bytes() == b"keep"


@pytest.mark.parametrize("conflict", ["statside.PY", "STATSIDE.xml", "STATSIDE.pyc", "home"])
def test_conflict_before_fetch(boot, conflict):
    p = boot.home / "keep" if conflict == "home" else boot.ext / conflict
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"custom")
    for action in ("install", "unregister", "unsupported"):
        assert not boot.m.main(action)
    assert p.read_bytes() == b"custom"
    boot.m._download.assert_not_called()
    boot.spss.Submit.assert_not_called()


@pytest.mark.parametrize("target", ["STATSIDE.py", "STATSIDE.xml", "template"])
def test_modified_pair_or_template_is_never_removed_or_activated(boot, target):
    b = boot
    assert b.m.main()
    p = b.home / WORKER / PAIR[1] if target == "template" else b.ext / target
    p.write_bytes(b"edited")
    b.spss.Submit.reset_mock()
    assert not b.m.main("unregister") and not b.m.main()
    assert p.read_bytes() == b"edited" and all((b.ext / n).exists() for n in PAIR)
    b.spss.Submit.assert_not_called()


def test_digest_covers_all_selected_bytes_and_names_only(boot):
    digest = boot.m.source_sha256
    assert digest(dict(reversed(list(FILES.items())))) == digest(FILES)
    for name in FILES:
        changed = dict(FILES)
        changed[name] += b"\0"
        assert (digest(changed) == digest(FILES)) == name.endswith(("install-0.2.0.py", "open_statside.py"))
    assert digest(dict(FILES, **{"src/statside/new": b""})) != digest(FILES)
    assert digest(boot.m.read_source(archive(FILES))) == digest(FILES)


@pytest.mark.parametrize("bad", ["../escape", "/absolute", "a\\b", "c:evil", "nul.txt", "name.",
                                 "SRC/statside/extra", "pyproject.TOML", "uv.lock", "link", "uv.lock/child"])
def test_unsafe_members_even_outside_selection(boot, bad):
    data = io.BytesIO(archive(FILES))
    with zipfile.ZipFile(data, "a") as z:
        member = zipfile.ZipInfo(PREFIX + bad)
        # The Windows ZipInfo constructor normalizes separators before writing.
        member.filename = PREFIX + bad
        if bad == "link":
            member.external_attr = (stat.S_IFLNK | 0o777) << 16
        if bad == "uv.lock":
            with pytest.warns(UserWarning):
                z.writestr(member, b"x")
        else:
            z.writestr(member, b"x")
    boot.payloads[boot.m.SOURCE_URL] = data.getvalue()
    assert not boot.m.main()
    assert not boot.home.exists() and not boot.calls


@pytest.mark.parametrize("bad", ["source", "wheel", "exe", "pin", "timeout"])
def test_untrusted_payloads_never_run(boot, bad, capsys):
    m = boot.m
    if bad == "source":
        boot.payloads[m.SOURCE_URL] = archive(dict(FILES, **{"uv.lock": b"edit"}))
    elif bad == "wheel":
        boot.payloads[m.UV_URL] += b"edit"
    elif bad == "exe":
        m.UV_EXE_SHA256 = "0" * 64
    elif bad == "pin":
        m.SOURCE_SHA256 = "...placeholder..."
    else:
        m._download.side_effect = TimeoutError("secret")
    assert not m.main()
    assert not boot.calls and not boot.home.exists()
    out = capsys.readouterr().out
    assert "secret" not in out and "StatSide" in out and any("\u4e00" <= c <= "\u9fff" for c in out)


@pytest.mark.parametrize("stage", ["sync", "--self-test", "late conflict"])
def test_failure_rolls_back_only_new_files(boot, monkeypatch, stage, capsys):
    b = boot
    keep = b.ext / "note"
    keep.write_bytes(b"keep")
    run = b.m.subprocess.run

    def fail(args, **kw):
        if stage in args:
            raise OSError("secret")
        result = run(args, **kw)
        if stage == "late conflict" and "--self-test" in args:
            (b.ext / PAIR[1]).write_bytes(b"custom")
        return result

    monkeypatch.setattr(b.m.subprocess, "run", fail)
    assert not b.m.main()
    assert "secret" not in capsys.readouterr().out
    assert not b.home.exists() and keep.read_bytes() == b"keep"
    assert not (b.ext / PAIR[0]).exists()
    if stage == "late conflict":
        assert (b.ext / PAIR[1]).read_bytes() == b"custom"
    b.spss.Submit.assert_not_called()


def test_activation_failure_is_nonfatal(boot, capsys):
    boot.spss.Submit.side_effect = RuntimeError("secret")
    assert boot.m.main()
    out = capsys.readouterr().out
    assert "restart" in out.lower() and "重启" in out and "secret" not in out
    assert boot.exe.exists() and (boot.ext / PAIR[1]).exists()


def test_bounded_https_only(boot, monkeypatch):
    from urllib import request
    opener = Mock()
    monkeypatch.setattr(request, "build_opener", lambda *handlers: opener)
    url = boot.m.SOURCE_URL
    assert url == "https://codeload.github.com/Wise-Zhi/StatSide/zip/refs/tags/v0.2.0"
    with pytest.raises(ValueError):
        boot.download("http://invalid", 4)
    opener.open.assert_not_called()
    for address, body in ((url, b"12345"), ("http://invalid", b"ok"), (url, b"ok")):
        response = io.BytesIO(body)
        response.geturl = lambda: address
        opener.open.return_value = response
        if address == url and len(body) <= 4:
            assert boot.download(url, 4) == body
        else:
            with pytest.raises(ValueError):
                boot.download(url, 4)
        assert opener.open.call_args.kwargs["timeout"] > 0


def test_second_write_failure_keeps_concurrent_file(boot, monkeypatch):
    original = Path.open
    target = boot.ext / PAIR[1]

    def race(path, mode="r", *a, **kw):
        if path == target and "x" in mode:
            target.write_bytes(b"other")
        return original(path, mode, *a, **kw)

    monkeypatch.setattr(Path, "open", race)
    assert not boot.m.main()
    assert target.read_bytes() == b"other" and not (boot.ext / PAIR[0]).exists()
    assert not boot.home.exists()


def test_second_unlink_failure_restores_pair(boot, monkeypatch):
    assert boot.m.main()
    before = {p: p.read_bytes() for p in boot.ext.iterdir()}
    unlink = Path.unlink

    def fail(path, *a, **kw):
        if path == boot.ext / PAIR[1]:
            raise PermissionError()
        unlink(path, *a, **kw)

    monkeypatch.setattr(Path, "unlink", fail)
    assert not boot.m.main("unregister")
    assert before == {p: p.read_bytes() for p in boot.ext.iterdir()}


def test_partial_write_leaves_no_extension(boot, monkeypatch):
    original = Path.open

    def interrupt(path, mode="r", *a, **kw):
        stream = original(path, mode, *a, **kw)
        if path == boot.ext / PAIR[1] and "x" in mode:
            write = stream.write

            def partial(data):
                write(data[:5])
                raise OSError("disk full")

            stream.write = partial
        return stream

    monkeypatch.setattr(Path, "open", interrupt)
    assert not boot.m.main()
    assert not list(boot.ext.iterdir()) and not boot.home.exists()


@pytest.mark.parametrize("replace", [True, False])
def test_rollback_requires_original_directory(boot, monkeypatch, replace):
    def interrupt(*a, **kw):
        boot.home.rename(boot.home.with_name("moved"))
        if replace:
            boot.home.mkdir()
            (boot.home / "other").write_bytes(b"keep")
        raise OSError

    monkeypatch.setattr(boot.m.subprocess, "run", interrupt)
    assert not boot.m.main()
    if replace:
        assert (boot.home / "other").read_bytes() == b"keep"


@pytest.mark.parametrize("where", ["path", "loaded", "junction"])
def test_conflict_outside_pair(boot, monkeypatch, where):
    if where == "path":
        shared = boot.local / "shared"
        shared.mkdir()
        (shared / PAIR[0]).write_bytes(b"other")
        monkeypatch.setenv("SPSS_EXTENSIONS_PATH", str(shared))
    elif where == "loaded":
        monkeypatch.setitem(sys.modules, "STATSIDE", SimpleNamespace(EXE="other"))
    else:
        original = Path.lstat
        monkeypatch.setattr(Path, "lstat", lambda p: SimpleNamespace(
            st_mode=stat.S_IFDIR, st_file_attributes=0x400) if p == boot.ext.parent else original(p))
    assert not boot.m.main()
    boot.m._download.assert_not_called()
    boot.spss.Submit.assert_not_called()


def test_other_major_without_extensions_folder(boot):
    boot.spss.__version__ = "29.0"
    profile = boot.ext.parents[1] / "29"
    profile.mkdir()
    assert boot.m.main()
    assert (profile / "extensions" / PAIR[0]).exists() and not list(boot.ext.iterdir())


def test_expansion_limit(boot):
    boot.m.MIB = 100
    assert not boot.m.main()
    assert not boot.calls and not boot.home.exists()


def test_nonzero_child_exit(boot, monkeypatch):
    def fail(args, **kw):
        if kw.get("check"):
            raise boot.m.subprocess.CalledProcessError(1, args)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(boot.m.subprocess, "run", fail)
    assert not boot.m.main()
    assert not boot.home.exists() and not list(boot.ext.iterdir())


def test_ascii_output_fallback(boot, monkeypatch):
    stream = io.TextIOWrapper(io.BytesIO(), encoding="ascii", write_through=True)
    monkeypatch.setattr(sys, "stdout", stream)
    assert boot.m.main()
    assert boot.m.main("unregister")
    assert b"Restart SPSS" in stream.buffer.getvalue()


def test_redirected_launcher_never_runs(boot, monkeypatch):
    original = Path.lstat

    def redirect(path):
        info = original(path)
        if path == boot.exe:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
        return info

    monkeypatch.setattr(Path, "lstat", redirect)
    assert not boot.m.main()
    assert len(boot.calls) == 1 and not boot.home.exists()


def test_unsupported_architecture(boot, monkeypatch):
    import sysconfig
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "win-arm64")
    assert not boot.m.main()
    boot.m._download.assert_not_called()
