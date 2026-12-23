"""#1537 (owner, 23.12.2026, odoo-erp#11636): what CEO David confirms in a stream's session, written on the
ticket by that stream, is acceptance, once gk has read the use on PROD. It replaces nothing else."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import discuss_close_guard as g
from _hook_state_cleanup import hermetic_hook_env

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "block-fork-no-merge-issue-close.sh"
BOT = "odoo-erp-stream-tokens-2[bot]"
# word for word the first paragraph of odoo-erp#7520 issuecomment-6682124761
CONFIRMED = ('Acceptance-cited: CEO David, david2 session, 6.11.2026, not a chatter message. Question as asked: do online '
             'card payments through Stripe work, and may #7520 close? Answer verbatim: "otvrd", read as a typo of "potvrd", '
             'the answer given to the two questions before it.')
CITED = "Acceptance-cited: CEO David, david2 session, issuecomment-77"
READ = "Closed.\n\n- **PROD read, 23.12.2026, SELECT only:** 12 payments `done`"


def ticket(cited=CITED, read=READ, reader="zbynekdrlik", labels=("needs-acceptance", "stream:david2")):
    return {"body": "x", "labels": [{"name": n} for n in labels],
            "comments": [{"body": cited, "author": {"login": BOT}}] + (
                [{"body": read, "author": {"login": reader}}] if read else [])}


HERE = "zbynekdrlik/odoo-erp/issues/7520"


class TheRule(unittest.TestCase):
    def why(self, body=CONFIRMED, login=BOT, on=HERE, **kw):
        return g.ceo_session_fault(ticket(**kw), {"user": {"login": login}, "body": body,
                                                  "issue_url": "https://api.github.com/repos/" + on}, HERE)

    def test_the_recorded_confirmation_with_gks_own_read_counts(self):
        self.assertIsNone(self.why())
        for text in ("CEO David, relácia david6, 23. 12. 2026\n**Otázka:** „Sedí to?“\n**Odpoveď doslova:** „1“",
                     "CEO David in the david3 session, 2026-11-06\nQuestions: a, b?\nVerbatim answer: `áno`",
                     "CEO David (david2 session, 6.11.2026)\nQuestion as asked:\n> Sedí to?\n\nAnswer verbatim:\n> „**potvrd**“",
                     "| kto | CEO David, session david2, 6.11.2026 |\n| Otázka: | Sedí to? |\n| Odpoveď: | 👍 |",
                     "CEO David, david2 session, 6.11.2026. Otázka: ‘Sedí to?’ Doslovná odpoveď: ‘sedi’"):
            with self.subTest(text):
                self.assertIsNone(self.why(text))
        self.assertIsNone(self.why(login="odoo-erp-stream-tokens[bot]", read="PROD-read 2026-12-23: 12 payments done"))

    def test_each_part_is_needed(self):
        for name, kw in {
                "no question": {"body": CONFIRMED.replace("Question as asked:", "We talked,")},
                "no answer": {"body": CONFIRMED.replace("Answer verbatim:", "He agreed,")},
                "an empty answer": {"body": 'CEO David, david2 session, 6.11.2026. Question: ok? Answer verbatim: ""'},
                "an answer that is none": {"body": "CEO David, david2 session, 6.11.2026. Question: ok? Answer: none yet"},
                "no date": {"body": CONFIRMED.replace("6.11.2026", "lately")},
                "not the CEO": {"body": CONFIRMED.replace("CEO David", "the client")},
                "the CEO only mentioned": {"body": CONFIRMED.replace(
                    "CEO David, david2 session", "The CEO was not available, so Patrik answered")},
                "somebody else wrote it": {"login": "somebody"},
                "a name that only begins like the stream's": {"login": "odoo-erp-stream-tokensX"},
                "a record of another ticket": {"on": "zbynekdrlik/odoo-erp/issues/752"},
                "no read of PROD": {"read": None},
                "a stream's read of PROD": {"reader": BOT},
                "a quoted read": {"read": "> PROD read, 23.12.2026: 12 payments"},
                "a read that is to come": {"read": "PROD read is still missing, 23.12.2026"},
                "a pending read": {"read": "PROD read, 23.12.2026: pending"},
                "a copy of PROD": {"read": "- PROD copy read, 23.12.2026: 12"},
                "another client's stream": {"labels": ("needs-acceptance", "stream:montalu1")}}.items():
            with self.subTest(name):
                self.assertTrue(self.why(**kw))

    def test_a_long_empty_comment_takes_no_time(self):
        start = time.monotonic()
        self.assertTrue(self.why("\n" * 60000 + "question " * 6000, read="\n" * 60000 + "PROD read " * 6000))
        self.assertLess(time.monotonic() - start, 2)


class TheHook(unittest.TestCase):
    def close(self, issue, body=CONFIRMED, login=BOT, broken=False):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "t.json").write_text(json.dumps(issue))
            Path(d, "c.json").write_text(json.dumps({"user": {"login": login}, "body": body,
                                                     "issue_url": "https://api.github.com/repos/" + HERE}))
            Path(d, "CLAUDE.md").write_text("<!-- airuleset:authority=full -->\n")
            Path(d, "gh").write_text('#!/bin/bash\ncase "$*" in\n  *issues/comments/77*--jq*) echo \'%s\' ;;\n'
                                     '  *issues/comments/77*) %s ;;\n  *) exit 1 ;;\nesac\n' % (
                                         login, "echo 'gh: HTTP 502' >&2; exit 1" if broken else "cat %s/c.json" % d))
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

    def test_a_read_that_fails_is_named(self):
        r = self.close(ticket(), body="\0broken", login=BOT, broken=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("HTTP 502", r.stderr)


if __name__ == "__main__":
    unittest.main()
