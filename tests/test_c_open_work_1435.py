"""#1435: a live (released-by-version) ticket that is an epic or still has an
open `- [ ]` line is NOT C: work remains, so it stays in its label bucket (I)
with the reason. The body is read in the SAME batched GraphQL call as the
stateReason (ruling 1), never a second call, and survives the cache.
Also: the watchdog closer leaf spawns `close-released --apply` hourly per
fresh facts root, without a /goal loop."""

import json
from unittest import mock
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_ticket_facts as f  # noqa: E402
import cli_ticket_state as ts  # noqa: E402
from ticket_facts_testlib import _graphql, _row  # noqa: E402


def _answer(bodies, reopened=()):
    return {"data": {"repository": {
        "i%d" % n: {"stateReason": "REOPENED" if n in reopened else None,
                    "title": t, "body": b}
        for n, (t, b) in bodies.items()}}}


BODIES = {
    5: ("Fix the till total", "Done.\n- [x] shipped"),
    6: ("Pokladna: odpis", "- [x] code\n- [ ] Box run, hand-off"),
    7: ("Epic: Granc ERP", "- [x] slice 1"),
}


def _gh(seen):
    def run(args):
        q = " ".join(args)
        seen.append(q)
        if "stateReason" in q:
            return json.dumps(_answer(BODIES))
        return json.dumps(_graphql())
    return run


class OpenWorkIsNotC(unittest.TestCase):
    def _refresh(self, home, seen):
        return f.refresh("/repo", "o/r", {5, 6, 7}, home=home, gh_fn=_gh(seen),
                         deploy_fn=lambda r, s: None,
                         released_fn=lambda *a: {5: ["abc1"], 6: ["abc2"], 7: ["abc3"]})

    def test_only_the_closable_row_is_c(self):
        with TemporaryDirectory() as home:
            seen = []
            facts = self._refresh(home, seen)
            self.assertEqual(ts.classify(_row(5, "bug"), facts.of(5), ts.Box())[0], "C")
            for n, why in ((6, "open checklist line"), (7, "epic")):
                bucket, reason = ts.classify(_row(n, "bug"), facts.of(n), ts.Box())
                self.assertEqual(bucket, "I", n)
                self.assertIn(why, reason)
                self.assertIn("1435", reason)

    def test_body_rides_the_one_state_reason_call(self):
        with TemporaryDirectory() as home:
            seen = []
            self._refresh(home, seen)
            calls = [q for q in seen if "stateReason" in q]
            self.assertEqual(len(calls), 1)
            self.assertIn("body", calls[0])
            self.assertIn("title", calls[0])

    def test_the_cache_keeps_open_work(self):
        with TemporaryDirectory() as home:
            self._refresh(home, [])
            loaded = f.load("/repo", home=home)
            self.assertEqual(ts.classify(_row(6, "bug"), loaded.of(6), ts.Box())[0], "I")
            self.assertEqual(ts.classify(_row(5, "bug"), loaded.of(5), ts.Box())[0], "C")

    def test_read_reopened_keeps_its_contract(self):
        self.assertEqual(f.read_reopened(
            "o/r", lambda a: json.dumps(_answer(BODIES, reopened=(6,))), [5, 6]),
            frozenset({6}))


class Closer(unittest.TestCase):
    def setUp(self):
        from watchdog import close_released_job
        self.j = close_released_job

    def _facts_file(self, home, root, ts_):
        d = Path(home) / ".claude" / "tickets-status"
        d.mkdir(parents=True, exist_ok=True)
        (Path(home) / ".claude" / "airuleset-box-class").write_text("shared-stream\n")
        (d / ("facts-%s.json" % abs(hash(root)))).write_text(
            json.dumps({"ts": ts_, "root": root}))

    def test_spawns_once_per_fresh_root_per_hour(self):
        now = time.time()
        with TemporaryDirectory() as home:
            self._facts_file(home, "/r/a", now - 60)
            self._facts_file(home, "/r/old", now - 2 * 3600)
            spawned = []
            state = {}
            self.j.run_job(now, state, home=home, spawn=lambda root: (spawned.append(root), (True, 'started'))[1])
            self.assertEqual(spawned, ["/r/a"])
            self.j.run_job(now + 600, state, home=home, spawn=lambda root: (spawned.append(root), (True, 'started'))[1])
            self.assertEqual(spawned, ["/r/a"])
            self._facts_file(home, "/r/a", now + 3600)   # the footer refreshed the facts
            self.j.run_job(now + 3700, state, home=home, spawn=lambda root: (spawned.append(root), (True, 'started'))[1])
            self.assertEqual(spawned, ["/r/a", "/r/a"])

    def test_dry_run_spawns_nothing(self):
        now = time.time()
        with TemporaryDirectory() as home:
            self._facts_file(home, "/r/a", now - 60)
            spawned = []
            self.j.run_job(now, {}, home=home, spawn=lambda r: (spawned.append(r), (True, 'started'))[1], dry_run=True)
            self.assertEqual(spawned, [])


