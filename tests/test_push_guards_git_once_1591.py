"""#1591: the guards of a push start git a fixed number of times, however many files and commits
the push brings. One process per file or commit took 10 to 78 s, and a guard without an answer
in 20 s refuses the call (1.5.1)."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gates import pushscope, testskips

ROOT = Path(__file__).resolve().parent.parent
SKIP = "@pytest.mark" + ".skip\n"
ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


class Repo(unittest.TestCase):
    """main and develop on origin; `work` was pushed once, then got a develop that changed `n` test files."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "home"
        (self.home / "bin").mkdir(parents=True)
        self.log = self.tmp / "git.log"
        shim = self.home / "bin" / "git"
        shim.write_text('#!/bin/sh\necho "$@" | head -n 1 >> "%s"\n[ -z "$GIT_BREAKS" ] || case "$*" in $GIT_BREAKS) echo "fatal: broken" >&2; exit 128 ;; esac\n'
                        'exec "%s" "$@"\n' % (self.log, shutil.which("git")))
        shim.chmod(0o755)

    def git(self, *args):
        self.clock = getattr(self, "clock", 1_790_000_000) + 60      # no two commits in the same second
        dates = {"GIT_AUTHOR_DATE": "%d +0000" % self.clock, "GIT_COMMITTER_DATE": "%d +0000" % self.clock}
        return subprocess.run(["git", *args], cwd=self.w, env={**os.environ, **ENV, **dates}, check=True, capture_output=True, text=True).stdout

    def put(self, name, text, mode="w"):
        p = self.w / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, mode, encoding="utf-8") as fh:
            fh.write(text)

    def commit(self, subject, **files):
        for name, text in files.items():
            self.put(name.replace("__", "/") + ".py", text, "a")
        self.git("add", "-A")
        self.git("commit", "-qm", subject)

    def build(self, n):
        self.w = self.tmp / ("w%d" % n)
        self.w.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("init", "-q", "--bare", str(self.tmp / ("o%d.git" % n)))
        self.git("remote", "add", "origin", str(self.tmp / ("o%d.git" % n)))
        for i in range(n):
            self.put("tests/test_f%d.py" % i, "def test_a%d():\n    assert %d == %d\n" % (i, i, i))
        self.commit("base")
        self.git("push", "-q", "origin", "main", "main:develop")
        self.git("checkout", "-qb", "work")
        self.commit("mine", tests__test_mine="def test_m():\n    assert 1 + 1 == 2\n    assert 2 == 2\n")
        self.git("push", "-q", "origin", "work")
        self.git("checkout", "-qb", "d", "origin/develop")
        for i in range(n):
            self.put("tests/test_f%d.py" % i, "def test_b%d():\n    assert %d + 1 > %d\n" % (i, i, i), "a")
        self.commit("more")
        self.git("push", "-q", "origin", "d:develop")
        self.git("checkout", "-q", "work")
        self.git("merge", "-q", "--no-edit", "origin/develop")

    def push(self, hook, folder=".", **more):
        """(exit code, what it says, how often it started git)"""
        self.log.write_text("")
        env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
        env.update(ENV, HOME=str(self.home), PATH="%s:%s" % (self.home / "bin", env["PATH"]), **more)   # the audit log goes to HOME
        r = subprocess.run(["bash", str(ROOT / "hooks" / (hook + ".sh"))], cwd=self.w / folder, env=env, capture_output=True, text=True,
                           input=json.dumps({"tool_name": "Bash", "session_id": "t1591", "cwd": str(self.w), "tool_input": {"command": "git push origin work"}}))
        return r.returncode, r.stderr, len(self.log.read_text().splitlines())


