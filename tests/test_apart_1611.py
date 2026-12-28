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
    snap.write_text('{"ts": "2026-12-28T15:00:00+01:00"}\n')             # the hour that ended at 15:00 UTC
    assert _count(tmp_path, state, start, NOW + 120) == []
    assert state["burn_snapshot_hour"] == int(NOW // 3600) and len(starts) == 2


@pytest.mark.parametrize("row", ['{"ts": "2026-12-28T13:00:00+00:00"}', "", '{"ts": null}', "{}", '{"ts": "2026-'])
def test_only_the_row_of_the_last_hour_says_that_it_is_counted(tmp_path, row):
    """A count that ended after the turn of the hour, or a write that failed, left a fresh file."""
    snap, starts, state = tmp_path / "snapshots.jsonl", [], {}
    snap.write_text(row + "\n")
    os.utime(snap, (NOW, NOW))
    _count(tmp_path, state, lambda *a: starts.append(1) or (True, "started"))
    assert starts == [1] and state == {}


def test_the_unit_does_not_count_an_hour_twice(tmp_path):
    state = {}
    _count(tmp_path, state, None)
    assert _count(tmp_path, {}, None) == []
    assert len((tmp_path / "snapshots.jsonl").read_text().splitlines()) == 1


def test_the_sum_of_the_house_waits_for_the_controllers_own_row(tmp_path):
    local, fleet = tmp_path / "snapshots.jsonl", tmp_path / "fleet.jsonl"
    old, new = ('{"ts": "2026-12-28T%d:00:00+00:00", "host": "ctl", "usd": 1, "msgs": 1, "avg_ctx": 1}\n' % h for h in (13, 14))

    def merge(minute, state):
        return wd.fleet_burn_job(NOW + (minute - 2) * 60, state, [], lambda *a, **k: True, local_snapshot_path=local,
                                 fleet_path=fleet, usage_cache={})
    local.write_text(old)
    state = {}
    assert merge(5, state) == [] and merge(20, state) == [] and state == {} and not fleet.exists()
    local.write_text(old + new)
    merge(21, state)
    assert "error" not in json.loads(fleet.read_text())["per_host"]["ctl"] and state
    local.write_text(old)                                   # it never came: the others are not kept waiting
    fleet.unlink()
    merge(25, {})
    assert "error" in json.loads(fleet.read_text())["per_host"]["ctl"]


def test_the_sweep_leaves_the_units_note_alone(tmp_path):
    """The note names the step a killed run was in; a sweep beside it neither replaces nor removes it."""
    unit = subprocess.Popen(["sleep", "60"])
    try:
        note = tmp_path / dg._dgt.INFLIGHT_NAME
        note.write_text(json.dumps({"label": "scratch-discovery", "poll": NOW, "pid": unit.pid}))
        before = note.read_text()
        sweep = dg._dgt.PollTimer(state_dir=tmp_path, now=NOW + 60)
        with sweep.step("quota-read", []):
            assert note.read_text() == before
        assert note.read_text() == before and sweep.lines == []
    finally:
        unit.kill()
        unit.wait()
    assert "scratch-discovery" in dg._dgt.PollTimer(state_dir=tmp_path, now=NOW + 120).lines[0]


def test_a_sweep_waits_while_the_cleaning_runs(tmp_path, quiet):
    """At a time when no cleaning is due: it would write an older picture over the unit's."""
    _guard(tmp_path, 85, None, [])                          # a drain ran just now
    status = tmp_path / ".claude" / "disk-guard" / "status.json"
    lock = dg._acquire_lock(str(tmp_path))
    before = [p.read_text() for p in tmp_path.rglob("status.json")]
    try:
        logs = _guard(tmp_path, 86, lambda: (True, "exists"), [])
    finally:
        dg._release_lock(lock)
    assert any("beside" in ln for ln in logs), (logs, status)
    assert [p.read_text() for p in tmp_path.rglob("status.json")] == before


def test_the_unit_has_time_for_more_than_one_step(monkeypatch):
    seen = []
    monkeypatch.setattr(dg, "run_disk_guard", lambda now: seen.append(dg._dgt.PollTimer().budget_s) or [])
    monkeypatch.setattr(dg._dgt, "DISK_GUARD_BUDGET_S", dg._dgt.DISK_GUARD_BUDGET_S)
    apart.main(["disk-guard"])
    assert seen[0] >= 240 and seen[0] + 300 <= apart.MAX_S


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
