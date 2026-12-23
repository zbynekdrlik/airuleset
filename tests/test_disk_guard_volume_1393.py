"""#1393 — disk-guard per mount: the declared data volume gets its own pressure.

Job 40 measured only `/`, `/home` and `/tmp`, so the data volume (session
scratch since #1393, the transcripts after the relocation, runners, docker)
could fill with no drain step and no alarm. Now (design on #1393):

  * every poll records `status["volume"]` (mount, name, %, level, streak);
  * volume pressure runs ONLY the volume-freeing rungs (session scratch under
    `<mount>/tmp-<user>/claude-<uid>`), never a root rung and never the legacy
    `/tmp` root;
  * an exhausted volume and >= 95 % show in the footer as `disk <name> NN%` and
    as one `VOLUME-SEVERE` journal line per day.

Fake mount table: an injected declaration + `ismount` + a `statvfs` keyed by
path, over real temp dirs.
"""

import json
import os
import time
import types
from pathlib import Path

import pytest

import cli_volume_session as vs
import statusbar
from watchdog import disk_guard as dg
from watchdog import disk_guard_volume as dgv

DAY = 86400
UUID_A = "aaaaaaaa-1111-2222-3333-444444444444"
UUID_B = "bbbbbbbb-1111-2222-3333-444444444444"


def _sv(pct):
    used = int(pct * 10)
    return types.SimpleNamespace(f_blocks=1000, f_bfree=1000 - used, f_bavail=1000 - used,
                                 f_frsize=4096, f_files=100000, f_ffree=90000)


class Box:
    """A fake box: root at `root_pct`, the volume (a temp dir) at `vol_pct`."""

    def __init__(self, tmp_path, monkeypatch, root_pct=50, vol_pct=85, mounted=True):
        self.base = tmp_path
        self.home = tmp_path / "home"
        (self.home / ".claude").mkdir(parents=True)
        self.mount = tmp_path / "gk-vol1"
        self.uid = os.getuid()
        self.vroot = self.mount / ("tmp-%s" % vs.account_name()) / ("claude-%d" % self.uid)
        self.legacy = tmp_path / "tmp" / ("claude-%d" % self.uid)
        self.vroot.mkdir(parents=True)
        self.legacy.mkdir(parents=True)
        self.root_pct, self.vol_pct = root_pct, vol_pct
        self.now = time.time()
        decl = {"mount": str(self.mount)}
        monkeypatch.setattr(dgv, "_resolve_decl", lambda: decl)
        monkeypatch.setattr(dgv, "_ismount", lambda p: mounted and p == str(self.mount))
        monkeypatch.setattr(vs, "claude_scratch_roots",
                            lambda *a, **kw: [self.legacy, self.vroot])
        noproc = tmp_path / "noproc"         # the act-time recheck reads THIS box only
        noproc.mkdir()
        from cli_scratch_sweep import scratch_session_live_recheck
        monkeypatch.setattr(dg, "_default_scratch_live", lambda p, now, floor_days=None: (
            scratch_session_live_recheck(p, home=str(self.home), now=now,
                                         proc_dir=str(noproc), child_min_age_days=floor_days)))

    def statvfs(self, path):
        return _sv(self.vol_pct if str(path) == str(self.mount) else self.root_pct)

    def dead_session(self, root, uuid=UUID_A, age_days=10):
        d = root / "ck" / uuid
        f = d / "scratchpad" / "big.bin"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"x" * 4096)
        t = self.now - age_days * DAY
        for p in (f, f.parent, d):
            os.utime(p, (t, t))
        return d

    def run(self, now=None, **kw):
        kw.setdefault("geteuid_fn", lambda: 1000)
        kw.setdefault("box_class_fn", lambda: "workstation")
        return dg.run_disk_guard(now=now or self.now, home=str(self.home),
                                 statvfs_fn=self.statvfs, dev_fn=lambda p: 1,
                                 top_consumers_fn=lambda *a, **k: [], **kw)

    def cache(self):
        return json.loads((self.home / ".claude" / "disk-guard" / "status.json").read_text())

    def log(self):
        p = self.home / ".claude" / "disk-guard" / "disk-guard.log"
        return p.read_text() if p.exists() else ""


