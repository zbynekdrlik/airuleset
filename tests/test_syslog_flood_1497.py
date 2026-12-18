"""#1497: dev1's syslog grew ~11 MB/min from api-watchdog drain rows.

Two causes, two locks:
* the #925-C rsyslog quiet rule was installed only on shared-stream boxes, so
  the many-account workstations (dev1, dev2) forwarded every watchdog line to
  /var/log/syslog. The disk-guard root leg now installs it there and restarts
  rsyslog until the running daemon is newer than the rule file.
* `execute_drain` printed one SKIP line per skipped row; at critical level a
  /tmp with thousands of foreign entries gave thousands of lines per poll per
  account. A rung now prints a few SKIP rows and one SKIP-MORE count line.
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_disk_guard_root as root  # noqa: E402
import cli_fleet  # noqa: E402
import cli_resource_guards as rg  # noqa: E402
from watchdog import disk_guard as dg  # noqa: E402

RULE = ':programname, isequal, "api-watchdog" stop'


class QuietRuleOnWorkstations(unittest.TestCase):

    def test_dev1_and_dev2_declare_the_quiet_rule(self):
        hosts = {h["name"]: h for h in cli_fleet.DISK_GUARD_ROOT_HOSTS}
        self.assertIs(hosts["dev1"].get("syslog_quiet"), True)
        self.assertIs(hosts["dev2"].get("syslog_quiet"), True)
        # subdev gets it from the shared-stream resource guards (#925-C): one writer
        self.assertFalse(hosts["subdev"].get("syslog_quiet"))

    def test_the_apply_installs_the_managed_rule_and_reads_it_back(self):
        script = root.build_apply_script(drain=False, syslog_quiet=True)
        self.assertIn("_install %s 0644 <<'" % rg.RSYSLOG_QUIET_PATH, script)
        self.assertIn(rg.render_rsyslog_quiet().rstrip("\n"), script)
        self.assertIn("rsyslogd -N1", script)
        self.assertIn("systemctl restart rsyslog.service", script)
        self.assertIn("grep -qxF", script)
        self.assertIn(RULE, script)
        self.assertIn("VERIFY FAIL: rsyslog quiet rule", script)

    def test_a_host_without_the_flag_gets_no_rule(self):
        script = root.build_apply_script(drain=False)
        self.assertNotIn(rg.RSYSLOG_QUIET_PATH, script)
        self.assertNotIn("rsyslogd -N1", script)


class ProvisionPassesTheFlag(unittest.TestCase):

    def _remote_cmd(self, extra):
        calls = []

        def fake_run(argv, **kw):
            calls.append(argv)

            class R:
                returncode = 0
                stdout = ""
                stderr = ""
            return R()
        host = dict({"name": "ws", "host": "192.0.2.7", "admin_user": "u", "sudo": True,
                     "identity": "~/id_test"}, **extra)
        root.provision_disk_guard_root(hosts=[host], run=fake_run)
        return calls[0][-1]

    def test_a_flagged_host_gets_the_rule_and_an_unflagged_one_does_not(self):
        flagged = self._remote_cmd({"syslog_quiet": True})
        self.assertIn(rg.RSYSLOG_QUIET_PATH, flagged)
        self.assertIn("rsyslogd -N1", flagged)
        plain = self._remote_cmd({})
        self.assertNotIn(rg.RSYSLOG_QUIET_PATH, plain)
        self.assertNotIn("rsyslogd -N1", plain)


def _run_leaf(tmp, mtime, started, n1_rc=0, restart_rc=0, restart_touch=False):
    """Run the leaf's step + read-back under stubs: the rule file lives in a
    scratch dir, `systemctl show` answers `started` (or nothing), and every
    restart is recorded."""
    import cli_syslog_quiet as sq
    rule = Path(tmp) / "30-airuleset-watchdog-quiet.conf"
    rule.write_text(rg.render_rsyslog_quiet())
    os.utime(rule, (mtime, mtime))
    stubs = Path(tmp) / "bin"
    stubs.mkdir()
    log = Path(tmp) / "calls.log"
    (stubs / "systemctl").write_text(
        "#!/bin/bash\necho \"systemctl $*\" >> %s\n"
        "case \"$1\" in\n"
        "  show) if [ -f %s/started ]; then echo \"@$(cat %s/started)\";\n"
        "        elif [ -n \"$SQ_STARTED\" ]; then echo \"@$SQ_STARTED\"; fi; exit 0;;\n"
        "  restart) { [ \"$SQ_RESTART_RC\" = 0 ] || [ -n \"$SQ_RESTART_TOUCH\" ]; } &&"
        " echo \"$(date +%%s)\" > %s/started;"
        " exit \"$SQ_RESTART_RC\";;\n"
        "esac\n" % (log, tmp, tmp, tmp))
    (stubs / "rsyslogd").write_text(
        "#!/bin/bash\necho \"rsyslogd $*\" >> %s\nexit \"$SQ_N1_RC\"\n" % log)
    for f in stubs.iterdir():
        f.chmod(0o755)
    body = "\n".join([
        "set -uo pipefail",
        sq.build_step().replace(sq.PATH, str(rule)),
        "fail=0",
        sq.build_readback().replace(sq.PATH, str(rule)),
        'echo "fail=$fail"'])
    env = dict(os.environ, PATH="%s:/usr/bin:/bin" % stubs, SQ_STARTED=started,
               SQ_N1_RC=str(n1_rc), SQ_RESTART_RC=str(restart_rc),
               SQ_RESTART_TOUCH="1" if restart_touch else "")
    r = subprocess.run(["bash", "-c", body], capture_output=True, text=True, env=env,
                       timeout=30)
    calls = log.read_text() if log.exists() else ""
    return r, calls


class QuietRuleLeafRuns(unittest.TestCase):

    def test_a_daemon_older_than_the_rule_is_restarted_after_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = int(time.time())
            r, calls = _run_leaf(tmp, mtime=now - 10, started=str(now - 3600))
            self.assertIn("rsyslogd -N1", calls)
            self.assertIn("systemctl restart rsyslog.service", calls)
            self.assertIn("fail=0", r.stdout, r.stderr)

    def test_a_daemon_newer_than_the_rule_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = int(time.time())
            r, calls = _run_leaf(tmp, mtime=now - 3600, started=str(now - 10))
            self.assertNotIn("restart", calls)
            self.assertIn("fail=0", r.stdout, r.stderr)

    def test_a_refused_config_is_never_restarted_and_fails_the_leg(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = int(time.time())
            r, calls = _run_leaf(tmp, mtime=now - 10, started=str(now - 3600), n1_rc=1)
            self.assertNotIn("restart", calls)
            self.assertIn("fail=1", r.stdout)

    def test_a_failed_restart_fails_the_leg(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = int(time.time())
            r, _calls = _run_leaf(tmp, mtime=now - 10, started=str(now - 3600),
                                  restart_rc=1)
            self.assertIn("fail=1", r.stdout)


    def test_a_failed_restart_fails_the_leg_even_when_the_daemon_restarted(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = int(time.time())
            r, _calls = _run_leaf(tmp, mtime=now - 10, started=str(now - 3600),
                                  restart_rc=1, restart_touch=True)
            self.assertIn("fail=1", r.stdout)


class DrainSkipLinesAreBounded(unittest.TestCase):

    def _drain(self, tmp, rows):
        status = {"worst_pct": 95, "dim": "bytes", "level": "critical"}
        planners = [("tmp-stray", lambda: rows)]
        logs = dg.execute_drain(
            status, tmp, planners, lambda: 95, lambda a: 0,
            geteuid_fn=lambda: 1000, log_path=os.path.join(tmp, "dg.log"),
            now=time.time())
        return status, logs

    def test_thousands_of_skipped_rows_print_a_few_lines_and_one_count(self):
        rows = [{"cls": "tmp-stray", "path": "/tmp/tmp%05d" % i, "bytes": 0, "kind": "skip",
                 "reason": "owned by another uid -- never touched"} for i in range(3000)]
        with tempfile.TemporaryDirectory() as tmp:
            status, logs = self._drain(tmp, rows)
            skip = [ln for ln in logs if " SKIP /tmp/" in ln]
            more = [ln for ln in logs if " SKIP-MORE " in ln]
            self.assertEqual(len(skip), 5)
            self.assertEqual(len(more), 1)
            self.assertIn("2995 more skipped", more[0])
            self.assertIn("owned by another uid -- never touched x2995", more[0])
            # the decision log gets the same bounded lines
            text = Path(tmp, "dg.log").read_text()
            self.assertEqual(text.count(" SKIP /tmp/"), 5)
            # the escalation counts still see every skipped row
            self.assertEqual(len(status["drain_skipped_rungs"]), 3000)

    def test_an_error_row_and_each_new_reason_keep_their_own_line(self):
        live = [{"cls": "scratch", "path": "/home/u/s%d" % i, "bytes": 1000, "kind": "skip",
                 "reason": "live session"} for i in range(8)]
        err = [{"cls": "tmp-stray", "path": "-", "bytes": 0, "kind": "skip",
                "reason": "could not scandir /tmp: PermissionError"}]
        odd = [{"cls": "scratch", "path": "/home/u/link", "bytes": 0, "kind": "skip",
                "reason": "symlink -- never followed"}]
        with tempfile.TemporaryDirectory() as tmp:
            _status, logs = self._drain(tmp, live + err + odd)
            self.assertTrue([ln for ln in logs if "could not scandir /tmp" in ln
                             and " SKIP " in ln])
            self.assertTrue([ln for ln in logs if " SKIP /home/u/link " in ln])
            more = [ln for ln in logs if " SKIP-MORE " in ln]
            self.assertEqual(len(more), 1)
            self.assertIn("3 more skipped", more[0])
            self.assertIn("bytes=3000", more[0])

    def test_an_error_row_after_many_reasons_still_gets_a_line(self):
        rows = [{"cls": "scratch", "path": "/home/u/r%d" % i, "bytes": 0, "kind": "skip",
                 "reason": "reason %s" % chr(97 + i)} for i in range(12)]
        rows.append({"cls": "scratch", "path": "-", "bytes": 0, "kind": "skip",
                     "reason": "reason a"})
        with tempfile.TemporaryDirectory() as tmp:
            _status, logs = self._drain(tmp, rows)
            self.assertEqual(len([ln for ln in logs if " SKIP - " in ln]), 1)

    def test_a_few_skipped_rows_print_as_before(self):
        rows = [{"cls": "tmp-stray", "path": "/tmp/tmp%d" % i, "bytes": 0, "kind": "skip",
                 "reason": "too recent (0.%dd < 7.0d)" % i} for i in range(5)]
        with tempfile.TemporaryDirectory() as tmp:
            _status, logs = self._drain(tmp, rows)
            self.assertEqual(len([ln for ln in logs if " SKIP /tmp/" in ln]), 5)
            self.assertFalse([ln for ln in logs if "SKIP-MORE" in ln])


if __name__ == "__main__":
    unittest.main()
