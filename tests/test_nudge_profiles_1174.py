"""#1174 — declared machine-nudge PROFILES per box type (owner decision 28.9.2026).

Each box type runs a DECLARED nudge profile (versioned fleet data,
`cli_fleet.NUDGE_PROFILES`) instead of hand-drifted toggles; the footer shows the
profile name (`nudges stream`), never the old `N/M` count, and a runtime override
(`nudges on|off --kind`) is KEPT and shown as a deviation (`+1` / `-2`), never
silently reset.

Locks:
- the profile table equals the LIVE per-box sets the owner read on 28.9.2026
  (so the rollout changes no behaviour);
- every `REMOTE_HOSTS` entry (and the controller) resolves a declared profile;
- `apply` writes the profile into the SAME store `nudges on|off` writes, keeps a
  runtime deviation and reports it; a later profile CHANGE applies only its delta;
- the footer says `reminders off N` when declared kinds are off (#1572); `nudges status` prints the
  `profile:` line.
"""
import io
import json
import os
import re
import sys
import unittest
import unittest.mock as m
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import airuleset  # noqa: E402
import cli_fleet  # noqa: E402
import cli_nudge_profiles as np  # noqa: E402
import statusbar  # noqa: E402
import watchdog as wd  # noqa: E402

_ANSI = re.compile(r"\x1b\[[0-9;]*m")

# The LIVE sets read on 28.9.2026 (ticket #1174 body, verbatim lists), minus
# lane-occupancy / lane-reconcile, which #1137 removed (owner 25.10.2026), plus
# working-stall (B9 fix 26.10.2026: job 4's stuck-check left the recovery set
# and keeps firing, once a day, where the autonomous loops run).
LIVE_GK = {"goal-guard", "infra-priority",
           "partition-audit", "queue-arrival", "release-gap",
           "u-freshness", "watch-trigger", "working-stall"}
LIVE_STREAM = {"bounce", "goal-guard",
               "partition-audit", "queue-arrival", "release-gap",
               "u-freshness", "checkout-lag",   # + checkout-lag: #1176 census 30.9.
               "working-stall"}
LIVE_CONTROLLER = {"queue-arrival"}
LIVE_WORKSTATION = set()
# #1404 (owner 28.11.2026): the W/I re-triage notice is ON for every session.
for _live in (LIVE_GK, LIVE_STREAM, LIVE_CONTROLLER, LIVE_WORKSTATION):
    _live.add("w-triage")


def _plain(seg):
    return _ANSI.sub("", seg)


def _state(home):
    with open(os.path.join(home, ".claude", "nudges-kinds.json"),
              encoding="utf-8") as fh:
        return json.load(fh)


def _write_state(home, payload):
    d = os.path.join(home, ".claude")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "nudges-kinds.json"), "w", encoding="utf-8") as fh:
        json.dump(payload, fh)


class TestProfileTableLock(unittest.TestCase):
    """The declared table is TODAY's live sets — the rollout changes nothing."""

    def test_profiles_equal_the_live_sets(self):
        self.assertEqual(set(cli_fleet.NUDGE_PROFILES["gk"]), LIVE_GK)
        self.assertEqual(set(cli_fleet.NUDGE_PROFILES["stream"]), LIVE_STREAM)
        self.assertEqual(set(cli_fleet.NUDGE_PROFILES["controller"]),
                         LIVE_CONTROLLER)
        self.assertEqual(set(cli_fleet.NUDGE_PROFILES["workstation"]),
                         LIVE_WORKSTATION)

    def test_exactly_the_declared_profiles(self):
        self.assertEqual(set(cli_fleet.NUDGE_PROFILES),
                         {"gk", "stream", "controller", "workstation"})

    def test_every_profile_kind_is_a_machine_kind(self):
        for name, kinds in cli_fleet.NUDGE_PROFILES.items():
            self.assertTrue(set(kinds) <= wd.MACHINE_NUDGE_KINDS,
                            "%s: unknown kinds %s"
                            % (name, set(kinds) - wd.MACHINE_NUDGE_KINDS))


