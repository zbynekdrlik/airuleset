"""#1585: a rule file nobody installs reaches nobody. `rust-strictness` lay in a profile that nothing had ever installed."""
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import airuleset  # noqa: E402


class RulesReachSomebody(unittest.TestCase):

    def test_every_rule_is_installed_triggered_or_linked_into_rig_projects(self):
        installed = {Path(e).name for e in airuleset.parse_profile(airuleset.UNIVERSAL_PROFILE) if e.startswith("rules/")}
        others = (REPO / "hooks/situational-triggers.conf").read_text(encoding="utf-8") + (REPO / "cli_rig_rules.py").read_text(encoding="utf-8")
        for rule in sorted((REPO / "rules").glob("*.md")):
            self.assertTrue(rule.name in installed or rule.name in others, "%s is installed nowhere" % rule.name)

    def test_every_profile_is_installed_by_code(self):
        for profile in (REPO / "profiles").glob("*.profile"):
            named = subprocess.run(["git", "-C", str(REPO), "grep", "-lF", profile.name, "--", "*.py", ":!tests"], capture_output=True, text=True).stdout
            self.assertTrue(named, "%s is installed by nothing" % profile.name)

    def test_the_rust_rule_meets_every_rust_file(self):
        front = (REPO / "rules/rust-strictness.md").read_text(encoding="utf-8").split("---")[1]
        self.assertIn('"**/*.rs"', front)


if __name__ == "__main__":
    unittest.main()