def test_volume_pressure_ages_out_volume_scratch_only(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, root_pct=50, vol_pct=85)
    on_vol = box.dead_session(box.vroot)
    on_root = box.dead_session(box.legacy, UUID_B)
    box.run()
    assert not on_vol.exists(), box.log()
    assert on_root.exists()                 # the legacy /tmp root is not volume bytes
    vol = box.cache()["volume"]
    assert vol["mount"] == str(box.mount) and vol["name"] == "gk-vol1"
    assert vol["worst_pct"] == 85 and vol["level"] == "drain"
    assert box.cache()["worst_pct"] == 50   # root's own % is untouched by the volume


def test_volume_ladder_has_only_volume_rungs(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch)
    box.dead_session(box.vroot)
    ladder = dgv.volume_planners(str(box.home), box.now, [box.vroot], None)
    # own labels: the low-yield memory and resume points never mix with root's rungs
    assert [lab for lab, _p in ladder] == ["volume-session-scratch", "volume-scratch"]
    classes = {a["cls"] for _lab, plan in ladder for a in plan()}
    assert classes == {"session-scratch", "scratch"}


def test_volume_roots_are_only_the_ones_under_the_mount(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch)
    assert dgv.volume_roots(str(box.mount)) == [box.vroot]


def test_below_drain_level_nothing_is_deleted(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=60)
    d = box.dead_session(box.vroot)
    box.run()
    assert d.exists()
    assert box.cache()["volume"]["worst_pct"] == 60


def test_root_pressure_alone_never_reaches_the_volume_pass(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, root_pct=85, vol_pct=40)
    called = []
    monkeypatch.setattr(dgv, "volume_planners", lambda *a: called.append(a) or [])
    box.run(planners_fn=lambda h, n: [])
    assert called == []


def test_unmounted_volume_is_recorded_and_never_drained(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=99, mounted=False)
    d = box.dead_session(box.vroot)
    box.run()
    assert d.exists()
    assert box.cache()["volume"] == {"mount": str(box.mount), "name": "gk-vol1",
                                     "mounted": False}


def test_no_declaration_no_volume_key(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch)
    monkeypatch.setattr(dgv, "_resolve_decl", lambda: None)
    box.run()
    assert "volume" not in box.cache()


def test_as_root_the_volume_is_measured_but_never_drained(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=96)
    d = box.dead_session(box.vroot)
    box.run(geteuid_fn=lambda: 0)
    assert d.exists()
    assert box.cache()["volume"]["worst_pct"] == 96


def test_dry_run_deletes_nothing(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=85)
    d = box.dead_session(box.vroot)
    lines = box.run(dry_run=True)
    assert d.exists()
    assert any("WOULD-DELETE" in ln and str(d) in ln for ln in lines), lines


def test_cadence_gates_the_80_94_band(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=85)
    box.run()
    d = box.dead_session(box.vroot, UUID_B)
    box.run(now=box.now + 60)               # < 600 s later: cadence-gated
    assert d.exists()
    box.run(now=box.now + 700)
    assert not d.exists()


def test_exhausted_volume_streak_footer_and_one_severe_line(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, root_pct=50, vol_pct=92)   # nothing to free
    box.now = box.now // DAY * DAY + DAY / 2      # the line comes once per UTC day: all runs on one
    box.run()
    box.run(now=box.now + 700)
    vol = box.cache()["volume"]
    assert vol["drain_exhausted_streak"] == 2
    seg = statusbar.disk_segment(home=str(box.home), now=box.now + 701)
    assert "gk-vol1 92%" in seg
    box.run(now=box.now + 1400)
    assert box.log().count("VOLUME-SEVERE") == 1, box.log()