class TestResolution(unittest.TestCase):
    def test_every_remote_host_resolves_a_declared_profile(self):
        for entry in cli_fleet.REMOTE_HOSTS:
            name = np.resolve_profile(entry.get("user"), entry)
            self.assertIn(name, cli_fleet.NUDGE_PROFILES,
                          "%s resolved to undeclared profile %r"
                          % (entry.get("name"), name))

    def test_box_types(self):
        self.assertEqual(np.resolve_profile("gatekeeper"), "gk")
        self.assertEqual(np.resolve_profile("airuleset"), "controller")
        for stream in ("david1", "david2", "david3", "david4", "miva1"):
            self.assertEqual(np.resolve_profile(stream), "stream", stream)
        self.assertEqual(np.resolve_profile("newlevel"), "workstation")
        # webterm observers run no Claude stream of their own
        for obs in cli_fleet.WEBTERM_OBSERVER_USERS:
            self.assertEqual(np.resolve_profile(obs), "workstation", obs)

    def test_explicit_entry_declaration_wins(self):
        self.assertEqual(
            np.resolve_profile("david1", {"nudge_profile": "workstation"}),
            "workstation")

    def test_box_profile_uses_self_entry(self):
        self.assertEqual(np.box_profile(user="gatekeeper"), "gk")
        self.assertEqual(np.box_profile(user="newlevel", hostname="dev2"),
                         "workstation")


class TestSharedClassifier(unittest.TestCase):
    """Review F2: the box-class marker and the nudge profile come from ONE
    classifier (cli_box_class), so they can never drift apart."""

    def test_profile_follows_the_marker_class_for_every_account(self):
        import cli_box_class
        users = {e.get("user") for e in cli_fleet.REMOTE_HOSTS} | {"airuleset"}
        for user in users:
            if user in cli_fleet.WEBTERM_OBSERVER_USERS:
                continue                     # the one explicit carve-out
            cls = cli_box_class.box_class_for_user(user,
                                                   cli_fleet.AUTHORITY_BY_USER)
            self.assertEqual(np.resolve_profile(user),
                             np.PROFILE_BY_BOX_CLASS[cls], user)

    def test_marker_writer_uses_the_shared_classifier(self):
        with TemporaryDirectory() as td, \
                m.patch.object(airuleset, "CLAUDE_DIR", Path(td)), \
                m.patch.object(airuleset, "_current_user",
                               return_value="montalu9"), \
                m.patch.object(airuleset, "AUTHORITY_BY_USER",
                               {"montalu9": "branch-merge"}), \
                redirect_stdout(io.StringIO()):
            airuleset._write_box_class_marker()
            self.assertEqual((Path(td) / "airuleset-box-class").read_text()
                             .strip(), "shared-stream")


