"""Inspect release inputs offline. No real packaging, installation, SPSS or UI."""

import ast
import importlib.util
import sys
import tomllib
import zipfile
from pathlib import Path
from types import SimpleNamespace

from conftest import ROOT
from statside.install_layout import MENU


def test_manual_window_check_no_longer_launches_any_process():
    tree = ast.parse((ROOT / "tests/check_dock.py").read_text("utf-8"))
    assert not any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in ast.walk(tree))
    assert {ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)} == {"SystemExit"}


def test_source_and_wheel_expose_only_the_desktop_command():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    project = config["project"]
    assert project["scripts"] == {"statside": "statside.desk:main"}
    assert "sidebar" not in project.get("optional-dependencies", {})
    build = config["tool"]["hatch"]["build"]
    assert build["targets"]["wheel"]["packages"] == ["src/statside"]
    assert {"/src/statside/app.py", "/src/statside/static", "/spss_ext",
            "/spss_menu/open_statside.py"} <= set(build["exclude"])
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
    packages = {p["name"]: p for p in lock["package"]}
    assert "pywebview" not in packages
    assert "sidebar" not in packages["statside"].get("optional-dependencies", {})
    assert {d["name"] for d in packages["statside"]["dependencies"]} <= packages.keys()


def test_powershell_installer_leaves_the_choice_to_spss():
    script = (ROOT / "install.ps1").read_text("utf-8-sig")
    assert script.count("Start-Process") == 1 and "-ArgumentList '--from-spss'" in script
    assert script.index("if ($hash -ne $want)") < script.index("if (-not $VerifyOnly)") < script.index("Start-Process")
    assert "STATSIDE. 输入 1" in script and "输入 2" in script
    assert "STATSIDE. in an SPSS syntax window" in script and "2 for the terminal" in script
    assert not any(t in script.lower() for t in ("--browser", "statside_ask", "sidebar", "open_statside"))


def test_packaging_passes_only_current_workers_and_menu_to_the_installer(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("builder", ROOT / "build_exe.py")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    calls, checks = [], []

    def pack(*args):
        calls.append(args)
        out = Path(args[args.index("--distpath") + 1])
        if args[0] == "--onedir":
            assert Path(args[-1]) == ROOT / "src/statside/__main__.py"
            excluded = {args[i+1] for i, arg in enumerate(args) if arg == "--exclude-module"}
            assert {"statside.app", "webview", "spss_ext", "STATSIDE_ASK"} <= excluded
            data = [args[i+1].rsplit(";", 1) for i, arg in enumerate(args) if arg == "--add-data"]
            worker = ROOT / "src/statside/worker"
            assert {Path(source) for source, dest in data if dest == "statside/worker"} == {
                worker / name for name in ("STATSIDE.py", "STATSIDE.xml", "spss_worker.py", "inside.py")}
            assert {dest for _, dest in data} == {"statside/worker", "statside/sample", "licenses"}
            (out / "statside").mkdir(parents=True)
            (out / "statside/statside.exe").write_text("placeholder")
        else:
            assert args[0] == "--onefile" and Path(args[-1]) == ROOT / "packaging/setup.py"
            with zipfile.ZipFile(args[args.index("--add-data") + 1].rsplit(";", 1)[0]) as z:
                assert set(z.namelist()) == {"statside.exe", *("menu/" + name for name in MENU)}
                for name, syntax in MENU.items():
                    assert z.read("menu/" + name).strip() == syntax
            (out / "statside-setup.exe").write_text("placeholder")

    monkeypatch.setattr(builder, "pack", pack)
    monkeypatch.setattr(builder, "notices", lambda _: None)
    monkeypatch.setattr(builder, "subprocess", SimpleNamespace(run=lambda args, **_: checks.append(args[1:])))
    monkeypatch.setattr(sys, "argv", ["build_exe.py", str(tmp_path)])
    builder.main()
    assert len(calls) == 2 and checks == [["--self-test"]]
