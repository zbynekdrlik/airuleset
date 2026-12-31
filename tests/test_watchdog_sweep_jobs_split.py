"""#433: `watchdog/sweep_jobs.py` is reached through the package, name by name."""

import inspect
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import watchdog  # noqa: E402
import watchdog.sweep_jobs as sweep_jobs  # noqa: E402

# Every name moved into sweep_jobs.py (8 functions + 5 module-level constants).
# Kept explicit — a hand-maintained list is the point: if a name is added to or
# dropped from the move, this list is the checklist the reviewer diffs against
# the facade import block in `__init__.py`.
MOVED_NAMES = [
    # functions (definition order)
    "_transcript_for_sid",
    "_safe_mtime",
    "_session_id_is_live",
    "cleanup_stale_exec_markers",
    # module-level constants (definition order)
    "MAIN_EXEC_MARKER_MAX_AGE_S",
    "_EXEC_MARKER_PREFIXES",
]


class FreshSubprocessImportIsClean(unittest.TestCase):
    def test_import_watchdog_in_fresh_process(self):
        r = subprocess.run(
            [sys.executable, "-c", "import watchdog; print('ok')"],
            capture_output=True, text=True, cwd=str(REPO),
        )
        self.assertEqual(r.returncode, 0, msg=f"stderr:\n{r.stderr}")
        self.assertEqual(r.stdout.strip(), "ok")
        self.assertEqual(r.stderr.strip(), "")

    def test_import_sweep_jobs_submodule_directly(self):
        # Importing the submodule first must still initialize the package
        # cleanly (the back-reference `import watchdog` gets a partially-init
        # module, and no `watchdog.<attr>` is touched at import time).
        r = subprocess.run(
            [sys.executable, "-c",
             "import watchdog.sweep_jobs as s; print(s.MAIN_EXEC_MARKER_MAX_AGE_S)"],
            capture_output=True, text=True, cwd=str(REPO),
        )
        self.assertEqual(r.returncode, 0, msg=f"stderr:\n{r.stderr}")
        self.assertEqual(r.stderr.strip(), "")
        self.assertEqual(r.stdout.strip(), "21600")


class ReExportIdentity(unittest.TestCase):
    def test_every_moved_name_is_reexported_with_object_identity(self):
        for name in MOVED_NAMES:
            with self.subTest(name=name):
                self.assertTrue(hasattr(sweep_jobs, name),
                                f"{name} missing from watchdog.sweep_jobs")
                self.assertTrue(hasattr(watchdog, name),
                                f"{name} not re-exported into watchdog namespace")
                self.assertIs(getattr(watchdog, name), getattr(sweep_jobs, name),
                              f"watchdog.{name} is not watchdog.sweep_jobs.{name}")

    def test_sweep_jobs_lives_in_its_own_module_file(self):
        self.assertTrue(sweep_jobs.__file__.endswith("watchdog/sweep_jobs.py"),
                        sweep_jobs.__file__)


class DefTimeDefaultsAndDelegate(unittest.TestCase):
    def test_cleanup_deftime_default_is_the_moved_max_age(self):
        params = inspect.signature(watchdog.cleanup_stale_exec_markers).parameters
        self.assertEqual(params["max_age_s"].default, watchdog.MAIN_EXEC_MARKER_MAX_AGE_S)


if __name__ == "__main__":
    unittest.main()
