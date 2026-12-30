"""Run python build_exe.py [directory]. Build a single-folder distribution for fast startup, then wrap it in a double-click installer."""

import hashlib
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from importlib.metadata import distribution
from pathlib import Path

ROOT = Path(__file__).parent
SRC = ROOT / "src/statside"
SKIP = ("statside.app", "spss_ext", "STATSIDE_ASK", "webview", "clr",
        "matplotlib", "PIL", "pytest", "pyarrow", "IPython")
WORKER_FILES = ("STATSIDE.py", "STATSIDE.xml", "spss_worker.py", "inside.py")


def notices(folder: Path) -> None:
    """Include the original copyright and license notices for the interpreter, runtime, and dependencies in the offline installer."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    packages = {p["name"]: p for p in lock["package"]}
    pending, runtime = ["statside"], set()
    while pending:
        for dep in packages[pending.pop()].get("dependencies", []):
            if dep["name"] not in runtime:
                runtime.add(dep["name"])
                pending.append(dep["name"])
    base = Path(sys.base_prefix)
    (folder / "python").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(base / "LICENSE.txt", folder / "python/LICENSE.txt")
    for license_file in (base / "tcl").glob("*/license.terms"):
        shutil.copyfile(license_file, folder / "python" / (license_file.parent.name + "-license.terms"))
    index = ["Python " + sys.version.split()[0]]
    for name in sorted(runtime | {"pyinstaller", "packaging", "setuptools"}):
        dist = distribution(name)
        index.append(f"{name} {dist.version}")
        declared = {Path(p) for p in dist.metadata.get_all("License-File", [])}
        for path in dist.files or ():
            if len(path.parts) < 2 or not path.parts[0].endswith(".dist-info") or ".." in path.parts:
                continue
            relative = Path(*path.parts[1:])
            if path.parts[1] == "licenses":
                relative = Path(*path.parts[2:])
            elif relative not in declared and not path.name.upper().startswith(("LICEN", "COPYING", "NOTICE")):
                continue
            dest = folder / name / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path.locate(), dest)
    (folder / "components.txt").write_text("\n".join(index) + "\n", encoding="utf-8")


def pack(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "PyInstaller", "--windowed", "--noconfirm", "--log-level", "WARN", *args], check=True)


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist"
    with tempfile.TemporaryDirectory(prefix="statside-build-") as d:
        notices(Path(d) / "licenses")
        pack("--onedir", "--name", "statside", "--paths", str(ROOT / "src"),
             *[arg for name in WORKER_FILES for arg in ("--add-data", f"{SRC / 'worker' / name};statside/worker")],
             "--add-data", f"{SRC / 'sample'};statside/sample",
             "--add-data", f"{d}/licenses;licenses",
             "--collect-all", "deepseek_harness", "--collect-all", "deepseek_harness_runtime", "--copy-metadata", "deepseek-harness-sdk", "--copy-metadata", "deepseek-harness-runtime-bin",
             *[x for m in SKIP for x in ("--exclude-module", m)], "--distpath", f"{d}/app", "--workpath", f"{d}/w1", "--specpath", d, str(SRC / "__main__.py"))
        app, body = Path(d) / "app/statside", Path(d) / "app.zip"
        (app / "menu").mkdir()
        for name in ("StatSide.sps", "Editor.sps", "Terminal.sps"):
            shutil.copyfile(ROOT / "spss_menu" / name, app / "menu" / name)
        subprocess.run([str(app / "statside.exe"), "--self-test"], cwd=app, check=True, timeout=90)
        with zipfile.ZipFile(body, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for f in app.rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(app))
        pack("--onefile", "--name", "statside-setup", "--paths", str(ROOT / "src"), "--add-data", f"{body};.", "--distpath", str(out), "--workpath", f"{d}/w2", "--specpath", d, str(ROOT / "packaging/setup.py"))
    setup = out / "statside-setup.exe"
    with setup.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    (out / "statside-setup.exe.sha256").write_text(f"{digest}  {setup.name}\n", encoding="ascii")
    print(out / "statside-setup.exe", (out / "statside-setup.exe").stat().st_size // 2 ** 20, "MB")


if __name__ == "__main__":
    main()
