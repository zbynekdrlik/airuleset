"""#1443: a machine the gateway reports as switched off is not an owner question.

Owner 6.12.2026: camera-box kept asking him about rig PCs it could not reach;
they were only powered off after the service. remoteos-mcp#158 tags the
gateway error: `[offline]` = no answer (switched off, asleep, off the network);
`[agent-down]`, `[dns]`, `[no-reply]` = real faults. Only the faults stay a
#1422 blocker; an `[offline]` machine gets a note and nothing is recorded.
"""
import json
import tempfile
import unittest
from pathlib import Path

from tests.test_mcp_access_1422 import fail_call, run, stop

OFFLINE = ("Machine 'linux-strih-snv' is unreachable through the gateway (ConnectTimeout) "
           "[offline]: the host gives no answer (switched off, asleep or off the network); "
           "last answered 2026-12-06 13:48 CET")


def fleet_reply(text, machine="linux-strih-snv"):
    return {"hook_event_name": "PostToolUse", "session_id": "s1",
            "tool_name": "mcp__fleet__Shell",
            "tool_input": {"machine": machine, "command": "hostname"},
            "tool_response": [{"type": "text", "text": text}]}


class OfflineIsNotAnOwnerQuestion(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def state(self):
        p = Path(self.dir, "s1.json")
        return json.loads(p.read_text()) if p.exists() else {}

    def test_offline_failure_event_is_a_note_not_a_blocker(self):
        rc, err = run("record", fail_call(error=OFFLINE), self.dir)
        self.assertEqual(rc, 0)
        self.assertEqual(self.state(), {})
        self.assertIn("switched off", err)
        self.assertNotIn("❓", err)

    def test_offline_fleet_reply_is_a_note_not_a_blocker(self):
        rc, _ = run("record", fleet_reply(OFFLINE), self.dir)
        self.assertEqual(rc, 0)
        self.assertEqual(self.state(), {})
        self.assertEqual(run("stop", stop("done"), self.dir)[0], 0)

    def test_offline_tag_beyond_the_stored_error_length_still_counts(self):
        long = OFFLINE.replace("Machine 'linux-strih-snv'", "Machine '" + "x" * 190 + "'")
        rc, _ = run("record", fail_call(error=long), self.dir)
        self.assertEqual(rc, 0)

    def test_real_fault_tags_stay_blockers(self):
        for tag in ("[agent-down]", "[dns]", "[no-reply]"):
            with self.subTest(tag=tag):
                text = OFFLINE.replace("[offline]", tag)
                rc, err = run("record", fleet_reply(text), self.dir)
                self.assertEqual(rc, 2)
                self.assertIn("fleet:linux-strih-snv", self.state())
                self.assertIn("❓", err)

    def test_offline_does_not_clear_an_earlier_real_fault(self):
        run("record", fleet_reply(OFFLINE.replace("[offline]", "[agent-down]")), self.dir)
        run("record", fleet_reply(OFFLINE), self.dir)
        self.assertIn("fleet:linux-strih-snv", self.state())

    def test_untagged_gateway_error_stays_a_blocker(self):
        rc, _ = run("record", fail_call(), self.dir)
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