class OnceForAllFiles(Repo):
    def test_the_skip_guard_does_not_start_git_for_every_file(self):
        counts = []
        for n in (3, 25):
            self.build(n)
            rc, said, count = self.push("block-test-skips")
            self.assertEqual((rc, said), (0, ""))
            counts.append(count)
        self.assertEqual(counts[0], counts[1])

    def test_a_skip_in_one_of_many_files_is_found_and_named(self):
        self.build(12)
        self.commit("two", tests__test_f7=SKIP + "def test_c():\n    assert 3 == 3\n", tests__test_mine="def test_n():\n    pass\n")
        rc, said, _ = self.push("block-test-skips")
        self.assertEqual(rc, 2)
        self.assertIn("tests/test_f7.py: pytest.mark", said)
        self.assertIn("tests/test_mine.py: empty test body", said)
        self.assertNotIn("test_f8.py", said)

    def test_a_skip_that_came_with_develop_is_not_this_push(self):
        self.build(4)
        self.git("checkout", "-q", "d")
        self.put("tests/test b plus.py", SKIP + "def test_t():\n    assert 4 == 4\n")
        self.commit("theirs", tests__test_f1=SKIP + "def test_t():\n    assert 4 == 4\n")
        self.git("push", "-q", "origin", "d:develop")
        self.git("checkout", "-q", "work")
        self.git("merge", "-q", "--no-edit", "origin/develop")
        self.assertEqual(self.push("block-test-skips")[0], 0)

    def test_names_with_spaces_and_diacritics_are_read_too(self):
        self.build(2)
        for name in ("tests/test žltý kôň.py", "tests/test b plus.py"):
            self.put(name, SKIP + "def test_c():\n    assert 3 == 3\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "names")
        rc, said, _ = self.push("block-test-skips")
        self.assertEqual(rc, 2)
        self.assertIn("tests/test žltý kôň.py", said)
        self.assertIn("tests/test b plus.py", said)

    def test_a_line_that_looks_like_a_header_does_not_move_the_next_one(self):
        self.build(2)
        self.commit("text", tests__test_mine='T = """\n++ b/tests/other.py\ndiff --git a/x b/x\n@@ -1 +1 @@\n"""\n' + SKIP + "def test_z():\n    assert 5 == 5\n")
        rc, said, _ = self.push("block-test-skips")
        self.assertEqual(rc, 2)
        self.assertIn("tests/test_mine.py: pytest.mark", said)
        self.assertNotIn("other.py", said)

    def refused(self, *names, **push):
        """The push is refused, and exactly these files are named."""
        rc, said, _ = self.push("block-test-skips", **push)
        self.assertEqual(rc, 2, said)
        self.assertEqual(sorted(set(ln.strip().split(": ")[0] for ln in said.splitlines() if ln.startswith("  tests/"))), sorted(names))

    def config(self, *args):
        self.git("config", *args)

    def test_what_develop_brings_does_not_start_git_for_every_file_either(self):
        counts = []
        for n in (3, 25):
            self.build(n)
            self.git("checkout", "-q", "d")
            for i in range(n):
                self.put("tests/test_f%d.py" % i, SKIP + "def test_t%d():\n    assert 4 == 4\n" % i, "a")
            self.commit("theirs")
            self.git("push", "-q", "origin", "d:develop")
            self.git("checkout", "-q", "work")
            self.git("merge", "-q", "--no-edit", "origin/develop")
            rc, _said, count = self.push("block-test-skips")
            self.assertEqual(rc, 0)
            counts.append(count)
        self.assertEqual(counts[0], counts[1])

    def test_a_body_with_nothing_but_a_comment_is_empty(self):
        self.build(1)
        self.put("tests/a.spec.ts", "it('saves the order', () => {\n  // TODO\n});\n")
        self.put("tests/test_b.rs", "fn test_saves() {\n    // todo\n}\n")
        self.commit("comments")
        self.refused("tests/a.spec.ts", "tests/test_b.rs")

    def test_a_body_whose_only_line_came_with_develop_is_empty(self):
        self.build(1)
        self.git("checkout", "-q", "d")
        self.commit("theirs", tests__test_f0="    # TODO\n")
        self.git("push", "-q", "origin", "d:develop")
        self.git("checkout", "-q", "work")
        self.git("merge", "-q", "--no-edit", "origin/develop")
        self.commit("mine", tests__test_f0="def test_new():\n    # TODO\n    pass\n")
        self.refused("tests/test_f0.py")

    def test_the_second_place_in_a_file_is_read_too(self):
        self.build(1)
        self.put("tests/test_f0.py", "import a\n" + (self.w / "tests/test_f0.py").read_text() + SKIP + "def test_z():\n    assert 6 == 6\n")
        self.commit("two places")
        self.refused("tests/test_f0.py")

    def test_more_files_than_fit_on_one_command_line(self):
        self.build(1)
        for i in range(5):
            self.put("tests/test_g%d.py" % i, (SKIP if i in (1, 4) else "") + "def test_g():\n    assert 7 == 7\n")
        self.commit("five")
        with mock.patch.object(pushscope, "_FILES_AT_ONCE", 2):
            said = testskips._target_violations("p", str(self.w), "HEAD", "work")
        self.assertEqual([ln.split(":")[0].strip() for ln in said], ["tests/test_g1.py", "tests/test_g4.py"])

    def test_a_push_from_a_subfolder_is_read_too(self):
        self.build(1)
        self.commit("skip", tests__test_mine=SKIP + "def test_z():\n    assert 6 == 6\n", src__a="A = 1\n")
        self.refused("tests/test_mine.py", folder="src")

    def test_a_moved_file_does_not_hide_its_skip(self):
        self.build(1)
        body = "".join("def test_h%d():\n    assert %d == %d\n" % (i, i, i) for i in range(30))
        self.commit("before", lib__helper=body + SKIP, tests__test_old=body)
        self.git("push", "-q", "origin", "work")
        self.config("diff.renames", "copies")
        self.git("mv", "lib/helper.py", "tests/test_new.py")
        self.git("rm", "-q", "tests/test_old.py")
        self.git("commit", "-qm", "moved")
        self.refused("tests/test_new.py")

    def test_odd_names_and_settings_hide_nothing(self):
        self.build(1)
        for key, value in (("diff.external", "true"), ("color.ui", "always"), ("diff.noprefix", "true"), ("diff.relative", "true"),
                           ("diff.t.textconv", "false")):
            self.config(key, value)
        self.put(".gitattributes", "*.py diff=t\n")
        for name in (":(x)test.py", ":!tests/test_mine.py"):
            self.put(name, "def test_c():\n    assert 3 == 3\n")
        self.commit("odd", tests__test_mine=SKIP + "def test_z():\n    assert 6 == 6\n")
        self.refused("tests/test_mine.py")

    def test_only_a_line_feed_ends_a_line(self):
        self.build(1)
        (self.w / "tests/test_cr.py").write_bytes(b"X = 'a\rdiff --git a/x b/x'\n" + SKIP.encode() + b"def test_c():\n    assert 3 == 3\n")
        (self.w / "tests/test_crlf.py").write_bytes(b"def test_new():\r\n    pass\r\n")
        self.commit("line ends")
        self.refused("tests/test_cr.py", "tests/test_crlf.py")

    def test_bytes_that_are_no_text_do_not_shift_what_develop_has(self):
        """The texts of develop come in one stream, cut by their sizes in bytes."""
        self.build(3)
        self.git("checkout", "-q", "d")
        for i in range(3):
            with open(self.w / ("tests/test_f%d.py" % i), "ab") as fh:
                fh.write(b"# \xe1\xe9 \xff\n" + SKIP.encode() + b"def test_t():\n    assert 4 == 4")
        self.commit("theirs")
        self.git("push", "-q", "origin", "d:develop")
        self.git("checkout", "-q", "work")
        self.git("merge", "-q", "--no-edit", "origin/develop")
        self.assertEqual(self.push("block-test-skips")[0], 0)

    def test_git_that_breaks_is_no_all_clear(self):
        self.build(2)
        for call in ("*diff*-U0*", "*cat-file*"):
            rc, said, _ = self.push("block-test-skips", GIT_BREAKS=call)
            self.assertEqual(rc, 2)
            self.assertIn("did not say what this push brings (git ", said)
            self.assertIn("fatal: broken", said)
            self.assertIn("Run the push again", said)

    def test_git_that_is_too_slow_is_no_all_clear(self):
        self.build(1)
        with mock.patch.object(pushscope, "READ_S", 0.05), mock.patch.object(pushscope, "_GIT", ["sh", "-c", "echo x; exec sleep 5"]):
            with self.assertRaisesRegex(pushscope.NoAnswer, "no answer in"):
                list(pushscope.read(["diff"], str(self.w)))


class OnceForAllCommits(Repo):
    def grow(self, k, marked=False):
        for i in range(k):
            self.commit("feat: step %d" % i + ("\n\n[no-test: text only %d]" % i if marked and i == 0 else ""), **{"src__s%d" % i: "X = %d\n" % i})

    def test_the_order_guard_does_not_start_git_for_every_commit(self):
        for marked in (False, True):
            counts = []
            for k in (2, 14):
                self.build(k)
                self.grow(k, marked)
                self.commit("test: last", tests__test_new="def test_x():\n    assert 1 == 1\n    assert 2 == 2\n")
                rc, _said, count = self.push("pre-push-test-check")
                self.assertEqual(rc, 0)
                counts.append(count)
                shutil.rmtree(self.w)
                shutil.rmtree(self.tmp / ("o%d.git" % k))
            self.assertEqual(counts[0], counts[1], "marked=%s" % marked)

    def order(self, *commits):
        """The guard's answer for a branch of its own with these (subject, files) commits."""
        self.build(1)
        self.git("checkout", "-qb", "other", "origin/develop")
        for subject, files in commits:
            self.commit(subject, **files)
        return self.push("pre-push-test-check")[:2]

    def test_a_fix_before_its_test_is_refused_and_a_later_fix_is_not(self):
        rc, said = self.order(("feat: a", {"src__a": "A = 1\n"}), ("fix: first", {"src__a": "A = 2\n"}),
                              ("test: it", {"tests__test_a": "def test_a():\n    assert 1 == 1\n    assert 2 == 2\n"}), ("fix: second", {"src__a": "A = 3\n"}))
        self.assertEqual(rc, 2)
        self.assertIn("fix: first", said)
        self.assertNotIn("fix: second", said)

    def test_an_inline_test_before_the_fix_counts(self):
        inline = {"src__a": "def test_inline():\n    assert 1 == 1\n"}
        self.assertEqual(self.order(("feat: with its test", inline), ("fix: later", {"src__a": "A = 2\n"}))[0], 0)

    def test_an_inline_test_after_the_fix_does_not(self):
        inline = {"src__a": "def test_inline():\n    assert 1 == 1\n"}
        rc, said = self.order(("fix: early", {"src__a": "A = 2\n"}), ("feat: with its test", inline))
        self.assertEqual(rc, 2)
        self.assertIn("fix: early", said)

    def test_a_fix_with_its_inline_test_in_the_same_commit_counts(self):
        both = {"src__a": "A = 2\ndef test_inline():\n    assert 1 == 1\n"}
        self.assertEqual(self.order(("feat: a", {"src__a": "A = 1\n"}), ("fix: with its test", both))[0], 0)

    def test_the_first_inline_test_decides_not_the_newest(self):
        inline = {"src__a": "def test_inline():\n    assert 1 == 1\n"}
        self.assertEqual(self.order(("feat: one", inline), ("fix: x", {"src__b": "B = 1\n"}), ("feat: two", inline), ("fix: y", {"src__b": "B = 2\n"}))[0], 0)

    def test_a_ticket_word_in_the_text_makes_a_fix(self):
        rc, said = self.order(("change a\n\nCloses #5", {"src__a": "A = 2\n"}), ("test: late", {"tests__test_l": "def test_l():\n    assert 1 == 1\n"}))
        self.assertEqual(rc, 2)
        self.assertIn("change a", said)

    def test_a_moved_source_file_brings_its_inline_tests(self):
        self.build(1)
        self.git("checkout", "-q", "d")
        self.commit("theirs", src__a="def test_inline():\n    assert 1 == 1\n" + "A = 1\n" * 40)
        self.git("push", "-q", "origin", "d:develop")
        self.git("checkout", "-qb", "other")
        self.git("mv", "src/a.py", "src/b.py")
        self.git("commit", "-qm", "refactor: move")
        self.commit("fix: x", src__c="C = 1\n")
        self.assertEqual(self.push("pre-push-test-check")[0], 0)

    def test_a_zero_byte_in_a_source_does_not_end_the_reading(self):
        text = {"src__a": "A = 1\n" * 2000 + "B = '\0'\ndef test_inline():\n    assert 1 == 1\n"}
        self.assertEqual(self.order(("feat: a", text), ("fix: x", {"src__b": "B = 1\n"}))[0], 0)

    def test_git_that_breaks_is_no_all_clear(self):
        self.build(1)
        self.git("checkout", "-qb", "other", "origin/develop")
        self.commit("fix: alone", src__a="A = 1\n")
        for call in ("*log*--name-only*", "*log*--no-walk*", "*diff*-U0*"):
            rc, said, _ = self.push("pre-push-test-check", GIT_BREAKS=call)
            self.assertEqual(rc, 2, call)
            if call != "*log*--no-walk*":        # the first gate has already refused before that call
                self.assertIn("did not say what this push brings (git ", said)
                self.assertNotIn("Bug-fix commit", said)

    def test_a_commit_without_a_parent_brings_no_files_of_its_own(self):
        """The edge of a shallow clone looks like a commit that adds the whole repository, tests included."""
        self.build(1)
        self.git("checkout", "-q", "--orphan", "edge")
        self.commit("edge of the clone")
        self.commit("fix: early", src__a="A = 2\n")
        self.commit("test: late", tests__test_l="def test_l():\n    assert 1 == 1\n    assert 2 == 2\n")
        rc, said, _ = self.push("pre-push-test-check")
        self.assertEqual(rc, 2)
        self.assertIn("fix: early", said)


if __name__ == "__main__":
    unittest.main()
