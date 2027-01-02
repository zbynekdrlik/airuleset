"""#1670: the red mark of a tab says what the footers of its live windows say.

It went out 30 minutes after the last drawing of a footer, so exactly where Claude had asked
and waited, and it never knew a question that was asked only in the chat.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cli_webterm as w  # noqa: E402
import cli_webterm_profiles as p  # noqa: E402
import cli_webterm_waits as waits  # noqa: E402
import statusbar  # noqa: E402
import watchdog  # noqa: E402
from watchdog import footer_rest  # noqa: E402

NOW = time.time()


class Home(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = d.name
        self.caches = Path(self.home) / ".claude" / "tickets-status"
        self.caches.mkdir(parents=True)

    def project(self, name):
        path = Path(self.home) / "devel" / name
        (path / ".git").mkdir(parents=True, exist_ok=True)
        return str(path)

    def numbers(self, cwd, u, age=10, root=None, **more):
        d = dict({"ts": NOW - age, "open": 0, "user_waiting": u, "user_waiting_numbers": list(range(1, (u or 0) + 1)),
                  "question_cover_numbers": [], "question_cover_rows": [], "question_pair_numbers": [],
                  "root": root or cwd, "name": "x"}, **more)
        (self.caches / (statusbar.cwd_key(cwd) + ".json")).write_text(json.dumps(d), encoding="utf-8")

    def asked(self, cwd, text="stačí tlačidlo?"):
        (Path(self.home) / ".claude" / "discord-questions.json").write_text(json.dumps(
            {"1": {"cwd": cwd, "question": text, "block": text, "ts": NOW}}), encoding="utf-8")

    def footer(self, cwd):
        m = re.search(r"U (\d+)", re.sub(r"\x1b\[[\d;]*m", "", statusbar.tickets_segment(cwd, home=self.home, spawn=False)))
        return int(m.group(1)) if m else 0

    def tab(self, panes, name="alfa", **kw):
        out = "\n".join("|".join((str(pid), cmd, session, group, cwd)) for session, group, pid, cmd, cwd in panes)
        return waits.waiting(name, home=self.home, run=lambda argv: out, **kw)


class TestTheMarkIsTheFooter(Home):
    def test_a_question_that_waits_for_hours_keeps_its_mark(self):
        a = self.project("alfa")
        self.numbers(a, 3, age=334 * 60)
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a)]), 3)
        self.assertEqual(self.footer(a), 3)

    def test_a_question_asked_only_in_the_chat_counts(self):
        a = self.project("alfa")
        self.numbers(a, 0)
        self.asked(a)
        self.assertEqual((self.tab([("alfa", "", 1, "claude", a)]), self.footer(a)), (1, 1))

    def test_a_question_before_github_was_ever_read_counts(self):
        a = self.project("alfa")
        self.asked(a)
        self.assertEqual((self.tab([("alfa", "", 1, "claude", a)]), self.footer(a)), (1, 1))

    def test_nothing_waits(self):
        a = self.project("alfa")
        self.numbers(a, 0)
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a)]), 0)
        self.numbers(a, None, open=None)
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a)]), 0)

    def test_a_folder_nobody_works_in_any_more_does_not_count(self):
        a, old = self.project("alfa"), self.project("old")
        self.numbers(a, 0)
        self.numbers(old, 7)
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a)]), 0)
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a), ("alfa", "", 999999999, "bash", old)]), 0)   # Claude ended

    def test_the_newest_numbers_of_the_same_checkout_count(self):
        a = self.project("alfa")
        self.numbers(a, 2, age=9000)
        self.numbers(a + "/sub", 0, age=60, root=a)        # the session moved into a folder below
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a)]), 0)
        self.numbers(a + "/sub", 5, age=99000, root=a)
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a)]), 2)

    def test_two_windows_of_one_project_count_once_and_two_projects_both(self):
        a, b = self.project("alfa"), self.project("beta")
        self.numbers(a, 2)
        self.numbers(b, 1)
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a), ("alfa", "", 2, "claude", a + "/.claude/worktrees/x"),
                                   ("alfa", "", 3, "claude", b)]), 3)


class TestWhichWindows(Home):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.project("alfa"), self.project("beta")
        self.numbers(self.a, 1)
        self.numbers(self.b, 4)

    def test_only_the_session_of_the_tab(self):
        panes = [("alfa", "", 1, "claude", self.a), ("beta", "", 2, "claude", self.b)]
        self.assertEqual((self.tab(panes), self.tab(panes, "beta"), self.tab(panes, "gama")), (1, 4, 0))

    def test_a_grouped_session_and_the_only_session_as_the_tab_opens_them(self):
        self.assertEqual(self.tab([("x-1", "alfa", 1, "claude", self.a), ("beta", "", 2, "claude", self.b)]), 1)
        self.assertEqual(self.tab([("other", "", 1, "claude", self.a)]), 1)
        self.assertEqual(self.tab([("marek", "", 1, "claude", self.a)], humans=("marek", "zbynek")), 0)

    def test_the_tab_of_one_project_in_a_shared_account(self):
        panes = [("zbynek", "", 1, "claude", self.a), ("zbynek", "", 2, "claude", self.b)]
        self.assertEqual(self.tab(panes, "dominika", window_dir="devel/beta"), 4)
        self.assertEqual(self.tab(panes, "dominika", window_dir="devel/bet"), 0)

    def test_a_claude_behind_a_shell_is_found(self):
        child = subprocess.Popen(["bash", "-c", "exec -a claude sleep 30"], cwd=self.b)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        end = time.time() + 5
        while time.time() < end and not Path("/proc/%d/cmdline" % child.pid).read_bytes().startswith(b"claude"):
            time.sleep(0.02)
        self.assertEqual(self.tab([("alfa", "", os.getpid(), "bash", "/")]), 4)

    def test_no_tmux_is_no_window_and_a_line_out_of_shape_is_passed(self):
        self.assertEqual(waits.waiting("alfa", home=self.home, run=lambda argv: ""), 0)
        self.assertEqual(waits.waiting("alfa", home=self.home, run=lambda argv: "x\n1|claude|alfa||" + self.a), 1)


class TestOnTheBox(Home):
    """The same file runs over ssh, fed to `python3 -` with the tab's name."""

    def test_it_runs_from_stdin_with_the_boxs_own_statusbar(self):
        a = self.project("alfa")
        self.numbers(a, 3, age=9000)
        (Path(self.home) / "devel" / "airuleset").symlink_to(ROOT)
        bin_ = Path(self.home) / "bin"
        bin_.mkdir()
        (bin_ / "tmux").write_text("#!/bin/sh\necho '1|claude|alfa||%s'\n" % a)
        (bin_ / "tmux").chmod(0o755)
        seen = []

        def run(argv, **kw):
            seen.append(argv)
            return subprocess.run(["sh", "-c", argv[-1]], cwd=self.home, env={"HOME": self.home, "PATH": "%s:/usr/bin:/bin" % bin_},
                                  **{k: v for k, v in kw.items()})
        u = w.collect_fleet_u([{"id": "t", "host": "10.0.0.2", "user": "alfa", "preferred": "alfa", "identity": "~/k"}], run=run)
        self.assertEqual(u, {"t": 3})
        self.assertNotIn("-t", seen[0])


