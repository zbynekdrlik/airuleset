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
        shim.write_text('#!/bin/sh\necho "$@" | head -n 1 >> "%s"\nexec "%s" "$@"\n' % (self.log, shutil.which("git")))
        shim.chmod(0o755)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.w, env={**os.environ, **ENV}, check=True, capture_output=True, text=True).stdout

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

    def push(self, hook):
        """(exit code, what it says, how often it started git)"""
        self.log.write_text("")
        env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
        env.update(ENV, HOME=str(self.home), PATH="%s:%s" % (self.home / "bin", env["PATH"]))   # the audit log goes to HOME
        r = subprocess.run(["bash", str(ROOT / "hooks" / (hook + ".sh"))], cwd=self.w, env=env, capture_output=True, text=True,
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

    def test_a_diff_that_git_does_not_deliver_is_no_all_clear(self):
        self.build(1)
        real = pushscope.git
        with mock.patch.object(pushscope, "git", side_effect=lambda a, cwd=None: None if "-U0" in a else real(a, cwd)):
            with self.assertRaises(RuntimeError):
                testskips._target_violations("p", str(self.w), "HEAD", "work")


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
