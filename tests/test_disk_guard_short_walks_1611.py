"""A pass of the disk guard ends within its unit's two minutes (issue 1611).

dev1, 28.12.2026: `tmp-test` read every file of 40 pytest folders of 135 MB on every pass to learn
that they are too recent (68 s), and the list of the largest folders was made twice in a row (20 and
17 s). 47 passes in three hours were killed, six times inside `tmp-test`, and nothing was cleaned."""
import os
import time
from unittest import mock

import watchdog.disk_guard as dg
from test_disk_guard_step_timing_1067 import FakeClock, _rung, _statvfs

DAY = 86400.0


def _run_dir(tmp_path, name, age, files=40):
    d = tmp_path / name
    for n in range(files):
        f = d / ("t%d" % (n % 5)) / ("f%d" % n)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x" * 100)
        os.utime(f, (time.time() - age, time.time() - age))
    return d


def test_a_recent_test_folder_is_known_by_its_first_recent_file(tmp_path):
    recent, old = _run_dir(tmp_path, "jest_new", 60), _run_dir(tmp_path, "jest_old", 3 * DAY)
    looked, real = [], os.lstat

    def lstat(path, *a, **kw):
        looked.append(str(path))
        return real(path, *a, **kw)

    with mock.patch("os.lstat", lstat):
        rows = {r["path"]: r for r in dg.discover_stale_tmp_test_dirs(tmp_dir=str(tmp_path), min_age_days=1)}
    assert "too recent" in rows[str(recent)]["reason"]
    assert rows[str(old)]["reason"] is None and rows[str(old)]["bytes"] > 0
    files = [p for p in looked if p.startswith(str(recent) + os.sep) and os.path.basename(p).startswith("f")]
    assert len(files) == 1, files


def test_one_recent_file_among_old_ones_still_keeps_the_folder(tmp_path):
    d = _run_dir(tmp_path, "jest_mixed", 3 * DAY)
    (d / "t4" / "late").write_text("x")
    rows = dg.discover_stale_tmp_test_dirs(tmp_dir=str(tmp_path), min_age_days=1)
    assert [("too recent" in r["reason"]) for r in rows] == [True]


def test_the_largest_folders_are_listed_once_a_pass(tmp_path, monkeypatch):
    clock, walks = FakeClock(), []
    found = [("/a", 9), ("/b", 8), ("/c", 7), ("/d", 6), ("/e", 5)]
    monkeypatch.setattr(dg, "_collect_top_consumers",
                        lambda _h, _n, limit=5, scratch_rows=None: walks.append(limit) or found[:limit])
    monkeypatch.setattr(dg, "_default_planners", lambda _h, _n, scratch_rows=None, **_kw: [_rung(clock, 0.0, [], "c")])
    named = []
    monkeypatch.setattr(dg, "escalate", lambda *_a, top_consumers_fn=None, **_kw: named.extend(top_consumers_fn()) or [])
    dg.run_disk_guard(now=10_000.0, clock_fn=clock, home=str(tmp_path), dry_run=False, statvfs_fn=_statvfs(93),
                      dev_fn=lambda _m: 1, mounts=("/",), geteuid_fn=lambda: 1000, sudo_probe_fn=lambda: False,
                      box_class_fn=lambda: "workstation", scratch_discover_fn=lambda _n, _h: [])
    assert walks == [5]
    assert named == found
    assert [r["path"] for r in dg._read_status_cache(str(tmp_path))["top_consumers"]] == ["/a", "/b", "/c"]
