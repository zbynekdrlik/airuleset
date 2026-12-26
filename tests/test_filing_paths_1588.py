"""The guard for new tickets reads the text the shell will hand to `gh`, and says only what is wrong (#1588).

In 90 days it refused 1,600 commands whose text it could not find, two of three because the path went
through a variable the same command had set, and wrote 4,600 characters each time."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from gates.filing import render  # noqa: E402
from test_scope_gate import run  # noqa: E402

GOOD = "Dedup-checked: searched open issues, none\nTwo repos share one rig.\nScope-gate: cross-cutting"
BAD = "Dedup-checked: searched open issues, none\nA small bug."


class ThePath(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def judge(self, before, path, text=GOOD, **kw):
        """`before` holds <<: the heredoc line of the text; %s in both is the folder."""
        cmd = "%s\ngh issue create -t 'a new one' -F %s" % (before.replace("<<", "<<'EOF'\n%s\nEOF" % text), path)
        return run(cmd.replace("DIR", self.dir), cwd=self.dir, **kw)

    def test_the_text_written_by_the_same_command_is_read(self):
        for before, path in (('S=DIR; cat > "$S/a.md" <<', "$S/a.md"), ("S=DIR; cat > $S/a.md <<", '"$S/a.md"'),
                             ('f=DIR/a.md && cat > "$f" <<', '"$f"'), ("f=DIR/a.md && cat > $f <<", "DIR/a.md"),
                             ("S=DIR\ncat > ${S}/a.md <<", "$S/a.md"), ('S=DIR; T="$S/x"; cat > $T.md <<', "DIR/x.md"),
                             ('S=DIR; cat > "$S"/a.md <<', "$S/a.md"), ("mkdir -p DIR/n && cat > DIR/n/a.md <<", "DIR/n/a.md"),
                             ("D=DIR/n && mkdir -p $D && cat > $D/a.md <<", "$D/a.md")):
            with self.subTest(before):
                self.assertEqual(self.judge(before, path).returncode, 0, self.judge(before, path).stderr)
                refused = self.judge(before, path, BAD)
                self.assertEqual(refused.returncode, 2)
                self.assertIn("no-scope-gate", refused.stderr)

    def test_a_text_that_is_there_is_read_through_a_variable(self):
        Path(self.dir, "a.md").write_text(GOOD)
        for before, path in (("S=DIR", "$S/a.md"), ("export S=DIR", '"${S}/a.md"'), ("S=DIR; cd $S", "a.md")):
            with self.subTest(before):
                r = self.judge(before, path)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_words_in_a_title_bind_no_variable(self):
        r = self.judge("S=DIR; echo 'wait for S, set S=1' \"read S\"; cat /dev/null\nS2=$S; cat > $S/a.md <<", "$S/a.md")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_home_folder(self):
        Path(self.dir, "a.md").write_text(GOOD)
        for path in ("~/a.md", "$HOME/a.md"):
            r = self.judge("true", path, home=self.dir)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_path_nobody_can_know_stays_refused(self):
        """a.md holds a text without its line, which is what gh would read; the good one goes elsewhere."""
        Path(self.dir, "a.md").write_text(BAD)
        os.mkdir(self.dir + "/n")
        for before, path in (("S=DIR/n; cat > $S/a.md <<\nS=DIR", "$S/a.md"), ("for S in DIR; do true; done; S=DIR/n; cat > $S/a.md <<", "$S/a.md"),
                             ("S=DIR/n; cat > $S/a.md <<\nread S < x", "$S/a.md"), ("S=DIR/n; cat > $S/a.md <<\nunset S", "$S/a.md"),
                             ("S=DIR/n; S+=x; cat > $S/a.md <<", "$S/a.md"), ("S=DIR/n; cat > $S/a.md <<\neval 'S=DIR'", "$S/a.md"),
                             ("S=$(pwd); cat > $S/a.md <<", "$S/b.md"), ("X=DIR/n; S='$X'; cat > $S/a.md <<", "DIR/n/a.md"),
                             ("S=DIR/n; cat > '$S/a.md' <<", "$S/a.md"), ("S=DIR/n; cat > $S/a.md <<", "'$S/a.md'"),
                             ('cat > "~/a.md" <<', "~/a.md")):
            with self.subTest(before, path=path):
                r = self.judge(before, path)
                self.assertEqual(r.returncode, 2, "let through: %s" % before)
                self.assertIn("body file", r.stderr)


class TheAnswer(unittest.TestCase):
    def refusal(self, body, title="a new one"):
        r = run("gh issue create -t '%s' --body '%s'" % (title, body))
        self.assertEqual(r.returncode, 2)
        return r.stderr

    def test_it_says_what_is_wrong_and_what_to_do_and_nothing_else(self):
        told = self.refusal("A small bug.")
        self.assertIn("no-scope-gate", told)
        self.assertIn("Scope-gate: separate-work", told)
        for other in ("Stream-routing", "net-flow", "dismiss", "chain"):
            self.assertNotIn(other, told)
        self.assertLess(len(told), 1100)

    def test_a_missing_search_line_needs_two_lines(self):
        told = self.refusal("Scope-gate: cross-cutting")
        self.assertIn("Dedup-checked: <what you searched for>", told)
        self.assertLess(len(told), 500)

    def test_the_same_help_stands_there_once(self):
        two = [("BLOCK", t, "no-dedup-line", "", "o/r", "") for t in ("a", "b")]
        self.assertEqual(render.render_block(two).count("Dedup-checked:"), 1)

    def test_every_reason_of_the_gate_comes_with_a_way_out(self):
        for reason in ("chain-depth-cap", "loc-mismatch", "missing-stream-label", "stream-routing-unjustified", "near-duplicate:#5",
                       "no-dedup-line", "invalid-scope-gate:owner", "none", "net-flow-brake (x)", "presence-required (y)"):
            told = render.render_block([("BLOCK", "t", reason, "", "o/r", "")])
            self.assertGreater(len(told.split(reason, 1)[1].strip()), 40, reason)


if __name__ == "__main__":
    unittest.main()
