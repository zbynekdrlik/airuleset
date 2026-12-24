"""#1434 — `session-shrink --apply` silently dropped an ACTIVE `/goal`.

Claude Code's compactor keeps no `goal_status` / `Goal set:` row (measured
21.12. on 2.1.353: the backup had 1 + 2, the rewrite 0 + 0, and
`claude --resume` came back with no goal). Claude Code restores a goal on resume
only from those rows, so the shrunk session lost its goal without a word.

Now the tool refuses a transcript whose newest goal marker (the canonical
`goal_scan.seed_goal_marker`) is active, unless `--drop-goal` is given; an
ended goal or no goal shrinks as before.
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_session_shrink as ss                           # noqa: E402
import test_session_shrink_1395 as base                    # noqa: E402
from watchdog import goal_scan                             # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _goal(met):
    return json.dumps({"parentUuid": None, "type": "attachment", "isSidechain": False, "sessionId": base.SID,
                       "uuid": "g-%s" % met, "timestamp": "2026-12-21T03:00:00Z",
                       "attachment": {"type": "goal_status", "met": met, "condition": "x"}},
                      separators=(",", ":"))


def _arm():
    return json.dumps({"parentUuid": None, "type": "user", "isSidechain": False, "sessionId": base.SID,
                       "uuid": "arm", "message": {"role": "user", "content":
                       "<local-command-stdout>Goal set: finish it</local-command-stdout>"}},
                      separators=(",", ":"))


class GoalRefusal(base._Box):
    def active(self):
        p = self.write(base._session(self.cwd) + [_arm(), _goal(False)])
        self.assertEqual(goal_scan.seed_goal_marker(p)[1]["state"], "set")
        return p

    def test_check_refuses_an_active_goal_and_names_the_flag(self):
        p = self.active()
        with self.assertRaises(ss.Refused) as cm:
            ss.check(p, home=self.home, min_idle_min=0)
        msg = str(cm.exception)
        self.assertIn("/goal", msg)
        self.assertIn("ACTIVE", msg)
        self.assertIn("--drop-goal", msg)

    def test_shrink_refuses_before_any_backup_or_run(self):
        p = self.active()
        before = open(p, "rb").read()
        with self.assertRaises(ss.Refused):
            self.shrink(p)
        self.assertEqual(open(p, "rb").read(), before)
        self.assertEqual(self.backups(), [])
        self.assertFalse(os.path.exists(self.log))

    def test_drop_goal_proceeds(self):
        p = self.active()
        res = self.shrink(p, drop_goal=True)
        self.assertEqual(res["action"], "shrunk")

    def test_the_arm_sentence_alone_is_active(self):
        p = self.write(base._session(self.cwd) + [_arm()])
        with self.assertRaises(ss.Refused) as cm:
            self.shrink(p)
        self.assertIn("--drop-goal", str(cm.exception))

    def test_an_ended_goal_shrinks(self):
        p = self.write(base._session(self.cwd) + [_arm(), _goal(False), _goal(True)])
        self.assertEqual(goal_scan.seed_goal_marker(p)[1]["state"], "cleared")
        self.assertEqual(self.shrink(p)["action"], "shrunk")

    def test_no_goal_shrinks(self):
        p = self.write(base._session(self.cwd))
        self.assertIsNone(goal_scan.seed_goal_marker(p)[1])
        self.assertEqual(self.shrink(p)["action"], "shrunk")


class GoalFarBack(base._Box):
    """The tool reads the whole transcript for a goal record. It used to stop at
    the seed cap and refuse a session that never had a goal."""

    def shrink_small_caps(self, p):
        with mock.patch.object(goal_scan, "GOAL_MARK_TAIL_BYTES", 256), \
                mock.patch.object(goal_scan, "GOAL_MARK_SEED_CAP_BYTES", 512):
            return self.shrink(p)

    def test_a_session_that_never_had_a_goal_shrinks(self):
        p = self.write(base._session(self.cwd, pad=200))
        self.assertEqual(self.shrink_small_caps(p)["action"], "shrunk")

    def test_an_active_goal_beyond_the_seed_cap_is_refused(self):
        p = self.write([_goal(False)] + base._session(self.cwd, pad=200))
        with self.assertRaises(ss.Refused) as cm:
            self.shrink_small_caps(p)
        self.assertIn("ACTIVE", str(cm.exception))
        self.assertIn("--drop-goal", str(cm.exception))
        self.assertEqual(self.backups(), [])


class GoalRefusalCli(base._Box):
    def run_cli(self, *args):
        env = dict(os.environ, HOME=self.home)
        return subprocess.run([sys.executable, str(ROOT / "airuleset.py"), "session-shrink"]
                              + list(args), capture_output=True, text=True, env=env, timeout=120)

    def big(self, extra):
        p = os.path.join(self.proj, base.SID + ".jsonl")
        with open(p, "wb") as fh:
            fh.write(b"\n" * (6 * ss.MIB))
            fh.write(("\n".join(base._session(self.cwd) + extra) + "\n").encode())
        os.utime(p, ns=(base.OLD_NS, base.OLD_NS))
        return p

    def test_the_dry_run_prints_the_refusal(self):
        p = self.big([_arm(), _goal(False)])
        r = self.run_cli(p, "--claude-bin", self.bin, "--min-mib", "5")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("REFUSED", r.stderr)
        self.assertIn("--drop-goal", r.stderr)

    def test_drop_goal_lets_the_dry_run_through(self):
        p = self.big([_arm(), _goal(False)])
        r = self.run_cli(p, "--claude-bin", self.bin, "--min-mib", "5", "--drop-goal")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("would run", r.stdout)
        self.assertFalse(os.path.exists(self.log))

    def test_apply_passes_drop_goal_to_the_shrink(self):
        p = self.write(base._session(self.cwd) + [_arm(), _goal(False)])
        args = ss.argparse.ArgumentParser()
        ss._add_options(args)
        a = args.parse_args([p, "--apply", "--drop-goal", "--claude-bin", self.bin,
                             "--min-mib", "5"])
        seen = {}

        def fake_shrink(path, **kw):
            seen.update(kw)
            return {"action": "skip", "reason": "test"}
        orig = ss.shrink
        ss.shrink = fake_shrink
        self.addCleanup(setattr, ss, "shrink", orig)
        self.assertEqual(ss._run(a), 0)
        self.assertIs(seen.get("drop_goal"), True)


if __name__ == "__main__":
    unittest.main()
