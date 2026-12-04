"""#1432 — a non-developer work account (sn-david, sn-patrik) got the whole
developer ruleset and no role: asked "aká je tvoja úloha?" its Claude answered
"Zatiaľ nemám žiadnu úlohu ... Kód: písať, opravovať" (owner 4.12.2026).

An account that declares ``role`` gets the office profile, the office skills
and an airuleset-managed ``CLAUDE.md`` with its role in the project dir.
"""
import inspect
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import airuleset                     # noqa: E402
import cli_account_bootstrap as bootstrap   # noqa: E402
import cli_account_policy as policy  # noqa: E402
import cli_deployer_glue as glue     # noqa: E402
import cli_office_profile as office  # noqa: E402
from cli_config import parse_profile  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WORKERS = ("sn-david", "sn-patrik")


class TestDeclaration(unittest.TestCase):

    def test_both_work_accounts_declare_a_role(self):
        for acct in WORKERS:
            self.assertEqual(office.role_for(acct), "roles/%s.md" % acct)
            self.assertEqual(bootstrap.validate_account(acct, bootstrap.SERVICE_ACCOUNTS[acct]), [])

    def test_a_developer_account_has_no_role(self):
        self.assertIsNone(office.role_for("fohmixer"))
        self.assertIsNone(office.role_for("newlevel"))      # undeclared: no role, no error

    def test_a_bad_role_path_is_refused(self):
        for bad in ("../x.md", "/etc/x.md", "roles/missing-1432.md", "docs/x.md", 7):
            self.assertTrue(policy.validate_role({"role": bad}), bad)
        self.assertEqual(policy.validate_role({}), [])


class TestProfile(unittest.TestCase):

    def test_the_office_profile_has_no_developer_modules(self):
        entries = office.profile_entries("sn-david", airuleset.UNIVERSAL_PROFILE)
        self.assertIn("modules/core/message-status-marker.md", entries)
        self.assertIn("modules/core/user-questions-slovak.md", entries)
        for dev in ("modules/core/ci-monitoring.md", "modules/core/tdd-workflow.md",
                    "modules/core/pr-merge-policy.md", "modules/git/two-branch-workflow.md"):
            self.assertNotIn(dev, entries)

    def test_a_developer_account_keeps_the_universal_profile(self):
        self.assertEqual(office.profile_entries("fohmixer", airuleset.UNIVERSAL_PROFILE),
                         parse_profile(airuleset.UNIVERSAL_PROFILE))

    def test_the_office_skills_only(self):
        got = glue.skill_names_for_user("sn-david")
        self.assertTrue(got)
        self.assertLessEqual(set(got), set(office.OFFICE_SKILLS))
        self.assertNotIn("autopilot", got)
        self.assertIn("autopilot", glue.skill_names_for_user("fohmixer"))

    def test_install_and_diff_read_the_account_profile(self):
        self.assertIn("cli_office_profile", inspect.getsource(airuleset.cmd_install))
        import cli_config
        self.assertIn("cli_office_profile", inspect.getsource(cli_config.cmd_diff))


class TestRoleFile(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="office-1432-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def target(self, acct):
        return self.tmp / "devel" / acct / "CLAUDE.md"

    def test_the_role_lands_in_the_project_dir_with_the_marker(self):
        self.assertTrue(office.install_role("sn-david", home=self.tmp))
        text = self.target("sn-david").read_text(encoding="utf-8")
        self.assertIn(office.MARKER, text)
        self.assertIn("search_guides", text)
        self.assertIn("David", text)
        self.assertTrue(office.install_role("sn-david", home=self.tmp))   # idempotent

    def test_a_changed_role_is_rewritten(self):
        office.install_role("sn-patrik", home=self.tmp)
        self.target("sn-patrik").write_text(office.MARKER + "\nold\n", encoding="utf-8")
        office.install_role("sn-patrik", home=self.tmp)
        self.assertIn("Patrik", self.target("sn-patrik").read_text(encoding="utf-8"))

    def test_a_foreign_claude_md_is_never_overwritten(self):
        t = self.target("sn-david")
        t.parent.mkdir(parents=True)
        t.write_text("mine\n", encoding="utf-8")
        self.assertFalse(office.install_role("sn-david", home=self.tmp))
        self.assertEqual(t.read_text(encoding="utf-8"), "mine\n")

    def test_a_developer_account_gets_no_role_file(self):
        self.assertFalse(office.install_role("fohmixer", home=self.tmp))
        self.assertFalse((self.tmp / "devel").exists())

    def test_each_role_states_the_job_and_the_limits(self):
        for acct in WORKERS:
            text = (ROOT / "roles" / ("%s.md" % acct)).read_text(encoding="utf-8")
            for token in ("slovnormal-odoo", "search_guides", "read_guide",
                          "nikdy neprogramuj", "potvrd"):
                self.assertIn(token, text, (acct, token))


if __name__ == "__main__":
    unittest.main()
