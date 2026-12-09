"""#1445: the hand-off composer reads the gate's field labels from odoo-erp's
generated `scripts/handoff_gate/handoff-schema.json` (develop), with today's
labels as the fallback when the file is missing or unreadable."""
import base64
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli_handoff_schema as hs  # noqa: E402
import cli_handoff_template as ht  # noqa: E402

LIVE_SHAPE = {
    "source": "scripts/handoff_gate/_gate.py",
    "required_fields": [{"key": "branch", "label": "Branch"}, {"key": "head", "label": "HEAD"},
                        {"key": "stack", "label": "Stack"},
                        {"key": "verified_at_utc", "label": "Verified-at-UTC"},
                        {"key": "harness", "label": "Harness"}],
    "optional_fields": [{"key": "shared_benefit", "label": "Shared-benefit"},
                        {"key": "evidence_head", "label": "Evidence-HEAD"},
                        {"key": "gate_dry_run", "label": "Gate-dry-run"}],
    "advisory_checks": ["CI-RED-AT-HEAD"],
}


def _fake_gh(payload=None, rc=0, calls=None):
    """A `run(argv)` that answers the contents API like `gh api -q .content`."""
    def run(argv, timeout=15):
        if calls is not None:
            calls.append(argv)
        if rc != 0:
            return subprocess.CompletedProcess(argv, rc, "", "HTTP 404: Not Found")
        text = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.CompletedProcess(argv, 0, base64.b64encode(text.encode()).decode() + "\n", "")
    return run


def _renamed(**ren):
    d = json.loads(json.dumps(LIVE_SHAPE))
    for f in d["required_fields"] + d["optional_fields"]:
        f["label"] = ren.get(f["key"], f["label"])
    return d


VALUES = dict(branch_field="me:fix", head_sha="abc1234", verified_at_utc="2026-12-09T10:00:00Z",
              stack="develop", harness="e2e ok", shared_benefit="n/a — local",
              self_review_table="| lens | ok |", bounce_round=1)


class TestLoad(unittest.TestCase):
    def test_reads_develop_ref_of_the_schema_file(self):
        calls = []
        s = hs.load("zbynekdrlik/odoo-erp", _fake_gh(LIVE_SHAPE, calls=calls))
        self.assertEqual(s.source, "schema")
        path = calls[0][2]
        self.assertIn("repos/zbynekdrlik/odoo-erp/contents/scripts/handoff_gate/handoff-schema.json", path)
        self.assertTrue(path.endswith("?ref=develop"), path)
        self.assertEqual([k for k, _ in s.required], ["branch", "head", "stack", "verified_at_utc", "harness"])

    def test_missing_file_falls_back_to_todays_labels(self):
        s = hs.load("o/r", _fake_gh(rc=1))
        self.assertEqual(s.source, "fallback")
        self.assertEqual(s.required, hs.FALLBACK_REQUIRED)
        self.assertEqual(s.label("gate_dry_run"), "Gate-dry-run")

    def test_malformed_schema_falls_back(self):
        for bad in ("not json", {"required_fields": "x"}, {"required_fields": [{"key": "head"}]}, {}):
            self.assertEqual(hs.load("o/r", _fake_gh(bad)).source, "fallback", bad)


class TestRender(unittest.TestCase):
    def test_renamed_labels_reach_the_body(self):
        s = hs.parse(json.dumps(_renamed(head="Head-SHA", shared_benefit="Benefit")))
        body = ht.render_extended_body(schema=s, **VALUES)
        self.assertIn("\nHead-SHA: abc1234\n", body)
        self.assertIn("\nBenefit: n/a — local\n", body)
        self.assertNotIn("\nHEAD: ", body)

    def test_required_order_follows_the_schema(self):
        d = _renamed()
        d["required_fields"].reverse()
        body = ht.render_extended_body(schema=hs.parse(json.dumps(d)), **VALUES)
        self.assertLess(body.index("\nHarness: "), body.index("\nBranch: "))

    def test_fallback_body_is_unchanged(self):
        self.assertEqual(ht.render_extended_body(schema=hs.fallback(), **VALUES),
                         ht.render_extended_body(**VALUES))

    def test_unknown_required_field_blocks(self):
        d = _renamed()
        d["required_fields"].append({"key": "box_lease", "label": "Box-lease"})
        lines, err = hs.required_lines(hs.parse(json.dumps(d)), {
            "branch": "b", "head": "h", "stack": "s", "verified_at_utc": "v", "harness": "x"})
        self.assertIsNone(lines)
        self.assertIn("Box-lease", err)
        self.assertIn("--body-file", err)


class TestFullBody(unittest.TestCase):
    def test_renamed_label_is_detected_as_full_body(self):
        s = hs.parse(json.dumps(_renamed(head="Head-SHA", branch="Lane")))
        table = "| lens | ok |\nLane: me:fix\nHead-SHA: abc1234\n"
        self.assertFalse(ht.is_full_body(table))
        self.assertTrue(ht.is_full_body(table, labels=s.required_labels()))


if __name__ == "__main__":
    unittest.main()
