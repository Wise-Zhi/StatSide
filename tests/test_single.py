"""Test reopening, concurrent launches and unresponsive assistants with our own child processes. Reject stale process IDs."""

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from statside import single

SRC = str(Path(single.__file__).parents[1])
OLD = """import sys, time; sys.path.insert(0, sys.argv[1])
from pathlib import Path
from statside import single
o = single.Only(Path(sys.argv[2]), sys.argv[3]); assert o.take(0); o.beat(); print("on", flush=True)
end = time.time() + float(sys.argv[4])
while time.time() < end:
    time.sleep(.1); o.last = 0
    if sys.argv[5] == "well": o.beat()
"""


@pytest.fixture
def old(tmp_path):
    name, made = "statside-test-" + uuid.uuid4().hex, []

    def start(seconds, how):
        p = subprocess.Popen([sys.executable, "-c", OLD, SRC, str(tmp_path), name, str(seconds), how], stdout=subprocess.PIPE, text=True)
        assert p.stdout.readline().strip() == "on"
        made.append(p)
        return p, single.Only(tmp_path, name)
    yield start
    for p in made:
        p.kill()
        p.wait()


def test_nobody_there(tmp_path):
    assert single.Only(tmp_path, "statside-test-" + uuid.uuid4().hex).take(0)


def test_waits_for_the_old_one_to_leave(old):
    p, new = old(1, "well")
    assert not new.take(0) and new.take(6)


def test_leaves_a_healthy_one_alone(old):
    p, new = old(30, "well")
    assert not new.take(1) and p.poll() is None


def test_unresponsive_owner_is_never_terminated(old):
    p, new = old(30, "frozen")
    os.utime(new.file, (time.time() - 99,) * 2)
    assert not new.take(0.5) and p.poll() is None


def test_never_stops_another_program(tmp_path, old):
    p, new = old(30, "frozen")
    other = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Start-Sleep -Seconds 30"],
                             stdout=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        new.file.write_text(str(other.pid))
        os.utime(new.file, (time.time() - 99,) * 2)
        assert not new.take(0.3) and other.poll() is None and p.poll() is None
    finally:
        other.terminate()
        other.wait(5)


def test_knows_whether_the_old_one_is_well(old, tmp_path):
    assert not single.Only(tmp_path, "statside-test-" + uuid.uuid4().hex).well()
    p, new = old(30, "well")
    assert new.well()
    os.utime(new.file, (time.time() - 40,) * 2)
    p.kill()
    p.wait()
    os.utime(new.file, (time.time() - 40,) * 2)
    assert not new.well()


def test_second_call_gives_up_once_the_window_is_there(old):
    """On a real machine, launching twice in quick succession and closing the window caused the waiting instance to reopen it."""
    p, new = old(30, "well")
    t = time.monotonic()
    assert not new.turn(lambda: time.monotonic() - t > 0.8, wait=6) and time.monotonic() - t < 2


def test_turn_takes_over_when_the_old_one_leaves(old, tmp_path):
    p, new = old(1, "well")
    assert new.turn(lambda: [], wait=6)


def test_turn_preserves_a_frozen_one_with_its_window_open(old):
    p, new = old(30, "frozen")
    os.utime(new.file, (time.time() - 99,) * 2)
    assert not new.turn(lambda: [1], wait=0.5) and p.poll() is None


def test_stale_pid_from_same_python_is_not_authority_to_stop_it(old, monkeypatch):
    owner, new = old(30, "frozen")
    attempted = []
    monkeypatch.setattr(single.K, "TerminateProcess", lambda *args: attempted.append(args) or False)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        new.file.write_text(str(other.pid), encoding="ascii")
        os.utime(new.file, (time.time() - 99,) * 2)
        assert not new.turn(lambda: [], wait=0.3)
        assert not attempted and owner.poll() is None and other.poll() is None
    finally:
        other.terminate()
        other.wait(5)
