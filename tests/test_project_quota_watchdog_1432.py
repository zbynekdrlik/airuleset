"""#1432 review: the account side must see the quota root applies to a project account.

Root caps a project account's home on subdev (the adoption marker,
tests/test_quota_project_accounts_1432.py), but the account's own Job 40 read
the quota only on a `shared-stream` box class, so a capped project account had
no `quota NN%` footer and no quota-pressure drain. The disk guard now also reads
it for a live project account on a shared-stream guard host.
"""
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from watchdog import disk_guard as dg  # noqa: E402
from watchdog import disk_guard_quota as dgq  # noqa: E402
import cli_account_hardening  # noqa: E402


def _sv(used_pct):
    free = 1000 - int(1000 * used_pct / 100)
    return lambda _m: types.SimpleNamespace(f_blocks=1000, f_bfree=free, f_bavail=free,
                                            f_frsize=4096, f_files=100000, f_ffree=90000)


def _run(tmp_path, box, quota):
    return dg.run_disk_guard(
        now=10_000.0, home=str(tmp_path), dry_run=True, statvfs_fn=_sv(50),
        dev_fn=lambda _p: 1, geteuid_fn=lambda: 1000, planners_fn=lambda _h, _n: [],
        box_class_fn=lambda: box, quota_usage_fn=quota, du_fn=lambda _p: None,
        sudo_probe_fn=lambda: False, scratch_discover_fn=lambda _n, _h: [])


def _cache(tmp_path):
    import json
    return json.loads((tmp_path / ".claude" / "disk-guard" / "status.json").read_text())


class TestHelper:

    def test_a_marked_account_on_subdev_reads_its_quota(self, tmp_path):
        (tmp_path / "sn-patrik").write_text("x")
        assert dgq.project_account_on_shared_box("sn-patrik", "subdev", str(tmp_path))

    def test_no_marker_or_another_box_does_not(self, tmp_path):
        (tmp_path / "fohmixer").write_text("x")
        assert not dgq.project_account_on_shared_box("sn-patrik", "subdev", str(tmp_path))
        assert not dgq.project_account_on_shared_box("fohmixer", "dev1", str(tmp_path))

    def test_a_symlinked_marker_does_not_count(self, tmp_path):
        (tmp_path / "real").write_text("x")
        os.symlink(str(tmp_path / "real"), str(tmp_path / "sn-david"))
        assert not dgq.project_account_on_shared_box("sn-david", "subdev", str(tmp_path))

    def test_the_marker_dir_matches_the_bootstrap(self):
        assert dgq.PROJECT_ACCOUNT_MARKER_DIR == cli_account_hardening.MARKER_DIR


class TestRunDiskGuard:

    def test_a_project_account_on_the_shared_box_gets_its_quota_read(self, tmp_path, monkeypatch):
        monkeypatch.setattr(dgq, "project_account_on_shared_box", lambda *a, **k: True)
        _run(tmp_path, "workstation", lambda: (5000, 10000))
        assert _cache(tmp_path).get("quota_pct") == 50

    def test_a_plain_workstation_account_is_never_read(self, tmp_path, monkeypatch):
        monkeypatch.setattr(dgq, "project_account_on_shared_box", lambda *a, **k: False)
        calls = []
        _run(tmp_path, "workstation", lambda: calls.append(1) or (5000, 10000))
        assert calls == []
        assert "quota_pct" not in _cache(tmp_path)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
