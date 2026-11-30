"""#1419 follow-ups from the first users (30.11.2026).

- dasio: `measure jobs declare` keyed jobs by name only, so one job name on a
  second box silently removed the first entry.
- dasio: a box's address list could only grow; a misleading address (a Dante
  range that leads to another machine from dev1) could not be taken out.
- remoteos-mcp#151: the gateway writes a per-box MCP call counter; preflight
  reads it, and a stale file or a box missing from it means "unknown", not 0.
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_measure_gate_1419 import NOW, OTHER  # noqa: E402
from test_measure_gate_1419 import _Registry as _BaseRegistry  # noqa: E402


class _Registry(_BaseRegistry):
    """These tests own the gateway counter: drop the base fixture's one."""

    def setUp(self):
        super().setUp()
        import shutil
        shutil.rmtree(Path(self.root, "gateway-fixture"))


class TestJobsPerBox(_Registry):

    def test_same_name_on_two_boxes_keeps_both(self):
        self.declare_strih()
        for box in ("strih", "pp"):
            rc, out = self.run_cli("jobs", "declare", "pc-keep", "--box", box,
                                   "--every", "2s", "--in-window", "keep: affinity")
            self.assertEqual(rc, 0, out)
        jobs = json.loads(Path(self.root, cli_me(), "jobs.json").read_text())["jobs"]
        self.assertEqual(sorted(j["box"] for j in jobs), ["pp", "strih"])

    def test_redeclare_same_name_and_box_replaces(self):
        for policy in ("skip", "passive"):
            self.run_cli("jobs", "declare", "w", "--box", "strih", "--every", "60s",
                         "--in-window", policy)
        jobs = json.loads(Path(self.root, cli_me(), "jobs.json").read_text())["jobs"]
        self.assertEqual([(j["box"], j["in_window"]) for j in jobs], [("strih", "passive")])


class TestBoxesReplace(_Registry):

    def test_replace_sets_the_list_exactly(self):
        self.run_cli("boxes", "declare", "dsg", "--address", "192.0.2.20",
                     "--address", "198.51.100.20", "--owner", "dasio")
        rc, out = self.run_cli("boxes", "declare", "dsg", "--address", "198.51.100.20",
                               "--owner", "dasio", "--replace")
        self.assertEqual(rc, 0, out)
        boxes = json.loads(Path(self.root, cli_me(), "boxes.json").read_text())["boxes"]
        self.assertEqual(boxes["dsg"]["addresses"], ["198.51.100.20"])

    def test_without_replace_addresses_accumulate(self):
        self.run_cli("boxes", "declare", "dsg", "--address", "192.0.2.20", "--owner", "dasio")
        self.run_cli("boxes", "declare", "dsg", "--address", "198.51.100.20", "--owner", "dasio")
        boxes = json.loads(Path(self.root, cli_me(), "boxes.json").read_text())["boxes"]
        self.assertEqual(len(boxes["dsg"]["addresses"]), 2)


class TestMcpCounter(_Registry):

    def counter(self, boxes, updated=None, period=60):
        self.write(OTHER, "mcp-calls.json",
                   {"updated": NOW if updated is None else updated, "period_s": period,
                    "boxes": boxes})

    def preflight(self):
        self.ss_stub([])
        return self.run_cli("preflight", "strih", "--seconds", "1")

    def test_calls_make_it_unclean(self):
        self.declare_strih()
        self.counter({"strih": 4})
        rc, out = self.preflight()
        self.assertEqual(rc, 3, out)
        self.assertIn("4 MCP call(s)", out)

    def test_zero_calls_stay_clean(self):
        self.declare_strih()
        self.counter({"strih": 0})
        rc, out = self.preflight()
        self.assertEqual(rc, 0, out)
        self.assertIn("0 MCP call(s)", out)

    def test_box_missing_is_unknown_not_zero(self):
        # remoteos review 30.11.: unknown is not clean; a window needs --accept
        self.declare_strih()
        self.counter({"pp": 2})
        rc, out = self.preflight()
        self.assertEqual(rc, 3, out)
        self.assertIn("MCP calls: unknown", out)
        self.assertIn("--accept", out)

    def test_stale_counter_is_unknown(self):
        self.declare_strih()
        self.counter({"strih": 9}, updated=NOW - 121, period=60)
        rc, out = self.preflight()
        self.assertEqual(rc, 3, out)
        self.assertIn("MCP calls: unknown", out)

    def test_no_counter_is_unknown(self):
        self.declare_strih()
        rc, out = self.preflight()
        self.assertIn("MCP calls: unknown", out)

    def test_hostile_counter_is_unknown(self):
        self.declare_strih()
        self.write(OTHER, "mcp-calls.json", '{"updated": "x", "boxes": {"strih": -1}}')
        rc, out = self.preflight()
        self.assertIn("MCP calls: unknown", out)


class TestReviewEdges(_Registry):

    def counter_text(self, text):
        self.write(OTHER, "mcp-calls.json", text)

    def preflight(self):
        self.ss_stub([])
        return self.run_cli("preflight", "strih", "--seconds", "1")

    def test_deep_nesting_does_not_crash(self):
        self.declare_strih()
        self.counter_text("[" * 200000)
        rc, out = self.preflight()
        self.assertIn("MCP calls: unknown", out)

    def test_bool_period_is_rejected(self):
        self.declare_strih()
        self.counter_text(json.dumps({"updated": NOW, "period_s": True, "boxes": {"strih": 3}}))
        rc, out = self.preflight()
        self.assertIn("MCP calls: unknown", out)

    def test_nan_or_infinite_times_are_unknown(self):
        self.declare_strih()
        for body in ('{"updated": NaN, "period_s": 60, "boxes": {"strih": 3}}',
                     '{"updated": %s, "period_s": Infinity, "boxes": {"strih": 3}}' % (NOW - 9999)):
            self.counter_text(body)
            rc, out = self.preflight()
            self.assertIn("MCP calls: unknown", out, body)

    def test_future_update_is_unknown(self):
        self.declare_strih()
        self.counter_text(json.dumps({"updated": NOW + 3600, "period_s": 60, "boxes": {"strih": 3}}))
        rc, out = self.preflight()
        self.assertIn("MCP calls: unknown", out)

    def test_redeclare_replaces_a_boxless_legacy_entry(self):
        self.write(cli_me(), "jobs.json", {"jobs": [{"name": "w", "every": "60s", "in_window": "skip"}]})
        self.run_cli("jobs", "declare", "w", "--box", "strih", "--every", "60s", "--in-window", "skip")
        jobs = json.loads(Path(self.root, cli_me(), "jobs.json").read_text())["jobs"]
        self.assertEqual([j.get("box") for j in jobs], ["strih"])


def cli_me():
    import cli_measure
    return cli_measure.caller_account()


if __name__ == "__main__":
    unittest.main()
