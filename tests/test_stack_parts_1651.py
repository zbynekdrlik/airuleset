"""#1651: the list of what the shared stacks have is made from their sources and goes out with every release."""
import base64
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_stack_parts as sp  # noqa: E402
from _stack_testlib import commit_all, git, git_repo  # noqa: E402

CRATES = {
    "wstack": {"crates/wstack-page": ("wstack-page", "Serves the page that Trunk built"),
               "pages/look": ("look-page", "The small page that the browser tests open")},
    "astack": {"crates/astack-eq": ("astack-eq", "An equaliser")},
    "vstack": {"av/ndi": ("av-ndi", "The cambox NDI side (camera-box #1487, vstack #8 batch 2): sender and receiver."),
               "jxs/sys": ("svt-jpegxs-sys", "the codec"), "vendor/pixelforge": ("pixelforge", "A library"),
               "av/new": ("av-new", "")},
    "dstack": {"crates/dlink": ("dlink", "The Dante device an application embeds")},
    "nstack": {"crates/nstack": ("nstack", "Network video")},
}
LOCK = ('[[package]]\nname = "wstack-page"\nversion = "0.28.0"\n'
        'source = "git+https://github.com/zbynekdrlik/wstack?tag=v0.28.0#abc"\n\n'
        '[[package]]\nname = "serde"\nversion = "1.0.0"\n'
        'source = "registry+https://github.com/rust-lang/crates.io-index"\n')
ROWS = [{"name": "streamer", "stack": "house", "work_branch": "dev"},
        {"name": "new-one", "stack": "house", "work_branch": "dev"},
        {"name": "odoo-erp", "stack": "odoo"}, {"name": "wstack", "stack": "house"}]


class FakeGh:
    """`gh api`, answering from CRATES; `down` makes every call fail."""

    def __init__(self, down=False):
        self.down, self.asked = down, []

    def __call__(self, argv, **_kw):
        path = argv[2]
        self.asked.append(path)
        out = None if self.down else self.answer(path)
        return SimpleNamespace(returncode=0 if out is not None else 1, stdout=out or "", stderr="HTTP 404")

    def answer(self, path):
        repo, rest = path.split("/", 3)[2], path.split("/", 3)[3]
        if rest == "releases/latest":
            return json.dumps({"tag_name": "v1.2.3"})
        if rest.startswith("git/trees/"):
            return json.dumps({"tree": [{"path": d + "/Cargo.toml"} for d in CRATES[repo]] + [{"path": "README.md"}]})
        if rest.startswith("contents/Cargo.lock"):
            return LOCK if repo == "streamer" else None
        name, about = CRATES[repo][rest[len("contents/"):-len("/Cargo.toml")]]
        text = '[package]\nname = "%s"\n%s' % (name, 'description = "%s"\n' % about if about else "")
        return json.dumps({"content": base64.b64encode(text.encode()).decode()})


