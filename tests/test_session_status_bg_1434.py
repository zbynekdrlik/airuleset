"""#1434 — the #486 heartbeat carries the Stop payload's background work.

The automatic shrink (Job 57) may restart only a session with no background
task and no scheduled `/loop` wakeup. Claude Code's session record shows a turn
(`busy`) and a running background Bash (`shell`), but a pending `/loop` wakeup
leaves it `idle` (measured on 2.1.353, finding on the ticket). The main Stop
payload carries both lists (`background_tasks`, `session_crons`; present and
empty when nothing is in flight), so the heartbeat written on every main Stop
keeps `bg_tasks` (type + status of each entry, nothing else) and `crons` (the
count). A payload without the keys (an older Claude Code) gives None: the
reader then knows nothing and must not act.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from watchdog import session_status as ss  # noqa: E402

SID = "5a1f0c2e-0d1b-4c3a-9e8f-123456789abc"


def _payload(**kw):
    base = {"session_id": SID, "cwd": "/w", "last_assistant_message": "✅ DONE: x"}
    base.update(kw)
    return base


class HeartbeatBackground(unittest.TestCase):
    def test_running_tasks_and_crons_are_kept_by_type_and_status_only(self):
        p = _payload(background_tasks=[
            {"id": "b1", "type": "shell", "status": "running", "command": "sleep 9 # token"},
            {"id": "a1", "type": "subagent", "status": "completed", "description": "x",
             "agent_type": "general-purpose"}],
            session_crons=[{"schedule": "*/5 * * * *", "loop": True, "next_fire_at": 1}])
        hb = ss.build_heartbeat(p, "stop", now=1)
        self.assertEqual(hb["bg_tasks"], [{"type": "shell", "status": "running"},
                                          {"type": "subagent", "status": "completed"}])
        self.assertEqual(hb["crons"], 1)
        self.assertNotIn("sleep 9", json.dumps(hb))

    def test_empty_lists_mean_nothing_in_flight(self):
        hb = ss.build_heartbeat(_payload(background_tasks=[], session_crons=[]), "stop", now=1)
        self.assertEqual(hb["bg_tasks"], [])
        self.assertEqual(hb["crons"], 0)

    def test_missing_or_mistyped_keys_are_unknown(self):
        hb = ss.build_heartbeat(_payload(), "stop", now=1)
        self.assertIsNone(hb["bg_tasks"])
        self.assertIsNone(hb["crons"])
        hb = ss.build_heartbeat(_payload(background_tasks="x", session_crons={}), "stop", now=1)
        self.assertIsNone(hb["bg_tasks"])
        self.assertIsNone(hb["crons"])

    def test_a_malformed_entry_stays_visible_as_unknown(self):
        hb = ss.build_heartbeat(_payload(background_tasks=["junk"], session_crons=[]),
                                "stop", now=1)
        self.assertEqual(hb["bg_tasks"], [{"type": "?", "status": "?"}])

    def test_only_a_main_stop_carries_the_fields(self):
        for event in ("session_start", "subagent_stop"):
            hb = ss.build_heartbeat(_payload(background_tasks=[], session_crons=[]), event, now=1)
            self.assertNotIn("bg_tasks", hb, event)
            self.assertNotIn("crons", hb, event)

    def test_the_hook_cli_writes_them(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, AIRULESET_SESSION_STATUS_DIR=d, PYTHONPATH=str(ROOT))
            r = subprocess.run([sys.executable, "-m", "watchdog.session_status", "--event", "stop"],
                               input=json.dumps(_payload(
                                   background_tasks=[{"type": "shell", "status": "running"}],
                                   session_crons=[])),
                               capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            st = ss.read_status(sid=SID, base_dir=d)
            self.assertEqual(st.data["bg_tasks"], [{"type": "shell", "status": "running"}])
            self.assertEqual(st.data["crons"], 0)


if __name__ == "__main__":
    unittest.main()
