"""#1537 (owner, 23.12.2026, odoo-erp#11636): what CEO David confirms in a stream's session, written on the
ticket by that stream, is acceptance, once gk has read the use on PROD. It replaces nothing else."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import discuss_close_guard as g
from _hook_state_cleanup import hermetic_hook_env

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "block-fork-no-merge-issue-close.sh"
BOT = "odoo-erp-stream-tokens-2[bot]"
CONFIRMED = ('CEO-session: CEO David, david2 session, 6.11.2026.\n\nQuestion as asked: do online card payments work, '
             'and may this ticket close?\nAnswer verbatim: "potvrd"')
CITED = "Acceptance-cited: CEO David, david2 session, issuecomment-77"
READ = "Closed.\n\n- **PROD read, 23.12.2026, SELECT only:** 12 payments `done`"


def ticket(cited=CITED, read=READ, reader="zbynekdrlik", labels=("needs-acceptance", "stream:david2")):
    return {"body": "x", "labels": [{"name": n} for n in labels],
            "comments": [{"body": cited, "author": {"login": BOT}}] + (
                [{"body": read, "author": {"login": reader}}] if read else [])}


class TheRule(unittest.TestCase):
    def why(self, body=CONFIRMED, login=BOT, **kw):
        return g.ceo_session_fault(ticket(**kw), {"user": {"login": login}, "body": body})

    def test_the_recorded_confirmation_with_gks_own_read_counts(self):
        self.assertIsNone(self.why())
        self.assertIsNone(self.why("CEO David, relácia david6, 23. 12. 2026\n**Otázka:** Sedí to?\n**Odpoveď doslova:** „1“"))

    def test_each_part_is_needed(self):
        for name, kw in {
                "no question": {"body": CONFIRMED.replace("Question as asked:", "We talked:")},
                "no answer": {"body": CONFIRMED.replace("Answer verbatim:", "He agreed.")},
                "an empty answer": {"body": CONFIRMED.replace('"potvrd"', "")},
                "no date": {"body": CONFIRMED.replace("6.11.2026", "lately")},
                "not the CEO": {"body": CONFIRMED.replace("CEO", "client")},
                "somebody else wrote it": {"login": "somebody"},
                "no read of PROD": {"read": None},
                "a stream's read of PROD": {"reader": BOT},
                "a copy of PROD": {"read": "- PROD copy read, 23.12.2026"},
                "another client's stream": {"labels": ("needs-acceptance", "stream:montalu1")}}.items():
            with self.subTest(name):
                self.assertTrue(self.why(**kw))


class TheHook(unittest.TestCase):
    def close(self, issue, body=CONFIRMED, login=BOT):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "t.json").write_text(json.dumps(issue))
            Path(d, "c.json").write_text(json.dumps({"user": {"login": login}, "body": body}))
            Path(d, "CLAUDE.md").write_text("<!-- airuleset:authority=full -->\n")
            Path(d, "gh").write_text('#!/bin/bash\ncase "$*" in\n  *issues/comments/77*--jq*) echo \'%s\' ;;\n'
                                     '  *issues/comments/77*) cat %s/c.json ;;\n  *) exit 1 ;;\nesac\n' % (login, d))
            os.chmod(Path(d, "gh"), 0o755)
            env = hermetic_hook_env(self)
            env.update(AIRULESET_DISCUSS_CLOSE_FIXTURE=d + "/t.json", PATH=d + ":" + env.get("PATH", ""))
            cmd = "gh issue close 7520 -R zbynekdrlik/odoo-erp --comment done"
            return subprocess.run(["bash", str(HOOK)], input=json.dumps({"tool_input": {"command": cmd}}),
                                  capture_output=True, text=True, cwd=d, env=env)

    def test_it_lets_the_close_through(self):
        r = self.close(ticket())
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_it_says_what_is_missing(self):
        r = self.close(ticket(read=None))
        self.assertEqual(r.returncode, 2)
        self.assertIn("PROD read", r.stderr)
        r = self.close(ticket(), body="CEO David said yes, 6.11.2026")
        self.assertEqual(r.returncode, 2)
        self.assertIn("question as asked", r.stderr)


if __name__ == "__main__":
    unittest.main()
