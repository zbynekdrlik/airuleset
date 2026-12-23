"""#1536: after a restart of the box, or a crash, the watchdog starts again exactly the Claude sessions
that ran. Owner, 23.12.2026: "ved ty vies ktore boli zapnute tak ich zapni v ich terminaloch"."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import watchdog
from watchdog import owner_stop
from watchdog import start_again as sr

NOW = 1_800_000_000.0
SHELL = "me@box:~/devel/app$ "


class Tmux:
    """The tmux commands the job uses, on a dict of panes {id: [session, command, folder, screen]}."""

    def __init__(self, panes=None):
        self.panes, self.typed, self.made, self.closing, self.scrolled = dict(panes or {}), [], [], False, False

    def __call__(self, argv, **_kw):
        if "systemctl" in argv[-1]:
            return "stopping\n" if self.closing else "running\n"
        cmd = argv[argv.index("tmux") + 1:]
        target = cmd[cmd.index("-t") + 1] if "-t" in cmd else None
        if cmd[0] == "list-panes":
            names = [n.strip("#{}") for n in cmd[cmd.index("-F") + 1].split("\t")]
            return "".join("\t".join({"pane_id": p, "session_name": v[0], "pane_current_command": v[1],
                                      "pane_current_path": v[2]}.get(n, "") for n in names) + "\n"
                           for p, v in self.panes.items())
        if cmd[0] == "display-message":
            return "1\n" if self.scrolled else "0\n"
        if cmd[0] == "capture-pane":
            return self.panes.get(target, [""] * 4)[3]              # a pane that is gone: tmux prints nothing
        if cmd[0] in ("new-session", "new-window"):
            pane = "%%%d" % (len(self.panes) + 7)
            name = cmd[cmd.index("-s") + 1] if cmd[0] == "new-session" else target.strip("=:")
            self.panes[pane] = [name, "bash", cmd[cmd.index("-c") + 1], SHELL]
            self.made.append((cmd[0], argv))
            return pane + "\n"
        if cmd[0] == "send-keys":
            self.typed.append((target, cmd[-1]))
            return ""
        raise AssertionError(argv)


class _Box(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.sessions = self.home / ".claude" / "sessions"
        self.projects = self.home / ".claude" / "projects"
        self.sessions.mkdir(parents=True)
        self.projects.mkdir()
        self.app = str(self.home / "devel" / "app")
        os.makedirs(self.app)
        self.alive, self.boot, self.state, self.now = set(), "boot-1", {}, NOW
        self.tmux, self.sent, self.latch, self.saved, self.full = Tmux(), [], None, [], False
        self.unconfirmed = False
        owner_stop.reset()
        for target, name, value in (
                (sr, "same_process", lambda pid, start: pid in self.alive),
                (sr, "boot_id", lambda: self.boot),
                (sr, "spread", lambda: 0),
                (sr, "boot_time", lambda: self.booted),
                (owner_stop, "sid_latch", lambda *_a, **_k: self.latch),
                (watchdog, "pane_at_idle_prompt", lambda cap: "❯" in cap),
                (watchdog, "send_verified", self.send)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def send(self, pane, text, **kw):
        self.sent.append((pane, text))
        if self.unconfirmed:            # Claude took it, but its file did not say so in time
            kw["out"]["delivered_unconfirmed"] = True
        return not self.unconfirmed

    def session(self, sid="s1", pid=100, cwd=None, status="busy", tmux="app:@0.%0", said="", **more):
        cwd = cwd or self.app
        os.makedirs(cwd, exist_ok=True)
        (self.sessions / ("%d.json" % pid)).write_text(json.dumps(
            {"pid": pid, "procStart": "5", "sessionId": sid, "cwd": cwd, "status": status, "tmux": tmux,
             "kind": "interactive", "entrypoint": "cli", **more}))
        d = self.projects / watchdog.encode_project_dir(cwd)
        d.mkdir(exist_ok=True)
        t = d / (sid + ".jsonl")
        t.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": said or "work"}}) + "\n")
        os.utime(t, (self.now, self.now))
        self.alive.add(pid)

    def ends(self, pid=100, crash=False):
        self.alive.discard(pid)
        if not crash:
            (self.sessions / ("%d.json" % pid)).unlink()

    def sweep(self, minutes=1):
        self.now += minutes * 60
        def save():
            if not self.full:
                self.saved.append(json.dumps(self.state))
            return not self.full

        if self.full:                   # the next sweep reads what was saved last
            self.state = json.loads(self.saved[-1])
        return (sr.observe(self.state, self.projects, self.now, self.tmux, save)
                + sr.job(self.state, self.projects, self.now, self.tmux, lambda _s: None, save))

    def restart_box(self):
        self.boot, self.alive, self.tmux, self.booted = "boot-2", set(), Tmux(), self.now + 30

    def starts(self):
        return [p for p, k in self.tmux.typed if k == "claude"]


class WhoIsStarted(_Box):
    def test_after_a_restart_of_the_box_the_session_that_ran(self):
        self.session()
        self.sweep()
        self.restart_box()
        self.sweep()
        self.assertEqual(len(self.starts()), 1)
        kind, argv = self.tmux.made[0]
        self.assertEqual((kind, argv[argv.index("-s") + 1], argv[argv.index("-c") + 1]), ("new-session", "app", self.app))
        self.assertEqual(argv[0], "systemd-run")                    # else tmux ends with the watchdog's own service
        self.assertIn("--property=OOMPolicy=continue", argv)

    def test_not_the_one_the_owner_had_closed_before(self):
        self.session()
        self.sweep()
        self.ends()
        self.sweep()
        self.restart_box()
        self.sweep()
        self.assertEqual((self.tmux.typed, self.tmux.made), ([], []))

    def test_a_session_that_the_owner_closes_stays_closed(self):
        self.session()
        self.sweep()
        self.ends()
        self.tmux = Tmux({"%0": ["app", "bash", self.app, SHELL]})
        self.sweep(), self.sweep()
        self.assertEqual(self.tmux.typed, [])

    def test_a_crashed_one_in_its_own_pane(self):
        self.session()
        self.sweep()
        self.ends(crash=True)
        self.tmux = Tmux({"%3": ["other", "bash", "/", SHELL], "%0": ["app", "bash", self.app, SHELL]})
        self.sweep()
        self.assertEqual((self.starts(), self.tmux.made), (["%0"], []))

    def test_sessions_that_end_while_the_box_shuts_down_still_count_as_running(self):
        self.session(), self.session("s2", 101, str(self.home / "devel/two"), tmux="two:@0.%1")
        self.sweep()
        self.tmux.closing = True
        self.ends()
        self.sweep()
        self.ends(101)
        self.sweep()
        self.restart_box()
        self.sweep(), self.sweep()
        self.assertEqual(len(self.starts()), 2)

    def test_a_folder_with_two_sessions_is_left_alone_and_said(self):
        self.session(), self.session("s2", 101)
        self.sweep()
        self.restart_box()
        self.assertIn("had 2 sessions", " ".join(self.sweep()))
        self.assertEqual(self.tmux.made, [])

    def test_two_that_crash_together_in_one_folder_too(self):
        self.session(), self.session("s2", 101)
        self.sweep()
        self.ends(crash=True), self.ends(101, crash=True)
        self.assertIn("had 2 sessions", " ".join(self.sweep()))
        self.assertEqual(self.tmux.made, [])

    def test_one_crashes_while_the_window_of_the_other_is_closed(self):
        """A closed window writes no `/exit`; `claude` could open either of the two."""
        for crashed, closed in ((100, 101), (101, 100)):
            with self.subTest(crashed):
                self.setUp()
                self.session(), self.session("s2", 101, tmux="app:@1.%1")
                self.sweep()
                self.ends(crashed, crash=True), self.ends(closed)
                self.tmux = Tmux({"%0": ["app", "bash", self.app, SHELL], "%1": ["app", "bash", self.app, SHELL]})
                logs = "".join(self.sweep(3))
                self.assertIn("had 2 sessions", logs)
                self.assertNotIn("starts again", logs)
                self.assertEqual(self.tmux.typed, [])

    def test_sessions_without_a_terminal_do_not_count(self):
        self.session(tmux=None), self.session("s2", 101, str(self.home / "x"), kind="bg")
        self.session("s3", 102, str(self.home / "y"), entrypoint="sdk-cli")
        self.sweep()
        self.restart_box()
        self.sweep()
        self.assertEqual(self.tmux.made, [])

    def test_one_the_owner_opened_and_closed_after_the_restart_stays_closed(self):
        self.session()
        self.sweep()
        self.restart_box()
        with mock.patch.object(sr, "spread", return_value=170):
            self.sweep()
            self.session(pid=200)
            self.sweep()
            self.ends(200)
            self.sweep()
        self.sweep(5)
        self.assertEqual((self.tmux.typed, self.tmux.made), ([], []))

    def test_one_the_owner_opened_and_closed_between_two_looks_stays_closed(self):
        self.session()
        self.sweep()
        self.restart_box()
        self.now += 60
        self.session(pid=200)                               # he opens it at once after the start, and leaves it
        self.ends(200)
        self.sweep(), self.sweep()
        self.assertEqual((self.tmux.typed, self.tmux.made), ([], []))

    def test_one_the_owner_closes_right_after_its_start_is_forgotten(self):
        self.session()
        self.sweep()
        self.restart_box()
        self.sweep()
        self.tmux.panes[self.starts()[0]][3] = "loading"
        self.session(pid=200, status="idle", tmux="app:@0." + self.starts()[0])
        self.sweep()
        self.ends(200)
        self.sweep()
        self.assertEqual(sr.waiting(self.state), set())

    def test_nothing_is_typed_when_the_state_cannot_be_saved(self):
        """A full disk: every sweep would find the same restart again."""
        self.session()
        self.sweep()
        self.state[sr.KEY]["live"]["s1"]["status"] = "busy"
        self.saved = [json.dumps(self.state)]
        self.restart_box()
        self.full = True
        self.sweep(), self.sweep()
        self.assertEqual(self.starts(), [])
        self.session(pid=200, status="idle")
        self.tmux = Tmux({"%0": ["app", "claude", self.app, "❯ \n"]})
        self.sweep(), self.sweep()
        self.assertEqual(self.sent, [])
        self.full = False
        self.sweep(), self.sweep()
        self.assertEqual(len(self.sent), 1)

    def test_a_new_conversation_in_the_same_process_is_not_the_end_of_it(self):
        self.session()
        self.sweep()
        self.ends(crash=True)
        self.tmux = Tmux({"%0": ["app", "bash", self.app, SHELL]})
        self.sweep()
        self.tmux.panes["%0"][1:] = ["claude", self.app, "loading"]
        self.session("placeholder", 200, status="idle")     # the id until the old conversation is open
        self.sweep()
        self.assertEqual(list(self.state[sr.KEY]["todo"]), ["s1"])
        self.session("s1", 200, status="idle")
        self.tmux.panes["%0"][3] = "❯ \n"
        self.sweep()
        self.assertEqual((len(self.sent), len(self.starts())), (1, 1))

    def test_closed_by_the_owner_after_an_earlier_crash_of_the_same_session(self):
        """The file of the crashed process stays, and the session goes on under the same id."""
        self.session()
        self.sweep()
        self.ends(crash=True)
        self.session(pid=200)
        self.sweep()
        self.ends(200)
        self.tmux = Tmux({"%0": ["app", "bash", self.app, SHELL]})
        self.sweep()
        self.assertEqual(self.tmux.typed, [])

    def test_a_second_restart_before_it_was_up(self):
        self.session()
        self.sweep()
        self.restart_box()
        self.sweep()
        self.boot, self.tmux = "boot-3", Tmux()
        self.sweep()
        self.assertEqual(len(self.starts()), 1)

    def test_a_second_restart_before_it_was_told_to_go_on(self):
        self.session(status="busy")
        self.sweep()
        self.restart_box()
        self.sweep()
        self.tmux.panes[self.starts()[0]][3] = "loading"
        self.session(pid=200, status="idle")
        self.sweep()
        self.assertEqual(self.sent, [])
        self.restart_box()
        self.boot = "boot-3"
        self.sweep()
        self.assertEqual(self.state[sr.KEY]["todo"]["s1"]["status"], "busy")

    def test_the_first_run_ever_starts_nothing(self):
        self.session()
        self.ends(crash=True)
        self.sweep()
        self.assertEqual(self.tmux.made + self.tmux.typed, [])
        self.assertEqual(self.state, {})                    # and nothing is kept where no session runs


class HowItIsStarted(_Box):
    def crash(self, screen=SHELL, command="bash", folder=None):
        self.session()
        self.sweep()
        self.ends(crash=True)
        self.tmux = Tmux({"%0": ["app", command, folder or self.app, screen]})

    def test_never_into_a_line_somebody_types(self):
        self.crash(screen=SHELL + "git sta")
        self.sweep()
        self.assertEqual((self.tmux.typed, self.tmux.made), ([], []))       # perhaps the owner is starting it

    def test_a_pane_that_runs_something_else_gets_a_window_beside_it(self):
        self.crash(command="vim")
        self.sweep()
        self.assertEqual([k for k, _a in self.tmux.made], ["new-window"])
        self.assertNotIn("%0", self.starts())

    def test_the_journal_names_the_cause_that_the_shell_printed(self):
        for screen, cause in (("Segmentation fault (core dumped)\n" + SHELL, " (Segmentation fault)"),
                              ("Killed\n" + SHELL, " (Killed)"), (SHELL, ""),
                              ("Killed\n" + "$ make\n" * 9 + SHELL, "")):        # of something long ago
            with self.subTest(screen):
                self.setUp()
                self.crash(screen=screen)
                self.assertIn("ended by a crash%s, starts again" % cause, "".join(self.sweep()))

    def test_typed_once_and_never_again(self):
        """The owner may start it and close it again between two sweeps."""
        self.crash()
        for _ in range(6):
            self.sweep(2)
        self.assertEqual(len(self.starts()), 1)

    def test_not_while_somebody_scrolls_there(self):
        self.crash()
        self.tmux.scrolled = True
        self.sweep()
        self.assertEqual(self.tmux.typed, [])
        self.tmux.scrolled = False
        self.sweep()
        self.assertEqual(self.starts(), ["%0"])

    def test_not_without_its_folder(self):
        """tmux would open the home instead, and Claude would start there."""
        self.crash(command="vim")
        os.rename(self.app, self.app + ".away")
        self.sweep()
        self.assertEqual(self.tmux.made, [])

    def test_a_pane_that_a_grouped_tmux_session_lists_under_another_name(self):
        self.crash()
        self.tmux.panes["%0"][0] = "app-clone"
        self.sweep()
        self.assertEqual((self.starts(), self.tmux.made), (["%0"], []))

    def test_what_was_typed_is_saved_at_once(self):
        """A sweep can be cut off after it; the next one must not type a second Claude."""
        self.crash()
        self.sweep()
        self.assertTrue(json.loads(self.saved[-1])[sr.KEY]["todo"]["s1"]["typed"])

    def test_it_gives_up_after_a_quarter_of_an_hour(self):
        self.crash()
        self.sweep()
        self.assertIn("gave up", " ".join(self.sweep(20)))
        n = len(self.starts())
        self.sweep(), self.sweep()
        self.assertEqual(len(self.starts()), n)

    def test_the_third_crash_in_an_hour_is_the_last(self):
        self.tmux = Tmux({"%0": ["app", "bash", self.app, SHELL]})
        lines = []
        for n in range(3):
            self.session(pid=100 + n, status="idle")
            self.sweep()
            self.ends(100 + n, crash=True)
            lines = self.sweep()
        self.assertEqual(len(self.starts()), 2)
        self.assertIn("3 crashes within an hour", " ".join(lines))

    def test_the_accounts_of_a_box_do_not_start_at_the_same_moment(self):
        self.session()
        self.sweep()
        self.restart_box()
        with mock.patch.object(sr, "spread", return_value=120):
            self.sweep(), self.sweep()
            self.assertEqual(self.starts(), [])
            self.sweep()
        self.assertEqual(len(self.starts()), 1)

    def test_the_sessions_of_one_account_start_one_after_another(self):
        for n in range(3):
            self.session("s%d" % n, 100 + n, str(self.home / ("p%d" % n)), tmux="p%d:@0.%%%d" % (n, n))
        self.sweep()
        self.restart_box()
        for n in (1, 2, 3):
            self.sweep()
            self.assertEqual(len(self.starts()), n)

    def test_the_last_of_twenty_gets_its_turn_too(self):
        for n in range(20):
            self.session("s%d" % n, 100 + n, str(self.home / ("p%d" % n)), tmux="p%d:@0.%%%d" % (n, n))
        self.sweep()
        self.restart_box()
        for _ in range(21):
            self.sweep()
        self.assertEqual(len(self.starts()), 20)

    def test_the_question_about_a_summary_gets_the_full_session(self):
        self.crash()
        self.sweep()
        self.tmux.panes["%0"][1:] = ["claude", self.app, "This session is large\n ❯ 1. Resume from summary (recommended)\n"
                                     "   2. Resume full session as-is\n   3. Don't ask me again\n"]
        self.sweep()
        self.assertEqual(self.tmux.typed[-1], ("%0", "2"))
        self.assertEqual(self.sent, [])

    def test_a_conversation_about_that_question_is_not_the_question(self):
        self.crash()
        self.sweep()
        n = len(self.tmux.typed)
        self.tmux.panes["%0"][1:] = ["claude", self.app, "● It asked:\n ❯ 1. Resume from summary (recommended)\n"
                                     "   2. Resume full session as-is\n────\n❯ my draft\n────\n"]
        self.sweep()
        self.assertEqual(len(self.tmux.typed), n)


class WhoGoesOn(_Box):
    def back(self, status="busy", said="", why="restart", marks=None):
        self.session(status=status, said=said)
        self.sweep()
        if why == "restart":
            self.restart_box()
        else:
            self.ends(crash=True)
            self.tmux = Tmux({"%0": ["app", "bash", self.app, SHELL]})
        self.sweep()
        pane = self.starts()[-1]
        self.session(pid=200, status="idle", tmux="app:@0." + pane, said=said)
        self.tmux.panes[pane][1:] = ["claude", self.app, "❯ \n"]
        with mock.patch.object(watchdog, "scan_goal_markers", return_value=(0, marks)):
            self.sweep(), self.sweep()
        return pane

    def test_a_session_that_worked_is_told_once(self):
        pane = self.back("busy")
        self.assertEqual([p for p, _t in self.sent], [pane])
        self.assertIn("restarted", self.sent[0][1])

    def test_a_prompt_that_was_taken_but_not_confirmed_is_not_sent_again(self):
        self.unconfirmed = True
        self.back("busy")
        self.assertEqual(len(self.sent), 1)

    def test_one_whose_own_command_ran_in_the_background_too(self):
        self.back("shell")
        self.assertEqual(len(self.sent), 1)

    def test_a_crash_is_called_a_crash(self):
        self.back(why="crash")
        self.assertIn("ended unexpectedly", self.sent[0][1])

    def test_one_that_had_finished_or_waited_for_the_owner_is_only_started(self):
        self.back("idle")
        self.assertEqual(self.sent, [])
        self.assertEqual(sr.waiting(self.state), set())

    def test_an_armed_goal_goes_on(self):
        self.back("idle", marks={"state": "set"})
        self.assertEqual(len(self.sent), 1)

    def test_one_the_owner_paused_for_the_restart_goes_on(self):
        self.back("idle", said="potrebujem restartovat tento pc, pauzni sa")
        self.assertEqual(len(self.sent), 1)

    def test_a_word_about_some_other_restart_is_no_pause(self):
        self.back("idle", said="restartni OBS")
        self.assertEqual(self.sent, [])

    def test_a_pause_for_a_restart_means_nothing_after_a_crash(self):
        self.back("idle", said="potrebujem restartovat tento pc, pauzni sa", why="crash")
        self.assertEqual(self.sent, [])

    def test_another_session_in_the_same_folder_gets_nothing(self):
        self.session()
        self.sweep()
        self.restart_box()
        self.session("other", 200, status="idle")
        self.tmux = Tmux({"%0": ["app", "claude", self.app, "❯ \n"]})
        self.sweep()
        self.assertEqual((self.sent, self.starts()), ([], []))

    def test_one_the_owner_stopped_does_not(self):
        self.latch = {"fact": "stop"}
        self.back("busy")
        self.assertEqual(self.sent, [])

    def test_one_the_owner_opened_himself_after_the_restart_goes_on_too(self):
        self.session()
        self.sweep()
        self.restart_box()
        self.session(pid=200, status="idle")
        self.tmux = Tmux({"%0": ["app", "claude", self.app, "❯ \n"]})
        self.sweep()
        self.assertEqual((self.starts(), len(self.sent)), ([], 1))


class TheOwnersStop(_Box):
    def test_a_crash_is_not_taken_for_a_session_the_owner_left(self):
        """The exit scan latches a pane at a bare shell, and a latched pane gets no keystroke."""
        self.session()
        self.sweep()
        self.ends(crash=True)
        sr.observe(self.state, self.projects, self.now + 60, self.tmux, lambda: True)
        t = self.projects / watchdog.encode_project_dir(self.app) / "s1.jsonl"
        with mock.patch.object(owner_stop, "_exits", return_value=[(self.app, t)]), \
                mock.patch.object(owner_stop, "_all_panes", return_value=([], [], {})):
            owner_stop.refresh(self.state, [], self.projects, self.now + 60, run=self.tmux)
            self.assertNotIn("s1", self.state.get(owner_stop.STATE_KEY) or {})
            self.state[sr.KEY]["todo"] = {}
            owner_stop.refresh(self.state, [], self.projects, self.now + 60, run=self.tmux)
            self.assertIn("s1", self.state[owner_stop.STATE_KEY])


class AFault(_Box):
    def test_it_never_stops_the_sweep(self):
        with mock.patch.object(sr, "boot_id", side_effect=OSError("no /proc")):
            self.assertIn("no /proc", " ".join(sr.observe(self.state, self.projects, NOW, self.tmux, lambda: None)))


class RealFacts(unittest.TestCase):
    def test_the_boot_id_and_a_spread_below_three_minutes(self):
        self.assertRegex(sr.boot_id(), r"^[0-9a-f-]{36}$")
        self.assertTrue(0 <= sr.spread() < 180)
        self.assertTrue(0 < sr.boot_time() < time.time())

    def test_a_box_that_shuts_down_is_seen_with_the_real_runner(self):
        """`systemctl is-system-running` fails then, and the runner drops what a failed command printed."""
        with tempfile.TemporaryDirectory() as d:
            Path(d, "systemctl").write_text("#!/bin/sh\necho stopping\nexit 1\n")
            os.chmod(Path(d, "systemctl"), 0o755)
            with mock.patch.dict(os.environ, PATH=d + ":" + os.environ["PATH"]):
                self.assertTrue(sr.closing(watchdog._default_run))

    def test_a_broken_record_is_no_session(self):
        with tempfile.TemporaryDirectory() as d:
            for i, text in enumerate(("{", "[]", '{"pid": "x"}', json.dumps({"pid": os.getpid(), "tmux": 5}))):
                Path(d, "%d.json" % i).write_text(text)
            self.assertEqual(sr.sessions(Path(d)), ({}, set()))
        self.assertEqual(sr.sessions(Path(d, "gone")), ({}, set()))


class SomebodyIsThere(_Box):
    def crash(self, screen, *others):
        self.tmux.panes["%0"] = ["app", "claude", self.app, "\u276f "]
        self.session()
        self.sweep()
        self.ends(crash=True)
        self.tmux.panes["%0"][1:] = ["bash", self.app, screen]
        for n, pane in enumerate(others):
            self.tmux.panes["%%%d" % (n + 1)] = pane

    def test_a_person_who_types_in_its_terminal_is_waited_for(self):
        """An empty shell beside it is no way around them: the conversation would open twice."""
        self.crash(SHELL + "clau", ["app", "bash", self.app, SHELL])
        self.sweep()
        self.assertEqual((self.tmux.typed, self.tmux.made), ([], []))
        self.tmux.panes["%0"][3] = SHELL
        self.sweep()
        self.assertEqual(self.tmux.typed, [("%0", "claude"), ("%0", "Enter")])

    def left(self, seconds):
        """`/exit` so long after the last sweep, as Claude Code keeps it in its history."""
        with (self.home / ".claude" / "history.jsonl").open("a") as f:
            f.write(json.dumps({"display": "/exit", "timestamp": int((self.now + seconds) * 1000),
                                "project": self.app, "sessionId": "s1"}) + "\n")

    def test_opened_and_left_between_two_sweeps_stays_closed(self):
        self.crash(SHELL)
        self.left(30)
        self.sweep()
        self.assertEqual((self.tmux.typed, sr.waiting(self.state)), ([], set()))

    def test_left_just_before_the_box_restarted_stays_closed(self):
        self.session()
        self.sweep()
        self.left(20)
        self.restart_box()
        self.sweep(3)
        self.assertEqual((self.tmux.made, sr.waiting(self.state)), ([], set()))

    def test_one_of_two_in_a_folder_left_just_before_the_restart(self):
        """`claude` would open the newest conversation of the folder, perhaps the one that was left."""
        self.session()
        self.session(sid="s2", pid=101, tmux="app:@1.%1")
        self.sweep()
        self.left(20)
        self.restart_box()
        logs = self.sweep(3)
        self.assertEqual((self.tmux.made, sr.waiting(self.state)), ([], set()))
        self.assertIn("open them by hand", "".join(logs))

    def test_a_claude_somebody_started_after_the_restart_is_waited_for(self):
        self.session(tmux="app:@0.%7")
        self.sweep()
        self.restart_box()
        self.tmux.panes["%0"] = ["app", "claude", self.app, ""]        # its record comes a moment later
        self.sweep(3)
        self.assertEqual((self.tmux.typed, self.tmux.made), ([], []))

    def test_left_and_opened_again_earlier_is_no_reason(self):
        self.session()
        self.left(20)
        self.sweep()
        self.restart_box()
        self.sweep(3)
        self.assertEqual(len(self.tmux.made), 1)

    def test_a_claude_that_was_just_started_there_is_waited_for(self):
        self.crash(SHELL, ["app", "bash", self.app, SHELL])
        self.tmux.panes["%0"][1] = "claude"
        self.sweep()
        self.assertEqual((self.tmux.typed, self.tmux.made), ([], []))


class TheWholeSweep(_Box):
    """The sweep as the timer runs it, with the real owner-stop latch."""

    def setUp(self):
        real = owner_stop.sid_latch
        super().setUp()
        for p in (mock.patch.object(owner_stop, "sid_latch", real), mock.patch.object(time, "sleep")):
            p.start()
            self.addCleanup(p.stop)
        self.tmux.panes["%0"] = ["app", "claude", self.app, "\u276f "]

    def whole(self, *pane):
        """One sweep; ``pane`` is what %0 shows from now on."""
        def tmux(argv, *_a, **_kw):
            try:
                return self.tmux(argv) if "tmux" in argv or "systemctl" in argv[-1] else ""
            except AssertionError:
                return ""

        self.now += 60
        if pane:
            self.tmux.panes["%0"][1:] = pane
        logs = watchdog.run_once(
            now=self.now, run=tmux, send_fn=lambda *_a, **_k: None, projects_dir=self.projects,
            state_path=self.home / "state.json", pending_prefix=str(self.home / "pending-"),
            burn_snapshot_path=self.home / "snap.jsonl")
        self.state = json.loads((self.home / "state.json").read_text())
        return [x for x in logs if "start-again" in x or "withheld" in x]

    def crash(self):
        self.whole()
        self.ends(crash=True)
        return self.whole("bash", self.app, SHELL)

    def test_a_crash(self):
        """The first real one on dev1: the job got no pause function from the sweep, typed `claude` and
        ended there without Enter. Every other test here hands it one."""
        self.session()
        logs = self.crash()
        self.assertEqual([k for _p, k in self.tmux.typed], ["claude", "Enter"], logs)

    def test_a_session_the_owner_had_stopped_opens_again_and_gets_no_prompt(self):
        """The latch forbids machine keystrokes there; it must not keep the session closed."""
        self.session(said="pauzni sa")
        logs = self.crash()
        self.assertEqual([k for _p, k in self.tmux.typed], ["claude", "Enter"], logs)
        self.session(pid=200, said="pauzni sa")
        logs = self.whole("claude", self.app, "\u276f 1. Resume from summary (instant)\n  2. Resume full session as-is\n")
        self.assertIn(("%0", "2"), self.tmux.typed, logs)
        logs = self.whole("claude", self.app, "\u276f ")
        self.assertEqual((self.sent, sr.waiting(self.state)), ([], set()), logs)


if __name__ == "__main__":
    unittest.main()
