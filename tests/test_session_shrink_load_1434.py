"""#1434 — `session-shrink --apply` on david3 (4.12., CC 2.1.337) produced a file
Claude Code could not load (`No conversation found to continue`): the native
compactor rewrote a data-flow session into conversation rows WITHOUT a `uuid`
(only `rowSource`) and put a `data-flow-incomplete` row first. The verify step
accepted it (new boundary, smaller file, metadata kept) and left the broken file
in place; the owner restored the backup by hand.

Now the verify also checks LOADABILITY — every user/assistant row has a uuid, and
a real `claude --resume <id> --fork-session -p` probe loads the rewrite — and on
ANY verify failure the original is restored from the backup automatically (the
backup is still marked failed).

5.12.: a `data-flow-incomplete` row is NOT a broken shape. A live repro (1.1 GB
data-flow session, CC 2.1.332 and 2.1.337) compacted to 4.35 MB with that row
first and resumed fine; the original already carried 4 of them. Refusing it
refused every data-flow session.
"""
import gzip
import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_session_shrink as ss                           # noqa: E402
import test_session_shrink_1395 as base                    # noqa: E402

BREAK = r'''
if mode in ("nouuid", "incomplete"):
    with open(path) as fh:
        rows = [json.loads(x) for x in fh if x.strip()]
    if mode == "nouuid":
        for r in rows:
            if r.get("type") in ("user", "assistant"):
                r.pop("uuid", None)
                r["rowSource"] = "dfr"
    else:
        rows.insert(0, {"type": "data-flow-incomplete", "sessionId": "x", "codes": [1]})
    with open(path, "w") as fh:
        fh.writelines(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
if mode.startswith("carry"):        # the row as Claude Code 2.1.358 writes it, read on 2.1.2027
    with open(path, "a") as fh:
        for n in (3, int(mode[5:])):
            fh.write(json.dumps({"parentUuid": "b-new", "type": "attachment", "uuid": "c%d" % n, "attachment": {
                "type": "session_cron_carry", "tasks": [{"id": str(i), "cron": "7 10 8 2 *"} for i in range(n)]}}) + "\n")
'''


class TestLoadability(base._Box):

    def setUp(self):
        super().setUp()
        with open(self.bin, "a") as fh:
            fh.write(BREAK)

    def _broken(self, mode):
        p = self.write(base._session(self.cwd))
        original = open(p, "rb").read()
        with self.assertRaises(ss.Refused) as cm:
            self.shrink(p, mode=mode)
        self.assertIn("unloadable", str(cm.exception))
        self.assertEqual(open(p, "rb").read(), original)          # restored
        failed = [n for n in os.listdir(self.proj) if n.endswith(".failed.gz")]
        self.assertEqual(len(failed), 1)
        with gzip.open(os.path.join(self.proj, failed[0]), "rb") as fh:
            self.assertEqual(fh.read(), original)

    def test_rows_without_uuid_are_refused_and_the_original_restored(self):
        self._broken("nouuid")

    def test_a_data_flow_incomplete_row_that_loads_is_kept(self):
        p = self.write(base._session(self.cwd))
        self.assertEqual(self.shrink(p, mode="incomplete")["action"], "shrunk")

    def test_a_rewrite_the_probe_cannot_load_is_refused_and_restored(self):
        self._broken("noload")

    def test_a_probe_without_the_loaded_answer_is_refused(self):
        self._broken("wronganswer")

    def test_an_answer_that_only_contains_loaded_is_refused(self):
        self._broken("notloaded")

    def _held(self, crons, ahead):
        d = os.path.join(self.home, ".claude", "session-status")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, base.SID + ".json"), "w") as fh:
            json.dump({"last_turn": "stop", "crons": crons, "cron_next": ahead and time.time() + ahead}, fh)
        p = self.write(base._session(self.cwd))
        return p, open(p, "rb").read()

    def test_a_rewrite_that_lost_a_reminder_is_refused_and_restored(self):
        """Nobody would notice: the rows that made it are gone from the file (review of 2.1.2027)."""
        for mode in ("gc", "carry1"):
            self.setUp()
            p, original = self._held(2, 86400)
            with self.assertRaises(ss.Refused) as cm:
                self.shrink(p, mode=mode)
            self.assertIn("reminders", str(cm.exception))
            self.assertEqual(open(p, "rb").read(), original)

    def test_a_rewrite_with_its_reminders_stays(self):
        p, _ = self._held(2, 86400)
        self.assertEqual(self.shrink(p, mode="carry2")["action"], "shrunk")

    def test_reminders_that_may_be_over_by_now_are_not_counted(self):
        """A passed one-shot and the wake-up of a `/loop` are not brought back; an old record has no time."""
        for crons, ahead in ((2, 3600), (2, -60), (2, None), (0, None), (None, None)):
            self.setUp()
            p, _ = self._held(crons, ahead)
            self.assertEqual(self.shrink(p)["action"], "shrunk", (crons, ahead))

    def test_another_word_that_begins_with_it_is_refused(self):
        self._broken("longer")

    def test_a_noise_line_before_the_json_result_still_passes(self):
        p = self.write(base._session(self.cwd))
        self.assertEqual(self.shrink(p, mode="noisy")["action"], "shrunk")
        self.assertEqual(sorted(n for n in os.listdir(self.proj) if n.endswith(".jsonl")),
                         [os.path.basename(p)])

    def test_a_status_line_of_the_persons_own_rules_may_follow(self):
        """The probe reads them too: a good rewrite was thrown away and blocked the next try (trial, 2.1.2027)."""
        p = self.write(base._session(self.cwd))
        self.assertEqual(self.shrink(p, mode="marked")["action"], "shrunk")

    def test_a_session_changed_during_the_probe_is_never_restored(self):
        p = self.write(base._session(self.cwd))
        with self.assertRaises(ss.Refused) as cm:
            self.shrink(p, mode="touch")
        self.assertIn("not restored", str(cm.exception))
        self.assertIn('"uuid":"p"', open(p).read())     # the new turn survives

    def test_the_probe_leaves_no_file_of_its_own(self):
        p = self.write(base._session(self.cwd))
        other = self.write(base._session(self.cwd), name=base.OTHER)
        self.shrink(p)
        with open(self.log + ".probe") as fh:
            argv = json.load(fh)["argv"]
        self.assertEqual(argv[:3], ["--resume", base.SID, "--fork-session"])
        self.assertIn("--output-format", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "claude-sonnet-5-5")
        left = sorted(n for n in os.listdir(self.proj) if n.endswith(".jsonl"))
        self.assertEqual(left, sorted([os.path.basename(p), os.path.basename(other)]))

    def test_a_healthy_compaction_still_passes(self):
        p = self.write(base._session(self.cwd))
        self.assertEqual(self.shrink(p)["action"], "shrunk")

    def test_other_verify_failures_also_restore(self):
        p = self.write(base._session(self.cwd))
        original = open(p, "rb").read()
        with self.assertRaises(ss.Refused):
            self.shrink(p, mode="bigger")
        self.assertEqual(open(p, "rb").read(), original)


if __name__ == "__main__":
    unittest.main()