class TestApply(unittest.TestCase):
    def test_first_adoption_matching_live_set_records_profile_no_change(self):
        with TemporaryDirectory() as home:
            _write_state(home, {"on": sorted(LIVE_STREAM), "since": "S",
                                "by": "david1"})
            r = np.apply_profile(home=home, user="david1")
            st = _state(home)
            self.assertEqual(st["profile"], "stream")
            self.assertEqual(set(st["on"]), LIVE_STREAM)
            self.assertEqual(st["since"], "S")      # live set untouched
            self.assertEqual((r["plus"], r["minus"]), ([], []))

    def test_first_adoption_never_changes_a_differing_live_set(self):
        # A box whose live set differs from its profile is KEPT and REPORTED,
        # never silently reset to the profile (the no-behaviour-change rollout).
        with TemporaryDirectory() as home:
            live = (LIVE_STREAM - {"bounce"}) | {"subagent-stuck"}
            _write_state(home, {"on": sorted(live)})
            r = np.apply_profile(home=home, user="david1")
            self.assertEqual(set(_state(home)["on"]), live)
            self.assertEqual(r["plus"], ["subagent-stuck"])
            self.assertEqual(r["minus"], ["bounce"])

    def test_a_new_account_starts_with_its_profile(self):
        """#1572: it started with nothing, and "nothing" was then kept for ever as somebody's wish."""
        with TemporaryDirectory() as home:
            r = np.apply_profile(home=home, user="david1")
            self.assertEqual(wd.nudges_on_kinds(home), LIVE_STREAM)
            self.assertEqual((_state(home)["profile"], r["minus"]), ("stream", []))

    def test_a_state_nobody_ever_switched_gets_its_profile_later_too(self):
        """The 19 accounts made after 28.11.2026: profile recorded, nothing on, no `since` (#1572)."""
        with TemporaryDirectory() as home:
            _write_state(home, {"on": [], "profile": "stream", "profile_kinds": sorted(LIVE_STREAM)})
            r = np.apply_profile(home=home, user="david1")
            self.assertEqual((wd.nudges_on_kinds(home), r["minus"]), (LIVE_STREAM, []))
            self.assertFalse(np.apply_profile(home=home, user="david1")["written"])

    def test_a_damaged_file_switches_nothing_on(self):
        """Nobody knows what a person had switched off in it, so all stays off, and the footer says so."""
        for text in ("", "{", '{"on": null, "since": "S", "by": "david1"}', "[]"):
            with TemporaryDirectory() as home:
                np.apply_profile(home=home, user="david1")
                Path(home, ".claude", "nudges-kinds.json").write_text(text)
                for _ in range(2):
                    np.apply_profile(home=home, user="david1")
                    self.assertEqual(wd.nudges_on_kinds(home), set(), text)
                self.assertEqual(np.footer_label(_state(home), set()), "reminders off %d" % len(LIVE_STREAM))
                Path(home, ".claude", "nudges-kinds.json").write_text(text)
                np.reset_to_profile(home=home, user="david1")
                self.assertEqual((wd.nudges_on_kinds(home), "unreadable" in _state(home)), (LIVE_STREAM, False))

    def test_what_a_person_switched_off_stays_off(self):
        with TemporaryDirectory() as home:
            np.apply_profile(home=home, user="david1")
            for kind in LIVE_STREAM:
                wd.set_nudge_kind(kind, False, home=home, by="david1")
            r = np.apply_profile(home=home, user="david1")
            self.assertEqual((wd.nudges_on_kinds(home), r["minus"]), (set(), sorted(LIVE_STREAM)))
            _write_state(home, {"on": [], "since": "S", "by": "david1"})   # ... also before the first profile
            np.apply_profile(home=home, user="david1")
            self.assertEqual(wd.nudges_on_kinds(home), set())

    def test_profile_change_applies_only_its_delta_and_keeps_overrides(self):
        with TemporaryDirectory() as home:
            old_profile = sorted(LIVE_STREAM - {"release-gap"})
            # runtime overrides vs the OLD profile: +subagent-stuck, -bounce
            live = (set(old_profile) - {"bounce"}) | {"subagent-stuck"}
            _write_state(home, {"on": sorted(live), "profile": "stream",
                                "profile_kinds": old_profile})
            r = np.apply_profile(home=home, user="david1")
            on = set(_state(home)["on"])
            self.assertIn("release-gap", on)      # added by the profile change
            self.assertIn("subagent-stuck", on)             # runtime +override kept
            self.assertNotIn("bounce", on)        # runtime -override kept
            self.assertEqual(r["added"], ["release-gap"])
            self.assertEqual((r["plus"], r["minus"]), (["subagent-stuck"], ["bounce"]))
            self.assertEqual(set(_state(home)["profile_kinds"]), LIVE_STREAM)

    def test_profile_change_turns_off_a_dropped_kind(self):
        with TemporaryDirectory() as home:
            old_profile = sorted(LIVE_STREAM | {"subagent-stuck"})
            _write_state(home, {"on": old_profile, "profile": "stream",
                                "profile_kinds": old_profile})
            r = np.apply_profile(home=home, user="david1")
            self.assertNotIn("subagent-stuck", set(_state(home)["on"]))
            self.assertEqual(r["removed"], ["subagent-stuck"])

    def test_malformed_profile_kinds_is_a_first_adoption(self):
        # Review F8: a recorded profile with a non-list profile_kinds must never
        # read as "previous profile = empty" and mass-enable every kind.
        with TemporaryDirectory() as home:
            _write_state(home, {"on": ["subagent-stuck"], "profile": "stream",
                                "profile_kinds": "garbage"})
            np.apply_profile(home=home, user="david1")
            self.assertEqual(set(_state(home)["on"]), {"subagent-stuck"})

    def test_write_is_atomic_no_tmp_left(self):
        with TemporaryDirectory() as home:
            np.apply_profile(home=home, user="gatekeeper")
            self.assertEqual(os.listdir(os.path.join(home, ".claude")),
                             ["nudges-kinds.json"])

    def test_apply_is_idempotent(self):
        with TemporaryDirectory() as home:
            _write_state(home, {"on": sorted(LIVE_GK)})
            np.apply_profile(home=home, user="gatekeeper")
            r = np.apply_profile(home=home, user="gatekeeper")
            self.assertFalse(r["written"])

    def test_runtime_toggle_preserves_profile_keys(self):
        # `nudges on|off --kind` writes the SAME store; it must not drop the
        # recorded profile (else the next apply would re-adopt from scratch).
        with TemporaryDirectory() as home:
            _write_state(home, {"on": sorted(LIVE_STREAM)})
            np.apply_profile(home=home, user="david1")
            wd.set_nudge_kind("subagent-stuck", True, home=home, by="owner")
            st = _state(home)
            self.assertEqual(st["profile"], "stream")
            self.assertEqual(set(st["profile_kinds"]), LIVE_STREAM)
            self.assertIn("subagent-stuck", st["on"])

    def test_reset_realigns_to_the_profile(self):
        with TemporaryDirectory() as home:
            _write_state(home, {"on": ["subagent-stuck"]})
            np.apply_profile(home=home, user="david1")
            r = np.reset_to_profile(home=home, user="david1", by="owner")
            self.assertEqual(wd.nudges_on_kinds(home), LIVE_STREAM)
            self.assertEqual((r["plus"], r["minus"]), ([], []))
            # Review F4: the discarded runtime deviations are REPORTED.
            self.assertEqual(r["dropped_plus"], ["subagent-stuck"])
            self.assertEqual(r["dropped_minus"], sorted(LIVE_STREAM))

    def test_install_step_prints_and_never_raises(self):
        with TemporaryDirectory() as home:
            buf = io.StringIO()
            with redirect_stdout(buf), \
                    m.patch.object(np, "apply_profile",
                                   side_effect=RuntimeError("boom")):
                self.assertIsNone(np.install_step(home=home))
            buf = io.StringIO()
            with redirect_stdout(buf), \
                    m.patch.object(np, "_current_user", return_value="miva1"):
                np.install_step(home=home)
            self.assertIn("Nudge profile: stream", buf.getvalue())

    def test_cmd_install_runs_the_apply_step(self):
        import ast
        import inspect
        src = inspect.getsource(airuleset.cmd_install)
        calls = {n.func.attr if isinstance(n.func, ast.Attribute) else
                 getattr(n.func, "id", None)
                 for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)}
        self.assertIn("_nudge_profile_install_step", calls)


