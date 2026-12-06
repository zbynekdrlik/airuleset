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
        rc, err = run("record", fail_call(error=OFFLINE.replace("linux-strih-snv", "win-dsg")), self.dir)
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
        long = "x" * 190 + " " + OFFLINE.replace("linux-strih-snv", "win-dsg")
        rc, _ = run("record", fail_call(error=long), self.dir)
        self.assertEqual(rc, 0)
        self.assertEqual(self.state(), {})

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

    def test_offline_for_another_machine_does_not_hide_a_fault(self):
        text = (OFFLINE.replace("linux-strih-snv", "linux-stream-pp") + "\n"
                + OFFLINE.replace("[offline]", "[agent-down]"))
        rc, _ = run("record", fleet_reply(text), self.dir)
        self.assertEqual(rc, 2)
        self.assertIn("fleet:linux-strih-snv", self.state())

    def test_offline_quote_beside_a_real_connect_error_stays_a_blocker(self):
        d = fail_call(error='ConnectError: connection refused',
                      tool_response=OFFLINE.replace("linux-strih-snv", "win-dsg"))
        rc, _ = run("record", d, self.dir)
        self.assertEqual(rc, 2)

    def test_offline_naming_another_machine_only_stays_a_blocker(self):
        rc, _ = run("record", fleet_reply(OFFLINE.replace("linux-strih-snv", "linux-x")), self.dir)
        self.assertEqual(rc, 2)

    def test_offline_wrapped_in_the_gateway_json_error_is_a_note(self):
        err = ('Error POSTing to endpoint: {"jsonrpc":"2.0","id":8,"error":{"code":-32000,'
               '"message":"' + OFFLINE.replace("linux-strih-snv", "win-dsg") + '"}}')
        rc, _ = run("record", fail_call(error=err), self.dir)
        self.assertEqual(rc, 0)
        self.assertEqual(self.state(), {})

    def test_a_fault_after_the_offline_sentence_on_one_line_stays_a_blocker(self):
        own = OFFLINE.replace("linux-strih-snv", "win-dsg")
        for tail in ("; ConnectError: connection refused on win-dsg agent", ". DNS ENOTFOUND for win-dsg"):
            with self.subTest(tail=tail):
                rc, _ = run("record", fail_call(error=own + tail), self.dir)
                self.assertEqual(rc, 2)

    def test_offline_error_with_a_faulty_tool_response_stays_a_blocker(self):
        d = fail_call(error=OFFLINE.replace("linux-strih-snv", "win-dsg"),
                      tool_response="ConnectError: connection refused")
        rc, _ = run("record", d, self.dir)
        self.assertEqual(rc, 2)

    def test_a_bare_50x_beside_an_offline_sentence_stays_a_blocker(self):
        err = "Error POSTing: 503 for linux-x. " + OFFLINE.replace("linux-strih-snv", "win-dsg")
        rc, _ = run("record", fail_call(error=err), self.dir)
        self.assertEqual(rc, 2)

    def test_untagged_gateway_error_stays_a_blocker(self):
        rc, _ = run("record", fail_call(), self.dir)
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
