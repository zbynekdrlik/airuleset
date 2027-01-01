"""#1579: `onboard-project --audit` names a project's own copy of a part that a shared stack has."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import cli_onboard_shared as shared  # noqa: E402
import cli_onboard_stack as stack  # noqa: E402


def cargo(*deps):
    return '[package]\nname = "x"\nversion = "1.0.0"\n[dependencies]\n' + "".join('%s = "1"\n' % d for d in deps)


PLAYER = "class P {\n  process(_inputs, outputs) { }\n}\nregisterProcessor('p', P)\n"


class OwnCopies(unittest.TestCase):
    def rows(self, files, name="presenter", via_audit=False):
        with tempfile.TemporaryDirectory() as d:
            for rel, text in files.items():
                (Path(d) / rel).parent.mkdir(parents=True, exist_ok=True)
                (Path(d) / rel).write_text(text)
            if via_audit:
                found = stack.audit_drift(d, claude_md="", entry={"name": name, "stack": "house"})
                return [r["detail"].split(":")[0] for r in found if r["kind"] == "own-copy"]
            return [r["detail"].split(":")[0] for r in shared.own_copies(d, name)]

    def test_an_own_https_tray_icon_or_player_is_named(self):
        self.assertEqual(self.rows({"crates/a/Cargo.toml": cargo("instant-acme", "axum")}), ["instant-acme"])
        self.assertEqual(self.rows({"crates/a/Cargo.toml": cargo("tray-icon")}), ["tray-icon"])
        self.assertEqual(self.rows({"Cargo.toml": cargo("axum"), "crates/a/src/listen/player.js": PLAYER}), ["registerProcessor"])
        self.assertEqual(self.rows({"crates/a/Cargo.toml": cargo("ksni", "rustls-acme")}), ["rustls-acme", "ksni"])

    def test_the_parts_of_the_stack_are_no_copies(self):
        self.assertEqual(self.rows({"crates/a/Cargo.toml": cargo("wstack-https", "wstack-tray", "tauri"), "ui/app.js": "play()\n"}), [])

    def test_what_is_built_or_only_tested_is_not_the_projects_own(self):
        self.assertEqual(self.rows({"Cargo.toml": cargo("axum") + "[dev-dependencies]\ninstant-acme = \"1\"\n",
                                    "target-win/doc/x.js": PLAYER, "crates/ui/dist/listen.js": PLAYER}), [])

    def test_a_microphone_is_no_player(self):
        self.assertEqual(self.rows({"ui/mic.js": "class M { process(inputs) { } }\nregisterProcessor('mic', M)\n", "ui/a.js": "process(a, b)\n"}), [])

    def test_the_stack_that_has_the_part_is_not_reported_the_other_stacks_are(self):
        files = {"crates/a/Cargo.toml": cargo("instant-acme", "tray-icon")}
        self.assertEqual((self.rows(files, "wstack"), self.rows(files, "dstack")), ([], ["instant-acme", "tray-icon"]))

    def test_a_box_that_cannot_be_read_is_said_once(self):
        def dead(argv, **_kw):
            return subprocess.CompletedProcess(argv, 255, "", "no route")
        rows = stack.audit_drift("/x", host="dev1", run=dead, claude_md="", entry={"name": "x", "stack": "house"})
        self.assertEqual([r["kind"] for r in rows], ["unverified-stack"])

    def test_the_audit_shows_them(self):
        self.assertEqual(self.rows({"crates/a/Cargo.toml": cargo("instant-acme")}, via_audit=True), ["instant-acme"])


class TheRules(unittest.TestCase):
    RULE = (REPO / "rules" / "house-stack.md").read_text()

    def test_the_tray_comes_from_wstack(self):
        row = next(ln for ln in self.RULE.splitlines() if ln.startswith("| Tray |"))
        self.assertIn("`wstack-tray`", row)
        self.assertNotIn("wb-tray", self.RULE)
        import cli_onboard_tray
        self.assertIn("wstack-tray", cli_onboard_tray.foundation_tray_body("x", "y"))

    def test_an_existing_project_takes_the_shared_parts_too(self):
        module = (REPO / "modules" / "quality" / "architecture-first.md").read_text()
        for text in (self.RULE, module):
            self.assertRegex(text, r"[Aa]n existing project keeps its (own )?stack, but takes")
        self.assertIn("`~/.claude/rules/stack-parts.md`", module)   # the stacks and their parts, #1651
        for name in ("wstack", "astack", "vstack", "dstack", "nstack"):
            self.assertIn("`%s`" % name, self.RULE)

    def test_every_part_the_audit_looks_for_has_its_stack_in_the_rule(self):
        for _what, owner in shared.PARTS.values():
            self.assertIn("`%s`" % owner, self.RULE)
        self.assertIn("`own-copy`", self.RULE)
        self.assertIn("`own-copy`", (REPO / "skills" / "onboard-project" / "SKILL.md").read_text())


if __name__ == "__main__":
    unittest.main()
