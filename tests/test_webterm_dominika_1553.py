"""#1553 (owner 24.12.2026): Dominika's webterm shows ONE window, presenter's, out of the owner's
tmux session on a shared account; and that window stays the owner's for every notice."""
import fcntl
import os
import struct
import subprocess
import sys
import termios
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cli_cloudflare_dns as dns  # noqa: E402
import cli_drop_gateway as dg  # noqa: E402
import cli_forced_command_reconcile as fc  # noqa: E402
import cli_webterm as w  # noqa: E402
import cli_webterm_access as access  # noqa: E402
import cli_webterm_only as wo  # noqa: E402
import cli_webterm_profiles as p  # noqa: E402
import notify  # noqa: E402
import test_tmux_revive_1256 as base  # noqa: E402

DIR = "devel/presenter"


class OneWindow(base._RealTmux):
    """The real attach command in a real terminal, beside an owner's session with two projects."""

    def setUp(self):
        super().setUp()
        for d in ("devel/presenter/presenter-dev2/.git", "devel/bakery", "devel/presenter-old"):
            os.makedirs(os.path.join(self.home, d))
        self.start_server("zbynek")
        self.tmux("respawn-pane", "-k", "-t", "zbynek:0", "-c", self.home + "/devel/bakery", "sleep 300")
        self.other = self.window("devel/presenter-old")
        self.presenter = self.window("devel/presenter/presenter-dev2")
        self.tmux("select-window", "-t", "zbynek:0")

    def window(self, rel):
        r = self.tmux("new-window", "-d", "-P", "-F", "#{window_id}", "-t", "zbynek:", "-c", os.path.join(self.home, rel), "sleep 300")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def connect(self, window_dir=DIR, who="dominika", **env):
        before = len(self.clients())
        body = base._scope(w._remote_command(who, start_dir_chain=[DIR + "/presenter-dev2"], window_dir=window_dir), self.sock)
        master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 176, 0, 0))
        proc = subprocess.Popen(["sh", "-c", body], stdin=slave, stdout=slave, stderr=slave, env=dict(self.env, **env),
                                close_fds=True, start_new_session=True)
        os.close(slave)
        self._clients.append((proc, master))
        if "SSH_ORIGINAL_COMMAND" in env:
            proc.wait(timeout=8)
            try:
                return os.read(master, 65536).decode()
            except OSError:
                return ""                       # it ended without a word
        deadline = time.time() + 8
        while time.time() < deadline:
            if len(self.clients()) > before:
                return None
            time.sleep(0.1)
        self.fail("the tab never attached")

    def clients(self):
        return self.tmux("list-clients", "-F", "#{client_session}").stdout.split()

    def paths(self):
        return self.tmux("list-panes", "-s", "-t", "=dominika", "-F", "#{pane_current_path}").stdout.split()

    def shown(self):
        return self.tmux("display-message", "-p", "-t", "=dominika:", "#{window_id}").stdout.strip()

    def claude(self):
        fake = os.path.join(self.dir, "claude")
        if not os.path.lexists(fake):
            os.symlink("/bin/sleep", fake)
        return fake + " 300"

    def windows(self, session="dominika"):
        return self.tmux("list-windows", "-t", "=" + session, "-F", "#{window_id}").stdout.split()

    def test_the_tab_holds_the_presenter_window_and_nothing_else(self):
        self.connect()
        self.assertEqual(self.windows(), [self.presenter])
        self.assertIn("dominika", self.tmux("list-clients", "-F", "#{client_session}").stdout)
        self.assertEqual(len(self.windows("zbynek")), 3)

    def test_connecting_again_adds_nothing(self):
        self.connect()
        self.connect()
        self.assertEqual(self.windows(), [self.presenter])

    def test_a_new_window_of_the_project_replaces_a_closed_one(self):
        self.connect()
        self.tmux("new-window", "-d", "-t", "dominika:", "-c", self.home, "sleep 300")      # a shell of her own
        self.tmux("kill-window", "-t", self.presenter)
        again = self.window("devel/presenter")
        self.connect()
        self.assertIn(again, self.windows())
        self.assertEqual(self.tmux("display-message", "-p", "-t", "=dominika:", "#{window_id}").stdout.strip(), again)

    def test_the_window_with_claude_in_it_wins(self):
        fake = os.path.join(self.dir, "claude")
        os.symlink("/bin/sleep", fake)
        r = self.tmux("new-window", "-d", "-P", "-F", "#{window_id}", "-t", "zbynek:", "-c", self.home + "/devel/presenter", fake + " 300")
        for _ in range(50):
            if "claude" in self.tmux("list-panes", "-a", "-F", "#{pane_current_command}").stdout.split():
                break
            time.sleep(0.1)
        self.connect()
        self.assertEqual(self.windows(), [r.stdout.strip()])

    def test_without_the_window_the_tab_opens_the_projects_folder(self):
        self.tmux("kill-window", "-t", self.presenter)
        self.connect()
        self.assertEqual(self.tmux("list-panes", "-s", "-t", "=dominika", "-F", "#{pane_current_path}").stdout.split(),
                         [self.home + "/devel/presenter/presenter-dev2"])
        self.assertNotIn(self.other, self.windows())

    def test_reading_for_the_phone_makes_no_session(self):
        self.assertEqual(self.connect(SSH_ORIGINAL_COMMAND="wt-capture"), "")
        self.assertEqual(self.tmux("has-session", "-t", "=dominika").returncode, 1)

    def test_a_lone_session_of_somebody_else_is_never_opened(self):
        self.tmux("kill-window", "-t", self.presenter)
        self.tmux("rename-session", "-t", "zbynek", "bakery")
        self.assertEqual(self.connect(SSH_ORIGINAL_COMMAND="wt-capture"), "")
        self.connect()
        self.assertEqual(self.clients(), ["dominika"])

    def test_no_key_leads_to_the_other_sessions(self):
        self.connect()
        for key in (b"\x02)", b"\x02s", b"\x02(", b"\x02c"):
            os.write(self._clients[-1][1], key)
        time.sleep(0.5)
        self.assertEqual(self.clients(), ["dominika"])
        self.assertEqual(self.windows(), [self.presenter])
        self.assertEqual(self.tmux("show-options", "-t", "=zbynek:", "-v", "key-table").stdout.strip(), "")

    def test_no_mouse_menu_leads_away_or_closes_the_owners_window(self):
        self.connect()
        for where in (b"10;20;10", b"2;2;50", b"0;2;50"):       # Alt + right on the pane, right and left on the status line
            for key in (b"\x1b[<" + where + b"M", b"X", b"n", b"\x1b[<" + where + b"m"):
                os.write(self._clients[-1][1], key)
                time.sleep(0.1)
        time.sleep(0.4)
        self.assertEqual((self.clients(), self.windows()), (["dominika"], [self.presenter]))
        self.assertEqual(len(self.windows("zbynek")), 3)

    def test_the_owner_who_steps_into_that_session_gets_out_again(self):
        self.connect()
        self.connect(window_dir=None, who="zbynek")
        for key, there in ((b")", ["dominika", "dominika"]), (b"x", ["dominika", "zbynek"])):
            os.write(self._clients[-1][1], b"\x02")
            time.sleep(0.1)
            os.write(self._clients[-1][1], key)
            time.sleep(0.4)
            self.assertEqual(sorted(self.clients()), there)

    def test_a_tmux_shortcut_types_nothing_into_the_window(self):
        keys = os.path.join(self.dir, "keys")
        self.tmux("respawn-pane", "-k", "-t", self.presenter, "-c", self.home + "/devel/presenter", "stty raw -echo; exec cat > " + keys)
        self.connect()
        time.sleep(0.5)
        for key in (b"\x02", b"s", b"\x02", b"n", b"ok"):
            os.write(self._clients[-1][1], key)
            time.sleep(0.1)
        time.sleep(0.4)
        with open(keys, "rb") as f:
            self.assertEqual(f.read(), b"ok")

    def test_the_tab_ends_with_its_window_whatever_the_server_says(self):
        self.tmux("set-option", "-g", "detach-on-destroy", "off")
        self.connect()
        self.tmux("kill-window", "-t", self.presenter)
        time.sleep(0.5)
        self.assertEqual(self.clients(), [])

    def test_the_phone_reads_only_the_projects_window(self):
        self.connect()
        self.assertNotEqual(self.connect(SSH_ORIGINAL_COMMAND="wt-capture"), "")
        self.tmux("respawn-pane", "-k", "-t", self.presenter, "-c", self.home + "/devel/bakery", "sleep 300")
        self.assertEqual(self.connect(SSH_ORIGINAL_COMMAND="wt-capture"), "")

    def test_a_window_the_owner_took_for_something_else_leaves_the_tab(self):
        self.connect()
        self.tmux("respawn-pane", "-k", "-t", self.presenter, "-c", self.home + "/devel/bakery", "sleep 300")
        self.connect()                          # no presenter window at all: a shell in its folder
        self.assertNotIn(self.presenter, self.windows())
        self.assertEqual(self.paths(), [self.home + "/devel/presenter/presenter-dev2"])
        again = self.window("devel/presenter/presenter-dev2")
        self.connect()
        self.assertEqual(self.shown(), again)
        self.assertNotIn(self.presenter, self.windows())
        self.assertIn(self.presenter, self.windows("zbynek"))

    def test_the_owners_claude_goes_before_one_started_in_the_tab(self):
        self.tmux("kill-window", "-t", self.presenter)
        self.connect()
        self.tmux("respawn-pane", "-k", "-t", "=dominika:", "-c", self.home + "/devel/presenter/presenter-dev2", self.claude())
        r = self.tmux("new-window", "-d", "-P", "-F", "#{window_id}", "-t", "zbynek:", "-c", self.home + "/devel/presenter", self.claude())
        for _ in range(50):
            if self.tmux("list-panes", "-a", "-F", "#{pane_current_command}").stdout.split().count("claude") == 2:
                break
            time.sleep(0.1)
        self.connect()
        self.assertEqual(self.shown(), r.stdout.strip())

    def test_the_owner_never_lands_in_that_session(self):
        self.assertIn("dominika", w.HUMAN_SESSION_NAMES)


