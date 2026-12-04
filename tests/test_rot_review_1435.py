"""#1435 reopened, review round 1: the rot clock, unknown reads, routing text.

- the clock is the last change of the OPEN-LINE SET (a comment or an
  unrelated body edit never resets it; carried in the facts cache);
- an unreadable ref read never turns a link-only row into rot;
- a row whose liveness is unknown, or that is reopened, never rots;
- self-links, Odoo task numbers and overflowing ints are not GitHub refs;
- the worksheet reads the footer entries by repo ROOT (any session cwd);
- the dispositions route owner / client / third party / gk the way the
  doctrine does; the gk ACCEPT item never re-queues a gk review.
"""

import io
import json
import sys
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_ticket_facts as f  # noqa: E402
import cli_ticket_rot as rot  # noqa: E402
from ticket_facts_testlib import _graphql, _row  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
NOW = 1796389790.0
DAY = 86400.0


def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


class Fake:
    """gh_fn for refresh: bodies, edit times, ref states, configurable."""

    def __init__(self, bodies, edited, refs=None, fail_refs=False, reopened=()):
        self.bodies, self.edited, self.refs = bodies, edited, refs or {}
        self.fail_refs, self.reopened = fail_refs, set(reopened)

    def __call__(self, args):
        q = " ".join(args)
        if "stateReason" in q:
            return json.dumps({"data": {"repository": {
                "i%d" % n: {"stateReason": "REOPENED" if n in self.reopened else None,
                            "title": "t", "body": b} for n, b in self.bodies.items()}}})
        if "issueOrPullRequest" in q:
            return "" if self.fail_refs else json.dumps({"data": {"repository": {
                "r%d" % n: {"__typename": "Issue", "state": s} for n, s in self.refs.items()}}})
        if "lastEditedAt" in q:
            return json.dumps({"data": {"repository": {
                "i%d" % n: {"createdAt": _iso(self.edited[n] - 30 * DAY),
                            "lastEditedAt": _iso(self.edited[n]),
                            "comments": {"nodes": [{"createdAt": _iso(NOW - 3600)}]}}
                for n in self.bodies}}})
        return json.dumps(_graphql())


def _refresh(home, fake, now=NOW, prs_ok=True):
    gh = fake if prs_ok else (lambda a: fake(a) if "stateReason" in " ".join(a)
                              or "lastEditedAt" in " ".join(a)
                              or "issueOrPullRequest" in " ".join(a) else "")
    return f.refresh("/repo", "o/r", set(fake.bodies), home=home, gh_fn=gh, now=now,
                     deploy_fn=lambda r, s: None,
                     released_fn=lambda *a: {n: ["abc%d" % n] for n in fake.bodies})


class Clock(unittest.TestCase):
    def test_a_fresh_comment_does_not_reset_rot(self):
        with TemporaryDirectory() as home:
            facts = _refresh(home, Fake({6: "- [ ] PROD check"}, {6: NOW - 5 * DAY}))
            self.assertEqual(set(facts.rot), {6})

    def test_an_edit_that_keeps_the_open_lines_keeps_the_clock(self):
        with TemporaryDirectory() as home:
            _refresh(home, Fake({6: "- [ ] PROD check\nnotes"}, {6: NOW - 5 * DAY}))
            later = _refresh(home, Fake({6: "- [ ] PROD check\nmore notes"}, {6: NOW}),
                             now=NOW + 600)
            self.assertEqual(set(later.rot), {6})
            self.assertEqual(later.rot[6]["days"], 5)

    def test_a_tick_resets_the_clock(self):
        with TemporaryDirectory() as home:
            _refresh(home, Fake({6: "- [ ] a\n- [ ] b"}, {6: NOW - 5 * DAY}))
            later = _refresh(home, Fake({6: "- [x] a\n- [ ] b"}, {6: NOW}), now=NOW + 600)
            self.assertEqual(later.rot, {})


class UnknownNeverRots(unittest.TestCase):
    def test_unknown_ref_states_skip_link_rows(self):
        with TemporaryDirectory() as home:
            facts = _refresh(home, Fake({6: "- [ ] PROD check", 9: "- [ ] #901 slice 2"},
                                        {6: NOW - 5 * DAY, 9: NOW - 9 * DAY},
                                        refs={901: "OPEN"}, fail_refs=True))
            self.assertEqual(set(facts.rot), {6})

    def test_unknown_liveness_claims_no_rot(self):
        with TemporaryDirectory() as home:
            facts = _refresh(home, Fake({6: "- [ ] PROD check"}, {6: NOW - 5 * DAY}),
                             prs_ok=False)
            self.assertEqual(facts.rot, {})

    def test_a_reopened_row_does_not_rot(self):
        with TemporaryDirectory() as home:
            facts = _refresh(home, Fake({6: "- [ ] PROD check"}, {6: NOW - 5 * DAY},
                                        reopened=(6,)))
            self.assertEqual(facts.rot, {})


