"""The scratch discovery looks at the running processes once (issue 1611).

dev1, 28.12.2026: 34 looks at every link of 1,700 processes, 119,000 reads. At a load of 100 that
took 75 to 97 s, the unit was killed at its two minutes, and from 11:40 no pass cleaned the disk."""
import os
import subprocess
import time
from unittest import mock

import cli_scratch_sweep as cs
import watchdog.disk_guard as dg

DAY = 86400.0


def _tree(tmp_path, now):
    """Two live sessions with three old children each; one child is a process's folder."""
    root = tmp_path / ("claude-%d" % os.getuid()) / "-home-x-devel-y"
    sessions = []
    for n in range(2):
        pad = root / ("a1611a11-5555-6666-7777-88888888888%d" % n) / "scratchpad"
        for child in ("one", "two", "three"):
            f = pad / child / "f"
            f.parent.mkdir(parents=True)
            f.write_bytes(b"x" * 64)
            os.utime(f, (now - 5 * DAY, now - 5 * DAY))
        sessions.append(pad)
    proc = tmp_path / "proc"
    for pid, cwd in ((41, sessions[0] / "two"), (42, sessions[1])):
        (proc / str(pid) / "fd").mkdir(parents=True)
        os.symlink(str(cwd.resolve()), proc / str(pid) / "cwd")
    return sessions, proc


def _discover(tmp_path, now, proc):
    return cs.discover_claude_scratch_candidates(tmp_dir=str(tmp_path), uid=os.getuid(), now=now,
                                                 proc_dir=str(proc), home=str(tmp_path))


def test_each_process_is_read_once(tmp_path):
    now, reads, real = time.time(), [], os.readlink
    _sessions, proc = _tree(tmp_path, now)

    def readlink(path, *a, **kw):
        if str(path).startswith(str(proc)):
            reads.append(str(path))
        return real(path, *a, **kw)

    with mock.patch("os.readlink", readlink):
        rows = _discover(tmp_path, now, proc)
    assert [r["live"] for r in rows] == [True, True], rows
    assert sorted(set(reads)) == sorted(reads), reads


def test_the_verdicts_stay(tmp_path):
    now = time.time()
    sessions, proc = _tree(tmp_path, now)
    rows = {r["path"]: r for r in _discover(tmp_path, now, proc)}
    first = {os.path.basename(c["path"]): c["reason"] for c in rows[str(sessions[0].parent)]["stale_children"]}
    assert first["one"] is None and first["three"] is None and "in live use" in first["two"]
    assert all(c["reason"] is None for c in rows[str(sessions[1].parent)]["stale_children"])


def test_without_proc_nothing_is_a_candidate(tmp_path):
    now = time.time()
    _tree(tmp_path, now)
    rows = _discover(tmp_path, now, tmp_path / "no-proc")
    assert all(r["reason"] for r in rows)
    assert all(c["reason"] for r in rows for c in r.get("stale_children", ()))


def test_a_folder_taken_into_use_after_the_look_stays(tmp_path):
    """A folder that belongs to no session has no session to ask, so the processes are read again."""
    loose = tmp_path / ("claude-%d" % os.getuid()) / "fswatch-probe-1"
    loose.mkdir(parents=True)
    held = subprocess.Popen(["sleep", "60"], cwd=loose)
    try:
        action = {"kind": "delete", "cls": "scratch", "path": str(loose), "bytes": 1}
        assert dg._perform_action(action, sudo_ok=False, now=time.time()) == -1
        assert loose.is_dir()
    finally:
        held.kill()
        held.wait()
    assert dg._perform_action(action, sudo_ok=False, now=time.time()) == 1
    assert not loose.exists()
