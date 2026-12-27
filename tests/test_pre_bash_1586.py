"""One door for the guards of Bash calls (#1586): hooks/pre-bash.sh starts only the guards a command concerns.

Forty guards started for every ``ls``; on a busy box they missed their time limit and the command ran unchecked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

import cli_config

REPO = Path(__file__).resolve().parent.parent
DOOR = REPO / "hooks/pre-bash.sh"


def payload(command, **more):
    return json.dumps({"session_id": "s", "transcript_path": "/home/x/.claude/projects/-home-x-devel-git-push/s.jsonl", "cwd": "/home/x/devel/ssh-gh",
                       "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command, "description": "x"}, **more})


def which(command, **more):
    r = subprocess.run(["bash", str(DOOR), "--which"], input=payload(command, **more), capture_output=True, text=True, check=True, env=dict(os.environ))
    return r.stdout.split()


class WhichGuards(unittest.TestCase):
    def test_an_ordinary_command_starts_the_vault_guard_alone(self):
        for command in ("ls -la /tmp | head -3", "ps aux | grep -c release", "python3 - <<'EOF'\nopen('a.py')\nEOF", "cd /x && python3 -m pytest -q", "sed -n 1,20p a.py; date"):
            self.assertEqual(which(command), ["block-vault-store-read"], command)

    def test_a_word_split_by_a_backslash_is_seen_and_a_large_script_is_read_at_once(self):
        self.assertIn("block-close-with-open-checklist", which("gh issue cl\\ose 5"))
        started = time.monotonic()
        self.assertIn("block-history-rewrite", which('x="a\n\'b\' \t" # y\n' * 15000 + "git push"))
        self.assertLess(time.monotonic() - started, 10)

    def test_words_of_the_folder_or_the_transcript_start_nothing(self):
        self.assertEqual(which("ls", cwd="/home/x/devel/git-push-ssh"), ["block-vault-store-read"])

    def test_the_guards_a_command_concerns(self):
        for command, name in {
            "ssh a 'reboot'": "block-destructive-remote", "python3 - <<'EOF'\nimport os\nos.system('ssh a reboot')\nEOF": "block-destructive-remote",
            "git push --force": "block-history-rewrite", "git \\\n  push -f": "pre-push-test-check", "x\ngh issue create -t a": "block-ungated-issue-filing",
            "PKILL -f x": "block-broad-pkill", "timeout 60 docker run --rm odoo:19 id": "block-heavy-build-toolchain", "cat ~/.claude/projects/a/b.jsonl": "block-own-transcript-read", "scp a.py h:/x": "block-odoo-message-post-without-html",
            "ls a.py | rsync -a --files-from=- . h:/x": "block-odoo-message-post-without-html", "odoo shell < a.py": "block-odoo-message-post-without-html",
            "grep -nR x /": "block-root-recursive-grep", "x | grep --include=a --recursive b": "block-root-recursive-grep",
            "while :; do gh pr view 1; sleep 30; done": "block-local-poll-repeat", "python3 ~/devel/airuleset/airuleset.py push": "block-foreign-airuleset-write",
        }.items():
            self.assertIn(name, which(command), command)

    def test_a_subagent_keeps_its_write_guard(self):
        self.assertIn("block-foreign-airuleset-write", which("cp a ../b", agent_id="a1"))

    def test_what_the_second_assistant_does_not_run_is_left_out(self):
        r = subprocess.run(["bash", str(DOOR), "--which"], input=payload("git commit -m x"), capture_output=True, text=True, check=True,
                           env={**os.environ, "AIRULESET_SKIP_GUARDS": "block-commit-without-design block-worker-close-trigger"})
        self.assertIn("block-sensitive-staging", r.stdout.split())
        self.assertNotIn("block-commit-without-design", r.stdout.split())

    def test_every_guard_behind_the_door_is_there_once_and_has_a_file(self):
        names = [n for n, _s in cli_config.bash_guards()]
        self.assertGreater(len(names), 35)
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual([n for n in names if not (REPO / "hooks" / (n + ".sh")).is_file()], [])


class Registration(unittest.TestCase):
    def test_claude_code_starts_the_door_and_the_rule_loader_and_a_broken_door_refuses(self):
        doc = json.loads((REPO / "settings/hooks.json").read_text())
        entries = [h for g in doc.get("hooks", doc)["PreToolUse"] if g["matcher"] == "Bash" for h in g["hooks"]]
        self.assertEqual([re.search(r"hooks/([\w-]+)\.sh", h["command"]).group(1) for h in entries], ["pre-bash", "inject-situational-rule"])
        self.assertEqual(entries[0]["onFailure"], "block")
        self.assertGreater(entries[0]["timeout"], max(s for _n, s in cli_config.bash_guards()) + 5)


class TheDoor(unittest.TestCase):
    """The door with stand-ins behind it: what it hands over, and what it makes of the answers."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        (self.dir / "pre-bash.sh").write_text(re.sub(r"\$\{2:-\d+\}", "${2:-1}", DOOR.read_text()))
        self.guard("block-vault-store-read", "exit 0")

    def guard(self, name, text):
        (self.dir / (name + ".sh")).write_text("#!/usr/bin/env bash\n%s\n" % text)

    def run_door(self, command="git push x"):
        for name, _s in cli_config.bash_guards():
            if not (self.dir / (name + ".sh")).exists():
                self.guard(name, "exit 0")
        self.sent = payload(command)
        return subprocess.run(["bash", str(self.dir / "pre-bash.sh")], input=self.sent, capture_output=True, text=True, timeout=30)

    def test_nobody_objects(self):
        r = self.run_door()
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_every_refusal_is_passed_on_with_its_name(self):
        self.guard("pre-push-test-check", "echo 'no test' >&2; exit 2")
        self.guard("block-history-rewrite", "echo 'no force' >&2; exit 2")
        r = self.run_door()
        self.assertEqual(r.returncode, 2)
        self.assertRegex(r.stderr, r"hooks/pre-push-test-check\.sh: no test")
        self.assertRegex(r.stderr, r"hooks/block-history-rewrite\.sh: no force")

    def test_a_guard_that_does_not_answer_refuses(self):
        self.guard("pre-push-test-check", "sleep 20")
        r = self.run_door()
        self.assertEqual(r.returncode, 2)
        self.assertRegex(r.stderr, r"hooks/pre-push-test-check\.sh: no answer in 1 s")
        self.assertRegex(r.stderr, r"load \d+\.\d+ on \d+ cores")   # a slow guard is not a busy box (#1591)
        self.assertIn("Twice in a row", r.stderr)

    def test_no_refusal_is_lost_when_the_load_cannot_be_read(self):
        self.guard("pre-push-test-check", "sleep 20")
        self.guard("block-history-rewrite", "echo 'no force' >&2; exit 2")
        tools = self.dir / "tools"
        tools.mkdir()
        (tools / "nproc").write_text("#!/bin/sh\nexit 1\n")
        (tools / "nproc").chmod(0o755)
        with mock.patch.dict(os.environ, PATH="%s:%s" % (tools, os.environ["PATH"])):
            r = self.run_door()
        self.assertEqual(r.returncode, 2)
        self.assertIn("no answer in 1 s", r.stderr)
        self.assertIn("no force", r.stderr)

    def test_a_guard_that_breaks_down_refuses(self):
        self.guard("pre-push-test-check", "no-such-command-1586")
        r = self.run_door()
        self.assertEqual(r.returncode, 2)
        self.assertRegex(r.stderr, r"hooks/pre-push-test-check\.sh: broke down \(exit 127\).*no-such-command-1586")

    def test_a_note_for_claude_gets_through(self):
        note = '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "x"}}'
        self.guard("pre-push-test-check", "echo '%s'; echo chatter >&2" % note)
        r = self.run_door()
        self.assertEqual((r.returncode, json.loads(r.stdout)), (0, json.loads(note)))

    def test_two_notes_are_one_object(self):
        for name in ("pre-push-test-check", "block-test-skips"):
            self.guard(name, """echo '{"systemMessage": "%s"}'""" % name)
        self.assertEqual(json.loads(self.run_door().stdout), {"systemMessage": "pre-push-test-check"})

    def test_a_push_does_not_wait_for_a_slow_linter(self):
        self.guard("pre-push-lint", "sleep 20")
        (self.dir / "pre-bash.sh").write_text((self.dir / "pre-bash.sh").read_text().replace("guard pre-push-lint 120", "guard pre-push-lint 1"))
        r = self.run_door()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("nobody linted this push", json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"])

    def test_a_guard_that_counts_waits_sees_only_calls_that_will_run(self):
        wait = "until gh run view 5 | grep done; do sleep 30; done"
        for name in ("block-ci-poll-repeat", "block-local-poll-repeat"):
            self.guard(name, "echo x >> %s/%s.count" % (self.dir, name))
        self.assertEqual(self.run_door(wait).returncode, 0)
        self.guard("block-vault-store-read", "exit 2")
        self.assertEqual(self.run_door(wait).returncode, 2)
        self.assertEqual([len((self.dir / (n + ".count")).read_text().split()) for n in ("block-ci-poll-repeat", "block-local-poll-repeat")], [1, 1])

    def test_the_guards_get_the_call_as_it_came(self):
        self.guard("pre-push-test-check", "cat > %s/got" % self.dir)
        self.run_door("git push  # ľ \\ \" ' $(x) `y` %s\n\n" + "a" * 300000)
        self.assertEqual((self.dir / "got").read_text(), self.sent)

    def test_a_guard_that_does_not_read_the_call_is_no_fault(self):
        self.guard("pre-push-test-check", "exit 0")
        self.assertEqual(self.run_door("git push " + "a" * 300000).returncode, 0)

    def test_they_run_side_by_side(self):
        for name in ("pre-push-test-check", "block-test-skips"):         # each waits until the other has started
            other = {"pre-push-test-check": "block-test-skips"}.get(name, "pre-push-test-check")
            self.guard(name, "touch %s/%s.on; until [ -e %s/%s.on ]; do sleep 0.05; done" % (self.dir, name, self.dir, other))
        self.assertEqual(self.run_door().returncode, 0)


class TheRealThing(unittest.TestCase):
    def test_a_long_script_is_judged_and_not_refused_for_its_length(self):
        with tempfile.TemporaryDirectory() as home:
            text = "cat > a.md <<'EOF'\n%sEOF\n" % "".join("- line %d, with `code` and some words\n" % n for n in range(2300))
            r = subprocess.run(["bash", str(DOOR)], input=payload(text), capture_output=True, text=True, timeout=60, env={**os.environ, "HOME": home}, cwd=home)
        self.assertGreater(len(text), 88000)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_a_refusal_of_a_real_guard_comes_through_the_door(self):
        with tempfile.TemporaryDirectory() as home:
            r = subprocess.run(["bash", str(DOOR)], input=payload("ssh root@203.0.113.9 reboot"), capture_output=True, text=True, timeout=60,
                               env={**os.environ, "HOME": home}, cwd=home)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertRegex(r.stderr, r"hooks/block-destructive-remote\.sh: ")

    def test_the_monthly_look_still_sees_which_guard_refused(self):
        import cli_usage_scan as scan
        text = "PreToolUse:Bash hook error: [bash ~/devel/airuleset/hooks/pre-bash.sh]: hooks/block-a.sh: no\nhooks/block-b.sh: no answer in 20 s"
        record = {"type": "user", "timestamp": "2026-12-26T10:00:00Z", "message": {"content": [{"type": "tool_result", "is_error": True, "content": text}]}}
        self.assertEqual(set(scan.traces(record, json.dumps(record))), {("hook", "pre-bash"), ("hook", "block-a"), ("late", "block-b")})
        blocked = {"type": "attachment", "timestamp": "2026-12-26T10:00:00Z", "attachment": {"type": "hook_blocking_error", "command": "bash ~/devel/airuleset/hooks/pre-bash.sh",
                   "blockingError": {"blockingError": "[bash ~/devel/airuleset/hooks/pre-bash.sh]: hooks/block-a.sh: no", "command": "bash ~/devel/airuleset/hooks/pre-bash.sh"}}}
        self.assertEqual(set(scan.traces(blocked, json.dumps(blocked))), {("hook", "pre-bash"), ("hook", "block-a")})


if __name__ == "__main__":
    unittest.main()
