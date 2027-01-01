"""#1651: the list of what the shared stacks have is made from their sources and goes out with every release."""
import base64
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import cli_stack_parts as sp  # noqa: E402
from _stack_testlib import commit_all, git, git_repo  # noqa: E402

LINUX = '#![cfg(target_os = "linux")]\n'
# stack: {folder: (name, description, lib.rs)}; a crate without lib.rs is a program
CRATES = {
    "wstack": {"crates/wstack-page": ("wstack-page", "Serves the page that Trunk built", "pub mod a;\n"),
               "crates/wstack-login": ("wstack-login", "Logging in with a PIN", ""),
               "crates/wstack-mute": ("wstack-mute", "", ""),
               "pages/look": ("look-page", "The small page that the browser tests open", "")},
    "astack": {"crates/astack-eq": ("astack-eq", "An equaliser", ""), "crates/astack-pan": ("astack-pan", "Pan laws", "")},
    "vstack": {"av/ndi": ("av-ndi", "The cambox NDI side (camera-box #1487, vstack #8 batch 2): sender and receiver.", LINUX),
               "av/spout": ("spout-out", "Pictures over Spout", '#[cfg(windows)]\nmod win;\n'),
               "app": ("vcapture", "A capture box", None),
               "jxs/sys": ("svt-jpegxs-sys", "the codec", ""), "vendor/pixelforge": ("pixelforge", "A library", "")},
    "dstack": {"crates/dlink": ("dlink", "The Dante device an application embeds", "")},
    "nstack": {"crates/secret": ("nstack-secret", "words of a private repository", "")},
}


def _locked(name, repo):
    return '[[package]]\nname = "%s"\nversion = "0.28.0"\nsource = "git+https://github.com/zbynekdrlik/%s?tag=v1#abc"\n\n' % (name, repo)


LOCKS = {"streamer": {"Cargo.lock": _locked("wstack-page", "wstack") + _locked("dsync-client", "dsync")
                      + '[[package]]\nname = "serde"\nversion = "1.0.0"\nsource = "registry+https://x"\n',
                      "crates/intake/Cargo.lock": _locked("rtmp", "restreamer"), "vendor/x/Cargo.lock": _locked("no", "wstack")},
         "wall-bridge": {"Cargo.lock": _locked("gpu-card", "wall-songs") + _locked("ippper", "ippper.rs") + _locked("x", "y.git") + _locked("wb-draw", "wall-bridge")}}
ROWS = [{"name": "streamer", "stack": "house", "work_branch": "dev"},
        {"name": "wall-bridge", "stack": "house", "work_branch": "dev"},
        {"name": "gone", "stack": "house"}, {"name": "odoo-erp", "stack": "odoo"}, {"name": "wstack", "stack": "house"}]


class FakeGh:
    """`gh api`, answering from CRATES and LOCKS; `broken` maps a part of a path to the answer given instead."""

    def __init__(self, **broken):
        self.broken, self.asked = broken, []

    def __call__(self, argv, **_kw):
        path = argv[2]
        self.asked.append(path)
        for part, answer in self.broken.items():
            if part.replace("__", "/").replace("_DOT_", ".") in path:
                return answer if isinstance(answer, SimpleNamespace) else SimpleNamespace(returncode=0, stdout=answer, stderr="")
        out = self.answer(path)
        return SimpleNamespace(returncode=0 if out is not None else 1, stdout=out or "", stderr="gh: Not Found (HTTP 404)")

    def answer(self, path):
        repo, rest = path.split("/", 3)[2], path.split("/", 3)[3].split("?")[0]
        if rest == "releases/latest":
            return json.dumps({"tag_name": "v1.2.3"})
        if rest.startswith("git/trees/"):
            files = ["README.md"]
            if repo in CRATES:
                assert rest == "git/trees/v1.2.3", "the list is of the release, not of the branch: " + rest
                for d, (_n, _a, lib) in CRATES[repo].items():
                    files += [d + "/Cargo.toml", d + ("/src/main.rs" if lib is None else "/src/lib.rs")]
            elif repo in LOCKS:
                files += list(LOCKS[repo])
            else:
                return None
            return json.dumps({"tree": [{"path": f} for f in files], "truncated": False})
        rest = rest[len("contents/"):]
        if rest.endswith("Cargo.lock"):
            return LOCKS[repo][rest]
        folder, _, name = rest.rpartition("/src/lib.rs" if rest.endswith("lib.rs") else "/Cargo.toml")
        folder = folder or name
        crate, about, lib = CRATES[repo][folder]
        if rest.endswith("lib.rs"):
            return lib or "\n"
        text = '[package]\nname = "%s"\n%s' % (crate, 'description = "%s"\n' % about if about else "description.workspace = true\n")
        return json.dumps({"content": base64.b64encode(text.encode()).decode()})


