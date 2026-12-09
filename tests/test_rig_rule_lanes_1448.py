"""#1448 line 7 — the av-rig rule reaches rig lane worktrees.

A lane is a subagent in `<checkout>/.claude/worktrees/agent-*`: the main
checkout's `.claude/rules` link never loads there. The trigger table injects
`rules/av-rig-services.md` on a Write|Edit inside an av-rig checkout (registry
`"domain": "av-rig"`), and its once-per-session marker is keyed per agent, so a
worker gets a topic even when its parent session already had it.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

from _hook_state_cleanup import hermetic_hook_env  # noqa: E402
from _stack_testlib import git_repo  # noqa: E402

INJECTOR = REPO / "hooks" / "inject-situational-rule.sh"
RIG_MARK = "Rig Service Settings and State Belong to dcontroller"
MERGE_MARK = "PR Merge Policy"


class _Inject(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.env = hermetic_hook_env(self, TMPDIR=str(self.tmp))
        self.n = 0

    def _ctx(self, tool_input, tool="Write", session=None, cwd=None, agent=None):
        self.n += 1
        payload = {"session_id": session or "rig1448-%s-%d" % (self.id()[-16:], self.n),
                   "cwd": str(cwd or self.tmp), "tool_name": tool, "tool_input": tool_input}
        if agent:
            payload["agent_id"] = agent
        r = subprocess.run(["bash", str(INJECTOR)], input=json.dumps(payload),
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout.strip()
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""

    def _write(self, path, **kw):
        return self._ctx({"file_path": str(path), "content": "x"}, **kw)


class RigScope(_Inject):
    def test_a_write_in_a_rig_lane_worktree_injects(self):
        vstack = git_repo(self.tmp / "vstack", "git@github.com:zbynekdrlik/vstack.git")
        lane = vstack / ".claude" / "worktrees" / "agent-a1"
        lane.mkdir(parents=True)
        self.assertIn(RIG_MARK, self._write(lane / "src" / "main.rs", cwd=lane, agent="a1"))

    def test_a_non_rig_project_gets_nothing(self):
        odoo = git_repo(self.tmp / "odoo-erp", "git@github.com:zbynekdrlik/odoo-erp.git")
        self.assertNotIn(RIG_MARK, self._write(odoo / "addons" / "x.py", cwd=odoo))
        bazos = git_repo(self.tmp / "nlch-finances", "git@github.com:zbynekdrlik/nlch-finances.git")
        self.assertNotIn(RIG_MARK, self._write(bazos / "src" / "app.py", cwd=bazos))

    def test_an_unregistered_repo_gets_nothing(self):
        new = git_repo(self.tmp / "nova", "git@github.com:zbynekdrlik/nova.git")
        self.assertNotIn(RIG_MARK, self._write(new / "src" / "main.rs", cwd=new))


class PerAgentMarker(_Inject):
    def setUp(self):
        super().setUp()
        self.vstack = git_repo(self.tmp / "vstack", "git@github.com:zbynekdrlik/vstack.git")

    def test_a_rig_worker_gets_the_rule_its_parent_already_had(self):
        f = self.vstack / "src" / "main.rs"
        self.assertIn(RIG_MARK, self._write(f, session="s-1448", cwd=self.vstack))
        self.assertNotIn(RIG_MARK, self._write(f, session="s-1448", cwd=self.vstack))
        self.assertIn(RIG_MARK, self._write(f, session="s-1448", cwd=self.vstack, agent="w1"))
        self.assertNotIn(RIG_MARK, self._write(f, session="s-1448", cwd=self.vstack, agent="w1"))
        self.assertIn(RIG_MARK, self._write(f, session="s-1448", cwd=self.vstack, agent="w2"))

    def test_other_topics_stay_once_per_session(self):
        # review 1: re-injecting every topic into every worker is a fleet-wide cost
        cmd = {"command": "gh pr merge 7 --merge"}
        self.assertIn(MERGE_MARK, self._ctx(cmd, tool="Bash", session="s-1448m"))
        self.assertNotIn(MERGE_MARK, self._ctx(cmd, tool="Bash", session="s-1448m", agent="w1"))

    def test_a_long_session_id_keeps_the_agent_apart(self):
        sid = "s" * 200
        f = self.vstack / "src" / "main.rs"
        self.assertIn(RIG_MARK, self._write(f, session=sid, cwd=self.vstack))
        self.assertIn(RIG_MARK, self._write(f, session=sid, cwd=self.vstack, agent="w1"))

    def test_a_ui_write_in_a_rig_checkout_is_not_deferred(self):
        # review 1: house-stack + version-on-dashboard filled MAX_TOTAL first
        out = self._ctx({"file_path": str(self.vstack / "web" / "index.html"),
                         "content": "<html></html>"}, cwd=self.vstack)
        self.assertIn(RIG_MARK, out)


class ConfOrder(unittest.TestCase):
    def test_the_rig_row_precedes_every_write_row(self):
        # review 2: a Write|Edit row above it would let MAX_TOTAL defer the contract again
        rows = [ln.split("\t") for ln in (REPO / "hooks" / "situational-triggers.conf")
                .read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
        writes = [r[0] for r in rows if len(r) > 1 and ("Write" in r[1] or "Edit" in r[1])]
        self.assertEqual(writes[0], "av-rig-services", writes[:3])


if __name__ == "__main__":
    unittest.main()