class TestOneBadAnswer(unittest.TestCase):
    """A box that did not answer once keeps its mark for a while."""

    def collect(self, d, u):
        with mock.patch.object(w, "WEBTERM_U_STATUS_PATH", Path(d) / "u.json"), \
                mock.patch.object(w, "_owner_u_entries", return_value=[{"id": "a"}, {"id": "b"}]), \
                mock.patch.object(w, "collect_fleet_u", return_value=dict(u)):
            w.cmd_webterm_u_collect([])
        return json.loads((Path(d) / "u.json").read_text())

    def test_it_keeps_the_last_number_then_drops_it(self):
        with tempfile.TemporaryDirectory() as d:
            self.collect(d, {"a": 2, "b": 1, "gone": 9})
            self.assertEqual(self.collect(d, {"b": 0})["u"], {"a": 2, "b": 0})
            f = Path(d) / "u.json"
            old = json.loads(f.read_text())
            old["at"]["a"] -= w.U_KEEP_S + 5
            f.write_text(json.dumps(old))
            self.assertEqual(self.collect(d, {"b": 0})["u"], {"b": 0})

    def test_a_broken_or_an_older_file_is_no_trouble(self):
        for text in ("{", "[]", '{"u": {"a": 3}, "ts": 1}', '{"u": 1, "at": 2}', '{"u": {"a": "x"}, "at": {"a": "y"}}'):
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "u.json").write_text(text)
                self.assertEqual(self.collect(d, {"b": 1})["u"], {"b": 1}, text)