class TestFooter(unittest.TestCase):
    def _seg(self, home):
        return _plain(statusbar.nudges_off_segment(home=home))

    def test_nothing_while_the_reminders_are_as_declared(self):
        """#1572 (owner 25.12.2026: "neviem ci to je zle alebo dobre"): a word in the footer is a thing to act on."""
        with TemporaryDirectory() as home:
            np.apply_profile(home=home, user="david1")
            self.assertEqual(self._seg(home), "")

    def test_one_more_than_declared_is_no_fault(self):
        with TemporaryDirectory() as home:
            _write_state(home, {"on": sorted(LIVE_STREAM | {"subagent-stuck"}), "since": "S"})
            np.apply_profile(home=home, user="david1")
            self.assertEqual(self._seg(home), "")

    def test_declared_ones_that_are_off_are_said_in_words(self):
        with TemporaryDirectory() as home:
            _write_state(home, {"on": sorted((LIVE_GK - {"goal-guard", "watch-trigger"}) | {"subagent-stuck"}), "since": "S"})
            np.apply_profile(home=home, user="gatekeeper")
            self.assertEqual(self._seg(home), "reminders off 2")

    def test_nothing_before_the_first_profile_and_on_an_unreadable_state(self):
        with TemporaryDirectory() as home:
            self.assertEqual(self._seg(home), "")
            with m.patch.object(wd, "nudges_on_kinds", side_effect=RuntimeError("boom")):
                self.assertEqual(self._seg(home), "")

    def test_the_vocabulary_knows_the_word(self):
        for f in ("modules/core/statusline-vocabulary.md", "skills/statusline-vocabulary-deep/DEEP-1.md"):
            text = (REPO / f).read_text(encoding="utf-8")
            self.assertIn("`reminders off N`", text, f)
            self.assertNotIn("`nudges ", text.replace("`nudges reset`", "").replace("`nudges status`", ""), f)


