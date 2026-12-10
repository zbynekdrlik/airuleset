"""The issue-filing gate judges a heredoc body written after `&&` / `;` (#1461).

Measured 12.11.-10.12.2026 on 29 accounts: 314 of 486 blocks of
hooks/block-ungated-issue-filing.sh were "body file does not exist yet -- write
the body file in a SEPARATE Bash call". The usual session shape is
`cd <dir> && cat > F <<'EOF'` or `S=...; cat > $S/F <<'EOF'`, followed by
`gh issue create -F F`. `gates/filing/parse.py` registered a heredoc as FILE's
body only when `cat > FILE` started the line, so these bodies were never read
and the same filing passed one turn later, unchanged.

Each test runs the real hook. The body must still be JUDGED (a body with no
Scope-gate line keeps blocking, now for the real reason), so the fix cannot
pass by skipping the gate.
"""

import sys
import tempfile
from pathlib import Path
from unittest import TestCase, main

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_scope_gate import run  # noqa: E402

VALID = ("Dedup-checked: searched open issues, found none\n"
         "Two repos coordinate one rig.\n"
         "Scope-gate: cross-cutting")
NO_GATE = ("Dedup-checked: searched open issues, found none\n"
           "Found this small bug while fixing #100.")


class PrefixedHeredoc(TestCase):
    def _dir(self):
        d = tempfile.mkdtemp(prefix="ar1461-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        return d

    def test_cd_and_cat_heredoc_body_is_judged_and_passes(self):
        d = self._dir()
        body = "%s/body.md" % d
        cmd = ("cd %s && cat > %s <<'EOF'\n%s\nEOF\n"
               "gh issue create -t 'prefixed and' -F %s" % (d, body, VALID, body))
        r = run(cmd)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_var_semicolon_cat_heredoc_body_is_judged_and_passes(self):
        d = self._dir()
        cmd = ("S=%s; cat > $S/b.md <<'EOF'\n%s\nEOF\n"
               "gh issue create -t 'prefixed semicolon' -F $S/b.md" % (d, VALID))
        r = run(cmd)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_prefixed_body_without_scope_gate_blocks_for_the_real_reason(self):
        d = self._dir()
        body = "%s/body.md" % d
        cmd = ("cd %s && cat > %s <<'EOF'\n%s\nEOF\n"
               "gh issue create -t 'no gate' -F %s" % (d, body, NO_GATE, body))
        r = run(cmd)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn("does not exist yet", r.stderr)
        self.assertIn("no-scope-gate", r.stderr)

    def test_last_cat_on_the_line_owns_the_heredoc(self):
        d = self._dir()
        cmd = ("cat > %s/old.md < /dev/null; cat > %s/b.md <<'EOF'\n%s\nEOF\n"
               "gh issue create -t 'two cats' -F %s/b.md" % (d, d, VALID, d))
        r = run(cmd)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    main()
