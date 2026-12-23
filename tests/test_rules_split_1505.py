"""#1505: `airuleset.py rules-split` shortens a rule file without losing a line."""
import contextlib
import io
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
import warnings
from collections import Counter

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_DIR)

import airuleset  # noqa: E402
import cli_rules_split as rs  # noqa: E402

FRONT = '---\npaths:\n  - "src/**"\n  - "tests/*.py"\n---\n'
LIMIT = 8000


def words(tag, n):
    return " ".join("%s%d" % (tag, i) for i in range(n))


def headings(n, size=40):
    """A file of `##` sections, each with an intro, a `###` part and a list."""
    out = ["\n# Area title\n\nWhat this area is.\n\n"]
    for i in range(n):
        out.append("## Topic %d: what went wrong there\n\nIntro %s.\n\n### Detail %d\n\n%s.\n\n- item %d a\n- item %d b\n\n"
                   % (i, words("i%dw" % i, size), i, words("d%dw" % i, size), i, i))
    return "".join(out)


def bullets(n, size=40):
    """One flat list, the leads written over two lines."""
    out = ["\n# Flat area\n\n"]
    for i in range(n):
        out.append("- **Lesson %d about the\n  second line of its lead.** Body %s.\n" % (i, words("b%dw" % i, size)))
    return "".join(out)


def full_lines(text):
    return Counter(s for s in text.split("\n") if s.strip())