class TestTheList(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGh()
        self.text = sp.render(sp.collect(ROWS, run=self.gh), "1.1.2027")

    def test_it_names_the_parts_and_nothing_internal(self):
        self.assertEqual(sp.part_names(self.text), {"wstack-page", "astack-eq", "av-ndi", "dlink", "nstack"})
        self.assertIn("**wstack** v1.2.3: around a page", self.text)

    def test_ticket_numbers_go_and_the_user_of_a_part_is_named(self):
        self.assertIn("- `av-ndi`: The cambox NDI side: sender and receiver\n", self.text)
        self.assertIn("- `wstack-page`: Serves the page that Trunk built [streamer]\n", self.text)

    def test_only_house_projects_are_asked_and_one_without_a_lock_file_is_fine(self):
        locks = sorted(p for p in self.gh.asked if "Cargo.lock" in p)
        self.assertEqual(locks, ["repos/zbynekdrlik/%s/contents/Cargo.lock?ref=dev" % r for r in ("new-one", "streamer")])

    def test_a_long_description_is_cut_at_a_word(self):
        short = sp.cut(sp.clean_about("word " * 60), 90)
        self.assertLessEqual(len(short), 92)
        self.assertTrue(short.endswith("word …"), short)

    def test_a_longer_list_gets_shorter_lines_so_that_it_still_fits(self):
        many = [{"stack": "vstack", "release": "v1", "crates": [
            {"name": "part-%d" % i, "about": "what it does in many words " * 9, "users": []} for i in range(75)]}]
        text = sp.render(many, "1.1.2027")
        self.assertEqual(len(sp.part_names(text)), 75)
        self.assertLessEqual(len(text), sp.LIST_MAX)

    def test_the_shipped_list_loads_with_a_cargo_toml_and_has_every_stack(self):
        shipped = (ROOT / sp.LIST_FILE).read_text(encoding="utf-8")
        self.assertIn('  - "**/Cargo.toml"', shipped[:80])
        self.assertIn(sp.LIST_FILE, (ROOT / "profiles/universal.profile").read_text(encoding="utf-8").split())
        for stack in sp.STACKS:
            self.assertRegex(shipped, r"(?m)^\*\*%s\*\* v\d" % stack)
        self.assertGreater(len(sp.part_names(shipped)), 40)

    def test_it_comes_together_with_the_house_stack(self):
        hook = (ROOT / "hooks/inject-situational-rule.sh").read_text(encoding="utf-8")
        house = (ROOT / "rules/house-stack.md").read_text(encoding="utf-8")
        self.assertLess(sp.LIST_MAX + len(house), int(hook.split("MAX_TOTAL = ", 1)[1].split()[0]))


class TestTheRelease(unittest.TestCase):
    """`push` ships the list as the stacks are on that day."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.repo = git_repo(Path(td.name) / "r")
        (self.repo / "rules").mkdir()
        git(self.repo, "config", "user.email", "t@example.invalid")
        git(self.repo, "config", "user.name", "t")
        (self.repo / sp.LIST_FILE).write_text("old\n", encoding="utf-8")
        commit_all(self.repo)

    def refresh(self, **kw):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            got = sp.refresh_for_push(self.repo, run=FakeGh(**kw))
        return got, out.getvalue() + err.getvalue()

    def test_a_changed_list_is_committed_alone(self):
        (self.repo / "other.txt").write_text("not mine\n", encoding="utf-8")
        got, said = self.refresh()
        self.assertTrue(got)
        self.assertIn("renewed and committed", said)
        self.assertEqual(git(self.repo, "show", "--name-only", "--format=", "HEAD").split(), [sp.LIST_FILE])
        self.assertEqual(git(self.repo, "status", "--porcelain").split(), ["??", "other.txt"])

    def test_only_a_new_day_changes_nothing(self):
        sp.write_list(self.repo, run=FakeGh(), day="1.1.2027")
        commit_all(self.repo)
        head = git(self.repo, "rev-parse", "HEAD")
        self.assertFalse(self.refresh()[0])
        self.assertEqual((git(self.repo, "rev-parse", "HEAD"), git(self.repo, "status", "--porcelain")), (head, ""))

    def test_without_the_network_the_release_goes_on_and_says_so(self):
        got, said = self.refresh(down=True)
        self.assertIsNone(got)
        self.assertIn("NOT renewed", said)
        self.assertEqual((self.repo / sp.LIST_FILE).read_text(encoding="utf-8"), "old\n")

    def test_push_makes_it_before_its_checks(self):
        body = (ROOT / "cli_remote.py").read_text(encoding="utf-8").split("def cmd_push(", 1)[1]
        self.assertLess(body.index("refresh_for_push(REPO_DIR)"), body.index('["ruff", "check", "."]'))


class TestTheCommand(unittest.TestCase):
    def test_it_is_registered(self):
        r = subprocess.run([sys.executable, str(ROOT / "airuleset.py"), "stack-parts", "--help"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--write", r.stdout)


if __name__ == "__main__":
    unittest.main()
