"""#1629 (presenter, 29.12.2026): a permission prompt was answered with a key at 15:24, and the footer
said `U 1` until 18:58. The note of an open dialog leaves the question map when the dialog is over."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import notify
import watchdog
from tests.test_owner_policy_1137 import _Tmux

SID = "5e55abc0-51d0-4a5e-9f1e-000000001629"
KEY, CWD, NOW = "suppressed:" + SID, "/devel/presenter", 1_000_000
DIALOG = ("│ Do you want to proceed?\n│ ❯ 1. Yes\n│ 2. No\n"
          "│ Enter to select · Tab/Arrow keys to navigate · Esc to cancel")
AT_WORK = "● Committed abc1234\n  done"


class ANoteOfADialog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.map = self.tmp / ".claude" / "discord-questions.json"
        self.map.parent.mkdir()
        self.projects = self.tmp / "projects"
        t = self.projects / watchdog.encode_project_dir(CWD) / (SID + ".jsonl")
        t.parent.mkdir(parents=True)
        t.write_text(json.dumps({"type": "assistant", "isApiErrorMessage": False, "message": {
            "role": "assistant", "content": [{"type": "text", "text": "Hotovo."}]}}) + "\n")
        os.utime(t, (NOW - 200, NOW - 200))
        for p in (mock.patch.object(watchdog.usage, "_USAGE_CACHE_PATH", str(self.tmp / "usage.json")),
                  mock.patch.object(notify, "_questions_path", lambda: str(self.map)),
                  mock.patch.dict(os.environ, {"HOME": str(self.tmp)})):
            p.start()
            self.addCleanup(p.stop)

    def sweep(self, after, screen, panes=None, calm=0, **kw):
        """One pass ``after`` seconds, a full one unless ``calm``; ``panes`` = the windows tmux names, one of
        this folder by default."""
        tmux = _Tmux("%5", CWD, screen)
        tmux_run = tmux if panes is None else (
            lambda cmd, *a, **k: panes if "list-panes" in cmd else tmux(cmd, *a, **k))
        with mock.patch.object(watchdog, "SWEEP_CALM_S", calm):
            watchdog.run_once(now=NOW + after, run=tmux_run, projects_dir=self.projects, grace=300, wait_grace=120,
                              state_path=str(self.tmp / "state.json"), send_fn=lambda body, **k: "suppressed", **kw)
        return json.loads(self.map.read_text()) if self.map.exists() else {}

    def opened(self):
        self.sweep(0, DIALOG)
        self.assertIn("Do you want to proceed", self.sweep(60, DIALOG)[KEY]["question"])

    def test_it_stays_while_the_dialog_is_open_and_goes_when_it_was_answered(self):
        self.opened()
        self.assertIn(KEY, self.sweep(3600, DIALOG))
        self.assertIn(KEY, self.sweep(3660, AT_WORK))         # one look may miss it
        self.assertNotIn(KEY, self.sweep(3780, AT_WORK))

    def test_a_calm_look_is_enough(self):
        """Seen live on dev1: answered at 21:21, still `U 1` at 21:27. A quiet box takes the full look every 5 minutes."""
        self.opened()
        self.sweep(3600, DIALOG)
        for after in (3660, 3780):
            left = self.sweep(after, AT_WORK, calm=300)
        self.assertNotIn(KEY, left)

    def test_a_window_nobody_looked_at_proves_nothing(self):
        """Review: a second Claude in the folder, an empty capture, no answer from tmux. The dialog is still open."""
        for name, screen, panes in (("two windows", DIALOG, "%5\tclaude\t" + CWD + "\n%6\tclaude\t" + CWD + "\n"),
                                    ("an empty capture", "", None), ("no window at all", DIALOG, "")):
            with self.subTest(name):
                self.opened()
                for after in (300, 3600, 7200):
                    self.assertIn(KEY, self.sweep(after, screen, panes))
                (self.tmp / "state.json").unlink()

    def test_it_goes_with_a_closed_window_and_a_lost_state(self):
        self.opened()
        (self.tmp / "state.json").unlink()
        self.assertNotIn(KEY, self.sweep(120, "", "%7\tclaude\t/devel/other\n"))

    def test_it_goes_when_the_window_has_a_new_conversation(self):
        """Review: answered, then `/clear`: the window has another session id, the old one never shows again."""
        self.opened()
        new = self.projects / watchdog.encode_project_dir(CWD) / "5e55abc0-51d0-4a5e-9f1e-0000000016ff.jsonl"
        new.write_text("{}\n")
        os.utime(new, (NOW + 100, NOW + 100))
        self.assertIn(KEY, self.sweep(120, DIALOG))
        self.assertNotIn(KEY, self.sweep(3600, AT_WORK))

    def test_a_lost_note_of_an_open_dialog_comes_back(self):
        self.opened()
        self.map.unlink()
        self.assertIn(KEY, self.sweep(120, DIALOG))

    def test_a_question_the_session_asked_itself_stays(self):
        self.opened()
        notify.record_question("", "", SID, CWD, now=NOW + 90, question="**❓ presenter** — otázka Zmazať staré piesne?", suppressed=True)
        self.assertIn("Zmazať", self.sweep(3600, AT_WORK)[KEY]["question"])

    def test_a_dry_run_writes_and_deletes_nothing(self):
        self.opened()
        self.assertIn(KEY, self.sweep(3600, AT_WORK, dry_run=True))
        self.map.unlink()
        self.sweep(3660, DIALOG)
        self.sweep(3720, DIALOG)
        self.map.unlink()
        self.assertEqual(self.sweep(3780, DIALOG, dry_run=True), {})


if __name__ == "__main__":
    unittest.main()