LIMIT = SimpleNamespace(returncode=1, stdout="", stderr="gh: API rate limit exceeded (HTTP 403)")


class TestTheList(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGh()
        self.found = sp.collect(ROWS, run=self.gh)
        self.text = sp.render(self.found, "1.1.2027")

    def test_it_names_the_parts_and_nothing_internal(self):
        self.assertEqual(sp.part_names(self.text), {"wstack-page", "wstack-login", "astack-eq", "astack-pan", "av-ndi",
                                                    "spout-out", "vcapture", "dlink", "nstack"})
        self.assertIn("**wstack** v1.2.3: around a page", self.text)

    def test_where_a_part_runs_and_what_is_a_program(self):
        self.assertIn("- `av-ndi` (Linux): The cambox NDI side: sender and receiver\n", self.text)
        self.assertIn("- `spout-out` (Windows): ", self.text)
        self.assertIn("- `vcapture` (program): ", self.text)
        self.assertEqual([sp.only_on(t) for t in ("pub mod a;", "#[cfg(unix)]\nmod u;\n#[cfg(windows)]\nmod w;")], ["", ""])

    def test_the_users_of_a_part_and_what_goes_between_applications(self):
        self.assertIn("- `wstack-page`: Serves the page that Trunk built [streamer]\n", self.text)
        self.assertIn("- ippper.rs: `ippper` [wall-bridge]\n- restreamer: `rtmp` [streamer]\n"
                      "- wall-songs: `gpu-card` [wall-bridge]\n- y: `x` [wall-bridge]\n", self.text)
        self.assertNotIn("dsync-client", self.text)
        self.assertNotIn("wb-draw", self.text)

    def test_a_private_repository_is_not_quoted(self):
        self.assertNotIn("secret", self.text)
        self.assertEqual([p for p in self.gh.asked if "/nstack/" in p], ["repos/zbynekdrlik/nstack/releases/latest"])

    def test_a_crate_that_says_nothing_about_itself_is_named_to_the_release(self):
        self.assertEqual(self.found["stacks"][0]["silent"], ["wstack-mute"])

    def test_half_an_answer_is_none(self):
        """GitHub may cut a tree, answer 200 with nothing, or end at its limit half way."""
        for broken in ({"astack__git": '{"tree": [{"path": "README.md"}], "truncated": true}'}, {"astack__git": '{"tree": []}'},
                       {"astack__git": '{"tree": [{"path": "README.md"}]}'}, {"dstack__releases": '{"tag_name": ""}'},
                       {"Cargo_DOT_lock": LIMIT}, {"wstack-page__Cargo": LIMIT}):
            with self.subTest(broken), self.assertRaises(RuntimeError):
                sp.collect(ROWS, run=FakeGh(**broken))

    def test_a_long_description_is_cut_at_a_word(self):
        short = sp.cut(sp.clean_about("word " * 60), 90)
        self.assertLessEqual(len(short), 92)
        self.assertTrue(short.endswith("word …"), short)

    def test_a_longer_list_gets_shorter_lines_so_that_it_still_fits(self):
        many = {"elsewhere": {}, "stacks": [{"stack": "vstack", "release": "v1", "crates": [
            {"name": "part-%d" % i, "about": "what it does in many words " * 9, "users": [], "marks": []} for i in range(75)]}]}
        text = sp.render(many, "1.1.2027")
        self.assertEqual(len(sp.part_names(text)), 75)
        self.assertLessEqual(len(text), sp.LIST_MAX)

    def test_the_shipped_list_loads_with_a_cargo_toml_and_has_every_stack(self):
        shipped = (ROOT / sp.LIST_FILE).read_text(encoding="utf-8")
        self.assertIn('  - "**/Cargo.toml"', shipped[:80])
        self.assertIn(sp.LIST_FILE, (ROOT / "profiles/universal.profile").read_text(encoding="utf-8").split())
        counts = sp._by_stack(shipped)
        for stack in sp.STACKS:
            self.assertGreaterEqual(counts[stack], 1 if stack in sp.FIXED_PARTS else 5, stack)


class TestTheRelease(unittest.TestCase):
    """`push` ships the list as the stacks are on that day."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.repo = git_repo(Path(td.name) / "r")
        (self.repo / "rules").mkdir()
        git(self.repo, "config", "user.email", "t@example.invalid")
        git(self.repo, "config", "user.name", "t")
        self.list = self.repo / sp.LIST_FILE
        self.list.write_text("old\n", encoding="utf-8")
        commit_all(self.repo)
        rows = mock.patch.object(sp, "_rows", return_value=ROWS)
        rows.start()
        self.addCleanup(rows.stop)

    def refresh(self, **broken):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            got = sp.refresh_for_push(self.repo, run=FakeGh(**broken))
        return got, out.getvalue() + err.getvalue()

    def assertUntouched(self, got, said, text="old\n"):
        self.assertIsNone(got)
        self.assertIn("NOT renewed", said)
        self.assertEqual(self.list.read_text(encoding="utf-8"), text)

    def test_a_changed_list_is_committed_alone(self):
        (self.repo / "other.txt").write_text("not mine\n", encoding="utf-8")
        git(self.repo, "add", "other.txt")
        got, said = self.refresh()
        self.assertTrue(got)
        self.assertIn("renewed and committed", said)
        self.assertIn("wstack-mute", said)
        self.assertEqual(git(self.repo, "show", "--name-only", "--format=", "HEAD").split(), [sp.LIST_FILE])
        self.assertEqual(git(self.repo, "status", "--porcelain").split(), ["A", "other.txt"])

    def test_only_a_new_day_changes_nothing(self):
        sp.write_list(self.repo, run=FakeGh(), day="1.1.2027")
        commit_all(self.repo)
        head = git(self.repo, "rev-parse", "HEAD")
        self.assertIs(self.refresh()[0], False)
        self.assertEqual((git(self.repo, "rev-parse", "HEAD"), git(self.repo, "status", "--porcelain")), (head, ""))

    def test_a_list_written_by_hand_before_the_release_goes_out_with_it(self):
        sp.write_list(self.repo, run=FakeGh(), day="1.1.2027")
        self.assertIs(self.refresh()[0], True)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_whatever_goes_wrong_the_release_goes_on_and_says_so(self):
        for broken in ({"repos": LIMIT}, {"repos": "null"}, {"repos": "[]"}, {"repos": "no json"}, {"git__trees": '{"tree": null}'}):
            with self.subTest(broken):
                self.assertUntouched(*self.refresh(**broken))

    def test_a_commit_that_fails_leaves_the_list_as_it_was(self):
        (self.repo / ".git/index.lock").write_text("", encoding="utf-8")
        self.assertUntouched(*self.refresh())
        (self.repo / ".git/index.lock").unlink()
        self.assertTrue(self.refresh()[0])

    def test_a_git_that_answers_nothing_does_not_empty_the_list(self):
        """The first release of 1.28.0: a test of `push` with a mocked `subprocess.run` emptied the real file."""
        nothing = SimpleNamespace(returncode=0, stdout="", stderr="")
        with mock.patch.object(sp.subprocess, "run", return_value=nothing):
            self.assertUntouched(*self.refresh())

    def test_not_on_another_branch(self):
        git(self.repo, "switch", "-q", "-c", "work")
        got, said = self.refresh()
        self.assertUntouched(got, said)
        self.assertIn("not on main", said)

    def test_a_stack_that_lost_its_parts_is_looked_at_first(self):
        sp.write_list(self.repo, run=FakeGh(), day="1.1.2027")
        commit_all(self.repo)
        before = self.list.read_text(encoding="utf-8")
        fewer = {"wstack": {"crates/wstack-page": CRATES["wstack"]["crates/wstack-page"]}}
        with mock.patch.dict(CRATES, fewer):
            got, said = self.refresh()
            self.assertUntouched(got, said, before)
            self.assertIn("wstack 1 of 2", said)
            self.assertTrue(sp.write_list(self.repo, run=FakeGh(), force=True))

    def test_push_makes_it_before_its_checks(self):
        body = (ROOT / "cli_remote.py").read_text(encoding="utf-8").split("def cmd_push(", 1)[1]
        self.assertLess(body.index("refresh_for_push(REPO_DIR)"), body.index('["ruff", "check", "."]'))

    def test_it_does_nothing_in_a_test_run(self):
        with mock.patch.dict(os.environ), mock.patch.object(sp, "write_list") as write:
            os.environ.pop("PYTEST_CURRENT_TEST", None)
            self.assertIsNone(sp.refresh_for_push(self.repo))
        write.assert_not_called()


class TestTheCommand(unittest.TestCase):
    def test_it_is_registered(self):
        r = subprocess.run([sys.executable, str(ROOT / "airuleset.py"), "stack-parts", "--help"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--write", r.stdout)

    def test_an_account_that_cannot_read_a_stack_is_told_where_the_list_is(self):
        err = io.StringIO()
        with mock.patch.object(sp, "collect", side_effect=RuntimeError("nstack: HTTP 404")), contextlib.redirect_stderr(err):
            self.assertEqual(sp.cmd_stack_parts(SimpleNamespace(write=False, force=False)), 1)
        self.assertIn("~/.claude/rules/stack-parts.md", err.getvalue())


if __name__ == "__main__":
    unittest.main()
