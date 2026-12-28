"""StatSide 0.2.1 bootstrap for a verified SPSS Python 3 program (Windows x64)."""

import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
from urllib import request
import zipfile


SOURCE_URL = "https://codeload.github.com/Wise-Zhi/StatSide/zip/refs/tags/v0.2.1"
SOURCE_SHA256 = "a0453109fe08cb4f4f28a1d7fa3f85f2f27421f53e077596fc01e8eb6ff62dab"
UV_URL = ("https://files.pythonhosted.org/packages/83/a2/"
          "02a3e74948f15440293723f183f38716c86328f0e234a9c733cce3bde12c/"
          "uv-0.11.29-py3-none-win_amd64.whl")
UV_WHEEL_SHA256 = "abc641b24be42dc5d62f63ecb3500c07a0fb3c596e407963708f59114f0816ad"
UV_EXE_SHA256 = "6d40479cd1d0d5db7fc0fe68ad703fc8acbd84bba50d864bb97461f6af9d9561"
MIB = 1024 * 1024
FIXED = ("pyproject.toml", "uv.lock", "spss_menu/StatSide.sps",
         "spss_menu/Terminal.sps", "spss_menu/Editor.sps")
PAIR = ("STATSIDE.xml", "STATSIDE.py")
WORKER = "src/statside/worker/"


def _say(message):
    try:
        print("StatSide: " + message)
    except UnicodeEncodeError:
        print("StatSide: " + message.split(" / ")[0])


def _selected(name):
    return name in FIXED or name.startswith("src/statside/")


def source_sha256(files):
    """Hash a mapping of repository-relative POSIX paths to raw Git blob bytes."""
    digest = hashlib.sha256()
    for name in sorted(filter(_selected, files)):
        digest.update(name.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(files[name]).digest())
    return digest.hexdigest()


def _members(z):
    """Check even ignored paths, including implicit parent and Windows aliases."""
    paths, seen = {}, set()
    if len(z.infolist()) > 4096:
        raise ValueError
    for item in z.infolist():
        name = item.filename
        directory = item.is_dir()
        parts = (name[:-1] if directory else name).split("/")
        mode = stat.S_IFMT(item.external_attr >> 16)
        if (item.orig_filename != name or name in seen or len(parts) > 32
                or mode not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                or item.external_attr & 0x400):
            raise ValueError
        seen.add(name)
        for i, part in enumerate(parts, 1):
            if (not part or part.endswith((" ", ".")) or re.search(r'[<>:"\\|?*\x00-\x1f]', part)
                    or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]",
                                    part.split(".")[0].rstrip(), re.I)):
                raise ValueError
            path = "/".join(parts[:i])
            entry = (path, i < len(parts) or directory)
            if paths.setdefault(path.casefold(), entry) != entry:
                raise ValueError
        if parts[0] != "StatSide-0.2.1" or (len(parts) == 1 and not directory):
            raise ValueError
        if not directory:
            yield "/".join(parts[1:]), item


def read_source(data):
    """Select files in memory from a codeload ZIP. The caller must check the digest."""
    files = {}
    remaining = 16 * MIB
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name, item in _members(z):
            if _selected(name):
                if item.file_size > remaining or item.compress_type not in (0, zipfile.ZIP_DEFLATED):
                    raise ValueError
                files[name] = z.read(item)
                remaining -= len(files[name])
    if not all(name in files for name in FIXED + tuple(WORKER + n for n in PAIR)):
        raise ValueError
    return files


