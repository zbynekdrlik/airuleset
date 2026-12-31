"""#1137/#1629: a dialog nobody answered (AskUserQuestion, a permission prompt) shows in the footer's `U`."""
import json
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock as m
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import notify                                             # noqa: E402
import watchdog                                           # noqa: E402


class _Tmux:
    def __init__(self, pane, cwd, capture):
        self.panes = "%s\tclaude\t%s\n" % (pane, cwd)
        self.capture = capture

    def __call__(self, argv, timeout=8):
        if argv[:2] == ["tmux", "list-panes"]:
            return self.panes
        if argv[:2] == ["tmux", "capture-pane"]:
            return self.capture
        return ""


class AnOpenDialogIsInTheFooter(unittest.TestCase):
    """A dialog of Claude Code that stays open for two looks is one entry of the question map."""

    SID = "5e55abc0-51d0-4a5e-9f1e-000000001138"

    def _run(self, seed=None):
        tmp = tempfile.mkdtemp(prefix="airuleset-1137-wq-")
        self.addCleanup(shutil.rmtree, tmp, True)
        home = Path(tmp) / "home"
        (home / ".claude").mkdir(parents=True)
        qpath = home / ".claude" / "discord-questions.json"
        if seed is not None:
            qpath.write_text(json.dumps(seed))
        projects = Path(tmp) / "projects"
        cwd = "/devel/asking1138"
        d = projects / watchdog.encode_project_dir(cwd)
        d.mkdir(parents=True)
        t = d / ("%s.jsonl" % self.SID)
        now = 1_000_000
        t.write_text(json.dumps({"type": "assistant", "isApiErrorMessage": False,
                                 "message": {"role": "assistant", "content": [
                                     {"type": "text", "text": "Hotovo."}]}}) + "\n")
        os.utime(t, (now - 200, now - 200))
        for patch in (m.patch.object(watchdog.usage, "_USAGE_CACHE_PATH",
                                     str(Path(tmp) / "usage.json")),
                      m.patch.object(notify, "_questions_path", lambda: str(qpath)),
                      m.patch.dict(os.environ, {"HOME": str(home)})):
            patch.start()
            self.addCleanup(patch.stop)
        cap = ("│ ❯ 1. Direction gates\n│ 2. Time + pairing\n"
               "│ Enter to select · Tab/Arrow keys to navigate · Esc to cancel")
        kw = dict(run=_Tmux("%5", cwd, cap),
                  send_fn=lambda body, **k: "suppressed",
                  projects_dir=projects, state_path=str(Path(tmp) / "state.json"),
                  grace=300, wait_grace=120)
        watchdog.run_once(now=now, **kw)
        watchdog.run_once(now=now + 60, **kw)
        return json.loads(qpath.read_text()) if qpath.exists() else {}

    def test_it_is_recorded_with_what_it_asks(self):
        q = self._run()
        entry = q.get("suppressed:%s" % self.SID)
        self.assertIsNotNone(entry, q)
        self.assertEqual(entry.get("cwd"), "/devel/asking1138")
        self.assertIn("Direction gates", entry.get("block", ""))

    def test_a_question_the_session_asked_itself_stays(self):
        key = "suppressed:%s" % self.SID
        seed = {key: {"session": self.SID, "cwd": "/devel/asking1138",
                      "ts": 1, "question": "vlastná", "block": "vlastná otázka"}}
        q = self._run(seed)
        self.assertEqual(list(q), [key])
        self.assertEqual(q[key]["block"], "vlastná otázka")


if __name__ == "__main__":
    unittest.main()
