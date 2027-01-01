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
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from gates import audit, credshape, secrets

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / "hooks" / "redact-vault-output.sh"
CASES = Path(__file__).resolve().parent / "fixtures" / "mask_by_shape_1665"
MARK = "<<REDACTED>>"
VALUE = "q7Zk" + "M4t9Xw2bLr8" * 2
SHORT = "Xk9mQ2" + "vLp8zR"
HEX40 = "4f0c9ab1d27e" * 3 + "4f0c"
UUID = "-".join(("2f1a" + "5c77", "9b1e", "4c55", "a1d3", "7c9e" + "0f2b4d61"))
BASIC = "dXNlcjpwYXNz" + "d29yZA=="
NAME = "SNAPSHOT_" + "SECRET"
SHOW = "  # airuleset:show-ok made-up value of a test"


def cases(name):
    for line in (CASES / name).read_text(encoding="utf-8").splitlines():
        for sign, text in (("@V@", VALUE), ("@S@", SHORT), ("@H@", HEX40), ("@N@", "\n"), ("@E@", "\x1b[32m"),
                           ("@K@", "\x1b[K"), ("@U@", UUID), ("@T@", "\t"), ("@R@", "\r"),
                           ("@B@", BASIC), ("@@", "")):
            line = line.replace(sign, text)
        yield line


def in_json(text, depth):
    for _ in range(depth):
        text = json.dumps({"stdout": text, "exit_code": 0})
    return text