class _Direct(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError


def _download(url, limit):
    if not url.startswith("https://"):
        raise ValueError
    with request.build_opener(_Direct()).open(url, timeout=60) as response:
        if response.geturl() != url:
            raise ValueError
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError
        return data


def _uv():
    wheel = _download(UV_URL, 27567430)
    if hashlib.sha256(wheel).hexdigest() != UV_WHEEL_SHA256:
        raise ValueError
    with zipfile.ZipFile(io.BytesIO(wheel)) as z:
        exe = z.read("uv-0.11.29.data/scripts/uv.exe")
    if hashlib.sha256(exe).hexdigest() != UV_EXE_SHA256:
        raise ValueError
    return exe


def _info(path):
    # Python 3.8 has no Path.is_junction().
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise FileExistsError
    return info


def _check_path(path):
    for parent in reversed(path.parents):
        _info(parent)
    return _info(path)


def _read(path, limit=16 * MIB):
    info = _check_path(path)
    if not info or not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise FileExistsError
    return path.read_bytes()


def _same(path, original):
    current = _check_path(path)
    return current and original.st_ino and os.path.samestat(current, original)


def _write(path, data):
    _check_path(path.parent)
    path.parent.mkdir(parents=True, exist_ok=True)
    created = None
    try:
        with path.open("xb") as stream:
            created = _info(path)
            stream.write(data)
    except BaseException:
        if created and _same(path, created):
            path.unlink()
        raise
    return created


def _run(home, args, offline=False):
    # In particular, do not inherit SPSS's Python, provider keys, or uv overrides.
    system = os.environ["SystemRoot"]
    env = dict(SYSTEMROOT=system, WINDIR=system, PATH=str(Path(system) / "System32"),
               TEMP=str(home / "tmp"), TMP=str(home / "tmp"),
               USERPROFILE=str(home), LOCALAPPDATA=str(home), APPDATA=str(home),
               STATSIDE_HOME=str(home / "self-test"), PYTHONNOUSERSITE="1",
               PYTHONDONTWRITEBYTECODE="1", UV_PYTHON_INSTALL_REGISTRY="0",
               UV_PYTHON_INSTALL_BIN="0", UV_PYTHON_INSTALL_DIR=str(home / "python"),
               UV_PROJECT_ENVIRONMENT=str(home / ".venv"), UV_NO_CACHE="1")
    if offline:
        env["UV_OFFLINE"] = "1"
    subprocess.run(args, cwd=str(home), env=env, check=True, timeout=120 if offline else 900,
                   shell=False, creationflags=0x08000000, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _receipt(exe):
    return (SOURCE_SHA256 + "\n" + hashlib.sha256(_read(exe)).hexdigest()).encode("ascii")


def _existing(home, exe):
    if _read(home / ".statside-install", 256) != _receipt(exe):
        raise FileExistsError
    files = {name: _read(home / name) for name in FIXED}

    def visit(folder):
        for path in folder.iterdir():
            info = _info(path)
            if stat.S_ISDIR(info.st_mode):
                if path.name != "__pycache__":
                    visit(path)
            else:
                files[path.relative_to(home).as_posix()] = _read(path)

    source = home / "src/statside"
    _check_path(source)
    visit(source)
    if source_sha256(files) != SOURCE_SHA256:
        raise FileExistsError
    return files


def _expected(files, exe):
    # Match calling.source_command's UTF-8, universal newlines and literal path.
    return {n: io.StringIO(files[WORKER + n].decode("utf-8"), newline=None).read()
            .replace("@EXE@", str(exe)).encode("utf-8") for n in PAIR}


def _registered(folder, expected):
    _check_path(folder)
    if any(_info(folder / name) for name in ("STATSIDE", "STATSIDE.pyc", "STATSIDE.pyd")):
        raise FileExistsError
    if not any(_info(folder / name) for name in PAIR):
        return False
    if not expected or any(_read(folder / n, len(expected[n])) != expected[n] for n in PAIR):
        raise FileExistsError
    return True


def _change(entries, remove=False):
    changed = []
    try:
        for path, data in entries.items():
            created = None
            if remove:
                if _read(path, len(data)) != data:
                    raise FileExistsError
                path.unlink()
            else:
                created = _write(path, data)
            changed.append((path, data, created))
    except BaseException:
        for path, data, created in reversed(changed):
            if remove:
                _write(path, data)
            elif _same(path, created) and _read(path, len(data)) == data:
                path.unlink()
        raise


def _profile(spss):
    major = str(spss.__version__).split(".")[0]
    local = Path(os.environ["LOCALAPPDATA"])
    if (sysconfig.get_platform() != "win-amd64" or not re.fullmatch("[0-9]{2}", major)
            or not local.is_absolute() or ".." in local.parts or re.search(r'["\r\n]', str(local))):
        raise ValueError
    profile = local / "IBM/SPSS/Statistics" / major
    if not _check_path(profile) or not profile.is_dir():
        raise FileNotFoundError
    return local / "StatSide/0.2.1", profile / "extensions"


def _conflicts(folder, exe):
    loaded = sys.modules.get("STATSIDE")
    if loaded is not None and getattr(loaded, "EXE", None) != str(exe):
        raise FileExistsError
    paths = os.environ.get("SPSS_EXTENSIONS_PATH", "").split(os.pathsep)
    paths.extend(p for p in sys.path if p and Path(p).name.lower() == "extensions")
    for entry in paths:
        if entry and Path(entry) != folder:
            _registered(Path(entry), None)


def main(action="install"):
    """Return True on success. Only a new registration needs in-session activation."""
    stage = "Check SPSS and the release pin / 请检查 SPSS 和版本校验值"
    owned = None
    try:
        import spss
        if action not in ("install", "unregister") or not re.fullmatch("[0-9a-f]{64}", SOURCE_SHA256):
            raise ValueError
        home, folder = _profile(spss)
        exe = home / ".venv/Scripts/statside.exe"
        stage = "Check existing installation and extensions. See docs/installation.md for upgrades. / 请先按升级说明检查已有安装和扩展。"
        existing = _check_path(home)
        expected = _expected(_existing(home, exe), exe) if existing else None
        present = _registered(folder, expected)
        if action == "unregister":
            if present:
                _change({folder / n: expected[n] for n in PAIR}, remove=True)
            _say("Unregistered. Restart SPSS. Data kept. / 已取消注册。请重启 SPSS，数据已保留。")
            if existing:
                _say(r"After closing StatSide, manually delete %LOCALAPPDATA%\StatSide\0.2.1 only if "
                     "no other profiles use it. / 关闭 StatSide，确认其他版本不用后可手动删除上述目录。")
            return True

        _conflicts(folder, exe)
        if present:
            _say("Already installed. / 已安装。")
            return True
        if not existing:
            stage = "Source download or verification failed / 源码下载或校验失败"
            files = read_source(_download(SOURCE_URL, 16 * MIB))
            if source_sha256(files) != SOURCE_SHA256:
                raise ValueError
            expected = _expected(files, exe)
            stage = "uv download or verification failed / uv 下载或校验失败"
            uv = _uv()

            # Stage at the final absolute path: venv launchers are not relocatable.
            stage = "Cannot create private folder / 无法创建独立目录"
            _check_path(home)
            home.mkdir(parents=True)
            owned = _info(home)
            for name, data in files.items():
                _write(home / name, data)
            _write(home / "uv.exe", uv)
            (home / "tmp").mkdir()
            stage = "Runtime setup failed / 运行环境安装失败"
            _run(home, [str(home / "uv.exe"), "--no-config", "sync", "--locked",
                        "--no-dev", "--python", "3.12", "--managed-python"])
            stage = "Installation self-test failed / 安装自检失败"
            receipt = _receipt(exe)
            _run(home, [str(exe), "--self-test"], offline=True)

        stage = "Extension registration failed / 扩展注册失败"
        _conflicts(folder, exe)
        _registered(folder, None)
        entries = {folder / n: expected[n] for n in PAIR}
        if owned:
            # Publish the receipt last so a concurrent run cannot reuse staging.
            if not _same(home, owned) or receipt != _receipt(exe):
                raise FileExistsError
            entries[home / ".statside-install"] = receipt
        _change(entries)
        owned = None
    except Exception:
        _say(stage)
        return False
    finally:
        if owned is not None:
            try:
                if _same(home, owned):
                    shutil.rmtree(home)
            except OSError:
                _say("Check the incomplete folder. / 请检查未完成的安装目录。")

    try:
        if not _registered(folder, expected):
            raise ValueError
        result = spss.Submit('EXTENSION ACTION=ADD /SPECIFICATION COMMAND="{}".'.format(folder / PAIR[0]))
        if result is False:
            raise ValueError
    except Exception:
        _say("Registered. Restart SPSS manually. / 已注册，请手动重启 SPSS。")
    else:
        _say("Run STATSIDE. in a syntax window. / 请在语法窗口运行 STATSIDE.")
    return True


if __name__ == "__main__":
    main()
