"""The two jobs whose length depends on the disk run beside the pass, not inside it (#1611, #1610).

dev1, 28.12.2026: passes were killed at two minutes in the disk guard and in the hourly count of
the tokens, and the goal of `/autopilot` waited 80 seconds for a running pass to end."""
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

import watchdog as wd
import watchdog.apart as apart
import watchdog.disk_guard as dg
from test_disk_guard_step_timing_1067 import _statvfs

NOW = datetime.datetime(2026, 12, 28, 15, 2, tzinfo=datetime.timezone.utc).timestamp()


def _guard(home, pct, start, cleaned, **kw):
    """One poll of the disk guard at `pct` %, with a ladder that only notes that it ran."""
    def planners(_home, _now):
        cleaned.append(True)
        return []
    return dg.run_disk_guard(now=NOW, home=str(home), statvfs_fn=_statvfs(pct), dev_fn=lambda p: 1, mounts=("/",),
                             geteuid_fn=lambda: 1000, planners_fn=planners, sudo_probe_fn=lambda: False,
                             scratch_discover_fn=lambda now, home: [], box_class_fn=lambda: "workstation",
                             top_consumers_fn=lambda *a, **k: [], start=start, **kw)


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(dg._dtc, "run_pass", lambda *a, **k: None)
    monkeypatch.setattr(dg._dgv, "run_pass", lambda *a, **k: [])


@pytest.mark.parametrize("why", ["started", "exists"])
def test_the_pass_only_starts_the_cleaning(tmp_path, quiet, why):
    cleaned = []
    logs = _guard(tmp_path, 91, lambda: (True, why), cleaned)
    assert cleaned == [] and any("beside" in ln and why in ln for ln in logs), logs
    assert not (tmp_path / ".claude" / "disk-guard" / "last-drain").exists(), "the cleaning itself notes that it ran"


def test_with_nothing_to_clean_nothing_is_started(tmp_path, quiet):
    starts = []
    _guard(tmp_path, 40, lambda: starts.append(1) or (True, "started"), [])
    assert starts == []
    _guard(tmp_path, 85, None, [])                                      # a drain ran just now
    _guard(tmp_path, 85, lambda: starts.append(1) or (True, "started"), [])
    assert starts == []


def test_when_the_unit_does_not_start_the_pass_cleans_as_before(tmp_path, quiet):
    cleaned = []
    _guard(tmp_path, 91, lambda: (False, "systemd-run absent"), cleaned)
    assert cleaned == [True]


def test_an_unknown_outcome_is_not_cleaned_twice(monkeypatch):
    from watchdog import user_unit
    monkeypatch.setattr(apart, "running_under_pytest", lambda: False)
    for why, beside in ((user_unit.TIMEOUT_WHY, True), ("systemd-run absent", False)):
        monkeypatch.setattr(user_unit, "launch", lambda *a, **k: (False, why))
        assert apart.start_disk_guard() == (beside, why)


def test_a_dry_run_starts_nothing(tmp_path, quiet):
    starts = []
    _guard(tmp_path, 91, lambda: starts.append(1) or (True, "started"), [], dry_run=True)
    assert starts == []


def test_the_prevention_at_70_percent_runs_beside_the_pass_too(tmp_path, quiet, monkeypatch):
    ran = []
    monkeypatch.setattr(dg, "_run_prevention_pass", lambda *a, **k: ran.append(1) or [])
    _guard(tmp_path, 75, lambda: (True, "started"), [])
    assert ran == []
    _guard(tmp_path, 75, None, [])
    assert ran == [1]


def _count(tmp_path, state, start, now=NOW):
    return wd.burn_snapshot_job(now, state, snapshot_path=tmp_path / "snapshots.jsonl",
                                transcripts_root=str(tmp_path / "none"), host="dev1", user="z",
                                usage_cache_path=tmp_path / "no-cache.json", start=start)


