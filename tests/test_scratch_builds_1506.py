"""#1506: a review builds into its session's scratchpad and leaves the Cargo output there. On
22.12.2026 dev1 held 28 GB of it, up to six days old, in sessions that still ran, so no rung took it."""
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from watchdog import disk_guard_stale_build as sb

NOW = time.time() + 40 * 86400      # so a folder made by the test is an old one
HOUR = 3600


def cargo_dir(path, age_h, tag=True):
    (path / "debug").mkdir(parents=True)
    files = {".rustc_info.json": '{"rustc_fingerprint": 1}', "debug/lib.rlib": "x" * 100,
             "debug/.cargo-lock": ""}
    if tag:
        files["CACHEDIR.TAG"] = sb._TAG_SIGNATURE + "\n"
    for name, text in files.items():
        (path / name).write_text(text, encoding="utf-8")
        os.utime(path / name, (NOW - age_h * HOUR,) * 2)
    return str(path)


class ScratchBuilds(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.root = Path(tmp.name) / "claude-1"
        self.pad = self.root / "s" / "044983251074" / "scratchpad"
        self.home.mkdir()
        self.pad.mkdir(parents=True)

    def rows(self, live=()):
        got = sb.discover_stale_build(home=str(self.home), now=NOW, live_fn=lambda p: p in live,
                                      roots=[str(self.root)])
        return {r["path"]: r["reason"] for r in got}

    def test_a_review_build_idle_for_more_than_a_day_goes_whatever_its_name(self):
        old = [cargo_dir(self.pad / "review-target", 30), cargo_dir(self.pad / "review3" / "tgt", 160)]
        cargo_dir(self.pad / "target", 27)      # last evening's build, this evening
        cargo_dir(self.pad / "notes", 160, tag=False)
        self.assertEqual(self.rows(), {p: None for p in old})
        self.assertTrue(all(sb.still_stale(p, NOW, roots=[str(self.root)]) for p in old))

    def test_a_folder_with_anything_cargo_does_not_write_stays(self):
        """`cargo build --target-dir <review folder>`: the notes and checkouts beside the output stay."""
        notes = Path(cargo_dir(self.pad / "review", 100))
        (notes / "notes.md").write_text("finding", encoding="utf-8")
        os.utime(notes / "notes.md", (NOW - 100 * HOUR,) * 2)
        tree = Path(cargo_dir(self.pad / "review2", 100)) / "checkout"
        tree.mkdir()
        (tree / "main.rs").write_text("x", encoding="utf-8")
        os.utime(tree / "main.rs", (NOW - 100 * HOUR,) * 2)
        self.assertEqual(self.rows(), {})

    def test_a_cross_build_with_docs_and_reports_goes(self):
        out = Path(cargo_dir(self.pad / "wintarget", 100))
        cross = out / "x86_64-pc-windows-gnu" / "release"
        cross.mkdir(parents=True)
        for f in (cross / ".cargo-lock", out / ".future-incompat-report.json"):
            f.write_text("", encoding="utf-8")
            os.utime(f, (NOW - 100 * HOUR,) * 2)
        for d in ("doc", "tmp", "package", "flycheck0"):
            (out / d).mkdir()
        self.assertEqual(self.rows(), {str(out): None})

    def test_looking_at_the_tag_is_no_use_of_the_folder(self):
        """A folder with Cargo output and notes ages by its last read (#1195); the rung's own look at
        the tag kept such a folder for ever."""
        d = Path(cargo_dir(self.pad / "review", 240))
        self.assertTrue(sb._has_cargo_tag(str(d)))
        self.assertEqual((d / "CACHEDIR.TAG").stat().st_atime, NOW - 240 * HOUR)

    def test_what_was_only_run_or_read_stays(self):
        d = Path(cargo_dir(self.pad / "review", 100))
        os.utime(d / "debug" / "lib.rlib", (NOW - 2 * HOUR, NOW - 100 * HOUR))
        self.assertEqual(self.rows(), {})
        self.assertFalse(sb.still_stale(str(d), NOW, roots=[str(self.root)]))

    def test_a_copy_is_as_young_as_its_folder(self):
        old = cargo_dir(self.root / "elsewhere", 0)
        for dirpath, _d, files in os.walk(old):
            for f in files:
                os.utime(os.path.join(dirpath, f), (time.time() - 100 * HOUR,) * 2)
        shutil.copytree(old, self.pad / "copy")
        shutil.rmtree(old)
        got = sb.discover_stale_build(home=str(self.home), now=time.time(), live_fn=lambda p: False, roots=[str(self.root)])
        self.assertEqual(got, [])

    def test_a_folder_with_a_programs_own_data_stays(self):
        for i, name in enumerate(("take1.wav", "data/app.db", "notes")):
            f = Path(cargo_dir(self.pad / ("run%d" % i), 100)) / "debug" / name
            f.parent.mkdir(exist_ok=True)
            f.write_text("x", encoding="utf-8")
            os.utime(f, (NOW - 100 * HOUR,) * 2)
        measured = Path(cargo_dir(self.pad / "bench", 100)) / "criterion"
        measured.mkdir()
        self.assertEqual(self.rows(), {})

    def test_everything_cargo_writes_beside_a_program_goes(self):
        d = Path(cargo_dir(self.pad / "full", 100))
        for name in ("deps/x.o", "build/x/out/gen.rs", ".fingerprint/x/y", "incremental/a/b", "examples/e", "app.exe", "app.pdb", "app.d", "libx.so", "tool"):
            f = d / "debug" / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("x", encoding="utf-8")
            os.utime(f, (NOW - 100 * HOUR,) * 2)
        (d / "debug" / "tool").chmod(0o755)
        self.assertEqual(self.rows(), {str(d): None})

    def test_a_loaded_library_keeps_the_folder(self):
        d = cargo_dir(self.pad / "plug", 100)
        seen = []

        def links(proc_dir=None, maps=False):
            seen.append(maps)
            lib = os.path.realpath(os.path.join(d, "debug", "lib.rlib"))
            return ({lib}, {lib[:i] for i, c in enumerate(lib) if c == "/" and i}) if maps else (set(), set())
        with mock.patch("cli_live_snapshot.live_links", links):
            got = sb.discover_stale_build(home=str(self.home), now=NOW, roots=[str(self.root)])
            self.assertEqual([r["reason"] for r in got], ["in live use"])
            self.assertFalse(sb.still_stale(d, NOW, roots=[str(self.root)]))
        self.assertTrue(all(seen))

    def test_one_in_use_stays(self):
        used = cargo_dir(self.pad / "wintarget", 100)
        self.assertEqual(self.rows(live=(used,)), {used: "in live use"})

    def test_a_projects_own_target_keeps_its_two_weeks(self):
        own = cargo_dir(self.home / "devel" / "app" / "target", 100)
        self.assertEqual(self.rows(), {})
        self.assertFalse(sb.still_stale(own, NOW, roots=[str(self.root)]))

    def test_a_link_out_of_the_scratchpad_is_not_followed(self):
        own = Path(cargo_dir(self.home / "devel" / "app" / "target", 100))
        (self.pad / "link").symlink_to(own.parent)
        self.assertEqual(self.rows(), {})


if __name__ == "__main__":
    unittest.main()
