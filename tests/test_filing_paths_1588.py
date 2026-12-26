"""The guard for new tickets reads the text the shell will hand to `gh`, and says only what is wrong (#1588).

In 90 days it refused 1,600 commands whose text it could not find, two of three because the path went
through a variable the same command had set, and wrote 4,600 characters each time."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from gates.filing import parse, render  # noqa: E402
from gates.heredocowner import heredoc_owner_file  # noqa: E402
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

    def test_a_file_the_command_writes_itself_is_not_judged_by_its_old_text(self):
        """The good text on the disk is left from an earlier ticket, `gh` sends the new one."""
        Path(self.dir, "a.md").write_text(GOOD)
        for before, path in (("S=DIR; cat > $S/a.md < DIR/n", "$S/a.md"), ("S=DIR; printf 'a bug' > $S/a.md", "$S/a.md"),
                             ("echo 'a bug' | tee DIR/a.md", "DIR/a.md"), ("S=DIR; cp $S/n $S/a.md", "$S/a.md"),
                             ("S=DIR; echo x; cd $S && cat > a.md <<", "$S/a.md"), ('S=DIR; echo bug >"$S/a.md"', "$S/a.md")):
            with self.subTest(before):
                r = self.judge(before, path, BAD)
                self.assertEqual(r.returncode, 2, "let through: %s" % before)
                self.assertIn("holds an older text", r.stderr)

    def test_a_script_in_the_command_writes_the_file(self):
        there = Path(self.dir, "a.md")
        for script, code in (("open('%s', 'w').write('a bug')", 2), ("print(len(open('%s').read()))", 0)):
            there.write_text(GOOD)
            cmd = "python3 - <<'EOF'\n%s\nEOF\ngh issue create -t 'a new one' -F %s" % (script % there, there)
            r = run(cmd, cwd=self.dir)
            self.assertEqual(r.returncode, code, r.stderr)
        there.unlink()
        self.assertIn("SEPARATE", run(cmd.replace(script % there, "open('%s', 'w').write('x')" % there), cwd=self.dir).stderr)

    def test_a_ticket_filed_inside_a_substitution_is_judged_too(self):
        """A fifth of all tickets are filed as `N=$(gh issue create … | tail -1)`, none of them was read."""
        for form in ("N=$(gh issue create -t 'a new one' -F DIR/a.md | tail -1); echo $N", 'N="$(gh issue create -t "a new one" -F DIR/a.md)"',
                     "echo $(gh issue create -t 'a new one' -F DIR/a.md)", "cd DIR && N=$(gh issue create -t 'a new one' -F a.md 2>&1)",
                     "(gh issue create -t 'a new one' -F DIR/a.md)", "if gh issue create -t 'a new one' -F DIR/a.md; then echo ok; fi",
                     "timeout 60 gh issue create -t 'a new one' -F DIR/a.md", "cat > DIR/b.md <<'EOF' && gh issue create -t 'a new one' -F DIR/a.md\nDon't\nEOF",
                     "cat <<'EOF' > DIR/b.md\nDon't\nEOF\ngh issue create -t 'a new one' -F DIR/a.md"):
            for text, code in ((GOOD, 0), (BAD, 2)):
                Path(self.dir, "a.md").write_text(text)
                with self.subTest(form, code=code):
                    r = run(form.replace("DIR", self.dir), cwd=self.dir)
                    self.assertEqual(r.returncode, code, r.stderr)
        worker = run(form.replace("DIR", self.dir), cwd=self.dir, agent_id="a1")
        self.assertIn("WORKER", worker.stderr)
        self.assertEqual(run("N=$(gh issue create -t x -b y)", agent_id="a1").returncode, 2)

    def test_a_text_inside_the_command_is_read(self):
        inside = "gh issue create -t 'a new one' --body \"$(cat <<'EOF'\n%s\nEOF\n)\""
        self.assertEqual(run(inside % GOOD).returncode, 0)
        self.assertIn("no-scope-gate", run(inside % BAD).stderr)
        for hidden in ('B=x; gh issue create -t one --body "$B"', 'gh issue create -t one --body "$(cat x.md)"'):
            self.assertIn("body-unresolved", run(hidden).stderr)

    def test_each_ticket_has_the_text_that_was_written_before_it(self):
        two = "cat > DIR/a.md <<'EOF'\n%s\nEOF\ngh issue create -t 'the lamp' -F DIR/a.md\ncat > DIR/a.md <<'EOF'\n%s\nEOF\ngh issue create -t 'a door' -F DIR/a.md"
        for texts, bad in (((GOOD, GOOD), ()), ((BAD, GOOD), ("the lamp",)), ((GOOD, BAD), ("a door",))):
            told = run((two % texts).replace("DIR", self.dir), cwd=self.dir).stderr
            for title in ("the lamp", "a door"):
                self.assertEqual('"%s" ->' % title in told, title in bad, told)

    def test_a_file_of_the_same_name_elsewhere_changes_nothing(self):
        Path(self.dir, "a.md").write_text(GOOD)
        for before in ("cp DIR/a.md DIR/n/a.md", "gh issue view 5 > DIR/n/a.md", "grep -c '>' DIR/a.md", "cp DIR/x DIR/n/",
                       "python3 - <<'EOF'\nopen('DIR/data.md', 'w').write('x')\nEOF"):
            with self.subTest(before):
                r = self.judge(before, "DIR/a.md")
                self.assertEqual(r.returncode, 0, r.stderr)
        for before in ("cp DIR/n/a.md DIR/", "cd DIR; cp n/a.md .", "cp -f DIR/b DIR/a.md 2>/dev/null"):
            with self.subTest(before):
                self.assertEqual(self.judge(before, "DIR/a.md").returncode, 2)

    def test_the_folder_of_the_command_is_part_of_the_path(self):
        Path(self.dir, "a.md").write_text(BAD)
        self.assertEqual(self.judge("cd DIR && cat > a.md <<", "DIR/a.md").returncode, 0)

    def test_an_api_call_with_a_file(self):
        Path(self.dir, "a.md").write_text(GOOD)
        r = run("gh api repos/o/r/issues -f title='a new one' -F body=@%s/a.md" % self.dir, cwd=self.dir)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_heredoc_in_front_of_its_file(self):
        Path(self.dir, "a.md").write_text(GOOD)
        r = run("S=%s\ncat <<'EOF' > $S/a.md\n%s\nEOF\ngh issue create -t 'a new one' -F $S/a.md" % (self.dir, BAD), cwd=self.dir)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_a_command_that_reads_or_extends_the_file_changes_nothing(self):
        Path(self.dir, "a.md").write_text(GOOD)
        for before in ("wc -c DIR/a.md", "echo more >> DIR/a.md", "gh issue list > DIR/b.md", "S=DIR; grep -c Scope $S/a.md 2>/dev/null"):
            with self.subTest(before):
                r = self.judge(before, "DIR/a.md")
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_counter_and_a_second_value_make_a_name_unknown(self):
        for n in ("a1", "a2"):
            Path(self.dir, n + ".md").write_text(GOOD if n == "a1" else BAD)
        for cmd in ("S=DIR; n=1; for t in one two; do gh issue create -t $t -F $S/a$n.md; ((n++)); done",
                    "S=DIR; n=1; for t in one two; do gh issue create -t $t -F $S/a$n.md; : $((n++)); done",
                    "f=DIR/a1.md; gh issue create -t 'don'\\''t do it' -F $f; f=DIR/a2.md; gh issue create -t 'the 2nd' -F $f"):
            with self.subTest(cmd):
                r = run(cmd.replace("DIR", self.dir), cwd=self.dir)
                self.assertEqual(r.returncode, 2, "let through: %s" % cmd)
                self.assertIn("write the full path", r.stderr)

    def test_words_that_only_look_like_a_binder(self):
        Path(self.dir, "a.md").write_text(GOOD)
        for before in ("S=DIR; /usr/local/bin/lint $S/a.md", "S=DIR\n# text for S, set S= later", "S=DIR; for p in $S/a.md; do wc $p; done",
                       "S=DIR; read -r a < $S/a.md", "S=DIR; ~/.local/bin/x $S/a.md"):
            with self.subTest(before):
                r = self.judge(before, "$S/a.md")
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_only_a_mkdir_that_cannot_fail_on_a_folder_that_is_there(self):
        self.assertEqual(heredoc_owner_file("mkdir -p /x/y /z && cat > /x/a.md <<'EOF'"), "/x/a.md")
        self.assertIsNone(heredoc_owner_file("mkdir /x && cat > /x/a.md <<'EOF'"))

    def test_a_long_command_is_read_at_once(self):
        began = time.monotonic()
        heredoc_owner_file("mkdir -p x; " * 22 + "cut <<'EOF'")
        for text in ('S=/x; echo "' + 'a\\"' * 40000, "S=/x; " + "a1" * 40000, "S=/x; " + "((" * 40000, "S=/x; " + "read a " * 20000,
                     " ".join("v%d=1" % n for n in range(30000))):
            parse.Names(text)
        self.assertLess(time.monotonic() - began, 5)


class TheAnswer(unittest.TestCase):
    def refusal(self, body, title="a new one"):
        r = run("gh issue create -t '%s' --body '%s'" % (title, body))
        self.assertEqual(r.returncode, 2)
        return r.stderr

    def test_it_says_what_is_wrong_and_what_to_do_and_nothing_else(self):
        told = self.refusal("A small bug.")
        self.assertIn("no-scope-gate", told)
        for line in ("Scope-gate: separate-work", "Dedup-checked: <", "Impact: <who is hit and how>", "Requested by owner/repo#N"):
            self.assertIn(line, told)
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
        for reason in ("chain-depth-cap", "loc-mismatch", "missing-stream-label", "stream-routing-unjustified", "near-duplicate:#5", "near-duplicate:in-this-batch",
                       "no-dedup-line", "invalid-scope-gate:owner", "none", "net-flow-brake (x)", "presence-required (y)"):
            told = render.render_block([("BLOCK", "t", reason, "", "o/r", "")])
            self.assertGreater(len(told.split(reason, 1)[1].replace(render.LAST, "").strip()), 30, reason)

    def test_two_alike_in_one_command_are_not_told_to_name_a_number_they_do_not_have(self):
        told = render.render_block([("BLOCK", "t", "near-duplicate:in-this-batch", "", "o/r", "")])
        self.assertNotIn("#N", told)
        self.assertIn("one ticket", told)

    def test_the_form_of_the_date_is_named(self):
        self.assertIn("26.12.2026", render.render_block([("BLOCK", "t", "presence-required (y)", "", "o/r", "")]))


if __name__ == "__main__":
    unittest.main()