class TheLane(unittest.TestCase):
    def test_one_tab_with_its_own_key(self):
        (e,) = w.webterm_inventory(profile=p.DOMINIKA)
        self.assertEqual((e["id"], e["user"], e["host"], e["window_dir"]), ("presenter", "newlevel", p.CODEX_HOST, DIR))
        self.assertEqual(w.WEBTERM_DASHBOARD_TABS["dominika"], ["presenter"])
        self.assertIn("webterm_dominika", e["identity"])
        self.assertNotIn("u_tenant", e)
        self.assertIn("L=devel/presenter; ", w.build_connect_argv(e)[-1])

    def test_the_address_comes_from_the_private_file(self):
        spec = access.WEBTERM_ACCESS_APPS["dominika"]
        self.assertEqual(spec["hostname"], "dominika.newlevel.media")
        source = Path(access.__file__).read_text(encoding="utf-8")
        self.assertIn('private_people("dominika")', source)
        with mock.patch.object(access, "WEBTERM_PEOPLE_FILE", "/nowhere/people.json"):
            self.assertEqual(access.private_people("dominika"), [])        # and an empty list lets nobody in

    def test_the_private_file_is_read(self):
        import json
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            json.dump({"dominika": ["a@example.org"]}, f)
            f.flush()
            with mock.patch.object(access, "WEBTERM_PEOPLE_FILE", f.name):
                self.assertEqual(access.private_people("dominika"), ["a@example.org"])
                self.assertEqual(access.private_people("nobody"), [])

    def test_a_broken_private_file_lets_nobody_in_and_breaks_nothing(self):
        import contextlib
        import io
        import tempfile
        for text in ("{", '{"dominika": "a@example.org"}', '{"dominika": [1]}', "[]"):
            said = io.StringIO()
            with tempfile.NamedTemporaryFile("w", suffix=".json") as f, contextlib.redirect_stderr(said):
                f.write(text)
                f.flush()
                with mock.patch.object(access, "WEBTERM_PEOPLE_FILE", f.name):
                    self.assertEqual(access.private_people("dominika"), [], text)
            self.assertIn("webterm people", said.getvalue(), text)

    def test_the_name_waits_for_the_login(self):
        (r,) = [r for r in dns.MANAGED_RECORDS if r["name"] == "dominika.newlevel.media"]
        self.assertEqual(r["requires_access_hostname"], r["name"])

    def test_only_the_upload_page_of_that_account_opens(self):
        with mock.patch.dict(access.WEBTERM_ACCESS_APPS["dominika"], allowed_emails=["a@example.org"]):
            mine = [inv for mails, inv in dg._webterm_readers() if "a@example.org" in mails]
        self.assertEqual([[(e["user"], e["host"]) for e in inv] for inv in mine], [[("newlevel", p.CODEX_HOST)]])


