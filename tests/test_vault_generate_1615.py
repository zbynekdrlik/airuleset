"""`airuleset.py secret generate --persist PATH`: a key nobody types and nobody sees (issue 1615)."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from filedrop import vault  # noqa: E402

KEYS = "." + "secrets"


class TestGenerate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.key = self.home / KEYS / "hall-key"

    def run_it(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "airuleset.py"), "secret", "generate", *args],
                              capture_output=True, text=True, timeout=60, env={**os.environ, "HOME": str(self.home)})

    def test_it_makes_the_file_and_shows_only_the_hash(self):
        r = self.run_it("--persist", "~/%s/hall-key" % KEYS)
        self.assertEqual(r.returncode, 0, r.stderr)
        value = self.key.read_text(encoding="utf-8")
        self.assertRegex(value, r"\A[0-9a-f]{64}\n\Z")
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(value.strip(), r.stdout + r.stderr)
        self.assertIn(hashlib.sha256(value.strip().encode()).hexdigest(), r.stdout)

    def test_two_keys_differ(self):
        for name in ("a", "b"):
            self.assertEqual(self.run_it("--persist", "~/%s/%s" % (KEYS, name)).returncode, 0)
        self.assertNotEqual((self.home / KEYS / "a").read_text(), (self.home / KEYS / "b").read_text())

    def test_a_key_that_is_there_stays(self):
        self.key.parent.mkdir()
        self.key.write_text("in use\n")
        r = self.run_it("--persist", str(self.key))
        self.assertEqual(r.returncode, 1)
        self.assertIn("exists", r.stderr)
        self.assertEqual(self.key.read_text(), "in use\n")

    def test_without_a_place_it_makes_nothing(self):
        for args in ((), ("HALL_KEY",), ("--persist", "~/%s/k" % KEYS, "extra")):
            with self.subTest(args=args):
                r = self.run_it(*args)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertFalse((self.home / KEYS).exists())

    def test_a_place_outside_the_key_folder_is_refused(self):
        mode = self.home.stat().st_mode
        r = self.run_it("--persist", str(self.home / "top-item"))
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.home / "top-item").exists())
        self.assertEqual(self.home.stat().st_mode, mode)

    def test_the_key_folder_itself_is_no_place(self):
        for there in (False, True):
            with self.subTest(there=there):
                if there:
                    self.key.parent.mkdir()
                mode = self.home.stat().st_mode
                self.assertEqual(self.run_it("--persist", "~/" + KEYS).returncode, 2)
                self.assertEqual((self.home / KEYS).exists(), there)
                self.assertEqual(self.home.stat().st_mode, mode)

    def test_a_failed_write_is_one_kind_of_error(self):
        self.key.parent.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}), \
                mock.patch("filedrop.vault._durable_bytes", side_effect=OSError(28, "No space left on device")), \
                mock.patch("pathlib.Path.unlink", side_effect=PermissionError(13, "no")):
            with self.assertRaises(vault.SecretError):
                vault.persist_durable(self.key, b"value")

    def test_a_failed_write_leaves_no_empty_key(self):
        self.key.parent.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}), \
                mock.patch("filedrop.vault._durable_bytes", side_effect=OSError(28, "No space left on device")):
            with self.assertRaisesRegex(vault.SecretError, "No space left"):
                vault.persist_durable(self.key, b"value")
        self.assertFalse(self.key.exists())

    def test_a_place_in_a_repository_is_refused(self):
        subprocess.run(["git", "init", "-q", str(self.home / "repo")], check=True, timeout=30,
                       env={**os.environ, "HOME": str(self.home)})
        r = self.run_it("--persist", str(self.home / "repo" / "key"))
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.home / "repo" / "key").exists())

    def test_the_guard_lets_a_session_call_it_and_nothing_beside_it(self):
        def verdict(command):
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/tmp"})
            return subprocess.run(["bash", str(ROOT / "hooks" / "block-vault-store-read.sh")], input=payload,
                                  capture_output=True, text=True, timeout=60,
                                  env={**os.environ, "HOME": str(self.home)}).returncode
        call = "python3 ~/devel/airuleset/airuleset.py secret generate --persist ~/%s/hall-key" % KEYS
        self.assertEqual(verdict(call), 0)
        self.assertEqual(verdict(call + " && cat ~/%s/hall-key" % KEYS), 2)

    def test_the_guide_names_it(self):
        guide = (ROOT / "skills/receive-files-credentials/DEEP.md").read_text(encoding="utf-8")
        self.assertTrue(re.search(r"secret generate --persist", guide))


if __name__ == "__main__":
    unittest.main()