class Repo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rules-split-")
        self.addCleanup(tmp.cleanup)
        self.repo = os.path.join(os.path.realpath(tmp.name), "project")
        os.makedirs(self.repo)
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
             "-c", "core.autocrlf=false", *args],
            check=True, capture_output=True, text=True).stdout

    def path(self, name, folder="rules"):
        return os.path.join(self.repo, ".claude", folder, name)

    def write(self, name, text, folder="rules", commit=True):
        path = self.path(name, folder)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(text)
        if commit:
            self.commit()
        return path

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "state", "--allow-empty")

    def read(self, name, folder="rules"):
        with open(self.path(name, folder), encoding="utf-8", errors="surrogateescape", newline="") as f:
            return f.read()

    def files(self):
        out = {}
        for folder, dirs, names in os.walk(self.repo):
            dirs[:] = [d for d in dirs if d != ".git"]
            for n in names:
                with open(os.path.join(folder, n), "rb") as f:
                    out[os.path.relpath(os.path.join(folder, n), self.repo)] = f.read()
        return out

    def split(self, *args, limit=LIMIT):
        """(exit code, stdout, stderr) of the command."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)    # of a thread that another test left behind
            code = rs.main([self.repo, "--limit", str(limit), *args])
        return code, out.getvalue(), err.getvalue()

    def apply(self, limit=LIMIT):
        code, out, err = self.split("--apply", limit=limit)
        self.assertEqual((code, err), (0, ""))
        return out

    def index(self, name):
        """[(depth, line number, text)] of the index in a split rule."""
        part = self.read(name).split(rs.INDEX_HEAD)[1].split("<!-- rules-split")[0]
        found = re.findall(r"^( *)- (\d+): (.*)$", part, re.M)
        return [(len(pad) // 2, int(n), text) for pad, n, text in found]


class FirstSplit(Repo):
    def check(self, body, front=FRONT, limit=LIMIT):
        self.write("area.md", front + body)
        self.apply(limit)
        rule, ref = self.read("area.md"), self.read("area.md", "rules-reference")
        self.assertTrue(ref.endswith(body), "the original body stands in the reference verbatim")
        self.assertEqual(ref[:-len(body)], "# Full text of `.claude/rules/area.md` "
                                           "(kept by `airuleset.py rules-split`)\n")
        self.assertEqual(rule[:len(front)], front)
        self.assertLessEqual(len(rule), limit // 2)
        self.assertFalse(full_lines(front + body) - full_lines(rule + "\n" + ref))
        ref_lines = ref.split("\n")
        for _, line, text in self.index("area.md"):
            there = " ".join(re.sub(r"(?m)^#+ ", "", "\n".join(ref_lines[line - 1:line + 2])).split())
            self.assertIn(re.sub(r"…?( \(\+\d+ more\))?$", "", text), there, "line %d of the reference" % line)
        return rule, ref

    def test_headings(self):
        rule, _ = self.check(headings(24))
        self.assertIn("# Area title\n\nWhat this area is.\n\nThe full text of this rule is in "
                      "`.claude/rules-reference/area.md`", rule)
        topics = [t for depth, _, t in self.index("area.md") if depth == 0]
        self.assertEqual(topics, ["Topic %d: what went wrong there" % i for i in range(24)])
        newest = rule.split(rs.NEWEST_HEAD)[1]
        self.assertTrue(headings(24).rstrip().endswith(newest.split(rs.GAP)[-1].strip()))
        self.assertIn("d23w39", newest)
        self.assertNotIn("d1w1 ", newest)

    def test_flat_list(self):
        rule, _ = self.check(bullets(40))
        self.assertEqual([t for _, _, t in self.index("area.md")],
                         ["Lesson %d about the second line of its lead." % i for i in range(40)])
        self.assertIn("b39w39", rule)

    def test_mixture(self):
        body = bullets(20) + "\n## A section after the list\n\n" + bullets(12).split("\n\n", 1)[1] + "\n" + \
            "**A bold line without a list.** " + words("z", 300) + "\n"
        rule, _ = self.check(body)
        entries = self.index("area.md")
        self.assertIn((0, "A section after the list"), [(d, t) for d, _, t in entries])
        self.assertTrue(any(t.startswith("Lesson 3 ") for _, _, t in entries))
        self.assertTrue(any(d > 0 for d, _, _ in entries), "a long section shows its parts")

    def test_no_frontmatter_and_no_title(self):
        rule, _ = self.check(headings(24).split("\n\n", 2)[2].join(["\n", ""]), front="")
        self.assertTrue(rule.startswith("The full text of this rule"))

    def test_frontmatter_with_crlf_and_undecodable_bytes(self):
        front = FRONT.replace("\n", "\r\n")
        body = headings(24).replace("\n", "\r\n") + "bad byte \udcff here\r\n"
        self.check(body, front=front)

    def test_code_blocks_are_whole_and_give_no_entries(self):
        block = "```bash\n# not a heading\n\n- not a list item\n## nor this\n%s\n```\n"
        body = "\n# T\n\n" + "".join(
            "## Part %d\n\nText.\n\n%s\n- item with a block:\n  ~~~\n  # indented %d\n\n- inside\n  ~~~\n\n"
            % (i, block % words("c%dw" % i, 60), i) for i in range(24))
        rule, _ = self.check(body)
        shown = rule.split(rs.NEWEST_HEAD)[1]
        self.assertEqual(shown.count("```") % 2, 0)
        self.assertEqual(shown.count("~~~") % 2, 0)
        self.assertIn("## nor this", shown)
        for _, _, text in self.index("area.md"):
            self.assertNotRegex(text, "not a heading|not a list|nor this|indented|inside")

    def test_a_fence_that_is_never_closed_does_not_swallow_the_file(self):
        self.check("\n# T\n\n```\nleft open\n\n" + headings(24).split("\n\n", 1)[1])
        self.assertIn("Topic 23: what went wrong there", [t for _, _, t in self.index("area.md")])

    def test_a_heading_written_on_two_lines_is_one_entry(self):
        self.check("\n# T\n\n## A long name that goes\n## on here\n\nText.\n\n" + headings(24).split("\n\n", 2)[2])
        self.assertEqual(self.index("area.md")[0][2], "A long name that goes on here")

    def test_long_entries_end_at_a_word(self):
        name = words("word", 60)
        self.check("\n# T\n\n" + "".join("## %d %s\n\n%s\n\n" % (i, name, words("t", 200)) for i in range(12)))
        for _, _, text in self.index("area.md"):
            self.assertLessEqual(len(text), 141)
            self.assertRegex(text, r"^\d+ (word\d+ )+word\d+…$")

    def test_entries_get_shorter_before_any_is_left_out(self):
        name = words("word", 60)
        self.check("\n# T\n\n" + "".join("## %d %s\n\n%s\n\n" % (i, name, words("t", 60)) for i in range(30)))
        entries = [t for _, _, t in self.index("area.md")]
        self.assertEqual([t.split()[0] for t in entries], [str(i) for i in range(30)])
        self.assertLess(max(map(len, entries)), 100)
        self.assertGreater(min(map(len, entries)), 40)

    def test_too_many_parts_stay_with_their_section(self):
        """A level that does not fit is left out; the next one up is complete."""
        many = "".join("- **Point %d with a lead that is long enough to count.** x\n" % i for i in range(400))
        rule, _ = self.check("\n# T\n\n## First\n\n%s\n## Second\n\n%s\n" % (many, words("s", 400)), limit=12000)
        self.assertEqual([t for d, _, t in self.index("area.md") if d == 0], ["First", "Second"])
        self.assertLess(len(rule.split(rs.INDEX_HEAD)[1].split("<!--")[0]), 6000)

    def test_a_flat_list_too_long_for_any_index_names_every_nth_entry(self):
        self.check("\n# T\n\n" + "".join("- **Point %d with a lead that is long enough to count.** x\n" % i
                                         for i in range(900)), limit=12000)
        entries = self.index("area.md")
        more = [int(re.search(r"\(\+(\d+) more\)$", t)[1]) for _, _, t in entries if t.endswith("more)")]
        self.assertEqual(sum(more) + len(entries), 900)

    def test_an_oversized_opening_is_indexed_instead(self):
        opening = "".join("Paragraph %d. %s\n\n" % (i, words("o%dw" % i, 150)) for i in range(12))
        rule, _ = self.check("\n# T\n\n" + opening + "## Later\n\nText.\n")
        self.assertIn("Later", [t for _, _, t in self.index("area.md")])
        self.assertTrue(any(t.startswith("Paragraph 3.") for _, _, t in self.index("area.md")))
        self.assertTrue(rule[len(FRONT):].startswith("\n# T\n\nThe full text"))


class Files(Repo):
    def test_dry_run_shows_the_table_and_writes_nothing(self):
        self.write("sub/big.md", FRONT + headings(24))
        self.write("small.md", "short\n")
        before = self.files()
        code, out, err = self.split()
        self.assertEqual((code, err, self.files()), (0, "", before))
        size = format(len(FRONT + headings(24)), ",")
        self.assertRegex(out, r"\.claude/rules/sub/big\.md +%s  rule [\d,]+ \+ reference [\d,]+ \(new file\)" % size)
        self.assertNotIn("small.md", out)
        self.assertIn("1 rule file over 8,000 characters; nothing written, add --apply", out)

    def test_apply_touches_only_the_two_folders_and_never_commits(self):
        path = self.write("sub/big.md", FRONT + headings(24))
        self.write("small.md", "short\n")
        os.chmod(path, 0o640)
        self.commit()
        head = self.git("rev-parse", "HEAD")
        before = self.files()
        self.apply()
        after = self.files()
        changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
        self.assertEqual(changed, {".claude/rules/sub/big.md", ".claude/rules-reference/sub/big.md"})
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        for folder in ("rules", "rules-reference"):
            self.assertEqual(stat.S_IMODE(os.stat(self.path("sub/big.md", folder)).st_mode), 0o640)

    def test_a_second_run_changes_nothing(self):
        self.write("a.md", FRONT + headings(24))
        self.write("b.md", bullets(40))
        self.apply()
        before = self.files()
        self.assertIn("no rule file is over 8,000 characters", self.apply())
        self.commit()
        self.apply()
        self.assertEqual(self.files(), before)

    def test_a_reference_of_somebody_else_is_kept(self):
        own = "# Archive\n\n## Topic 3: what went wrong there\n\nHand-written.\n"
        self.write("area.md", own, folder="rules-reference")
        self.write("area.md", FRONT + headings(24))
        self.assertIn("added below the text already there", self.apply())
        ref = self.read("area.md", "rules-reference")
        self.assertTrue(ref.startswith(own + "\n# Full text of `.claude/rules/area.md` (kept by"))
        self.assertTrue(ref.endswith(headings(24)))
        line = next(n for _, n, t in self.index("area.md") if t.startswith("Topic 3:"))
        self.assertIn("i3w0", ref.split("\n")[line + 1])
        self.commit()
        self.write("area.md", self.read("area.md") + "\n" + bullets(40).split("\n\n", 1)[1])
        self.apply()
        ref = self.read("area.md", "rules-reference")
        self.assertEqual((ref.count("Hand-written."), ref.count("i3w0 "), ref.count("b39w39")), (1, 1, 1))

    def test_a_run_that_stopped_between_the_two_files_is_repeated_safely(self):
        self.write("area.md", FRONT + headings(24))
        self.apply()
        done = self.files()
        self.write("area.md", FRONT + headings(24))
        self.apply()
        self.assertEqual(self.files(), done)

    def test_a_linked_rule_is_left_alone(self):
        outside = os.path.join(os.path.dirname(self.repo), "shared.md")
        with open(outside, "w", encoding="utf-8") as f:
            f.write(headings(24))
        self.write("small.md", "short\n")
        os.symlink(outside, self.path("shared.md"))
        self.commit()
        self.assertIn("no rule file is over", self.apply())
        self.assertTrue(os.path.islink(self.path("shared.md")))


class Refusals(Repo):
    def refused(self, *args):
        before = self.files()
        code, out, err = self.split(*args)
        self.assertEqual((code, self.files()), (1, before))
        self.assertIn("refused, nothing was written", err)
        return err

    def test_no_rules_folder(self):
        self.assertIn("has no .claude/rules directory", self.refused("--apply"))
        self.assertIn("has no .claude/rules directory", self.refused())

    def test_uncommitted_change(self):
        self.write("area.md", FRONT + headings(24))
        self.write("other.md", FRONT + headings(24))
        self.write("area.md", FRONT + headings(24) + "new\n", commit=False)
        for args in (["--apply"], []):
            err = self.refused(*args)
            self.assertIn(".claude/rules/area.md", err)
            self.assertNotIn("other.md", err)

    def test_a_file_git_does_not_know(self):
        self.write("area.md", FRONT + headings(24), commit=False)
        self.assertIn(".claude/rules/area.md", self.refused("--apply"))

    def test_uncommitted_reference(self):
        self.write("area.md", FRONT + headings(24))
        self.write("area.md", "notes\n", folder="rules-reference", commit=False)
        self.assertIn(".claude/rules-reference/area.md", self.refused("--apply"))

    def test_a_reference_folder_that_git_ignores(self):
        # the full text would live on one box only, and the commit would lose it
        self.write("area.md", FRONT + headings(24))
        with open(os.path.join(self.repo, ".gitignore"), "w") as f:
            f.write(".claude/*\n!.claude/rules/\n")
        before = self.read("area.md")
        err = self.refused("--apply")
        self.assertIn("!.claude/rules-reference/", err)
        self.assertEqual(self.read("area.md"), before)
        with open(os.path.join(self.repo, ".gitignore"), "a") as f:
            f.write("!.claude/rules-reference/\n")
        self.apply()
        self.assertLess(len(self.read("area.md")), len(before))

    def test_an_uncommitted_small_rule_is_no_reason(self):
        self.write("area.md", FRONT + headings(24))
        self.write("small.md", "short\n", commit=False)
        self.apply()

    def test_no_git_repository(self):
        self.write("area.md", FRONT + headings(24))
        os.rename(os.path.join(self.repo, ".git"), os.path.join(self.repo, "not-git"))
        self.assertIn("git cannot tell", self.refused("--apply"))

    def test_a_reference_folder_that_leads_elsewhere(self):
        self.write("area.md", FRONT + headings(24))
        outside = os.path.join(os.path.dirname(self.repo), "outside")
        os.mkdir(outside)
        os.symlink(outside, os.path.join(self.repo, ".claude", "rules-reference"))
        self.assertIn("link to another place", self.refused("--apply"))
        self.assertEqual(os.listdir(outside), [])

    def test_a_frontmatter_that_leaves_no_room(self):
        front = "---\npaths:\n" + "".join('  - "src/%d/**"\n' % i for i in range(700)) + "---\n"
        self.write("area.md", front + headings(4))
        self.assertIn("frontmatter and opening text alone", self.refused("--apply"))


class SecondGrowth(Repo):
    """The rule is over the limit again, after people wrote in it."""

    FILLER = "".join("- **Later lesson %d.** %s\n" % (i, words("f%dw" % i, 40)) for i in range(30))

    def setUp(self):
        super().setUp()
        self.write("area.md", FRONT + headings(24))
        self.apply()
        self.commit()
        self.first = self.read("area.md", "rules-reference")

    def grow(self, change=lambda text: text, added="", filler=FILLER):
        """Edit the split rule, append `added` and filler, run again; the new reference."""
        text = self.read("area.md")
        edited = change(text)
        self.write("area.md", edited.rstrip("\n") + "\n\n" + added + filler)
        self.out = self.apply()
        rule, ref = self.read("area.md"), self.read("area.md", "rules-reference")
        self.assertLessEqual(len(rule), LIMIT // 2)
        self.assertTrue(rule.startswith(FRONT))
        for generated in ("<!-- rules-split", rs.INDEX_HEAD, rs.NEWEST_HEAD, rs.GAP, "not loaded automatically"):
            self.assertNotIn(generated, ref)
        state = self.files()
        self.commit()
        self.apply()
        self.assertEqual(self.files(), state, "a third run finds nothing to do")
        body = rs.split_frontmatter(rule)[1]
        full = ref.split("\n", 1)[1]
        self.assertEqual(rs.merge(full, body), (full, 0), "nothing in the new rule counts as new")
        return ref

    def replaced(self, old, new):
        def change(text):
            head, tail = text.split(rs.NEWEST_HEAD)
            self.assertEqual(tail.count(old), 1, old)
            return head + rs.NEWEST_HEAD + tail.replace(old, new)
        return change

    def test_added_text_is_appended_once(self):
        added = "## New topic\n\nWhy it broke.\n\n```\n## code\n```\n\n"
        ref = self.grow(added=added)
        self.assertEqual(ref, self.first + added + self.FILLER)
        self.assertIn("(33 parts added or corrected)", self.out)
        self.assertIn("New topic", [t for _, _, t in self.index("area.md")])
        self.assertIn("f29w39", self.read("area.md"))

    def test_twice(self):
        ref = self.grow()
        again = "".join("- **Even later %d.** %s\n" % (i, words("g%dw" % i, 40)) for i in range(30))
        self.assertEqual(self.grow(filler=again), ref.rstrip("\n") + "\n" + again)

    def test_a_corrected_block_replaces_its_old_wording(self):
        ref = self.grow(self.replaced("d23w7 ", "RIGHT "))
        want = self.first.replace("d23w7 ", "RIGHT ")
        self.assertEqual(ref, want + self.FILLER)

    def test_a_block_that_got_longer_is_not_doubled(self):
        ref = self.grow(self.replaced("d23w39.", "d23w39. And %s." % words("more", 90)))
        self.assertEqual((ref.count("d23w39."), ref.count("more89")), (1, 1))

    def test_a_shortened_block_keeps_its_full_text(self):
        ref = self.grow(self.replaced(" ".join("d23w%d" % i for i in range(6, 40)), "d23w6"))
        self.assertEqual(ref, self.first + self.FILLER)

    def test_a_removed_block_stays_in_the_reference(self):
        ref = self.grow(self.replaced("- item 23 a\n", ""))
        self.assertEqual(ref, self.first + self.FILLER)

    def test_text_put_between_shown_blocks_stands_there_in_the_reference(self):
        ref = self.grow(self.replaced("- item 23 a\n", "- item 23 a\n- item 23 new\n"))
        self.assertIn("- item 23 a\n- item 23 new\n- item 23 b\n", ref)

    def test_a_heading_and_a_line_used_before_are_new_again_in_a_new_section(self):
        """Equal text elsewhere is no reason to leave a line out of a section."""
        added = "## New topic\n\n### Detail 23\n\n- item 23 a\n\n"
        self.assertEqual(self.grow(added=added), self.first + added + self.FILLER)

    def test_text_written_into_the_opening_and_the_index(self):
        def change(text):
            text = text.replace("What this area is.\n", "What this area is.\n\nAlso this.\n")
            return text.replace(rs.INDEX_HEAD + "\n\n", rs.INDEX_HEAD + "\n\n- **Put here.** By mistake.\n")
        ref = self.grow(change)
        self.assertEqual((ref.count("Also this."), ref.count("- **Put here.** By mistake.")), (1, 1))
        self.assertIn("What this area is.\n\nAlso this.\n", ref)
        self.assertIn("Also this.", self.read("area.md").split("The full text")[0])

    def test_a_correction_made_only_in_the_reference_is_not_undone(self):
        self.write("area.md", self.first.replace("d23w7 ", "RIGHT "), folder="rules-reference")
        ref = self.grow()
        self.assertEqual(ref, self.first.replace("d23w7 ", "RIGHT ") + self.FILLER)
        self.assertNotIn("d23w7 ", self.read("area.md"))

    def test_the_same_block_corrected_in_both_files_keeps_both(self):
        self.write("area.md", self.first.replace("d23w7 ", "ONE "), folder="rules-reference")
        ref = self.grow(self.replaced("d23w9 ", "TWO "))
        self.assertEqual((ref.count("ONE "), ref.count("TWO ")), (1, 1))

    def test_a_new_section_on_top_of_the_shown_ones_stays_in_one_piece(self):
        """Its lines also stand in an old section that the rule does not show."""
        added = "## New topic\n\n### Detail 3\n\n- item 3 a\n\n"
        first_shown = self.read("area.md").split(rs.NEWEST_HEAD)[1].split("\n")[2]
        ref = self.grow(self.replaced(first_shown + "\n", added + first_shown + "\n"))
        self.assertEqual(ref, self.first.replace(first_shown + "\n", added + first_shown + "\n") + self.FILLER)

    def test_without_the_hash_comment(self):
        ref = self.grow(lambda text: re.sub(r"<!-- rules-split.*-->\n", "", text))
        self.assertEqual(ref, self.first + self.FILLER)


class Command(Repo):
    def test_it_is_a_subcommand_of_airuleset(self):
        self.assertIs(airuleset.SUBCOMMANDS["rules-split"], rs.cmd_rules_split)
        self.write("area.md", FRONT + headings(120))
        r = subprocess.run([sys.executable, os.path.join(REPO_DIR, "airuleset.py"), "rules-split", self.repo],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 rule file over 40,000 characters; nothing written", r.stdout)
        os.rename(self.path(""), self.path("").rstrip("/") + "-gone")
        r = subprocess.run([sys.executable, os.path.join(REPO_DIR, "airuleset.py"), "rules-split", self.repo],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main()
