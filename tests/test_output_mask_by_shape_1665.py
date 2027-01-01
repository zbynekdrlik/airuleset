"""#1665: a credential in the output of a command is masked by its SHAPE too.

`hooks/redact-vault-output.sh` knew only the values this machine keeps in its
own key folders. The key of a daily job stood in the text of a start script on
ANOTHER machine; a look at that script over ssh printed it into the record of
the session (28.12.2026, #1656). These tests drive the hook the way Claude Code
does, with an EMPTY store, so nothing here can pass by the known-value road.

The lines that must be hidden or stay are in `fixtures/mask_by_shape_1665/`.
Every value is made up and put together at run time: a literal `NAME=value`
would stop the staging gate, which reads with the same formats. The `@@` in some
lines is for that gate too; it is taken out.
"""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from gates import credshape, secrets

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / "hooks" / "redact-vault-output.sh"
CASES = Path(__file__).resolve().parent / "fixtures" / "mask_by_shape_1665"
MARK = "<<REDACTED>>"
VALUE = "q7Zk" + "M4t9Xw2bLr8" * 2
SHORT = "Xk9mQ2" + "vLp8zR"
HEX40 = "4f0c9ab1d27e" * 3 + "4f0c"
NAME = "SNAPSHOT_" + "SECRET"
SHOW = "  # airuleset:show-ok made-up value of a test"


def cases(name):
    for line in (CASES / name).read_text(encoding="utf-8").splitlines():
        for sign, text in (("@V@", VALUE), ("@S@", SHORT), ("@H@", HEX40), ("@N@", "\n"), ("@E@", "\x1b[32m"),
                           ("@B@", "dXNlcjpwYXNz" + "d29yZA=="), ("@@", "")):
            line = line.replace(sign, text)
        yield line


def in_json(text, depth):
    for _ in range(depth):
        text = json.dumps({"stdout": text, "exit_code": 0})
    return text