def test_volume_back_under_target_resets_the_streak(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=92)
    box.run()
    box.run(now=box.now + 700)
    box.vol_pct = 50
    box.run(now=box.now + 1400)
    assert box.cache()["volume"]["drain_exhausted_streak"] == 0


def test_after_drain_rewrite_keeps_the_volume(tmp_path, monkeypatch):
    status = {"volume": {"mount": "/mnt/v", "worst_pct": 96}}
    post = {"worst_pct": 91}
    assert dg._dgq.carry_quota_fields(status, post)["volume"]["worst_pct"] == 96


@pytest.mark.parametrize("cache,expect", [
    ({"worst_pct": 50, "volume": {"name": "gk-vol1", "worst_pct": 96}}, "disk gk-vol1 96%"),
    ({"worst_pct": 96, "volume": {"name": "gk-vol1", "worst_pct": 97}},
     "disk 96% · gk-vol1 97%"),
    ({"worst_pct": 96, "volume": {"name": "gk-vol1", "worst_pct": 60}}, "disk 96%"),
    ({"worst_pct": 50, "volume": {"name": "gk-vol1", "worst_pct": 94}}, ""),
    ({"worst_pct": 50, "volume": {"name": "gk-vol1", "worst_pct": 91,
                                  "drain_exhausted_streak": 2}}, "disk gk-vol1 91%"),
    ({"worst_pct": 50, "volume": {"mount": "/mnt/v", "mounted": False}}, ""),
])
def test_footer_shows_the_volume_like_root(tmp_path, cache, expect):
    d = Path(tmp_path) / ".claude" / "disk-guard"
    d.mkdir(parents=True)
    (d / "status.json").write_text(json.dumps(dict(cache, ts=1000.0)))
    seg = statusbar.disk_segment(home=str(tmp_path), now=1000.0)
    assert seg.replace("\033[38;5;196m", "").replace("\033[0m", "") == expect


# --------------------------------------------------------------------------- #
# Review round 1 locks.
# --------------------------------------------------------------------------- #
class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _rung(clock, step, ran, name):
    def plan():
        clock.t += step
        ran.append(name)
        return []
    return plan


def test_a_slow_volume_ladder_never_starves_the_root_drain(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, root_pct=85, vol_pct=85)
    clock, ran = Clock(), []
    monkeypatch.setattr(dgv, "volume_planners", lambda *a: [
        ("v1", _rung(clock, 25, ran, "v1")), ("v2", _rung(clock, 25, ran, "v2"))])
    box.run(clock_fn=clock, budget_s=40, planners_fn=lambda h, n: [
        (r, _rung(clock, 1, ran, r)) for r in ("r1", "r2", "r3")])
    assert ran == ["v1", "r1", "r2", "r3"]          # the volume gets half the budget
    assert (box.home / ".claude" / "disk-guard" / "last-drain").exists()
    st = json.loads((box.home / ".claude" / "disk-guard" / "volume.json").read_text())
    assert "last_drain" not in st                  # a cut volume ladder is retried


def test_dry_run_writes_no_journal_line_and_no_state(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=96)
    box.run(dry_run=True)
    box.run(dry_run=True, now=box.now + 60)
    assert "VOLUME-SEVERE" not in box.log() and "VOLUME-DRAIN" not in box.log()
    assert not (box.home / ".claude" / "disk-guard" / "volume.json").exists()


def test_drain_band_with_nothing_to_free_is_not_exhausted(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=85)
    box.run()
    box.run(now=box.now + 700)
    assert box.cache()["volume"]["drain_exhausted_streak"] == 0
    assert statusbar.disk_segment(home=str(box.home), now=box.now + 701) == ""


def test_a_drain_that_frees_something_resets_the_streak(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=92)
    box.run()                                       # streak 1
    real = dgv.volume_planners

    def freeing(*a):
        box.vol_pct = 91
        return real(*a)
    monkeypatch.setattr(dgv, "volume_planners", freeing)
    box.run(now=box.now + 700)
    vol = box.cache()["volume"]
    assert vol["drain_exhausted_streak"] == 0
    assert vol["worst_pct"] == vol["used_pct"] == 91   # the whole row is re-read


