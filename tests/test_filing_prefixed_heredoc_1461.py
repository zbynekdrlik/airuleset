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

    def test_cd_then_assignment_then_cat(self):
        d = self._dir()
        cmd = ("cd %s && S=%s; cat > $S/b.md <<'EOF'\n%s\nEOF\n"
               "gh issue create -t 'cd and var' -F $S/b.md" % (d, d, VALID))
        r = run(cmd)
        self.assertEqual(r.returncode, 0, r.stderr)


class HeredocOwner(TestCase):
    """Review round 1: a heredoc counts as FILE's body only when `cat > FILE`
    owns the `<<DELIM` and always runs once the line runs. Each command below
    feeds a valid body to something that never reaches FILE, while FILE on disk
    holds a stale body with no Scope-gate line, which is what `gh` reads. Since
    #1588 the gate judges neither text and says so."""

    def _stale(self):
        d = tempfile.mkdtemp(prefix="ar1461-own-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        f = Path(d) / "stale.md"
        f.write_text(NO_GATE + "\n", encoding="utf-8")
        return d, str(f)

    def _blocks(self, first_line, f, why="holds an older text"):
        cmd = "%s\n%s\nEOF\ngh issue create -t 'owner' -F %s" % (first_line, VALID, f)
        r = run(cmd)
        self.assertEqual(r.returncode, 2, "fail-open for: %s\n%s" % (first_line, r.stderr))
        self.assertIn(why, r.stderr)

    def test_quoted_semicolon_is_not_a_separator(self):
        d, f = self._stale()
        self._blocks("echo \"x; cat > %s \" <<'EOF'" % f, f, "no-scope-gate")       # nothing writes the file

    def test_comment_line_opens_no_heredoc_for_cat(self):
        d, f = self._stale()
        self._blocks("# note; cat > %s <<'EOF'" % f, f)

    def test_or_branch_cat_may_not_run(self):
        d, f = self._stale()
        self._blocks("[ -f %s ] || cat > %s <<'EOF'" % (f, f), f)

    def test_cat_that_does_not_own_the_heredoc(self):
        d, f = self._stale()
        self._blocks("cd %s && cat > %s && gh issue list <<'EOF'" % (d, f), f)

    def test_line_start_cat_that_does_not_own_the_heredoc(self):
        d, f = self._stale()
        self._blocks("cat > %s && gh issue list <<'EOF'" % f, f)

    def test_quoted_file_name_after_cd_is_read(self):
        d = tempfile.mkdtemp(prefix="ar1461-q-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        cmd = ("cd %s && cat > \"%s/b.md\" <<'EOF'\n%s\nEOF\n"
               "gh issue create -t 'quoted' -F \"%s/b.md\"" % (d, d, VALID, d))
        r = run(cmd)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_other_command_before_semicolon_is_not_trusted(self):
        # Review round 2: `X; cat > F` is not always run (a `#`, a group, an
        # `if` or a subshell can sit around it), so only cd / NAME=value
        # segments may precede the cat; anything else is read from disk.
        d = tempfile.mkdtemp(prefix="ar1461-s-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        cmd = ("gh issue list --search 'a;b' --json number; cat > %s/b.md <<'EOF'\n%s\nEOF\n"
               "gh issue create -t 'after list' -F %s/b.md" % (d, VALID, d))
        r = run(cmd)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("does not exist yet", r.stderr)

    def test_single_quoted_dollar_name_is_another_file(self):
        # Review round 3: cat writes the literal file `$X`; gh -F $X reads the
        # stale file the variable names.
        d, f = self._stale()
        cmd = ("X=%s; cat > '$X' <<'EOF'\n%s\nEOF\n"
               "gh issue create -t 'quoted var' -F $X" % (f, VALID))
        r = run(cmd, cwd=d)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_mid_line_comment_hides_the_cat(self):
        d, f = self._stale()
        self._blocks("true #; cat > %s <<'EOF'" % f, f)

    def test_failing_substitution_assignment(self):
        d, f = self._stale()
        self._blocks("X=\"$(false)\" && cat > %s <<'EOF'" % f, f)

    def test_if_branch_not_taken(self):
        d, f = self._stale()
        cmd = ("if false; then :; cat > %s <<'EOF'\n%s\nEOF\nfi\n"
               "gh issue create -t 'if' -F %s" % (f, VALID, f))
        r = run(cmd)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("holds an older text", r.stderr)

    def test_subshell_writes_another_file(self):
        d, f = self._stale()
        cmd = ("(cd sub; cat > stale.md <<'EOF'\n%s\nEOF\n)\n"
               "gh issue create -t 'sub' -F stale.md" % VALID)
        r = run(cmd, cwd=d)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("holds an older text", r.stderr)

    def test_cat_continued_from_a_conditional_line(self):
        d, f = self._stale()
        cmd = ("[ -f %s ] ||\ncat > %s <<'EOF'\n%s\nEOF\n"
               "gh issue create -t 'continued' -F %s" % (f, f, VALID, f))
        r = run(cmd)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("holds an older text", r.stderr)


if __name__ == "__main__":
    main()