class TestAWindowAtRest(Home):
    """The footer stops reading GitHub when it is not drawn: its last number is read once more."""

    def setUp(self):
        super().setUp()
        self.a = self.project("alfa")
        self.talk = Path(self.home) / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", self.a)
        self.talk.mkdir(parents=True)
        self.state, self.started = {}, []

    def said(self, age):
        f = self.talk / "s.jsonl"
        f.write_text("{}\n")
        os.utime(f, (NOW - age, NOW - age))

    def sweep(self, later=0, ok=True, **kw):
        def start(cwd):
            self.started.append(cwd)
            return ok, "started"
        footer_rest.run_job(NOW + later, self.state, [("%1", self.a)], self.talk.parent, home=self.home, start=start, **kw)
        got, self.started = self.started, []
        return got

    def test_once_after_the_last_word(self):
        self.numbers(self.a, 0, age=100)
        self.said(10)
        self.assertEqual(self.sweep(), [])                     # it works: its footer reads by itself
        self.assertEqual(self.sweep(later=60), [self.a])
        self.assertEqual(self.sweep(later=120), [])            # the answer is on its way
        self.numbers(self.a, 0, age=-62)
        self.assertEqual(self.sweep(later=3 * 3600), [])

    def test_numbers_read_while_the_last_word_was_written_are_read_again(self):
        self.said(100)
        self.numbers(self.a, 0, age=95)
        self.assertEqual(self.sweep(), [self.a])

    def test_what_waits_is_looked_at_every_hour(self):
        self.said(9000)
        self.numbers(self.a, 2, age=3000)
        self.assertEqual(self.sweep(), [])
        self.assertEqual(self.sweep(later=700), [self.a])
        self.assertEqual(self.sweep(later=760), [])

    def test_a_reading_that_fails_is_tried_every_ten_minutes_only(self):
        self.said(100)
        self.numbers(self.a, 0, age=500)
        self.assertEqual([len(self.sweep(later=t, ok=False)) for t in (0, 60, 300, 601, 700)], [1, 0, 0, 1, 0])

    def test_two_windows_of_a_project_ask_once_and_what_is_not_read_is_left(self):
        self.said(100)
        self.assertEqual(self.sweep(), [])                     # no numbers were ever read here: no project of GitHub
        self.numbers(self.a, 0, age=500)
        footer_rest.run_job(NOW, self.state, [("%1", self.a), ("%2", self.a)], self.talk.parent, home=self.home,
                            start=lambda c: (self.started.append(c), (True, ""))[1])
        self.assertEqual(self.started, [self.a])
        footer_rest.run_job(NOW, {}, [("%1", "/nowhere")], self.talk.parent, home=self.home, start=self.fail)

    def test_a_dry_run_starts_nothing_and_says_what_it_would_do(self):
        self.said(100)
        self.numbers(self.a, 0, age=500)
        lines = footer_rest.run_job(NOW, self.state, [("%1", self.a)], self.talk.parent, home=self.home, start=self.fail, dry_run=True)
        self.assertEqual(len(lines), 1)
        self.assertIn(self.a, lines[0])
        self.assertEqual(self.state, {})

    def test_a_gone_project_leaves_the_state(self):
        self.said(100)
        self.numbers(self.a, 0, age=500)
        self.sweep()
        self.assertTrue(self.state[footer_rest.KEY])
        footer_rest.run_job(NOW, self.state, [], self.talk.parent, home=self.home, start=self.fail)
        self.assertFalse(self.state[footer_rest.KEY])

    def test_the_watchdogs_sweep_does_it(self):
        self.numbers(self.a, 0, age=400)
        self.said(100)

        def tmux(argv, *_a, **_kw):
            return "%%1\tclaude\t%s\n" % self.a if "list-panes" in argv else ""

        with mock.patch("watchdog.user_unit.launch", return_value=(True, "started")) as launch, \
                mock.patch("watchdog.disk_guard_escalation.running_under_pytest", return_value=False):
            logs = [x for _ in range(2) for x in watchdog.run_once(
                now=NOW, run=tmux, send_fn=lambda *_a, **_k: None, projects_dir=self.talk.parent,
                state_path=Path(self.home) / "state.json", burn_snapshot_path=Path(self.home) / "snap.jsonl")]
        self.assertEqual([x for x in logs if x.startswith("footer-rest")], ["footer-rest: %s: read again" % self.a])
        self.assertEqual([c[0][1] for c in launch.call_args_list if c[0][0].startswith("airuleset-footer-")], [self.a])

    def test_it_is_started_outside_the_watchdogs_own_unit(self):
        with mock.patch("watchdog.user_unit.launch", return_value=(True, "started")) as launch, \
                mock.patch("watchdog.disk_guard_escalation.running_under_pytest", return_value=False):
            self.assertEqual(footer_rest.start("/x/y"), (True, "started"))
        unit, folder, argv = launch.call_args[0][:3]
        self.assertTrue(unit.startswith("airuleset-footer-"))
        self.assertEqual((folder, argv[2:]), ("/x/y", ["tickets-status", "--refresh", "--cwd", "/x/y"]))
        with mock.patch("watchdog.user_unit.launch", side_effect=self.fail), \
                mock.patch("watchdog.disk_guard_escalation.running_under_pytest", return_value=True):
            self.assertFalse(footer_rest.start("/x/y")[0])     # never from a test


class TestWho(unittest.TestCase):
    def test_every_tab_names_its_session(self):
        for e in w._owner_u_entries() + p.u_tenant_entries(p.DAVID):
            self.assertTrue(e.get("preferred"), e["id"])


if __name__ == "__main__":
    unittest.main()