def test_session_scratch_is_rechecked_live_at_act_time(tmp_path):
    d = tmp_path / "ck" / UUID_A
    d.mkdir(parents=True)
    a = {"cls": "session-scratch", "kind": "delete", "path": str(d), "bytes": 1}
    assert dg._perform_action(a, scratch_live_fn=lambda *x, **k: True, now=1.0) == -1
    assert d.exists()


def test_as_root_the_refusal_is_logged(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=85)
    lines = box.run(geteuid_fn=lambda: 0)
    assert any("volume 85% but euid==0" in ln for ln in lines), lines


def test_unmounted_declared_volume_is_one_journal_line_per_day(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, mounted=False)
    box.run()
    box.run(now=box.now + 60)
    assert box.log().count("VOLUME-UNMOUNTED") == 1, box.log()


def test_a_symlinked_mount_path_is_measured(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=60)
    link = tmp_path / "vol-link"
    link.symlink_to(box.mount)
    monkeypatch.setattr(dgv, "_resolve_decl", lambda: {"mount": str(link)})
    monkeypatch.setattr(dgv, "_ismount", lambda p: p == str(box.mount))
    box.run()
    assert box.cache()["volume"].get("mounted", True) is True


def test_shared_stream_volume_drain_uses_the_hourly_cadence(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=85)
    box.run(box_class_fn=lambda: "shared-stream")
    d = box.dead_session(box.vroot, UUID_B)
    box.run(now=box.now + 700, box_class_fn=lambda: "shared-stream")
    assert d.exists()


def test_emptied_cwd_key_dir_is_removed(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=85)
    d = box.dead_session(box.vroot)
    box.run()
    assert not d.parent.exists()


def test_the_real_declaration_is_never_read_under_pytest(monkeypatch):
    monkeypatch.setattr(vs, "_box_decl", lambda: {"mount": "/mnt/real"})
    assert dgv._resolve_decl() is None


def test_volume_exhaustion_reaches_the_controller_record(tmp_path, monkeypatch):
    from watchdog import disk_guard_exhausted as dge
    box = Box(tmp_path, monkeypatch, vol_pct=92)
    for i in range(3):
        box.run(now=box.now + 700 * i)
    rec = dge.read_record(str(box.home))
    assert rec["volume"]["name"] == "gk-vol1" and rec["volume"]["streak"] == 3
    calls = []
    dge.escalate_fleet(rec["volume"]["ts"], {}, {"gatekeeper@gk": rec},
                       gh_fn=lambda argv: calls.append(argv) or (0, "[]"))
    assert any("gk-vol1" in " ".join(c) for c in calls), calls
    # the root writer keeps the volume entry; a volume back to 0 drops the record
    dge.write_record(str(box.home), rec["volume"]["ts"], {"drain_exhausted_streak": 0}, {})
    assert dge.read_record(str(box.home))["volume"]["streak"] == 3
    box.vol_pct = 50
    box.run(now=box.now + 5000)
    assert dge.read_record(str(box.home)) is None


# --------------------------------------------------------------------------- #
# Review round 2 locks.
# --------------------------------------------------------------------------- #
def test_a_deleted_uuid_named_child_never_takes_its_scratchpad_dir(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=85)
    pad = box.vroot / "ck" / UUID_A / "scratchpad"
    child = pad / UUID_B
    child.mkdir(parents=True)
    monkeypatch.setattr(dgv, "volume_planners", lambda *a: [("v", lambda: [
        {"cls": "scratch", "kind": "delete", "path": str(child), "bytes": 1, "reason": None}])])
    monkeypatch.setattr(dg, "_default_scratch_live", lambda *a, **k: False)
    box.run()
    assert not child.exists() and pad.is_dir()


