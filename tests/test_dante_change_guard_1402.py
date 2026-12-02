"""#1402: Dante names, grouping and patching are dcontroller's (owner 27.11.2026).

Incident 28.11.2026: the dasio session renamed PP TX labels with netaudio on its
own; presenter-listen's subscriptions went Unresolved and PP had no handheld
audio for 43 minutes. The hook refuses netaudio CHANGES outside the dcontroller
account; reads stay free.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / "hooks" / "block-dante-change-outside-dcontroller.sh"


def _run(cmd, user="dasio"):
    with tempfile.TemporaryDirectory() as d:
        stub = Path(d, "id")
        stub.write_text("#!/bin/sh\necho %s\n" % user)
        stub.chmod(0o755)
        env = dict(os.environ, PATH="%s:%s" % (d, os.environ.get("PATH", "")))
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}})
        return subprocess.run(["bash", str(HOOK)], input=payload, env=env,
                              capture_output=True, text=True, timeout=20)


class Blocks(unittest.TestCase):
    CASES = [
        "netaudio channel name tx:5 'Hand 1 PP'",
        "netaudio -n dsg-pp channel name tx:5 'Hand 1 PP'",
        "netaudio --name=dsg-pp --timeout 3 channel name 'FROM SG 5' 'Hand 1'",
        "netaudio channel name tx:1 ''",
        "netaudio -n alex-klavir device name alex-klavir-2",
        "netaudio subscription add --tx tx:1@dsg-pp --rx rx:1@presenter-listen",
        "netaudio subscription remove --rx rx:3@presenter-listen",
        "netaudio preset load ~/presets/pp.xml",
        "sudo -u dasio bash -lc 'netaudio channel name tx:5 Hand1'",
        "timeout 10 netaudio subscription add --tx X --rx Y",
        "ssh newlevel@100.104.8.125 'netaudio -n dsg-pp channel name tx:5 Hand1'",
        "python3 -m netaudio subscription add --tx X --rx Y",
        "cd /tmp && netaudio device name new-name",
        "netaudio channel name tx:5 X  # airuleset:dante-ok",
    ]

    def test_changes_outside_dcontroller_are_blocked(self):
        for cmd in self.CASES:
            with self.subTest(cmd=cmd):
                r = _run(cmd)
                self.assertEqual(r.returncode, 2, (cmd, r.stdout, r.stderr))
                self.assertIn("dcontroller", r.stderr)
                self.assertIn("gh issue create -R zbynekdrlik/dcontroller", r.stderr)


class Allows(unittest.TestCase):
    CASES = [
        "netaudio status",
        "netaudio -n dsg-pp channel list",
        "netaudio channel name tx:5",
        "netaudio -n alex-klavir device name",
        "netaudio subscription list",
        "netaudio preset show ~/presets/pp.xml",
        "netaudio preset save --output pp.xml",
        "netaudio device show",
        "grep -n netaudio README.md",
        "echo 'netaudio channel name tx:1 X' > notes.txt",
        "ls -la",
    ]

    def test_reads_pass(self):
        for cmd in self.CASES:
            with self.subTest(cmd=cmd):
                r = _run(cmd)
                self.assertEqual(r.returncode, 0, (cmd, r.stderr))

    def test_dcontroller_itself_may_change(self):
        r = _run("netaudio -n dsg-pp channel name tx:5 'Hand 1 PP'", user="dcontroller")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_cited_dcontroller_ticket_allows_applying_its_layout(self):
        r = _run("netaudio -n alex-klavir channel name tx:1 'ALEX kl L'"
                 "  # airuleset:dante-ok dcontroller#164")
        self.assertEqual(r.returncode, 0, r.stderr)


class Registered(unittest.TestCase):
    def test_hook_is_in_the_pretooluse_bash_chain(self):
        doc = json.loads((REPO / "settings" / "hooks.json").read_text())
        cmds = [h.get("command", "") for entry in doc["hooks"]["PreToolUse"]
                if entry.get("matcher") == "Bash" for h in entry.get("hooks", [])]
        self.assertTrue(any(HOOK.name in c for c in cmds))


if __name__ == "__main__":
    unittest.main()