class Lines(unittest.TestCase):
    """The recognition itself, plain and inside the JSON of a remote tool."""

    def test_hidden(self):
        for line in cases("hidden.txt"):
            for depth in (0, 1, 2):
                with self.subTest(line, depth=depth):
                    shown, hits = credshape.hide(in_json(line, depth))
                    self.assertGreater(hits, 0)
                    for piece in (VALUE[:9], VALUE[-9:], SHORT[:6], SHORT[-6:], "dXNlcj"):
                        self.assertNotIn(piece, shown)
                    for _ in range(depth):
                        shown = json.loads(shown)["stdout"]

    def test_shown(self):
        for line in cases("shown.txt"):
            with self.subTest(line):
                self.assertEqual(credshape.hide(line), (line, 0))

    def test_known_formats_need_no_name(self):
        x = "aB3d5F7h"
        for made in (
                "ghp_" + x * 5, "gho_" + x * 5, "ghs_" + x * 5, "github_" + "pat_" + x * 5,
                "glpat-" + x * 3, "sk-ant-" + "api03-" + x * 5, "sk-ant-" + "oat01-" + x * 5, "sk-proj-" + "a_" + x * 5,
                "sk-or-" + "v1-" + "0a1b2c3d" * 8, "sk-" + x * 5, "sk_live_" + x * 4,
                "pk_" + "12345678_" + "A1B2C3D4" * 4, "AKIA" + "ABCDEFGH23456789", "GOCSPX-" + x * 4,
                "AIza" + (x * 5)[:35], "npm_" + (x * 5)[:36], "xoxb-" + x * 3, "cfat_" + x * 6, "cfut_" + x * 6,
                "tskey-" + "auth-" + x * 3, "hf_" + x * 4,
                "123456789" + ":" + (x * 5)[:35], "eyJ" + x * 2 + ".eyJ" + x * 2 + "." + x * 4,
                "M" + x * 3 + "." + "aB3d5F" + "." + x * 4):
            for before in ("found ", "one line\n", "\x1b[32m"):
                for depth in (0, 1):
                    with self.subTest(made[:7], before=before, depth=depth):
                        shown = credshape.hide(in_json("%s%s here" % (before, made), depth))[0]
                        self.assertEqual(shown, in_json("%s%s here" % (before, MARK), depth))
        for made in ("discord.com/api/" + "webhooks/123456789/" + x * 8,
                     "hooks.slack.com/" + "services/T012AB/B034CD/" + x * 3):
            with self.subTest(made[:7]):
                self.assertEqual(credshape.hide("POST https://%s\n" % made)[0], "POST https://%s\n" % MARK)

    def test_a_private_key(self):
        run, last = "MIIEvQIBADANBgkqhkiG9w0B" * 2, "Ab3dE5=="
        whole = "-----BEGIN {0}-----\n{1}\n{1}\n{1}\n{2}\n-----END {0}-----\nafter\n".format("PRIVATE KEY", run, last)
        lines = whole.split("\n")
        for name, text in {
                "whole": whole, "head": "\n".join(lines[:3]), "its first line": "\n".join(lines[:2]),
                "tail": "\n".join(lines[3:]), "cat -n": "\n".join("%6d\t%s" % p for p in enumerate(lines[:4])),
                "grep -n": "\n".join("%d-%s" % p for p in enumerate(lines[:3])),
                "diff": "\n".join("> " + line for line in lines[:3]),
                "indented": "\n".join("    " + line for line in lines),
                "encrypted": whole.replace("-----\n", "-----\nProc-Type: 4,ENCRYPTED\n\n", 1),
                "pgp": whole.replace("PRIVATE KEY", "PGP PRIVATE KEY BLOCK")}.items():
            for depth in (0, 1):
                with self.subTest(name, depth=depth):
                    shown = credshape.hide(in_json(text, depth))[0]
                    self.assertNotIn(run[:12], shown)
                    self.assertNotIn(last, shown)
                    self.assertEqual("after" in text, "after" in shown)

    def test_a_source_that_speaks_of_keys_stays(self):
        source = '_START = b"-----BEGIN %s-----"\n' % "PRIVATE KEY" + "".join(
            "def f%d():\n    return %d\n" % (i, i) for i in range(50)) + '_END = b"-----END CERTIFICATE-----"\n'
        self.assertEqual(credshape.hide(source), (source, 0))

    def test_time_grows_with_the_length_only(self):
        """One long line of each piece that makes some pattern start again and again."""
        line = "%s=%s " % (NAME, VALUE)
        for filler in ("eyJhbGciOi", "a_", '"key": "', "x.y-z", "token=a.b2,", "token='", "AKIA" + "ABCDEFGH23456789_",
                       "token=a1(", "\\", "pass" + " " * 30, "name: token ", "-----BEGIN PRIVATE " + "KEY-----\n"):
            with self.subTest(filler[:12]):
                start = time.monotonic()
                shown = credshape.hide(filler * (200_000 // len(filler)) + "\n" + line)[0]
                self.assertLess(time.monotonic() - start, 4)
                self.assertNotIn(VALUE, shown)


class Hook(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.home = Path(self._td.name) / "home"
        self.home.mkdir()

    def tearDown(self):
        self._td.cleanup()

    def run_hook(self, response, tool="Bash", given=None, keys=None, rc=0):
        for name, value in (keys or {}).items():
            folder = self.home / ("." + "secrets")
            folder.mkdir(mode=0o700, exist_ok=True)
            (folder / name).write_text(value)
        payload = json.dumps({"hook_event_name": "PostToolUse", "permission_mode": "bypassPermissions",
                              "tool_name": tool, "tool_input": {"command": "x"} if given is None else given,
                              "tool_response": response})
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home)}
        r = subprocess.run(["/bin/bash", str(HOOK)], input=payload, capture_output=True,
                           text=True, env=env)
        self.assertEqual(r.returncode, rc, r.stderr)
        self.assertNotIn(VALUE, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def shown(self, text, **kw):
        """What Claude sees of `text` printed by a command."""
        got = self.run_hook({"stdout": text, "stderr": "", "interrupted": False}, **kw)
        return text if got is None else got["updatedToolOutput"]["stdout"]

    TEXT = "%s=%s\n" % (NAME, VALUE)

    def test_the_start_script_of_another_machine(self):
        text = "#!/bin/bash\nexport %s='%s'\npython3 job.py\n"
        self.assertEqual(self.shown(text % (NAME, VALUE)), text % (NAME, MARK))

    def test_stderr_and_several_on_one_line(self):
        text = "A_%s=%s B_%s=%s end"
        got = self.run_hook({"stdout": "", "stderr": text % ("TOKEN", VALUE, "TOKEN", VALUE[::-1])})
        self.assertEqual(got["updatedToolOutput"]["stderr"], text % ("TOKEN", MARK, "TOKEN", MARK))

    def test_every_remote_tool_and_a_field_named_like_a_secret(self):
        got = self.run_hook({"content": [{"type": "text", "text": self.TEXT}],
                             "structuredContent": {"api_token": VALUE, "site": "snv", "nextPageToken": VALUE}},
                            tool="mcp__other__read", given={"id": 7})
        self.assertEqual(got["updatedToolOutput"], {
            "content": [{"type": "text", "text": "%s=%s\n" % (NAME, MARK)}],
            "structuredContent": {"api_token": MARK, "site": "snv", "nextPageToken": VALUE}})
        self.assertNotIn("show-ok", got["additionalContext"])      # it has no command to run again

    def test_a_picture_is_left_alone(self):
        picture = ("AKIA" + "ABCDEFGH23456789" + "abcd") * 400
        self.assertIsNone(self.run_hook([{"type": "image", "data": picture}], tool="mcp__x__screenshot"))

    def test_a_file_read_for_editing_stays_a_saved_output_does_not(self):
        answer = {"type": "text", "file": {"content": self.TEXT}}
        for keys in (None, {"other": "another-value-%d" % 20261231}):
            for tool in ("Read", "Grep", "Edit"):
                for path in ("/home/app/devel/x/tasks/main.yml", "/home/app/job.env"):
                    self.assertIsNone(self.run_hook(answer, tool=tool, given={"file_path": path}, keys=keys))
            for path in ("/home/app/.claude/projects/x/s/tool-results/b1.txt", "/tmp/claude-1000/x/s/tasks/b1.output"):
                got = self.run_hook(answer, tool="Read", given={"file_path": path}, keys=keys)
                self.assertEqual(got["updatedToolOutput"]["file"]["content"], "%s=%s\n" % (NAME, MARK))

    def test_the_saved_whole_of_a_long_output_is_masked_too(self):
        folder = self.home / ".claude" / "projects" / "x" / "s" / "tool-results"
        folder.mkdir(parents=True)
        saved, text = folder / "b1.txt", "line\n" * 9000 + self.TEXT
        for command, keys, left in (("cat x", None, MARK), ("cat x" + SHOW, None, VALUE), ("cat x" + SHOW, {"job": VALUE}, None)):
            saved.write_text(text)
            got = self.run_hook({"stdout": text[:300], "stderr": "", "persistedOutputPath": str(saved)},
                                given={"command": command}, keys=keys)
            self.assertIsNone(got)             # nothing to hide in the part it shows
            if left:
                self.assertEqual(saved.read_text(), text.replace(VALUE, left))
            self.assertEqual(VALUE in saved.read_text(), left == VALUE)
        other = self.home / "notes.txt"        # a path of the output itself is no saved output
        other.write_text(text)
        self.run_hook({"stdout": "", "persistedOutputPath": str(other)})
        self.assertEqual(other.read_text(), text)

    def test_the_marker_at_the_end_shows_a_harmless_text(self):
        for given in ({"command": "cat fixture.env" + SHOW},
                      {"command": "cat 'a b'  # it's a fixture\ncat c" + SHOW},
                      {"machine": "m", "tool": "Shell", "arguments": {"command": "cat x" + SHOW}}):
            tool = "mcp__fleet__Call" if "machine" in given else "Bash"
            self.assertEqual(self.shown(self.TEXT, tool=tool, given=given), self.TEXT)
        self.shown(self.TEXT, given={"command": "cat x%s of %s" % (SHOW, self.TEXT.strip())})
        log = (self.home / "devel" / "airuleset" / "audits" / "secret-scan-bypasses.log").read_text()
        self.assertEqual(log.count("output: made-up value of a test"), 4)
        self.assertNotIn(VALUE, log)

    def test_words_of_the_marker_elsewhere_do_not(self):
        for command in ("echo '%s'" % SHOW, "cat x%s\ncat y" % SHOW, "cat > d <<X\n%s\nX\nssh box cat start.sh" % SHOW,
                        "cat a#airuleset:show-ok b", "grep \\# airuleset:show-ok docs", "cat x  # airuleset:show-ok",
                        "echo \"don't\"; echo '# airuleset:show-ok x'; cat x",
                        "cat x  # airuleset:secret-ok the marker of the staging gate"):
            with self.subTest(command):
                self.assertNotIn(VALUE, self.shown(self.TEXT, given={"command": command}))

    def test_a_value_of_this_machine_is_never_uncovered(self):
        self.assertNotIn(VALUE, self.shown(self.TEXT, keys={"job": VALUE}, given={"command": "cat x" + SHOW}))

    def test_an_error_in_this_pass_keeps_the_work_of_the_first(self):
        broken = {"command": "cat x" + SHOW}
        got = self.run_hook({"stdout": VALUE + "\n" + "B_" + self.TEXT.replace(VALUE, VALUE[::-1])},
                            tool="Bash", given=[broken], keys={"job": VALUE})
        self.assertNotIn(VALUE, json.dumps(got["updatedToolOutput"]))

    def test_the_message_says_what_to_do(self):
        got = self.run_hook({"stdout": self.TEXT, "stderr": ""})
        for words in ("secret exec", "airuleset:show-ok", "never write that mark into a file"):
            self.assertIn(words, got["additionalContext"])
        self.assertNotIn(VALUE, json.dumps(got))

    def test_other_tools_start_no_python_on_a_box_without_keys(self):
        copy = Path(self._td.name) / "hooks"
        copy.mkdir()
        (copy / HOOK.name).write_text(HOOK.read_text())
        (copy / "vault_output_redact.py").write_text("import sys\nsys.exit('python was started')\n")

        def rc(tool, **given):
            payload = json.dumps({"tool_name": tool, "tool_input": given, "tool_response": {"stdout": self.TEXT}})
            return subprocess.run(["/bin/bash", str(copy / HOOK.name)], input=payload, text=True, capture_output=True,
                                  env={"PATH": os.environ["PATH"], "HOME": str(self.home)}).returncode
        self.assertEqual([rc("Read", file_path="/home/app/x.py"), rc("Edit"), rc("Bash"), rc("mcp__x__y")],
                         [0, 0, 1, 1])


HARNESS = """
import { spawnSync } from 'node:child_process'
const { register } = await import(process.argv[1])
const { e, ran, broken } = JSON.parse(process.argv[2])
let calls = 0, hook
register((event, h) => { hook = h })
const $ = { process: { run: async (argv, { stdin }) => {
  calls += 1
  if (broken) throw new Error('timeout')
  const r = spawnSync(argv[0], argv.slice(1), { input: stdin, encoding: 'utf-8' })
  return { exitCode: r.status, stdout: r.stdout }
} } }
console.log(JSON.stringify({ got: await hook($, e, async () => ran), calls }))
"""


class AFailedCall(unittest.TestCase):
    """No settings hook may change the output of a failed call; `mods/mask-failed` does."""

    def run_mod(self, ran, broken=False, **e):
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td) / "devel" / "airuleset"      # not the repo itself: the log of the marker goes there
            tree.mkdir(parents=True)
            (tree / "hooks").symlink_to(REPO / "hooks")
            r = subprocess.run(
                ["node", "--input-type=module", "-e", HARNESS, (REPO / "mods/mask-failed/hooks/register.js").as_uri(),
                 json.dumps({"e": {"tool": "Bash", "tool_use_id": "t1", **e}, "ran": ran, "broken": broken})],
                capture_output=True, text=True, timeout=60, check=True, env={"PATH": os.environ["PATH"], "HOME": td})
        return json.loads(r.stdout)

    TEXT = "Exit code 3\n%s=%s" % (NAME, VALUE)

    def test_its_output_is_masked(self):
        ran = {"ref": 1, "isError": True, "text": self.TEXT, "result": self.TEXT}
        for e in ({"command": "ssh box cat x"}, {"tool": "mcp__fleet__Call", "arguments": {"command": "type x"}}):
            got = self.run_mod(ran, **e)["got"]
            self.assertEqual(list(got), ["deny"])
            self.assertTrue(got["deny"].startswith("Exit code 3\n%s=%s\n\n" % (NAME, MARK)), got)
            self.assertNotIn(VALUE, got["deny"])

    def test_every_other_call_passes_as_it_is(self):
        failed = {"ref": 1, "isError": True, "text": "Exit code 1\nno such file", "result": "x"}
        wished = {"ref": 1, "isError": True, "text": self.TEXT, "result": "x"}
        for ran, calls, e in (({"ref": 1, "text": self.TEXT, "result": "x"}, 0, {"command": "x"}),
                              ({"deny": self.TEXT}, 0, {"command": "x"}), (failed, 1, {"command": "x"}),
                              (wished, 1, {"command": "x" + SHOW}), (wished, 1, {"broken": True, "command": "x"})):
            self.assertEqual(self.run_mod(ran, **e), {"got": ran, "calls": calls})

    def test_it_is_installed(self):
        import cli_mods
        self.assertIn("mask-failed", cli_mods.MODS)


class TheStagingGate(unittest.TestCase):
    def test_reads_the_same_formats(self):
        for line in ("%s=%s" % (NAME, VALUE), "pk_" + "12345678_" + "A1B2C3D4" * 4, "db_%s: %s" % ("password", VALUE)):
            self.assertIsNotNone(secrets.scan_line(line), line)
        self.assertIsNone(secrets.scan_line("x = 1"))

    def test_a_format_counts_in_the_middle_of_a_word(self):
        x = "aB3d5F7h"
        jwt = "eyJ" + x * 2 + ".eyJ" + x * 2 + "." + x * 4
        for made in ("d=Bearer%20" + jwt, "token_" + jwt, "\\u0027sk-" + x * 4, "\x1b[32mAKIA" + "ABCDEFGH23456789"):
            self.assertIsNotNone(secrets.scan_line(made), made)

    def test_stars(self):
        self.assertIsNone(secrets.scan_line('{"%s": "ghs_1%s"}' % ("token", "*" * 12)))
        self.assertIsNotNone(secrets.scan_line("%s = 'real***pass1Q'" % "password"))

    def test_does_not_quote_the_value(self):
        """It printed the first 100 characters of the line: the value itself."""
        for line in ("export %s='%s'" % (NAME, VALUE), '%s = "%s\\n%s"' % ("password", SHORT, VALUE),
                     "%s=%s$%s" % (NAME, VALUE, SHORT)):
            with self.subTest(line), tempfile.TemporaryDirectory() as td:
                subprocess.run(["git", "-C", td, "init", "-q"], check=True, capture_output=True)
                (Path(td) / "job.sh").write_text(line + "\n")
                r = subprocess.run(["python3", "-P", "-m", "gates.secrets"], cwd=td, text=True,
                                   input=json.dumps({"tool_name": "Bash",
                                                     "tool_input": {"command": "git add job.sh"}}),
                                   capture_output=True, env=dict(os.environ, PYTHONPATH=str(REPO)))
                said = r.stdout + r.stderr
                self.assertEqual(r.returncode, 2, said)
                self.assertIn(line[:8], said)
                self.assertNotIn(VALUE[:9], said)
                self.assertNotIn(SHORT, said)


if __name__ == "__main__":
    unittest.main()