class TheBakedLine(unittest.TestCase):
    def line(self):
        (e,) = p.dominika_inventory()
        return wo.lane_key_line(e, wo.WEBTERM_CONTROLLER_LANE_PUBKEYS["dominika"])

    def test_an_install_on_the_box_keeps_the_one_window(self):
        line = self.line()
        self.assertTrue(line.startswith('restrict,pty,command="P=dominika; '), line[:60])
        self.assertIn("L=devel/presenter; ", line)
        self.assertEqual(fc.plan(line + "\n", "newlevel"), (line + "\n", 0))
        text, changed = fc.plan(line.replace("select-window", "select-windowx") + "\n", "newlevel")
        self.assertEqual((text, changed), (line + "\n", 1))

    def test_every_other_line_is_as_before(self):
        for who in ("zbynek", "marek", "david"):
            cmd = w._remote_command(who, user="newlevel")
            self.assertNotIn("link-window", cmd)
            self.assertEqual(fc.desired_command(cmd, "newlevel"), cmd)


class TheWindowStaysTheOwners(unittest.TestCase):
    def test_a_notice_from_that_window_goes_to_the_owner(self):
        def tmux(argv, **_kw):
            return subprocess.CompletedProcess(argv, 0, "" if argv[-1] == "#{session_group}" else "dominika\n", "")
        env = {k: v for k, v in os.environ.items() if k != "AIRULESET_NOTIFY_OWNER"}
        with mock.patch.dict(os.environ, dict(env, TMUX="x"), clear=True), \
                mock.patch.object(notify, "_current_user", return_value="newlevel"), \
                mock.patch.object(notify.subprocess, "run", tmux):
            self.assertEqual(notify.resolve_owner(), "zbynek")

    def test_the_watchdog_says_the_same(self):
        from watchdog.tmux_io import pane_owner
        said = pane_owner("%16", lambda argv: "" if argv[-1] == "#{session_group}" else "dominika\n")
        self.assertEqual(notify.stream_redirect(said), "zbynek")

    def test_after_a_restart_claude_starts_in_the_owners_session(self):
        import json
        import tempfile
        from watchdog import start_again
        with tempfile.TemporaryDirectory() as d, mock.patch.object(start_again, "same_process", return_value=True):
            Path(d, "1.json").write_text(json.dumps({"kind": "interactive", "tmux": "dominika:@16.%16", "cwd": "/x",
                                                     "pid": 1, "procStart": "1", "sessionId": "s"}))
            live, _dead = start_again.sessions(Path(d))
        self.assertEqual(live["s"]["session"], "zbynek")
        # pane ids begin again after a reboot, and her tab may be there first
        listed = "%0\tdominika\tbash\t/x\n%0\tzbynek\tbash\t/x\n%1\tdominika\tbash\t/x\n"
        self.assertEqual([f[:2] for f in start_again._panes(lambda argv: listed)], [["%0", "zbynek"]])


if __name__ == "__main__":
    unittest.main()
