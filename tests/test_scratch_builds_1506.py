"""#1506: a review builds into its session's scratchpad and leaves the Cargo output there. On
22.12.2026 dev1 held 28 GB of it, up to six days old, in sessions that still ran, so no rung took it."""
import os
import tempfile
import unittest
from pathlib import Path

from watchdog import disk_guard_stale_build as sb

NOW = 1_800_000_000.0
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

    def test_a_review_build_idle_for_half_a_day_goes_whatever_its_name(self):
        old = [cargo_dir(self.pad / "review-target", 13), cargo_dir(self.pad / "review3" / "tgt", 160)]
        cargo_dir(self.pad / "target", 11)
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
