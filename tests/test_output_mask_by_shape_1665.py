"""#1665: a credential in the output of a command is masked by its SHAPE too.

`hooks/redact-vault-output.sh` knew only the values this machine keeps in its
own key folders. The key of a daily job stood in the text of a start script on
ANOTHER machine; a look at that script over ssh printed it into the record of
the session (28.12.2026, #1656). These tests drive the hook the way Claude Code
does, with an EMPTY store, so nothing here can pass by the known-value road.

Every value is made up and put together at run time: a literal `NAME=value`
would stop the staging gate, which reads with the same patterns.
"""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from gates import secrets, credshape

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / "hooks" / "redact-vault-output.sh"
MARK = "<<REDACTED>>"
VALUE = "q7Zk" + "M4t9Xw2bLr8" * 4                 # 48 characters, like the real one
HEX40 = "4f0c9ab1d27e" * 3 + "4f0c"
NAME = "SNAPSHOT_" + "SECRET"


class Hook(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.home = Path(self._td.name) / "home"
        self.home.mkdir()

    def tearDown(self):
        self._td.cleanup()

    def run_hook(self, response, tool="Bash", command="x", keys=None):
        for name, value in (keys or {}).items():
            folder = self.home / ("." + "secrets")
            folder.mkdir(mode=0o700, exist_ok=True)
            (folder / name).write_text(value)
        payload = json.dumps({"hook_event_name": "PostToolUse", "tool_name": tool,
                              "tool_input": {"command": command}, "tool_response": response})
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home)}
        r = subprocess.run(["/bin/bash", str(HOOK)], input=payload, capture_output=True,
                           text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def shown(self, text, **kw):
        """What Claude sees of `text` printed by a command."""
        got = self.run_hook({"stdout": text, "stderr": "", "interrupted": False}, **kw)
        return text if got is None else got["updatedToolOutput"]["stdout"]


class Masked(Hook):
    def test_the_start_script_of_another_machine(self):
        text = "#!/bin/bash\nexport %s='%s'\npython3 job.py\n" % (NAME, VALUE)
        self.assertEqual(self.shown(text),
                         "#!/bin/bash\nexport %s='%s'\npython3 job.py\n" % (NAME, MARK))

    def test_the_same_inside_the_json_of_a_remote_tool(self):
        inner = json.dumps({"stdout": "export %s=%s\nnext line\n" % (NAME, VALUE), "code": 0})
        got = self.run_hook([{"type": "text", "text": inner}], tool="mcp__fleet__Shell")
        text = got["updatedToolOutput"][0]["text"]
        self.assertNotIn(VALUE, text)
        self.assertEqual(json.loads(text)["stdout"], "export %s=%s\nnext line\n" % (NAME, MARK))

    def test_a_json_value_inside_json(self):
        inner = json.dumps({"stdout": json.dumps({"api_key": VALUE, "site": "snv"})})
        got = self.run_hook([{"type": "text", "text": inner}], tool="mcp__fleet__Shell")
        text = got["updatedToolOutput"][0]["text"]
        self.assertEqual(json.loads(json.loads(text)["stdout"]), {"api_key": MARK, "site": "snv"})

    def test_a_header_named_like_a_secret(self):
        self.assertEqual(self.shown("> X-Snapshot-%s: %s\n" % ("Secret", VALUE)),
                         "> X-Snapshot-%s: %s\n" % ("Secret", MARK))

    def test_known_formats_need_no_name(self):
        """Each one through the whole hook on a box without keys, so the cheap
        look of its shell half is never narrower than the patterns."""
        x = "aB3d5F7h"
        for made in (
                "ghp_" + x * 5, "gho_" + x * 5, "ghs_" + x * 5, "github_" + "pat_" + x * 5,
                "glpat-" + x * 3, "sk-ant-" + "api03-" + x * 5, "sk-proj-" + x * 5,
                "sk-or-" + "v1-" + "0a1b2c3d" * 8, "sk-" + x * 5, "sk_live_" + x * 4,
                "pk_" + "12345678_" + "A1B2C3D4" * 4, "AKIA" + "ABCDEFGH23456789",
                "AIza" + (x * 5)[:35], "npm_" + (x * 5)[:36], "xoxb-" + x * 3, "cfat_" + x * 6,
                "123456789" + ":" + (x * 5)[:35], "eyJ" + x * 2 + ".eyJ" + x * 2 + "." + x * 4,
                "M" + x * 3 + "." + "aB3d5F" + "." + x * 4):
            with self.subTest(made[:7]):
                self.assertEqual(self.shown("found %s here\n" % made), "found %s here\n" % MARK)
        for made in ("discord.com/api/" + "webhooks/123456789/" + x * 8,
                     "hooks.slack.com/" + "services/T012AB/B034CD/" + x * 3):
            with self.subTest(made[:7]):
                self.assertEqual(self.shown("POST https://%s\n" % made), "POST https://%s\n" % MARK)

    def test_every_name_of_the_patterns(self):
        for before, after in (
                ("CAMERA_%s=" % "PASS", ""), ("db_%s: " % "password", ""), ("%s=" % "passphrase", ""),
                ("API_%s=" % "KEY", ""), ('"client_%s": "' % "secret", '",'), ("'auth': '", "'"),
                ("Authorization: Bearer ", ""), ("> authorization: Basic ", ""), ("pat = '", "'"),
                ("postgres://app:", "@db.lan/app"), ("sshpass -p '", "' ssh box")):
            with self.subTest(before):
                self.assertEqual(self.shown("%s%s%s\n" % (before, VALUE, after)),
                                 "%s%s%s\n" % (before, MARK, after))

    def test_several_on_one_line_and_stderr(self):
        a, b = VALUE, VALUE[::-1]
        got = self.run_hook({"stdout": "", "interrupted": False,
                             "stderr": "A_%s=%s B_%s=%s end" % ("TOKEN", a, "TOKEN", b)})
        self.assertEqual(got["updatedToolOutput"]["stderr"],
                         "A_%s=%s B_%s=%s end" % ("TOKEN", MARK, "TOKEN", MARK))

    def test_the_body_of_a_private_key(self):
        body = "\n".join(["b3BlbnNzaC1rZXktdjEA" * 3] * 4)
        text = "-----BEGIN OPENSSH %s-----\n%s\n-----END OPENSSH %s-----\nafter\n" % (
            "PRIVATE KEY", body, "PRIVATE KEY")
        shown = self.shown(text)
        self.assertNotIn("b3BlbnNzaC1r", shown)
        self.assertIn("BEGIN OPENSSH", shown)
        self.assertTrue(shown.endswith("\nafter\n"))

    def test_a_private_key_cut_by_head(self):
        text = "-----BEGIN %s-----\n%s\nother text stays\n" % ("PRIVATE KEY", "MIIEvQIBADANBgkq" * 4)
        shown = self.shown(text)
        self.assertNotIn("MIIEvQ", shown)
        self.assertIn("other text stays", shown)

    def test_the_message_says_what_to_do(self):
        got = self.run_hook({"stdout": "%s=%s\n" % (NAME, VALUE), "stderr": ""})
        self.assertIn("secret exec", got["additionalContext"])
        self.assertIn("airuleset:secret-ok", got["additionalContext"])
        self.assertNotIn(VALUE, json.dumps(got))


class StaysReadable(Hook):
    def same(self, text, **kw):
        self.assertEqual(self.shown(text, **kw), text)

    def test_hashes_paths_names_and_prose(self):
        self.same("commit %s\nsha256 %s\n" % (HEX40, HEX40 + HEX40[:24]))
        self.same("%s=$OTHER_NAME\n%s=/home/app/keys/job-1\n" % (NAME, NAME))
        self.same('{"token": "/run/app/job-7/token"}\n')
        self.same("the token count is 48213 and the secret of it is patience\n")
        self.same('"%s": "Zadajte heslo 2 razy, prosím"\n' % "password")

    def test_what_is_masked_already(self):
        self.same("  - Token: gho_************************************\n")
        self.same("%s=%s\n" % (NAME, MARK))
        self.same("%s=<hidden>\n" % NAME)

    def test_a_file_read_for_editing(self):
        text = "%s = '%s'\n" % (NAME.lower(), VALUE)
        for tool in ("Read", "Grep", "Edit"):
            self.assertIsNone(self.run_hook({"file": {"content": text}}, tool=tool))

    def test_the_marker_shows_a_harmless_text(self):
        text = "%s=%s\n" % (NAME, VALUE)
        self.same(text, command="cat fixture.env  # airuleset:secret-ok made-up value of a test")
        self.assertNotIn(VALUE, self.shown(text, command="echo 'airuleset:secret-ok x y'"))

    def test_the_marker_never_uncovers_a_value_of_this_machine(self):
        shown = self.shown("%s=%s\n" % (NAME, VALUE), keys={"job": VALUE},
                           command="cat x  # airuleset:secret-ok made-up value of a test")
        self.assertNotIn(VALUE, shown)


class Cost(Hook):
    def timed(self, text):
        start = time.monotonic()
        shown = self.shown(text)
        return shown, time.monotonic() - start

    def test_a_big_output_and_one_long_line(self):
        line = "%s=%s " % (NAME, VALUE)
        shown, took = self.timed(("a line of an ordinary log, token count 5\n" * 25000) + line)
        self.assertNotIn(VALUE, shown)
        self.assertLess(took, 5)
        for filler in ("eyJhbGciOi" * 100000, "a_" * 500000, '"key": "' * 120000, "x.y-z" * 200000):
            with self.subTest(filler[:8]):
                _, took = self.timed(filler + "\n" + line)
                self.assertLess(took, 5)

    def test_python_starts_only_for_a_hint(self):
        """An output without a name or a format never reaches the Python half."""
        copy = Path(self._td.name) / "hooks"
        copy.mkdir()
        (copy / HOOK.name).write_text(HOOK.read_text())
        (copy / "vault_output_redact.py").write_text("import sys\nsys.exit('python was started')\n")

        def rc(text):
            payload = json.dumps({"tool_name": "Bash", "tool_input": {},
                                  "tool_response": {"stdout": text}})
            return subprocess.run(["/bin/bash", str(copy / HOOK.name)], input=payload, text=True,
                                  capture_output=True, env={"PATH": os.environ["PATH"],
                                                            "HOME": str(self.home)}).returncode
        self.assertEqual(rc("total 12\ndrwxr-xr-x 2 app app\n"), 0)
        self.assertEqual(rc("%s=%s\n" % (NAME, VALUE)), 1)


class OneListOfPatterns(unittest.TestCase):
    def test_the_hit_has_its_place(self):
        line = "a %s=%s b" % (NAME, VALUE)
        hits = list(credshape.find_values(line))
        self.assertTrue(hits)
        self.assertTrue(all(line[h.start:h.end] == VALUE for h in hits), hits)

    def test_the_staging_gate_reads_the_same(self):
        for line in ("%s=%s" % (NAME, VALUE), "x = 1", "pk_" + "12345678_" + "A1B2C3D4" * 4):
            self.assertEqual(secrets.scan_line(line) is not None,
                             any(True for _ in credshape.find_values(line)), line)

    def test_a_value_masked_with_stars_is_no_value(self):
        self.assertIsNone(secrets.scan_line("  - Token: gho_" + "*" * 36))

    def test_the_staging_gate_does_not_quote_the_value(self):
        """It printed the first 100 characters of the line: the value itself."""
        with tempfile.TemporaryDirectory() as td:
            def git(*args):
                subprocess.run(["git", "-C", td, *args], check=True, capture_output=True)
            git("init", "-q")
            (Path(td) / "job.sh").write_text("export %s='%s'\n" % (NAME, VALUE))
            r = subprocess.run(["python3", "-P", "-m", "gates.secrets"], cwd=td, text=True,
                               input=json.dumps({"tool_name": "Bash",
                                                 "tool_input": {"command": "git add job.sh"}}),
                               capture_output=True, env=dict(os.environ, PYTHONPATH=str(REPO)))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(NAME, r.stdout + r.stderr)
        self.assertNotIn(VALUE, r.stdout + r.stderr)
        self.assertNotIn(VALUE.lower(), r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