class TestStatus(unittest.TestCase):
    def _status(self, home, user):
        args = m.Mock(nudges_action="status", kind=None, all=False, fleet=False)
        buf = io.StringIO()
        with m.patch("os.path.expanduser",
                     side_effect=lambda p: p.replace("~", home, 1)), \
                m.patch.object(np, "_current_user", return_value=user), \
                redirect_stdout(buf):
            airuleset.cmd_nudges(args)
        return buf.getvalue()

    def test_status_prints_profile_line(self):
        with TemporaryDirectory() as home:
            _write_state(home, {"on": sorted(LIVE_STREAM)})
            np.apply_profile(home=home, user="david1")
            out = self._status(home, "david1")
            self.assertIn("profile: stream (%d kinds)" % len(LIVE_STREAM), out)
            self.assertIn("deviation: none", out)
            self.assertIn("nudges: ON", out)     # fleet parser shape kept

    def test_status_lists_deviations(self):
        with TemporaryDirectory() as home:
            _write_state(home, {"on": sorted((LIVE_STREAM - {"bounce"})
                                             | {"subagent-stuck"})})
            np.apply_profile(home=home, user="david1")
            out = self._status(home, "david1")
            self.assertIn("+subagent-stuck", out)
            self.assertIn("-bounce", out)

    def test_status_names_a_pending_profile_change(self):
        # Review F3: a recorded profile differing from the fleet's declaration
        # says so (the next install/push applies it).
        with TemporaryDirectory() as home:
            _write_state(home, {"on": [], "profile": "workstation",
                                "profile_kinds": []})
            out = self._status(home, "david1")
            self.assertIn("profile: workstation (0 kinds)", out)
            self.assertIn("fleet declares 'stream'", out)

    def test_status_survives_a_profile_read_error(self):
        with TemporaryDirectory() as home, \
                m.patch.object(np, "status_lines",
                               side_effect=RuntimeError("boom")):
            out = self._status(home, "david1")
            self.assertIn("nudges: OFF", out)
            self.assertIn("profile: <unreadable", out)

    def test_reset_rejects_kind_and_reports_dropped(self):
        with TemporaryDirectory() as home:
            _write_state(home, {"on": sorted(LIVE_STREAM | {"subagent-stuck"})})
            np.apply_profile(home=home, user="david1")
            args = m.Mock(nudges_action="reset", kind="subagent-stuck", all=False,
                          fleet=False)
            buf = io.StringIO()
            with m.patch("os.path.expanduser",
                         side_effect=lambda p: p.replace("~", home, 1)), \
                    m.patch.object(np, "_current_user", return_value="david1"), \
                    redirect_stdout(buf):
                self.assertEqual(airuleset.cmd_nudges(args), 2)
                self.assertIn("subagent-stuck", wd.nudges_on_kinds(home))   # untouched
                args.kind = None
                self.assertEqual(airuleset.cmd_nudges(args), 0)
            self.assertIn("dropped: +subagent-stuck", buf.getvalue())
            self.assertEqual(wd.nudges_on_kinds(home), LIVE_STREAM)

    def test_status_before_first_apply_names_the_declared_profile(self):
        with TemporaryDirectory() as home:
            out = self._status(home, "gatekeeper")
            self.assertIn("profile: gk (%d kinds)" % len(LIVE_GK), out)


if __name__ == "__main__":
    unittest.main()