if __name__ == "__main__":
    unittest.main()


class ReviewRound1(unittest.TestCase):
    def test_unknown_open_work_never_gives_c(self):
        facts = f._facts((), {}, {}, {5: ts.DEPLOYED}, reopened=frozenset(), open_work=None)
        self.assertNotEqual(ts.classify(_row(5, "bug"), facts.of(5), ts.Box())[0], "C")

    def test_an_old_cache_without_open_work_is_unknown(self):
        with TemporaryDirectory() as home:
            OpenWorkIsNotC()._refresh(home, [])
            path = f.cache_path("/repo", home=home)
            data = json.loads(Path(path).read_text())
            data.pop("open_work")
            Path(path).write_text(json.dumps(data))
            loaded = f.load("/repo", home=home)
            self.assertNotEqual(ts.classify(_row(6, "bug"), loaded.of(6), ts.Box())[0], "C")

    def test_body_is_read_only_for_live_candidates(self):
        seen = []
        f.read_live("o/r", lambda a: (seen.append(" ".join(a)), json.dumps(_answer(BODIES)))[1],
                    [5, 6, 7], body_numbers={5})
        self.assertIn("i5:issue(number:5){stateReason title body}", seen[0])
        self.assertIn("i6:issue(number:6){stateReason}", seen[0])

    def test_checklist_and_epic_parsing(self):
        from cli_close_released import keep_reason
        self.assertIsNone(keep_reason("Epicentre map", "done"))
        self.assertEqual(keep_reason("EPIC: x", ""), "epic")
        self.assertIsNone(keep_reason("t", "```\n- [ ] example in a code block\n```\n- [x] done"))
        self.assertEqual(keep_reason("t", "intro\n  - [ ] real"), "open checklist line")
        self.assertIsNone(keep_reason("t", "\n\n\n- [x] a\n"))


class CloserGate(unittest.TestCase):
    def setUp(self):
        from watchdog import close_released_job
        self.j = close_released_job

    def _home(self, home, cls, roots, now):
        c = Path(home) / ".claude"
        (c / "tickets-status").mkdir(parents=True)
        if cls:
            (c / "airuleset-box-class").write_text(cls + "\n")
        for i, r in enumerate(roots):
            (c / "tickets-status" / ("facts-%d.json" % i)).write_text(json.dumps({"ts": now, "root": r}))

    def test_only_on_a_shared_stream_box(self):
        now = time.time()
        for cls in ("controller", "workstation", None):
            with TemporaryDirectory() as home:
                self._home(home, cls, ["/r/a"], now)
                self.assertEqual(self.j.run_job(now, {}, home=home, spawn=lambda r: (True, 'started')), [], cls)

    def test_one_spawn_per_sweep(self):
        now = time.time()
        with TemporaryDirectory() as home:
            self._home(home, "shared-stream", ["/r/a", "/r/b"], now)
            state, spawned = {}, []
            self.j.run_job(now, state, home=home, spawn=lambda r: (spawned.append(r), (True, 'started'))[1])
            self.assertEqual(len(spawned), 1)
            self.j.run_job(now + 60, state, home=home, spawn=lambda r: (spawned.append(r), (True, 'started'))[1])
            self.assertEqual(sorted(spawned), ["/r/a", "/r/b"])


