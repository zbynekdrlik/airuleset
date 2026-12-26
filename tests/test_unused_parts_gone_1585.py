"""Skills and an agent that nobody used are gone, and nothing points at them.

The list was measured over all accounts (ref issue 1585). docs/, audits/ and
.claude/rules-reference/ are history and keep the old names.
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import airuleset  # noqa: E402

SKILLS = ("autopilot-dialog", "autopilot-master", "claude-code-log",
          "ask-before-assuming-deep", "issue-planner", "mutation-sweep",
          "odoo-discuss-xmlrpc", "rules-audit")
COMMANDS = ("autopilot-dialog", "autopilot-master", "issue-planner",
            "mutation-sweep", "rules-audit")
AGENT = "ticket-validator"

HISTORY = ("docs/", "audits/", ".claude/rules-reference/")
# What a session reads; here the bare name is a pointer too.
TEXTS = ("modules/", "skills/", "agents/", "rules/", "profiles/", "hooks/")

# A path (also `ROOT / "skills" / "x"` and the `odoo-discuss-*` wildcard) or a
# typed command.
POINTER = re.compile(
    r"skills(?:/|\" / \")(?:%s)(?![\w-])|skills/odoo-discuss-\*"
    r"|agents(?:/|\" / \")%s(?![\w-])"
    r"|(?<![\w./~>-])/(?:%s)(?![\w-])"
    % ("|".join(SKILLS), AGENT, "|".join(COMMANDS)))
NAME = re.compile(r"(?<![\w-])(?:%s)(?![\w-])" % "|".join(SKILLS + (AGENT,)))


def live_files():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=str(ROOT), check=True,
                         capture_output=True, text=True).stdout
    me = Path(__file__).resolve()
    for rel in out.split("\0"):
        path = ROOT / rel
        if rel and not rel.startswith(HISTORY) and path.is_file() \
                and path.resolve() != me:
            yield rel, path.read_text(encoding="utf-8", errors="replace")


class TestTheyAreGone(unittest.TestCase):

    def test_no_files(self):
        for name in SKILLS:
            self.assertFalse((ROOT / "skills" / name).exists(), name)
        self.assertFalse((ROOT / "agents" / (AGENT + ".md")).exists())

    def test_not_registered(self):
        for reg in (airuleset.SKILL_NAMES, airuleset.SKILLS_MAINTAINER_ONLY,
                    airuleset.SKILLS_FULL_AUTHORITY_ONLY):
            self.assertEqual(set(SKILLS) & set(reg), set())
        self.assertNotIn(AGENT, airuleset.AGENT_NAMES)

    def test_no_trigger_row(self):
        conf = (ROOT / "hooks/situational-triggers.conf").read_text("utf-8")
        topics = {ln.split("\t")[0] for ln in conf.splitlines()
                  if "\t" in ln and not ln.startswith("#")}
        self.assertEqual(set(SKILLS) & topics, set())


class TestNothingPointsAtThem(unittest.TestCase):
    maxDiff = None

    def test_no_path_and_no_command(self):
        hits = ["%s: %s" % (rel, m.group(0)) for rel, text in live_files()
                for m in POINTER.finditer(text)]
        self.assertEqual(hits, [])

    def test_no_name_in_what_a_session_reads(self):
        hits = ["%s: %s" % (rel, m.group(0)) for rel, text in live_files()
                if rel.startswith(TEXTS) for m in NAME.finditer(text)]
        self.assertEqual(hits, [])

    def test_the_patterns_catch_every_form(self):
        for text in ("skills/rules-audit/SKILL.md", "skills/odoo-discuss-*/x",
                     "agents/ticket-validator.md", "run `/issue-planner`",
                     'ROOT / "skills" / "autopilot-master"'):
            self.assertRegex(text, POINTER)
        for text in ("/home/x/claude-code-log/run.py", "skills/autopilot/x",
                     "/autopilot dialog", "skills/process-subdev/SKILL.md"):
            self.assertNotRegex(text, POINTER)


if __name__ == "__main__":
    unittest.main()
