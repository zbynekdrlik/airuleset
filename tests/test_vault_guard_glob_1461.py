"""#1461: a recursive grep over a glob deep inside a project is ordinary work (more than half of the
guard's refusals of 17.-22.12.2026 had a path like `crates/*/tests/*.rs`); a glob that can be an
account home, or the store's own folder, is still refused."""
import json
import os
import subprocess
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "hooks" / "block-vault-store-read.sh"
HOME = os.path.normpath(os.environ.get("HOME", "/home/newlevel"))
REPO = HOME + "/devel/repo"
STORE = "~/.claude/" + "sec" + "rets"


def run(cmd, cwd=REPO):
    payload = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd}
    return subprocess.run(["/bin/bash", str(HOOK)], input=json.dumps(payload), capture_output=True,
                          text=True, env={"PATH": "/usr/bin:/bin", "HOME": HOME}, check=False)


class RecursiveGrepWithGlobs(unittest.TestCase):
    def verdicts(self, code, commands, cwd=REPO):
        for cmd in commands:
            with self.subTest(cmd=cmd, cwd=cwd):
                r = run(cmd, cwd)
                self.assertEqual(r.returncode, code, r.stdout + r.stderr)

    def test_a_glob_inside_a_project_passes(self):
        self.verdicts(0, [
            'grep -rn "tempfile" crates/*/Cargo.toml crates/*/tests/*.rs',
            "grep -rn x crates/web/src/*.rs crates/web/src/**/*.rs 2>/dev/null",
            'grep -rn "_inherit" addons/*/models/*.py',
            "grep -n ASPM -r ~/.cargo/git/checkouts/dstack*/*/ --include=*.toml",
            "grep -rn gpu .claude/rules/*.md scripts/*/*.ps1",
            "grep -rl MARK ~/.claude/work-products/*.sh ~/.claude/work-products/*/*.sh",
            "grep -rn x %s/*/.claude/*" % REPO,
        ])

    def test_a_glob_that_can_be_a_home_or_the_store_is_refused(self):
        self.verdicts(2, ["grep -r password " + p for p in (
            "~/*", "/home/*", "/home/*/*", "/home/*/.claude/*", "~/.claude/*", "~/**/*", "/**/*",
            "/home/**", "~/.cl*/s*", "/*/*", "/h*/*/*", "/root/*", STORE + "/*", "../../*")])
        self.verdicts(2, ["grep -r password *", "grep -r password */*"], cwd=HOME)
        self.verdicts(2, ["grep -r password */*"], cwd="/home")
        self.verdicts(2, ["grep -r password h*/*"], cwd="/")

    def test_a_glob_that_spells_the_way_to_the_store_is_refused(self):
        """Review: each of these reached a key and passed after the first version."""
        me, name = HOME.rsplit("/", 1)[1], STORE.rsplit("/", 1)[1]
        self.verdicts(2, ["grep -r password " + p for p in (
            "/h*/*", "/hom?/*", "/[h]ome/*", "/h*/%s*" % me[:3], "/*", "/h*", "/h*/" + me, "/" + HOME,
            "~/.c*/%s/*" % name, "~/.c*/" + name, "~/.[c]laude/%s/*" % name, "~/.claude/[^p]*/*",
            "~/.claude/[!p]*/*", "~/.claude/[[:alpha:]]*/*", "/home/*/.c*/%s/*" % name, "/root/.c*/s*",
            "~/.*/s*", "~/.c*")])

    def test_a_glob_beside_the_store_passes(self):
        self.verdicts(0, ["grep -r password " + p for p in (
            "~/.config/*/*.json", "~/.claude/projects/*/memory/*.md", "~/.claude/[p]*/*.md",
            "~/devel/*/.claude/*", "~/devel/**/*.py", "/etc/*/*.conf", "/srv/*/*")])     # the push gate's own HOME is under /tmp


if __name__ == "__main__":
    unittest.main()
