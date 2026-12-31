"""run_once never deletes the named stores of its jobs.

The api-error clean-up after the pane loop used to delete every key without a prefix that
was not a stalled session, so a job that kept a clock under a name started it anew every
minute. An api-error episode is a bare session id (a UUID); only that shape is the
clean-up's to delete. The stores of jobs that no longer exist are dropped by name.
"""

import json
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import watchdog as wd


def _no_tmux_run(argv, timeout=8):
    return ""                      # no panes, no tmux server


class NamedStateKeysSurviveRunOnce(unittest.TestCase):
    def _cycle(self, state, dry_run=True):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        sp = Path(td.name) / "state.json"
        sp.write_text(json.dumps(state))
        wd.run_once(now=time.time(), dry_run=dry_run, run=_no_tmux_run,
                    send_fn=lambda *a, **k: None,
                    projects_dir=str(Path(td.name) / "projects"),
                    state_path=str(sp))
        return json.loads(sp.read_text())

    def test_job_owned_named_keys_survive_a_cycle(self):
        state = {"goalarm": {"%1": 1}, "backlog_cache": {}, "u_freshness": {"x": 1}}
        saved = self._cycle(state)
        for k, v in state.items():
            self.assertEqual(saved.get(k), v,
                             "named job state key %r must survive run_once" % k)

    def test_the_stores_of_the_removed_jobs_go(self):
        """What the answers from Discord kept (#1648): nothing reads it, so it must not stay."""
        gone = ("dreply_blocked", "dreply_acked", "dreply_done", "dreply_pointer", "dreply_channels",
                "dreply_typed", "dcard_done", "dreact_done", "dq_posted", "dorphan_done",
                "inputdead", "u_label_reconcile",
                "burn_alert_hour", "long_turn", "delivery_stall", "delivery_stall_reduced_authority_ts", "card_unreported",
                "card_reopen", "report_owed", "net_drift", "net_drift_last_sweep", "net_drift_cursor", "stuck_main",
                "stuck_main_last_sweep", "stuck_main_cursor")
        saved = self._cycle(dict({k: {"x": 1} for k in gone}, goalarm={"%1": 1}), dry_run=False)
        self.assertEqual([k for k in gone if k in saved], [])
        self.assertEqual(saved.get("goalarm"), {"%1": 1})

    def test_a_killed_sweep_has_already_told_what_it_did(self):
        """The journal gets each line when it happens: a sweep killed half way returns nothing (#172)."""
        seen, td = [], TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.addCleanup(wd.end_sweep_memo)      # a killed run_once leaves it active

        def killed(*a, **k):
            raise SystemExit("killed in this job")
        with mock.patch.object(wd, "bounce_backstop", lambda *a, **k: ["bounce::ran"]), \
                mock.patch.object(wd, "burn_snapshot_job", killed), self.assertRaises(SystemExit):
            wd.run_once(now=time.time(), run=_no_tmux_run, send_fn=lambda *a, **k: None, log_fn=seen.append,
                        projects_dir=str(Path(td.name) / "projects"), state_path=str(Path(td.name) / "state.json"),
                        bounce_fetch=lambda *a, **k: [], burn_snapshot_path=str(Path(td.name) / "snap.jsonl"))
        self.assertIn("bounce::ran", seen)

    def test_stale_uuid_session_key_is_still_cleaned(self):
        # a dead api-error episode (bare UUID session key, session gone) is
        # exactly what the cleanup exists for — it must keep working
        sid = "12345678-1234-1234-1234-123456789abc"
        saved = self._cycle({sid: {"first_seen": 1}})
        self.assertNotIn(sid, saved)


if __name__ == "__main__":
    unittest.main()