def test_the_hourly_count_is_started_once_and_noted_when_its_row_is_there(tmp_path):
    state, starts, snap = {}, [], tmp_path / "snapshots.jsonl"

    def start(*argv):
        starts.append(argv)
        return True, "started" if len(starts) == 1 else "exists"
    _count(tmp_path, state, start)
    _count(tmp_path, state, start, NOW + 60)
    assert len(starts) == 2 and "burn_snapshot_hour" not in state and not snap.exists()
    snap.write_text("{}\n")
    os.utime(snap, (NOW + 70, NOW + 70))
    assert _count(tmp_path, state, start, NOW + 120) == []
    assert state["burn_snapshot_hour"] == int(NOW // 3600) and len(starts) == 2


def test_a_row_of_the_hour_before_does_not_count(tmp_path):
    snap, starts = tmp_path / "snapshots.jsonl", []
    snap.write_text("{}\n")
    os.utime(snap, (NOW - 3600, NOW - 3600))
    _count(tmp_path, {}, lambda *a: starts.append(1) or (True, "started"))
    assert starts == [1]


def test_when_its_unit_does_not_start_the_pass_counts_as_before(tmp_path):
    state = {}
    _count(tmp_path, state, lambda *a: (False, "systemd-run absent"))
    assert len((tmp_path / "snapshots.jsonl").read_text().splitlines()) == 1 and state["burn_snapshot_hour"]


def test_the_units(monkeypatch):
    from watchdog import user_unit
    seen = []
    monkeypatch.setattr(user_unit, "launch", lambda unit, workdir, argv, max_s, **kw: seen.append((unit, argv, max_s, kw)) or (True, "started"))
    assert apart.start_disk_guard() == (False, "not under test") and seen == []       # never a real one from a test
    with mock.patch.object(apart, "running_under_pytest", lambda: False):
        assert apart.start_disk_guard() == (True, "started")
        assert apart.start_burn(NOW, "/x/snapshots.jsonl", "/x/projects") == (True, "started")
    (disk, dargv, dmax, dkw), (burn, bargv, bmax, _bkw) = seen
    assert disk != burn and 120 < dmax <= 1800 and 120 < bmax <= 1800
    assert "SyslogIdentifier=api-watchdog" in dkw["properties"]
    assert "AIRULESET_" in dkw["env_prefixes"]                      # the box's own ~/.claude/watchdog.env
    assert dargv[0] == bargv[0] == sys.executable
    assert dargv[-1] == "disk-guard" and bargv[-4:] == ["burn", str(NOW), "/x/snapshots.jsonl", "/x/projects"]


def test_the_count_as_its_own_process(tmp_path):
    """The body of the unit, really started, on a home of its own."""
    snap = tmp_path / "burn" / "snapshots.jsonl"
    with mock.patch.object(apart, "running_under_pytest", lambda: False), \
            mock.patch("watchdog.user_unit.launch", lambda unit, workdir, argv, max_s, **kw: (True, [workdir, argv])):
        workdir, argv = apart.start_burn(NOW, str(snap), str(tmp_path / "projects"))[1]
    env = {**os.environ, "HOME": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTEST_CURRENT_TEST", None)
    r = subprocess.run(argv, cwd=workdir, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    row = json.loads(snap.read_text())
    assert row["window_h"] == 1 and "burn-snapshot" in r.stdout


def test_the_cleaning_as_its_own_process(tmp_path):
    with mock.patch.object(apart, "running_under_pytest", lambda: False), \
            mock.patch("watchdog.user_unit.launch", lambda unit, workdir, argv, max_s, **kw: (True, [workdir, argv])):
        workdir, argv = apart.start_disk_guard()[1]
    code = "import sys, watchdog.disk_guard as d; d.run_disk_guard = lambda *a, **k: print('ran', a, k) or ['line']\n" + argv[2]
    env = {**os.environ, "HOME": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([argv[0], argv[1], code, *argv[3:]], cwd=workdir, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[-1] == "line" and "start" not in r.stdout, r.stdout


def test_the_sweep_wires_both():
    src = Path(wd.__file__).read_text(encoding="utf-8")
    assert "start=apart.start_disk_guard" in src and "start=apart.start_burn" in src