class ReviewRound2(unittest.TestCase):
    def test_fences_comments_and_quotes(self):
        from cli_close_released import keep_reason as k
        self.assertIsNone(k("t", "~~~\n- [ ] in a tilde fence\n~~~"))
        self.assertEqual(k("t", "```x```\n- [ ] real after a one-line fence"), "open checklist line")
        self.assertEqual(k("t", "````\n```\n- [ ] inside\n````\n- [ ] real"), "open checklist line")
        self.assertIsNone(k("t", "<!-- template\n- [ ] hidden\n-->\n- [x] done"))
        self.assertEqual(k("t", "> - [ ] quoted task"), "open checklist line")

    def test_the_closer_runs_in_its_own_unit(self):
        from watchdog import close_released_job as j
        calls = []
        with mock.patch("watchdog.disk_guard_escalation.running_under_pytest", return_value=False), \
                mock.patch("watchdog.user_unit.launch",
                           side_effect=lambda *a, **kw: (calls.append((a, kw)), (True, "started"))[1]):
            self.assertEqual(j._spawn("/r/a"), (True, "started"))
        (unit, workdir, argv, max_s), _kw = calls[0]
        self.assertEqual(unit, j.UNIT_NAME)
        self.assertEqual(workdir, "/r/a")
        self.assertEqual(argv[-2:], ["close-released", "--apply"])

    def test_never_a_real_unit_under_pytest(self):
        from watchdog import close_released_job as j
        with mock.patch("watchdog.user_unit.launch") as launch:
            self.assertFalse(j._spawn("/r/a")[0])
        launch.assert_not_called()

    def test_state_keeps_only_current_roots(self):
        now = time.time()
        from watchdog import close_released_job as j
        with TemporaryDirectory() as home:
            CloserGate()._home(home, "shared-stream", ["/r/a"], now)
            state = {j.STATE_KEY: {"/gone": now - 10}}
            j.run_job(now, state, home=home, spawn=lambda r: (True, "started"))
            self.assertEqual(set(state[j.STATE_KEY]), {"/r/a"})


class GkCloses(unittest.TestCase):
    """#1435 (owner 4.12.: "aj gk-infra ma C-11 ktore sa uz dlho nehybu"): the
    gatekeeper box closes its own C rows too; it is the box that closes tickets."""

    def test_the_gk_box_runs_the_closer(self):
        from watchdog import close_released_job as j
        now = time.time()
        with TemporaryDirectory() as home:
            CloserGate()._home(home, "gk", ["/r/odoo-erp"], now)
            self.assertEqual(j.run_job(now, {}, home=home, spawn=lambda r: (True, "started")),
                             ["/r/odoo-erp"])


class FullBoxOwed(unittest.TestCase):
    """On a full-authority box (gk) the owed C rows come from core-quals; the
    slice listing is empty there (live gk 4.12.: 'no owed (C) rows' with C=9)."""

    def test_owed_rows_ask_core_quals_on_a_full_box(self):
        import cli_close_released as cr
        calls = []

        def fake_run(argv, **kw):
            calls.append(argv)
            out = "full\n" if "authority" in argv else "6108\tci costs\n"
            return mock.Mock(returncode=0, stdout=out, stderr="")
        with mock.patch.object(cr.subprocess, "run", side_effect=fake_run):
            self.assertEqual(cr.owed_rows("/r"), [(6108, "ci costs")])
        self.assertIn("core-quals", calls[-1])

    def test_core_quals_accepts_list_owed(self):
        import inspect
        import cli_quals_cmd
        src = inspect.getsource(cli_quals_cmd.cmd_core_quals)
        self.assertIn("want_list_owed", src)


class OwedRowsFailures(unittest.TestCase):
    def test_a_failed_or_slow_authority_read_owes_nothing(self):
        import subprocess as sp
        import cli_close_released as cr
        for effect in (sp.TimeoutExpired("x", 60),
                       lambda argv, **kw: mock.Mock(returncode=1, stdout="", stderr="boom")):
            with mock.patch.object(cr.subprocess, "run", side_effect=effect):
                self.assertEqual(cr.owed_rows("/r"), [])