def test_a_cut_ladder_resumes_at_the_deferred_rung(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=96)
    clock, ran = Clock(), []
    monkeypatch.setattr(dgv, "volume_planners", lambda *a: [
        ("v1", _rung(clock, 25, ran, "v1")), ("v2", _rung(clock, 1, ran, "v2"))])
    box.run(clock_fn=clock, budget_s=40)
    clock.t = 0.0
    box.run(now=box.now + 60, clock_fn=clock, budget_s=40)
    assert ran[:2] == ["v1", "v2"], ran


def test_a_cut_ladder_and_a_dry_run_leave_the_streak_alone(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=92)
    box.run()
    clock = Clock()
    monkeypatch.setattr(dgv, "volume_planners", lambda *a: [
        ("v1", _rung(clock, 25, [], "v1")), ("v2", _rung(clock, 1, [], "v2"))])
    box.run(now=box.now + 700, clock_fn=clock, budget_s=40)
    assert box.cache()["volume"]["drain_exhausted_streak"] == 1
    box.run(now=box.now + 1400, dry_run=True)
    assert box.cache()["volume"]["drain_exhausted_streak"] == 1


def test_below_critical_the_streak_is_zero_even_when_cadence_gated(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=92)
    box.run()
    box.run(now=box.now + 700)                      # streak 2
    box.vol_pct = 85
    box.run(now=box.now + 760)                      # cadence-gated, but below critical
    assert box.cache()["volume"]["drain_exhausted_streak"] == 0


def test_lockless_drain_is_logged(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=85)
    monkeypatch.setattr(dg, "_acquire_lock", lambda h: dg._LOCK_UNAVAILABLE)
    assert any("volume 85% — lock uncreatable" in ln for ln in box.run())


def test_severe_line_rearms_after_the_episode(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=96)
    box.run()
    box.vol_pct = 50
    box.run(now=box.now + 60)
    box.vol_pct = 96
    box.run(now=box.now + 120)
    assert box.log().count("VOLUME-SEVERE") == 2


def test_a_symlinked_mount_is_shown_by_its_declared_path(tmp_path, monkeypatch):
    box = Box(tmp_path, monkeypatch, vol_pct=96)
    link = tmp_path / "vol-link"
    link.symlink_to(box.mount)
    monkeypatch.setattr(dgv, "_resolve_decl", lambda: {"mount": str(link)})
    box.run()
    assert box.cache()["volume"]["mount"] == str(link)
    assert box.cache()["volume"]["worst_pct"] == 96


def test_a_stale_volume_entry_never_keeps_the_record_alive(tmp_path):
    from watchdog import disk_guard_exhausted as dge
    home = tmp_path / "h"
    (home / ".claude" / "disk-guard").mkdir(parents=True)
    dge.record_volume(str(home), 1000.0, {"name": "gk-vol1", "worst_pct": 92,
                                          "drain_exhausted_streak": 3})
    dge.write_record(str(home), 1000.0 + dge.FRESH_S + 1, {"drain_exhausted_streak": 0}, {})
    assert dge.read_record(str(home)) is None


def test_the_public_body_carries_only_numbers_and_safe_names(tmp_path):
    from watchdog import disk_guard_exhausted as dge
    rec = {"streak": 0, "quota_streak": 0, "volume": {
        "name": "gk-vol1", "pct": "<b>x</b>", "streak": 3, "ts": 1000.0}}
    body = dge._body("gk", {"gatekeeper@gk": rec}, 1000.0)
    assert "<b>" not in body and "None %" not in body and "gk-vol1" in body


def test_footer_falls_back_to_the_mount_name(tmp_path):
    d = Path(tmp_path) / ".claude" / "disk-guard"
    d.mkdir(parents=True)
    (d / "status.json").write_text(json.dumps(
        {"ts": 1000.0, "worst_pct": 50, "volume": {"mount": "/mnt/v2", "worst_pct": 97}}))
    seg = statusbar.disk_segment(home=str(tmp_path), now=1000.0)
    assert "v2 97%" in seg and "None" not in seg
