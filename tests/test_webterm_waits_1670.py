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

    def talk(self, started_in, now_in):
        folder = Path(self.home) / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", started_in)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "old.jsonl").write_text('{"cwd": "/nowhere"}\n')
        os.utime(folder / "old.jsonl", (1, 1))
        f = folder / "s.jsonl"
        f.write_text("".join(json.dumps(d) + "\n" for d in (
            {"type": "user", "cwd": started_in}, {"type": "user", "cwd": now_in, "text": '"cwd":"/x"'}, {"type": "summary"})))
        return f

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

    def test_a_session_that_moved_has_the_numbers_of_the_folder_it_is_in(self):
        a, inner = self.project("alfa"), self.project("alfa/odoo")
        self.numbers(a, 2, age=9000)
        self.talk(a, a)
        self.assertEqual((self.tab([("alfa", "", 1, "claude", a)]), self.footer(a)), (2, 2))
        for now, u, root in ((a + "/sub", 0, a), (a + "/sub", 5, a), (inner, 3, inner), (a + "/new", None, a)):
            if u is not None:
                self.numbers(now, u, age=99000, root=root)
            self.talk(a, now)
            self.assertEqual((self.tab([("alfa", "", 1, "claude", a)]), self.footer(now)), (u or 0, u or 0), now)

    def test_a_conversation_that_cannot_be_read_leaves_the_folder_of_the_program(self):
        a = self.project("alfa")
        self.numbers(a, 2)
        f = self.talk(a, a)
        for text in ("", "{\n", '[1]\n{"type":"x"}\n', "\u017e" * 300000):
            f.write_text(text, encoding="utf-8")
            self.assertEqual(self.tab([("alfa", "", 1, "claude", a)]), 2)
        self.talk(a, a + "/sub")                           # of an earlier Claude: agy lives there now
        self.assertEqual(self.tab([("alfa", "", 1, "agy", a)]), 2)

    def test_a_line_longer_than_the_end_that_is_read(self):
        a, b = self.project("alfa"), self.project("beta")
        self.numbers(a, 0)
        self.numbers(b, 1)
        f = self.talk(a, b)
        with open(f, "a") as h:
            h.write(json.dumps({"type": "user", "text": "x" * 100000}) + "\n")
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a)]), 1)

    def test_two_windows_of_one_project_count_once_and_two_projects_both(self):
        a, b = self.project("alfa"), self.project("beta")
        self.numbers(a, 2)
        self.numbers(b, 1)
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a), ("alfa", "", 2, "claude", a + "/.claude/worktrees/x"),
                                   ("alfa", "", 3, "claude", b)]), 3)
        self.numbers(a + "/sub", 1, root=a)
        self.talk(a + "/sub", a + "/sub")
        self.assertEqual(self.tab([("alfa", "", 1, "claude", a), ("alfa", "", 2, "claude", a + "/sub")]), 2)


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

    def test_a_claude_behind_a_shell_is_found(self):
        child = subprocess.Popen(["bash", "-c", "exec -a claude sleep 30"], cwd=self.b)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        end = time.time() + 5
        while time.time() < end and not Path("/proc/%d/cmdline" % child.pid).read_bytes().startswith(b"claude"):
            time.sleep(0.02)
        self.assertEqual(self.tab([("alfa", "", os.getpid(), "bash", "/")]), 4)
        with mock.patch.object(waits.os, "readlink", side_effect=PermissionError):
            self.assertEqual(self.tab([("alfa", "", os.getpid(), "sudo", self.a)]), 0)     # another account's Claude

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

    def test_a_slow_reading_does_not_put_off_the_next_one(self):
        def slow(entries):
            time.sleep(1.2)
            return {"a": 1}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(w, "WEBTERM_U_STATUS_PATH", Path(d) / "u.json"), \
                mock.patch.object(w, "_owner_u_entries", return_value=[{"id": "a"}]), mock.patch.object(w, "collect_fleet_u", side_effect=slow):
            began = int(time.time())
            w.cmd_webterm_u_collect([])
            got = json.loads((Path(d) / "u.json").read_text())
        self.assertLessEqual(got["ts"], began + 1)
        self.assertLess(got["ts"], time.time() - 1)

    def test_it_keeps_the_last_number_then_drops_it(self):
        with tempfile.TemporaryDirectory() as d:
            self.collect(d, {"a": 2, "b": 1, "gone": 9})
            kept = self.collect(d, {"b": 0})
            self.assertEqual((kept["u"], kept["missed"]), ({"a": 2, "b": 0}, ["a"]))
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
    """The footer is drawn every minute, and asks GitHub for a window at rest every hour only."""

    def asks(self, rest=True, **numbers):
        a = self.project("alfa")
        if numbers:
            self.numbers(a, **numbers)
        with mock.patch.object(statusbar, "_spawn_refresh") as spawn:
            statusbar.tickets_segment(a, now=NOW, home=self.home, rest=rest)
        return spawn.called

    def test_once_an_hour_while_something_waits(self):
        self.assertFalse(self.asks())                      # a new window in which nobody typed yet
        self.assertFalse(self.asks(u=2, age=3500))
        self.assertTrue(self.asks(u=2, age=3700))
        self.assertFalse(self.asks(u=0, age=99000))

    def test_what_could_not_be_read_is_read_again(self):
        self.assertTrue(self.asks(u=0, age=3700, stale_since=NOW - 9000))

    def test_a_window_at_work_as_before(self):
        self.assertTrue(self.asks(rest=False))
        self.assertTrue(self.asks(rest=False, u=0, age=130))
        self.assertFalse(self.asks(rest=False, u=2, age=100))


class TestWho(unittest.TestCase):
    def test_every_tab_names_its_session(self):
        for e in w._owner_u_entries() + p.u_tenant_entries(p.DAVID):
            self.assertTrue(e.get("preferred"), e["id"])


if __name__ == "__main__":
    unittest.main()
