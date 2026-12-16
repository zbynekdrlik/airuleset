"""#1492 (owner 16.12.2026): an install never changes the effort or the compact
window the owner set. Every push used to reset `effortLevel` to "high" and strip
`autoCompactWindow` plus the per-model `modelSettings.<model>` copies that
`/effort` and `/autocompact` write, on every managed box."""
import unittest

import airuleset


def _apply(settings):
    return airuleset.apply_managed_settings_defaults(settings)


class TestOwnerSettingsKept(unittest.TestCase):
    def test_top_level_effort_is_kept(self):
        self.assertEqual(_apply({"effortLevel": "xhigh"})["effortLevel"], "xhigh")
        self.assertEqual(_apply({"effortLevel": "medium"})["effortLevel"], "medium")

    def test_effort_default_only_when_absent(self):
        self.assertEqual(_apply({})["effortLevel"], airuleset.MANAGED_EFFORT_LEVEL)

    def test_per_model_effort_and_window_are_kept(self):
        ms = {"claude-opus-5-5": {"effortLevel": "xhigh", "autoCompactWindow": 1000000}}
        out = _apply({"modelSettings": ms})
        self.assertEqual(out["modelSettings"], ms)

    def test_top_level_window_is_kept(self):
        self.assertEqual(_apply({"autoCompactWindow": 1000000})["autoCompactWindow"], 1000000)

    def test_idempotent_on_the_controllers_live_shape(self):
        live = {"effortLevel": "high", "model": airuleset.MANAGED_MODEL,
                "modelSettings": {"claude-opus-5-5": {"effortLevel": "xhigh"}}}
        once = _apply(live)
        self.assertEqual(_apply(once), once)
        self.assertEqual(once["modelSettings"]["claude-opus-5-5"]["effortLevel"], "xhigh")


if __name__ == "__main__":
    unittest.main()