class Lines(unittest.TestCase):
    """The recognition itself, plain and inside the JSON of a remote tool."""

    def test_hidden(self):
        """The value goes, all of it, and nothing beside it. `@[ … @]` in a case is the whole value."""
        for case in cases("hidden.txt"):
            line = case.replace("@[", "").replace("@]", "")
            want = re.sub(r"(?s)@\[.*?@\]", MARK, case)
            for value in (VALUE, SHORT, UUID, HEX40, BASIC):
                want = want.replace(value, MARK)
            for depth in (0, 1, 2):
                with self.subTest(line, depth=depth):
                    self.assertNotEqual(line, want)
                    self.assertEqual(credshape.hide(in_json(line, depth))[0], in_json(want, depth))

    def test_shown(self):
        for line in cases("shown.txt"):
            with self.subTest(line):
                self.assertEqual(credshape.hide(line), (line, 0))

    def test_a_value_with_signs_that_json_escapes(self):
        """Go writes `&` as `\\u0026`, PHP a slash as `\\/`; a quote in a password is one of its signs."""
        def go(text):
            return json.dumps(text).replace("&", "\\u0026").replace("<", "\\u003c")

        def php(text):
            return json.dumps(text).replace("/", "\\/")
        for value in ("Ab1cd&Ef2gh9", "Xk9<mQ2vLp8", "aB3+x9Q/zz81kL0mPpQ7rT2vW4yA=", 'Ab1"cdEf2gh9Kq', "Ab1cdEf2g'h9\\Kq",
                      'x"9' + SHORT, "Ab1cdEf2gh9K'", "Ab1cdEf2gh9K&", "Ab1cdEf2gh9K/"):
            for dump in (json.dumps, go, php):
                for text in ({"Password": value}, {"client_secret": value}, {"Env": ["DB_PASSWORD='%s'" % value]}):
                    shown = dump(text)
                    for depth in range(3):
                        with self.subTest(value, dump=dump.__name__, field=list(text), depth=depth):
                            got = credshape.hide(shown)[0]
                            for _ in range(depth):
                                got = json.loads(got)["out"]
                            got = json.loads(got)
                            if "'" not in value or "Env" not in text:          # a shell ends the text there
                                self.assertEqual(got, json.loads(json.dumps(text).replace(json.dumps(value)[1:-1], MARK)))
                        shown = json.dumps({"out": shown})

    def test_a_long_value_is_hidden_to_its_end(self):
        for text in ("TLS_KEY=%s y", "--token %s y", '"tls.key": "%s", "x": 1', "TLS_KEY='%s' y", 'TLS_KEY="%s'):
            self.assertEqual(credshape.hide(text % ("aB3d5F7h" * 545))[0], text % MARK)

    def test_a_quote_of_another_level_swallows_no_neighbour(self):
        text = '"access_token": "%s\\", \\"expires\\": 7, \\"scope\\": \\"all\\"}'
        self.assertEqual(credshape.hide(text % VALUE), (text % MARK, 1))

    def test_an_object_with_a_field_for_the_name(self):
        for obj in ({"name": "DB_PASSWORD", "value": SHORT}, {"Key": "apiToken", "Value": VALUE, "On": True}):
            names = credshape.field_names(obj)
            self.assertEqual([credshape.hide_field(names[k], v)[0] for k, v in obj.items() if isinstance(v, str)],
                             [obj.get("name", obj.get("Key")), MARK])
        self.assertEqual(credshape.field_names({"type": "text", "text": "x"}), {"type": "type", "text": "text"})
        self.assertEqual(credshape.hide_field("text", VALUE), (VALUE, 0))

    def test_a_long_line_of_names_costs_what_its_length_costs(self):
        """A copy of the line for each name in it made 4 MB take 30 s, and the hook has 10."""
        took = []
        for n in (16_000, 64_000):
            start = time.process_time()
            shown, hits = credshape.hide('{"token": "abc", "n": "\U0001f600"}, ' * n + "token=" + VALUE)
            took.append(time.process_time() - start)
            self.assertEqual((shown[-len(MARK):], hits), (MARK, 1))
        self.assertLess(took[1], 6 * took[0])            # four times as long

    def test_a_long_private_key(self):
        body = "\n".join(("aB3d5F7h" * 8)[i % 7:] + "x" * (i % 7) for i in range(50))
        banner = "-----%s RSA PRIVATE " + "KEY-----"
        text = "a\n%s\n%s\n%s\nb" % (banner % "BEGIN", "%s", banner % "END")
        self.assertEqual(credshape.hide(text % body), (text % MARK, 1))

    def test_known_formats_need_no_name(self):
        x = "aB3d5F7h"
        for made in (
                "ghp_" + x * 5, "gho_" + x * 5, "ghs_" + x * 5, "github_" + "pat_" + x * 5,
                "glpat-" + x * 3, "sk-ant-" + "api03-" + x * 5, "sk-ant-" + "oat01-" + x * 5, "sk-proj-" + "a_" + x * 5,
                "sk-or-" + "v1-" + "0a1b2c3d" * 8, "sk-" + x * 5, "sk_live_" + x * 4,
                "pk_" + "12345678_" + "A1B2C3D4" * 4, "AKIA" + "ABCDEFGH23456789", "GOCSPX-" + x * 4,
                "AIza" + (x * 5)[:35], "npm_" + (x * 5)[:36], "xoxb-" + x * 3, "cfat_" + x * 6, "cfut_" + x * 6,
                "tskey-" + "auth-" + x * 3, "hf_" + x * 4, "ASIA" + "ABCDEFGH23456789", "sk-svcacct-" + x * 4,
                "glpat-" + x * 3 + ".01.0y" + "1ab2cd3", "ghr_" + x * 5, "ghu_" + x * 5, "gldt-" + x * 3, "glcbt-" + x * 3,
                "shpca_" + "0a1b2c3d" * 4, "shppa_" + "0a1b2c3d" * 4, "shpss_" + "0a1b2c3d" * 4,
                "glrt-" + x * 3, "whsec_" + x * 4, "SG" + "." + x * 3 + "." + x * 4, "dckr_pat_" + x * 3, "pypi-" + x * 7,
                "hvs" + "." + x * 3, "gsk_" + x * 6, "xai-" + x * 6, "shpat_" + "0a1b2c3d" * 4, "ya29" + "." + x * 4,
                "AGE-SECRET-" + "KEY-1" + "A2B3C4D5" * 7, "eyJ" + x * 400 + ".eyJ" + x * 2 + "." + x * 4,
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
                       "token=a1(", "\\", "pass" + " " * 30, "name: token ", "-----BEGIN PRIVATE " + "KEY-----\n",
                       "-----BEGIN PRIVATE " + "KEY----- ", "-----END PRIVATE " + "KEY----- ", "\\\"", "| token | ",
                       "token_a_b_c_d_e_", "value: a1b2c3d4, "):
            with self.subTest(filler[:12]):
                start = time.process_time()        # not the clock: other work on the machine
                shown = credshape.hide(filler * (200_000 // len(filler)) + "\n" + line)[0]
                self.assertLess(time.process_time() - start, 4)
                self.assertNotIn(VALUE, shown)


class Hook(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.home = Path(self._td.name) / "home"
        self.home.mkdir()

    def tearDown(self):
        self._td.cleanup()

    def run_hook(self, response, tool="Bash", given=None, keys=None, rc=0, **more):
        for name, value in (keys or {}).items():
            folder = self.home / ("." + "secrets")
            folder.mkdir(mode=0o700, exist_ok=True)
            (folder / name).write_text(value)
        payload = json.dumps({"hook_event_name": "PostToolUse", "permission_mode": "bypassPermissions",
                              "tool_name": tool, "tool_input": {"command": "x"} if given is None else given,
                              "tool_response": response, **more})
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home)}
        r = subprocess.run(["/bin/bash", str(HOOK)], input=payload, capture_output=True,
                           text=True, env=env, timeout=30)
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

    def test_a_tool_of_a_machine_and_a_field_named_like_a_secret(self):
        answer = {"content": [{"type": "text", "text": self.TEXT}],
                  "structuredContent": {"api_token": VALUE, "site": "snv", "nextPageToken": VALUE, "token": [VALUE],
                                        "env": [{"name": "DB_PASSWORD", "value": SHORT}, {"name": "MODE", "value": VALUE}]}}
        for tool in ("mcp__fleet__Call", "mcp__win-songs-snv__FileRead"):
            got = self.run_hook(answer, tool=tool, given={"id": 7})
            self.assertEqual(got["updatedToolOutput"], {
                "content": [{"type": "text", "text": "%s=%s\n" % (NAME, MARK)}],
                "structuredContent": {"api_token": MARK, "site": "snv", "nextPageToken": VALUE, "token": [MARK],
                                      "env": [{"name": "DB_PASSWORD", "value": MARK}, {"name": "MODE", "value": VALUE}]}})

    def test_a_tool_that_hands_out_a_token_for_the_next_call_stays(self):
        """`preview_write` answers the token `execute_approved_write` asks for."""
        answer = {"approval": {"token": HEX40}, "upload_url": "https://up.example/x?token=" + VALUE}
        for keys in (None, {"other": "another-value-%d" % 20261231}):
            for tool in ("mcp__claude_ai_Odoo__preview_write", "mcp__fleetwood__x"):
                self.assertIsNone(self.run_hook(answer, tool=tool, given={}, keys=keys))

    def test_a_picture_is_left_alone(self):
        picture = ("AKIA" + "ABCDEFGH23456789" + "abcd") * 400
        self.assertIsNone(self.run_hook([{"type": "image", "data": picture}], tool="mcp__fleet__Screenshot"))

    def test_a_file_read_for_editing_stays_a_saved_output_does_not(self):
        answer = {"type": "text", "file": {"content": self.TEXT}}
        for keys in (None, {"other": "another-value-%d" % 20261231}):
            for tool in ("Read", "Grep", "Edit"):
                for path in ("/home/app/devel/x/tasks/main.yml", "/home/app/job.env"):
                    self.assertIsNone(self.run_hook(answer, tool=tool, given={"file_path": path}, keys=keys))
            for path in ("/home/app/.claude/projects/x/s/tool-results/b1.txt", "/tmp/claude-1000/x/s/tasks/b1.output"):
                for tool, given in (("Read", {"file_path": path}), ("Grep", {"path": path, "pattern": "x"}),
                                    ("Grep", {"path": os.path.dirname(path), "pattern": "x"})):
                    got = self.run_hook(answer, tool=tool, given=given, keys=keys)
                    self.assertEqual(got["updatedToolOutput"]["file"]["content"], "%s=%s\n" % (NAME, MARK))

    def saved(self, text, folder=".claude/projects/x/s/tool-results"):
        path = self.home / folder / "b1.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def becomes(self, path, text):
        """The file is masked by a process of its own, a moment after the answer."""
        end = time.monotonic() + 20
        while path.read_text() != text and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(path.read_text()[-200:], text[-200:])
        self.assertEqual(path.read_text(), text)

    def stays(self, path, text):
        time.sleep(1)
        self.assertEqual(path.read_text(), text)

    LONG = "line\n" * 9000 + TEXT

    def test_the_saved_whole_of_a_long_output_is_masked_too(self):
        masked = self.LONG.replace(VALUE, MARK)
        path = self.saved(self.LONG)
        self.assertIsNone(self.run_hook({"stdout": self.LONG[:300], "persistedOutputPath": str(path)}))
        self.becomes(path, masked)
        path = self.saved(self.LONG)
        self.run_hook({"content": [{"type": "text", "text": "Error: too long. Output has been saved to %s.\n" % path}]},
                      tool="mcp__fleet__Call", given={"machine": "m"})
        self.becomes(path, masked)
        self.assertEqual([p.name for p in path.parent.iterdir()], ["b1.txt"])

    def test_the_marker_shows_the_saved_output_as_well(self):
        path = self.saved(self.LONG + "\n" + SHORT)
        answer = {"stdout": "x", "persistedOutputPath": str(path)}
        self.run_hook(answer, given={"command": "cat x" + SHOW})
        self.stays(path, self.LONG + "\n" + SHORT)
        self.run_hook(answer, given={"command": "cat x" + SHOW}, keys={"job": SHORT})
        end = time.monotonic() + 20
        while SHORT in path.read_text() and time.monotonic() < end:
            time.sleep(0.05)
        self.assertNotIn(SHORT, path.read_text())
        self.assertIn(VALUE, path.read_text())

    def test_only_a_file_of_claude_code_itself_is_written_anew(self):
        for folder, tool in (("notes", "Bash"), ("devel/x/tool-results", "Bash"),
                             (".claude/projects/x/s/tool-results", "mcp__other__read")):
            with self.subTest(folder, tool=tool):
                path = self.saved(self.LONG, folder)
                self.run_hook({"stdout": "saved to %s" % path, "persistedOutputPath": str(path)}, tool=tool)
                self.stays(path, self.LONG)
        target = self.saved(self.LONG, "devel/y")
        link = self.home / ".claude/projects/x/s/tool-results/b2.txt"
        link.symlink_to(target)
        self.run_hook({"stdout": "", "persistedOutputPath": str(link)})
        self.stays(target, self.LONG)
        self.assertTrue(link.is_symlink())

    def test_a_strange_saved_path_costs_no_mask(self):
        """Nothing about the saved file may hold up or lose the answer itself."""
        folder = self.saved("x").parent
        os.mkfifo(folder / "pipe")
        for path in (str(folder / "pipe"), str(folder) + "/a\0b", str(folder / "gone.txt"), 7, None, str(folder)):
            with self.subTest(path):
                got = self.run_hook({"stdout": self.TEXT, "persistedOutputPath": path})
                self.assertEqual(got["updatedToolOutput"]["stdout"], "%s=%s\n" % (NAME, MARK))

    def test_a_full_disk_leaves_the_file_and_no_rest(self):
        path = self.saved("\udcff".encode("utf-8", "surrogateescape").decode("latin-1") + self.LONG)
        before = path.read_bytes()
        code = ("import resource, sys; sys.dont_write_bytecode = True; resource.setrlimit(resource.RLIMIT_FSIZE, (1000, 1000)); "
                "import signal; signal.signal(signal.SIGXFSZ, signal.SIG_IGN); "
                "sys.path.insert(0, %r); import vault_output_redact as v; v.mask_saved(%r, True)")
        r = subprocess.run(["python3", "-c", code % (str(HOOK.parent), str(path))], capture_output=True, text=True,
                           env={"PATH": os.environ["PATH"], "HOME": str(self.home)})
        self.assertIn("OSError", r.stderr)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual([p.name for p in path.parent.iterdir()], ["b1.txt"])

    def test_bytes_that_are_no_text_survive_in_the_saved_file(self):
        path = self.saved("")
        raw = b"\xff\xfe plain\n" + self.TEXT.encode()
        path.write_bytes(raw)
        self.run_hook({"stdout": "", "persistedOutputPath": str(path)})
        end = time.monotonic() + 20
        while path.read_bytes() == raw and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(path.read_bytes(), raw.replace(VALUE.encode(), MARK.encode()))

    def test_the_marker_at_the_end_shows_a_harmless_text(self):
        for given in ({"command": "cat fixture.env" + SHOW},
                      {"command": "cat 'a b'  # it's a fixture\ncat c" + SHOW},
                      {"command": "sed s#a#b# x | grep '#' \\# ${#y}" + SHOW},
                      {"machine": "m", "tool": "Shell", "arguments": {"command": "cat x" + SHOW}}):
            tool = "mcp__fleet__Call" if "machine" in given else "Bash"
            self.assertEqual(self.shown(self.TEXT, tool=tool, given=given), self.TEXT)
        self.shown(self.TEXT, given={"command": "cat x%s of %s" % (SHOW, self.TEXT.strip())})
        self.assertIsNone(self.run_hook({"stdout": "nothing to hide"}, given={"command": "cat x" + SHOW}))
        log = (self.home / "devel" / "airuleset" / "audits" / "output-shown.log").read_text()
        self.assertEqual(log.count("made-up value of a test"), 5)
        self.assertIn(("output-shown.log", ()), audit.CLI_BYPASS_LOGS)
        self.assertNotIn(VALUE, log)

    def test_words_of_the_marker_elsewhere_do_not(self):
        for command in ("echo '%s'" % SHOW, "cat x%s\ncat y" % SHOW, "cat > d <<X\n%s\nX\nssh box cat start.sh" % SHOW,
                        "cat a#airuleset:show-ok b", "grep \\# airuleset:show-ok docs", "cat x  # airuleset:show-ok",
                        "echo \"don't\"; echo '# airuleset:show-ok x'; cat x",
                        "sed -i s#a#b# f; grep -rn '%s' docs" % SHOW, "echo ${#x}; ssh box 'cat s.sh%s'" % SHOW,
                        "cat <<X\nit's\n" + SHOW, "cat x  # a 'quote\n'%s" % SHOW,
                        "cat x  # airuleset:secret-ok the marker of the staging gate"):
            with self.subTest(command):
                self.assertNotIn(VALUE, self.shown(self.TEXT, given={"command": command}))

    def test_a_value_of_this_machine_is_never_uncovered(self):
        self.assertNotIn(VALUE, self.shown(self.TEXT, keys={"job": VALUE}, given={"command": "cat x" + SHOW}))

    def test_an_error_in_this_pass_keeps_the_work_of_the_first(self):
        text = VALUE + "\nB_" + self.TEXT.replace(VALUE, VALUE[::-1])
        got = self.run_hook({"stdout": text}, given={"command": "cat x" + SHOW}, keys={"job": VALUE}, cwd=5)
        self.assertEqual(got["updatedToolOutput"]["stdout"], text.replace(VALUE, MARK))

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
        self.assertEqual([rc("Read", file_path="/home/app/x.py"), rc("Edit"), rc("Bash"), rc("mcp__fleet__y")],
                         [0, 0, 1, 1])


HARNESS = """
import { spawnSync } from 'node:child_process'
const { register } = await import(process.argv[1])
const { call, row, broken } = JSON.parse(process.argv[2])
const hooks = {}, logs = [], runs = []
register((event, ...rest) => { hooks[event] = rest })
const $ = { ui: { log: text => logs.push(text) }, process: { run: async (argv, { stdin, timeoutMs }) => {
  runs.push(timeoutMs)
  if (broken === 'throw') throw new Error('timeout')
  const r = spawnSync(argv[0], argv.slice(1), { input: stdin, encoding: 'utf-8' })
  return { exitCode: broken ? 1 : r.status, stdout: r.stdout }
} } }
await hooks['tool.call'].at(-1)($, call, async e => { if (e !== call) throw new Error('the call was changed') })
const [{ door }, hook] = hooks['session.append']
const kept = door.includes(row.door) ? await hook($, row, async e => e) : row
console.log(JSON.stringify({ content: kept.message.content, logs, runs }))
"""


class WhereNoSettingsHookReaches(unittest.TestCase):
    """The output of a failed call and the lines of a Monitor: `mods/mask-failed`."""

    def run_mod(self, content, door="tool-result", origin=None, broken=None, **call):
        call = {"tool": "Bash", "tool_use_id": "t1", "command": "x", **call}
        row = {"door": door, "origin": origin or {"kind": "tool", "tool": call["tool"]},
               "message": {"type": "user", "content": content}}
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td) / "devel" / "airuleset"      # not the repo itself: the log of the marker goes there
            tree.mkdir(parents=True)
            (tree / "hooks").symlink_to(REPO / "hooks")
            r = subprocess.run(
                ["node", "--input-type=module", "-e", HARNESS, (REPO / "mods/mask-failed/hooks/register.js").as_uri(),
                 json.dumps({"call": call, "row": row, "broken": broken})],
                capture_output=True, text=True, timeout=60, env={"PATH": os.environ["PATH"], "HOME": td})
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertTrue(all(ms == 10000 for ms in got["runs"]), got["runs"])
        return got

    TEXT = "Exit code 3\n%s=%s" % (NAME, VALUE)
    HIDDEN = TEXT.replace(VALUE, MARK)

    def failed(self, content):
        return [{"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": content}]

    def test_a_failed_call(self):
        for call in ({"command": "ssh box cat x"}, {"tool": "mcp__fleet__Call", "arguments": {"command": "type x"}}):
            got = self.run_mod(self.failed(self.TEXT), **call)["content"][0]
            self.assertEqual((got["tool_use_id"], got["is_error"]), ("t1", True))
            self.assertTrue(got["content"].startswith(self.HIDDEN + "\n\n"), got)
            self.assertIn("airuleset:show-ok", got["content"])
        picture = {"type": "image", "source": {"data": "x"}}
        got = self.run_mod(self.failed([{"type": "text", "text": self.TEXT}, picture]))["content"][0]["content"]
        self.assertEqual(got[:2], [{"type": "text", "text": self.HIDDEN}, picture])
        self.assertIn("airuleset:show-ok", got[2]["text"])

    def test_the_lines_of_a_monitor_and_the_queue_they_wait_in(self):
        text = "<task-notification>\n<event>%s</event>" % self.TEXT
        row = [{"type": "text", "text": text}]
        for door in ("delivery", "prompt"):                # within a turn, and when nothing runs
            got = self.run_mod(row, door=door, origin={"kind": "task-notification"})["content"][0]["text"]
            self.assertTrue(got.startswith(text.replace(VALUE, MARK) + "\n\n"), got)
        self.assertEqual(self.run_mod(row, door="queue", origin={"kind": "engine"})["content"],
                         [{"type": "text", "text": text.replace(VALUE, MARK)}])

    def test_every_other_row_passes_as_it_is(self):
        typed = [{"type": "text", "text": self.TEXT}]
        for content, runs, more in (
                ([{**self.failed(self.TEXT)[0], "is_error": False}], 0, {}),
                (self.failed("Exit code 1\nno such file"), 1, {}),
                (self.failed(self.TEXT), 1, {"command": "x" + SHOW}), (self.failed([]), 0, {}),
                (typed, 0, {"door": "delivery", "origin": {"kind": "composer"}}),
                (typed, 0, {"door": "delivery", "origin": {"kind": "channel", "server": "peer"}}),
                (typed, 0, {"door": "queue", "origin": {"kind": "engine"}}),
                (typed, 0, {"door": "prompt", "origin": {"kind": "composer"}})):
            with self.subTest(more, runs=runs):
                got = self.run_mod(content, **more)
                self.assertEqual((got["content"], len(got["runs"]), got["logs"]), (content, runs, []))

    def test_a_check_that_could_not_run_is_said(self):
        for broken in ("throw", "exit"):
            got = self.run_mod(self.failed(self.TEXT), broken=broken)
            self.assertEqual(got["content"], self.failed(self.TEXT))
            self.assertIn("was not checked for credentials", got["logs"][0])
            self.assertNotIn(VALUE, got["logs"][0])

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

    def test_a_comment_behind_a_path_is_read_too(self):
        for name, path, said in (("admin_password", "./conf/pw1", "default password"), ("db-token", "~/.cfg/t1", "old token"),
                                 ("smtp_secret", "/run/app/s1", "was secret")):
            self.assertIsNotNone(secrets.scan_line("%s: %s  # %s: %s" % (name, path, said, SHORT)))
            self.assertIsNone(secrets.scan_line("%s: %s  # %s" % (name, path, said)))

    def test_stars(self):
        self.assertIsNone(secrets.scan_line('{"%s": "ghs_1%s"}' % ("token", "*" * 12)))
        for real in ("real***pass1Q", "Summer26" + "***", "Ab1cdEf2" + "***x9"):
            self.assertIsNotNone(secrets.scan_line("%s = '%s'" % ("password", real)))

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