class Refs(unittest.TestCase):
    def test_not_github_refs(self):
        self.assertEqual(rot.line_refs("- [ ] odpoveď v úlohe #2029 a task #31, krok #3"), [])
        self.assertEqual(rot.line_refs("- [ ] ship #99999999999 then #12"), [12])

    def test_self_link_is_open_and_closed_ref_is_only_a_check(self):
        st = {9: "OPEN", 900: "MERGED"}
        self.assertEqual(rot.line_kind("- [ ] #9 itself", st, own=9), "open")
        self.assertEqual(rot.line_kind("- [ ] ship in #900", st), "ref-closed")
        self.assertNotIn("tick it", rot.describe({"days": 3, "open": 1, "done": 1}))


class Worksheet(unittest.TestCase):
    def test_reads_footer_entries_by_root_from_any_cwd(self):
        with TemporaryDirectory() as home:
            d = Path(home) / ".claude" / "tickets-status"
            d.mkdir(parents=True)
            (d / "some-session-cwd.json").write_text(json.dumps(
                {"ts": int(time.time()), "root": "/repo", "rot": 1, "rot_numbers": [6]}))
            with mock.patch.dict("os.environ", {"HOME": home}):
                self.assertEqual(rot.rot_numbers_for("/repo", home=home), [6])
                self.assertEqual(rot.rot_numbers_for("/other", home=home), [])


class Order(unittest.TestCase):
    def _rows(self):
        old = dict(_row(1, "bug"), createdAt="2026-01-01")
        young = dict(_row(2, "bug"), createdAt="2026-11-01", _rot={"rank": 0, "days": 4})
        return {1: old, 2: young}

    def test_list_dispatchable_prints_rot_first(self):
        import cli_quals_cmd
        out = io.StringIO()
        with mock.patch.object(cli_quals_cmd, "_dep_wait_map_for", return_value=({}, "o/r", True)), \
                redirect_stdout(out):
            cli_quals_cmd._emit_list_dispatchable(self._rows(), "/repo")
        self.assertEqual(out.getvalue().splitlines()[0].split("\t")[0], "2")

    def test_dep_wait_mirror_keeps_rot_first(self):
        import cli_work_class
        self.assertEqual(cli_work_class._sorted_row_keys(self._rows())[0], 2)

    def test_list_tag_rides_after_the_title(self):
        import cli_quals_cmd
        out = io.StringIO()
        with redirect_stdout(out):
            cli_quals_cmd._print_issue_rows(self._rows())
        first = out.getvalue().splitlines()[0].split("\t")
        self.assertEqual(first[3], "t2 [ROT 4d]")


class NudgeWiring(unittest.TestCase):
    def test_spec_signal_carries_the_real_clause(self):
        from watchdog import ops_wait_recheck as o
        with TemporaryDirectory() as home:
            import statusbar
            with mock.patch.object(statusbar, "cache_dir", return_value=Path(home)):
                (Path(home) / (statusbar.cwd_key("/s") + ".json")).write_text(json.dumps(
                    {"rot": 4, "rot_numbers": [10031, 10843, 10947, 5]}))
                self.assertIn("#10031 #10843 #10947", o._spec_missing_signal("/s")[2])

    def test_worst_case_nudge_keeps_the_real_clause(self):
        from watchdog import ops_wait_recheck as o
        clause = rot.nudge_clause({"rot": 999, "rot_numbers": [99999, 99998, 99997]})
        self.assertIn("airuleset.py close-released --rot", clause)
        self.assertIn("gk-request", clause)
        members = [{"number": n, "reason": "ops-wait", "title": "t"} for n in range(60)]
        text = o._nudge_text(9999, members, discuss_audit=True, unpark_audit_n=9,
                             rot_clause=clause)
        self.assertLessEqual(len(text), o.NUDGE_MAX_CHARS)
        self.assertIn(clause, text)


class Doctrine(unittest.TestCase):
    def test_dispositions_route_like_the_doctrine(self):
        text = "\n".join(rot.DISPOSITIONS)
        self.assertIn("needs-acceptance", text)          # client, not yet sent
        self.assertIn("ops-wait", text)                   # client / third party, sent
        self.assertIn("gk-request", text)                 # gk owes it
        self.assertIn("never open a new ticket", text)    # #1378
        self.assertNotIn("needs-gatekeeper", text)        # would re-queue a gk review

    def test_gk_item_never_keeps_the_review_label(self):
        t = (REPO / "skills/process-subdev/SKILL.md").read_text()
        start = t.index("Open lines at ACCEPT (#1435)")
        window = " ".join(t[start:start + 1400].split())
        self.assertNotIn("keep `needs-gatekeeper`", window)
        self.assertIn("own `stream:core` ticket", window)
        self.assertIn("`- [ ] #N`", window)


if __name__ == "__main__":
    unittest.main()
