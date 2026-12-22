"""#1436: a Cargo target whose root was created before Cargo has no CACHEDIR.TAG.

dev2 (4.12.2026): ``presenter-dev2/target`` (62 G) was made by a ``mkdir -p
target/release`` before the first build, so Cargo never wrote its tag, and every
Cargo rung (stale-build, build-incremental, stale-target-artifacts, target-cap)
skipped it while the guard read ``drain_exhausted``. Cargo's own files prove it:
``.rustc_info.json`` with a ``rustc_fingerprint`` and a profile's ``.cargo-lock``.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from watchdog import disk_guard_stale_build as sb
from watchdog import disk_guard_target_cap as tc

DAY = 86400
NOW = 1_800_000_000.0
RUSTC_INFO = {"rustc_fingerprint": 6458761324195024449, "outputs": {}, "successes": {}}


def _untagged(parent, profile="debug", info=RUSTC_INFO, lock=True, days=30):
    d = Path(parent) / "target"
    prof = d / profile
    (prof / "deps").mkdir(parents=True)
    (prof / "deps" / "libx-0123456789abcdef.rlib").write_bytes(b"x" * 100)
    if lock:
        (prof / ".cargo-lock").write_bytes(b"")
    if info is not None:
        (d / ".rustc_info.json").write_text(info if isinstance(info, str) else json.dumps(info))
    t = NOW - days * DAY
    for root, _dirs, files in os.walk(d):
        for n in files:
            os.utime(os.path.join(root, n), (t, t))
    return d


class TestUntaggedTarget(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name

    def found(self):
        return sorted(sb._cargo_targets(self.home))

    def test_a_pre_created_target_with_cargo_files_is_found(self):
        d = _untagged(Path(self.home) / "devel" / "presenter" / "presenter-dev2")
        self.assertEqual(self.found(), [str(d)])

    def test_a_cross_compile_profile_lock_proves_it_too(self):
        d = _untagged(Path(self.home) / "app", profile="wasm32-unknown-unknown/release")
        self.assertEqual(self.found(), [str(d)])

    def test_rustc_info_without_a_profile_lock_stays_out(self):
        _untagged(Path(self.home) / "app", lock=False)
        self.assertEqual(self.found(), [])

    def test_a_profile_lock_without_rustc_info_stays_out(self):
        _untagged(Path(self.home) / "app", info=None)
        self.assertEqual(self.found(), [])

    def test_rustc_info_that_is_not_cargos_stays_out(self):
        for info in ("{}", "not json", '{"rustc_fingerprint": "abc"}',
                     '{"rustc_fingerprint": true}', "[1, 2]"):
            with self.subTest(info=info):
                home = tempfile.mkdtemp(dir=self.home)
                _untagged(Path(home) / "app", info=info)
                self.assertEqual(sb._cargo_targets(home), [])

    def test_a_symlinked_rustc_info_stays_out(self):
        d = _untagged(Path(self.home) / "app", info=None)
        real = Path(self.home) / "elsewhere.json"
        real.write_text(json.dumps(RUSTC_INFO))
        os.symlink(real, d / ".rustc_info.json")
        self.assertEqual(self.found(), [])

    def test_a_fifo_named_rustc_info_never_hangs(self):
        d = _untagged(Path(self.home) / "app", info=None)
        os.mkfifo(d / ".rustc_info.json")
        self.assertEqual(self.found(), [])

    def test_a_symlinked_profile_lock_does_not_prove_it(self):
        d = _untagged(Path(self.home) / "app", lock=False)
        other = Path(self.home) / "lockfile"
        other.write_bytes(b"")
        os.symlink(other, d / "debug" / ".cargo-lock")
        self.assertEqual(self.found(), [])

    def test_the_stale_build_rung_now_sees_an_old_untagged_target(self):
        d = _untagged(Path(self.home) / "app")
        rows = sb.discover_stale_build(home=self.home, now=NOW, live_fn=lambda p: False)
        self.assertEqual([r["path"] for r in rows if r["reason"] is None], [str(d)])

    def test_the_incremental_rung_finds_the_owning_untagged_target(self):
        d = _untagged(Path(self.home) / "app")
        inc = d / "debug" / "incremental"
        inc.mkdir()
        self.assertEqual(sb._owning_target(str(inc)), str(d))

    def test_the_target_cap_lists_an_untagged_target(self):
        d = _untagged(Path(self.home) / "devel" / "p")
        state = {"targets": {}, "listed": 0, "list": None}
        self.assertEqual(tc._targets(self.home, NOW, state, True), [str(d)])

    def test_a_deeply_nested_rustc_info_never_breaks_discovery(self):
        _untagged(Path(self.home) / "app", info="[" * 200000 + "]" * 200000)
        d = _untagged(Path(self.home) / "other")
        self.assertEqual(self.found(), [str(d)])

    def test_an_unreadable_sibling_never_hides_the_profile_lock(self):
        d = _untagged(Path(self.home) / "app", profile="z-triple/release")
        locked = d / "a-unreadable"
        locked.mkdir()
        real = sb._subdirs

        def listing(p):     # listed first, and unreadable whatever the uid
            if p == str(locked):
                raise PermissionError(13, "denied", p)
            return sorted(real(p))
        with mock.patch.object(sb, "_subdirs", side_effect=listing):
            self.assertEqual(self.found(), [str(d)])

    def test_a_symlinked_profile_lock_proves_no_profile_child(self):
        d = _untagged(Path(self.home) / "app", lock=False)
        (d / "debug" / "incremental").mkdir()
        other = Path(self.home) / "lockfile"
        other.write_bytes(b"")
        os.symlink(other, d / "debug" / ".cargo-lock")
        self.assertEqual(sb.profile_children(str(d), "incremental"), [])
        os.unlink(d / "debug" / ".cargo-lock")
        (d / "debug" / ".cargo-lock").write_bytes(b"")
        self.assertEqual(sb.profile_children(str(d), "incremental"),
                         [str(d / "debug" / "incremental")])

    def test_a_deeply_nested_fingerprint_json_gives_no_source_id(self):
        fp = Path(self.home) / "lib-x.json"
        fp.write_text("[" * 200000 + "]" * 200000)
        group, program, _used = tc._identity("debug", "x", self.home)
        self.assertEqual((group[3], program), (None, None))

    def test_the_proof_read_never_bumps_the_atime(self):
        d = _untagged(Path(self.home) / "app")
        info = d / ".rustc_info.json"
        before = os.stat(info).st_atime
        self.found()
        self.assertEqual(os.stat(info).st_atime, before)


if __name__ == "__main__":
    unittest.main()
