"""#1250 — the ❓ ping waits for the question gate's PENDING decision.

The enforced Spec-trace check reads gh synchronously inside
`stop-check-question-quality.sh`. Stop hooks run in parallel, and
`notify-discord-pending.sh` decides "was this draft rejected?" by reading the
gate's block marker after its `ND_BLOCK_SETTLE`. A block that lands later let
the rejected acceptance draft ping the phone (measured: blocks at 3.2-3.3 s
with all Stop hooks running on a loaded 2-core box). The gate now holds
`/tmp/airuleset-question-quality-pending-<sid>` while it reads; the notifier
waits for it, bounded by the marker's age (a gate hook killed at its timeout
leaves a stale one that must not hold the ping).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _hook_state_cleanup import new_hook_sid  # noqa: E402

PENDING_HOOK = ROOT / "hooks" / "notify-discord-pending.sh"

QUESTION = (
    "**Otázka — projekt odoo-erp (klientsky Odoo systém):** funkcia ponuky je "
    "nasadená, toto je akceptačná správa klientovi.\n"
    "\n"
    "- Poslať (odporúčam) — odíde tak, ako je\n"
    "- Upraviť — napíš zmeny\n"
    "\n"
    "❓ NEEDS YOU: môžem poslať klientovi túto akceptačnú správu k #4242?")


class GatePending(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="airuleset-1250-notify-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        d = self.home / ".claude" / "channels" / "discord"
        d.mkdir(parents=True)
        (d / ".env").write_text("%s=%s\nDISCORD_NOTIFICATION_CHANNEL_ID=123\n"
                                % ("DISCORD_BOT_TOKEN", "fake"))
        self.sid = new_hook_sid(self, "t1250n", ["airuleset-question-quality-pending-t1250n-*"])
        self.pending = Path("/tmp/airuleset-question-quality-pending-%s" % self.sid)
        self.block = Path("/tmp/airuleset-question-quality-block-%s" % self.sid)
        self.at_send = self.tmp / "at-send"    # was the gate's marker there at the send?
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "curl").write_text(
            "#!/usr/bin/env bash\n"
            "[ -e %s ] && echo present >> %s || echo absent >> %s\n"
            "printf '%%s\\n%%s' '{\"id\":\"781250\"}' '200'\n"
            % (self.pending, self.at_send, self.at_send))
        (self.bin / "curl").chmod(0o755)

    def _fire(self):
        env = {**os.environ, "HOME": str(self.home),
               "PATH": "%s%s%s" % (self.bin, os.pathsep, os.environ["PATH"]),
               "ND_BLOCK_SETTLE": "0", "TMUX_PANE": "", "AIRULESET_NOTIFY_OWNER": "",
               "AIRULESET_TEST_DISCORD_READERS": "david,marek,shared"}
        env.pop("DISCORD_NOTIFY_DRYRUN", None)
        env.pop("ND_DRYRUN_FILE", None)
        payload = json.dumps({"session_id": self.sid, "last_assistant_message": QUESTION,
                              "cwd": str(self.tmp)})
        return subprocess.run(["bash", str(PENDING_HOOK)], input=payload, text=True,
                              capture_output=True, env=env, timeout=60)

    def _sent(self):
        p = self.home / ".claude" / "discord-questions.json"
        return "781250" in (json.loads(p.read_text()) if p.exists() else {})

    def _dlog(self):
        p = self.home / ".claude" / "notify-delivery.log"
        return p.read_text() if p.exists() else ""

    def _gate_decides_later(self, secs, block):
        def decide():
            if block:
                self.block.write_text("1")
            self.pending.unlink()
        t = threading.Timer(secs, decide)
        t.start()
        self.addCleanup(t.cancel)
        return t

    def test_block_after_the_settle_still_suppresses_the_ping(self):
        self.pending.write_text("")
        self._gate_decides_later(1.0, block=True)
        r = self._fire()
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertFalse(self._sent(), "the rejected draft pinged: " + self._dlog())
        self.assertIn("question-quality-rewrite", self._dlog())

    def test_pass_after_the_settle_pings_once_decided(self):
        self.pending.write_text("")
        self._gate_decides_later(1.0, block=False)
        t0 = time.monotonic()
        r = self._fire()
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertTrue(self._sent(), self._dlog())
        self.assertGreaterEqual(time.monotonic() - t0, 0.9, "did not wait for the gate")
        self.assertEqual("absent", self.at_send.read_text().split()[0],
                         "sent while the gate was still deciding")

    def test_stale_marker_of_a_killed_gate_does_not_hold_the_ping(self):
        self.pending.write_text("")
        old = time.time() - 8
        os.utime(self.pending, (old, old))
        r = self._fire()
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertTrue(self._sent(), self._dlog())
        self.assertIn("question-gate-pending-stale", self._dlog())

    def test_marker_from_the_future_is_stale(self):
        self.pending.write_text("")
        ahead = time.time() + 3600
        os.utime(self.pending, (ahead, ahead))
        r = self._fire()
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertTrue(self._sent(), self._dlog())
        self.assertIn("question-gate-pending-stale", self._dlog())

    def test_foreign_symlink_marker_is_ignored(self):
        target = self.tmp / "elsewhere"
        target.write_text("")
        self.pending.symlink_to(target)
        r = self._fire()
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertTrue(self._sent(), self._dlog())
        # Never waited on: a wait would end only at the age bound, logged stale.
        self.assertNotIn("question-gate-pending-stale", self._dlog())


if __name__ == "__main__":
    unittest.main()
