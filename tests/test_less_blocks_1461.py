"""#1461: five hooks blocked messages and commands that did nothing wrong (samples of 12.11.-10.12.2026
in issuecomment-7583363115). Each class has the false sample, now quiet, beside the real one it must still stop."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from _hook_state_cleanup import MODULE_HOOK_HOME, sweep_session_files  # noqa: E402
from gates import designbypost, mcpaccess, selfservice  # noqa: E402

LANE = "/r/.claude/worktrees/agent-x"


def stop_hook(name, msg):
    sid = "less1461-%s" % uuid.uuid4().hex[:10]
    p = subprocess.run(["bash", str(ROOT / "hooks" / name)], text=True, capture_output=True, timeout=120,
                       input=json.dumps({"session_id": sid, "last_assistant_message": msg}),
                       env={**os.environ, "HOME": MODULE_HOOK_HOME})
    sweep_session_files(sid)
    for f in ("/tmp/airuleset-question-quality-block-", "/tmp/claude-lastq-refs-"):
        Path(f + sid).unlink(missing_ok=True)
    return p.stdout + p.stderr if '"block"' in p.stdout else ""


def question(brief):
    return ("**Otázka — projekt dfb (hra na mobil):** %s\n\n• Áno (odporúčam) — hotovo dnes\n"
            "• Nie — ostane to tak\n\n❓ NEEDS YOU: mám to spraviť?" % brief)


class Question(unittest.TestCase):
    HOOK = "stop-check-question-quality.sh"

    def test_a_marker_named_inside_a_report_is_not_a_question(self):
        self.assertEqual(stop_hook(self.HOOK, "## ✅ Work Complete\n\n**Riešenie:** hook berie `❓ ASKED: text` "
                                              "aj uprostred vety.\n\n✅ DONE: hotovo"), "")

    def test_a_marker_on_its_own_line_still_needs_its_briefing(self):
        for line in ("❓ ASKED: mám to spraviť?", "- **❓ ASKED:** mám to spraviť?", "• ❓ ASKED: mám to spraviť?"):
            self.assertIn("no briefing", stop_hook(self.HOOK, line + "\n\n⏳ WORKING: testy"), line)

    def test_a_briefing_a_few_letters_over_the_limit_passes_a_wall_does_not(self):
        self.assertEqual(stop_hook(self.HOOK, question("Hra má nový level. " * 33)), "")
        self.assertIn("wall of text", stop_hook(self.HOOK, question("Hra má nový level. " * 55)))


class AskPile(unittest.TestCase):
    HOOK = "stop-check-prose-violations.sh"

    def test_links_and_one_ticket_named_often_are_no_pile(self):
        links = "".join("- #%d (faktúry) — https://x.sk/odoo/discuss?active_id=%d\n" % (n, n) for n in (11, 12, 13))
        one = "- #11 (faktúry): poslať?\n- #11 variant A: hneď?\n- #11 variant B: zajtra?\n"
        for body in (links, one):
            self.assertNotIn("#606", stop_hook(self.HOOK, body + "\n❓ NEEDS YOU: poslať faktúry?"), body)

    def test_three_tickets_with_their_own_asks_are_a_pile(self):
        self.assertIn("#606", stop_hook(self.HOOK, "- #11 (faktúry): poslať?\n- #12 (sklad): zavrieť?\n"
                                                   "- #13 (mzdy) — \"teraz?\"\n\n❓ NEEDS YOU: čo s nimi?"))


class MachineAccess(unittest.TestCase):
    def fail(self, error):
        return mcpaccess.failure_text({"hook_event_name": "PostToolUseFailure", "error": error}, True)

    def test_a_command_that_ran_too_long_reached_the_machine(self):
        for e in ("Error: Command timed out after 45s", "command timed out after 120 seconds\nstdout: a"):
            self.assertIsNone(self.fail(e), e)

    def test_a_connection_that_timed_out_did_not(self):
        for e in ("MCP error -32001: Request timed out", "connect ETIMEDOUT 10.0.0.1:8092",
                  "Command timed out after 45s; machine 'a' is unreachable through the gateway"):
            self.assertIsNotNone(self.fail(e), e)


class DesignStamp(unittest.TestCase):
    def verdict(self, body):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.md"
            f.write_text(body)
            return designbypost.evaluate("gh issue comment 5 --body-file %s" % f, LANE)[0]

    def test_a_stamp_quoted_in_a_sentence_passes(self):
        """The dispatch gate reads a stamp only at the start of a line, so this one signs nothing."""
        self.assertEqual(self.verdict("Anchors-confirmed: comment 77 (`Design-by: main claude-opus-5-6`), all exist\n"),
                         "allow")

    def test_a_stamp_the_dispatch_gate_would_read_is_blocked(self):
        for body in ("Design-by: main x\n", "text\n> - **Design-by:** main x\n", "# Design-by: main x\n"):
            self.assertEqual(self.verdict(body), "block", body)

    def test_a_stamp_in_the_command_itself_is_blocked(self):
        for cmd in ('gh issue comment 5 --body "Design-by: main x"', "gh issue comment 5 --body 'a\nDesign-by: main x'",
                    "gh issue comment 5 --body=Design-by:\\ main",
                    "gh issue comment 5 -b \"$(printf 'a\\nDesign-by: main x')\"",
                    "gh issue comment 5 --body-file - <<'E'\nDesign-by: main x\nE"):
            self.assertEqual(designbypost.evaluate(cmd, LANE)[0], "block", cmd)

    def test_a_file_written_by_a_heredoc_is_no_post(self):
        """22.12.2026: writing the test above was refused, because one of its lines names `gh issue comment`."""
        cmd = "cat > t.py <<'EOF'\nrun('gh issue comment 5')\nDesign-by: main x\nEOF\npython3 t.py"
        self.assertEqual(designbypost.evaluate(cmd, LANE)[0], "allow")


class SelfService(unittest.TestCase):
    AR = "python3 ~/devel/airuleset/airuleset.py gk-request "

    def verdicts(self, cmd):
        return [v for v, *_ in selfservice.classify_command(cmd, "/tmp")]

    def test_a_request_that_reads_nothing_on_prod_needs_no_line(self):
        for cmd in (self.AR + '--title "hook blocks a report" --repo zbynekdrlik/airuleset --comment "the hook is wrong"',
                    self.AR + '--repo=zbynekdrlik/airuleset --title "hook bug" --comment "it reads a quote"',
                    'gh issue comment 5 --body "GATEKEEPER-ACTION: close, delivered in PR 7"',
                    'gh issue comment 5 --body "GATEKEEPER-ACTION: merge PR 7"'):
            self.assertEqual(self.verdicts(cmd), ["PASS"], cmd)

    def test_a_read_still_needs_it(self):
        for cmd in ('gh issue comment 5 --body "GATEKEEPER-ACTION: over počty odoslaných mailov"',
                    'gh issue comment 5 --body "GATEKEEPER-ACTION: close it after you check the count on PROD"',
                    'gh issue comment 5 --body "GATEKEEPER-ACTION: merge PR 7\nGATEKEEPER-ACTION: over počty mailov"',
                    self.AR + '--issue 5 --comment "read the group on PROD"', self.AR + "--issue 5"):
            self.assertEqual(self.verdicts(cmd), ["BLOCK"], cmd)


if __name__ == "__main__":
    unittest.main()
