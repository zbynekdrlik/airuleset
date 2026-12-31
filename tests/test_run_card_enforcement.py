"""#134 — the per-ticket completion card can no longer be silently skipped.

Five days, ~85 merged PRs, ~103 closed issues, and not one completion report
on the user's phone. Nothing was broken: the card is an ACTION WITH NO
ARTIFACT ANYONE CHECKS. The mandate lives in `agents/autopilot-worker.md`
(which does reach the worker — it IS its system prompt) but the
full-authority evidence block has no card field at all, so the supervisor
"re-verifies every line" of a block that never had a line to verify.
Measured on the real corpus: 2 of 339 worker evidence blocks mention
`cards_fired`.

Three mechanisms are locked here, plus the parser facts that only a corpus
read gives you.

  1. GATE (`hooks/subagent-stop-check-run-card.sh`, SubagentStop) — a worker
     that claims a real merge AND closed issues, with no DELIVERED marker for
     one of them, is blocked once and told to fire the card. Bounded by
     construction: at most one block per (session, repo#issue), so a worker
     that genuinely cannot deliver still finishes.
  2. BACKSTOP (watchdog job 25) — the gate cannot see a worker that DIED
     mid-run (it never reaches SubagentStop) or a delivery that failed after
     it returned. Job 25 reads local git: merges that landed on the base
     branch and the `Closes #N` they carry, against the markers.
  3. SUPPRESSION (`notify-discord-pending.sh`) — the `✅` is dropped only
     when a card was actually DELIVERED for this repo since the previous `✅`
     boundary. Never merely because a `/goal` is armed. That premise is the
     design error the ticket names: marek's pane has had a goal armed for 18h+
     across 7 re-arms with zero `Goal cleared:`, so the suppression was total
     rather than occasional, and it deferred to something with no guarantee of
     happening.

Parser facts, taken from the 339 real evidence blocks rather than from the
template (both would be invisible to a test written against the docs):

  * `merge_sha:` is frequently NOT a sha — `NOT MERGED — dispatch = ...`,
    `STOPPED: DYNAX eshop in maintenance ...`. Requiring hex is what keeps
    the gate off a worker that correctly did not merge.
  * `issue_state:` carries `#6=closed`, `#7=closed, #8=closed`,
    `#10 = CLOSED (via PR #11 merge)`, `#183=OPEN (auto-closes on merge)`,
    and the trap `#109=closed (auto-closed by Closes #109 at 15:18:14Z on
    the #133 merge)` — where a naive "any #N near the word closed" claims
    #133, an issue that was never closed at all.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Add this file's own directory so sibling test-support modules import as
# top-level names (mirrors test_ask_before_assuming_dropped_rows.py).
sys.path.insert(0, str(Path(__file__).resolve().parent))

import notify                                            # noqa: E402
from _hook_state_cleanup import (                         # noqa: E402
    new_hook_sid)

ROOT = Path(__file__).resolve().parent.parent
GATE = ROOT / "hooks" / "subagent-stop-check-run-card.sh"

NOW = 1785200000.0

# Real 40-char merge shas from the corpus, spelled as two halves so the
# source carries no 40-char hex RUN. `block-sensitive-staging.sh` cannot
# tell a git sha from a leaked key and is right not to try; the repo's own
# rule is to break the literal, never to reach for the bypass marker.

SHA40_014e = ("014e9159ade4c55fb02a"
              "5eca823771bee26da677")
SHA40_226a = ("226ab46446196f758d14"
              "9b9bc5baa57a58c30a8d")
SHA40_3c09 = ("3c094683b7ad770ee5e6"
              "5d50279809c3c6b242ce")
SHA40_7f82 = ("7f821cbf05672e2199c6"
              "59500097be11f5721b4d")
SHA40_8153 = ("8153549c5fa670a58555"
              "b6d50d3ddd6963379ba2")
SHA40_edee = ("edee6619fb4b604f0a44"
              "99546cb5ba22908acc11")


def _git(repo, *args, ts=None):
    env = dict(os.environ)
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull})
    if ts is not None:
        stamp = "%d +0000" % int(ts)
        env["GIT_AUTHOR_DATE"] = stamp
        env["GIT_COMMITTER_DATE"] = stamp
    return subprocess.run(["git", "-C", str(repo)] + list(args), check=True,
                          capture_output=True, text=True, env=env)


# --------------------------------------------------------------------------- #
# the evidence-block parser
# --------------------------------------------------------------------------- #

class TestWorkerEvidenceParser(unittest.TestCase):
    """Every specimen below is VERBATIM from the real corpus (339 evidence
    blocks extracted from 5,180 subagent transcripts under
    `~/.claude/projects/**`)."""

    def p(self, text):
        return notify.parse_worker_evidence(text)

    def test_a_plain_merge_and_one_closed_issue(self):
        r = self.p("merge_sha: " + SHA40_014e + "\n"
                   "issue_state: #106=closed")
        self.assertTrue(r["merged"])
        self.assertEqual(r["closed"], [106])

    def test_two_closed_issues_on_one_line(self):
        r = self.p("merge_sha: " + SHA40_edee + "\n"
                   "issue_state: #7=closed, #8=closed (both auto-closed by the merge)")
        self.assertEqual(r["closed"], [7, 8])

    def test_spaces_around_the_equals_and_uppercase_state(self):
        r = self.p("merge_sha: " + SHA40_3c09 + "\n"
                   "issue_state: #10 = CLOSED (via PR #11 merge)")
        self.assertEqual(r["closed"], [10],
                         "#11 is the PR, not a closed issue")

    def test_the_trap_a_hash_inside_the_parenthetical_is_not_claimed(self):
        # verbatim corpus line — a naive scan claims #133, which was never
        # closed by this worker at all.
        r = self.p("merge_sha: " + SHA40_226a + "\n"
                   "issue_state: #109=closed (auto-closed by Closes #109 at "
                   "15:18:14Z on the #133 merge)")
        self.assertEqual(r["closed"], [109])

    def test_open_issues_are_never_claimed(self):
        r = self.p("merge_sha: " + SHA40_7f82 + "\n"
                   "issue_state: #183=OPEN (auto-closes on merge), "
                   "#185=OPEN (auto-closes on merge)")
        self.assertEqual(r["closed"], [])

    def test_not_merged_is_not_a_merge(self):
        r = self.p("merge_sha: NOT MERGED — dispatch = STOP-at-green-PR "
                   "(autorita FULL, ale supervízor reviewne + merguje)\n"
                   "issue_state: #60 = OPEN (Closes #60 v PR body)")
        self.assertFalse(r["merged"])

    def test_stopped_is_not_a_merge(self):
        r = self.p("merge_sha: STOPPED: DYNAX eshop in maintenance (HTTP 503) "
                   "— hard blocker\nissue_state: #76=OPEN")
        self.assertFalse(r["merged"])

    def test_a_sha_with_a_trailing_parenthetical_still_reads_as_merged(self):
        r = self.p("merge_sha: " + SHA40_7f82 + "  "
                   "(merge commit; auto-merge, no manual marker)\n"
                   "issue_state: #14=closed")
        self.assertTrue(r["merged"])

    def test_a_fenced_block_parses_the_same(self):
        r = self.p("```\nissues: #5 t\n"
                   "merge_sha: " + SHA40_8153 + "\n"
                   "issue_state: #5=closed\n```")
        self.assertTrue(r["merged"])
        self.assertEqual(r["closed"], [5])

    def test_a_batch_that_lists_one_sha_PER_ISSUE_is_a_merge(self):
        # Found by the corpus replay, not by reading the template: 6 real
        # merges write the shas per issue instead of one merge commit, and
        # the first rule (sha must START the value) missed every one.
        r = self.p("merge_sha: #133 = 2223f12 (feature, v0.51.0) ; "
                   "#134 = 4d56813 (docs, v0.52.0)\n"
                   "issue_state: #133=closed, #134=closed")
        self.assertTrue(r["merged"])
        self.assertEqual(r["closed"], [133, 134])

    def test_a_batch_with_red_green_shas_per_issue_is_a_merge(self):
        r = self.p("merge_sha: #82 test:3c280b2[red]→fix:246dc57[green]; "
                   "#81 test:0b34762[red]→feat:6a733ce[green]\n"
                   "issue_state: #82=closed")
        self.assertTrue(r["merged"])

    def test_a_refusal_that_merely_MENTIONS_issue_numbers_is_not_a_merge(self):
        # The shape the widening had to stay off: a NOT-MERGED value dense
        # with issue references, none of them carrying a sha.
        r = self.p("merge_sha: NOT MERGED — required Full-path E2E gate still "
                   "red on unrelated pre-existing blockers "
                   "(#707/#689/#726/#741)\nissue_state: #740=closed")
        self.assertFalse(r["merged"])

    def test_a_message_with_neither_field_is_inert(self):
        r = self.p("⏳ WORKING: monitoring CI run 123")
        self.assertFalse(r["merged"])
        self.assertEqual(r["closed"], [])

    def test_closes_elsewhere_in_the_block_is_not_an_issue_state_claim(self):
        r = self.p("pr: #12 https://example.invalid (body Closes #99)\n"
                   "merge_sha: " + SHA40_014e + "\n"
                   "issue_state: #12=closed")
        self.assertEqual(r["closed"], [12], "#99 is outside issue_state")


# --------------------------------------------------------------------------- #
# 1. the GATE
# --------------------------------------------------------------------------- #

class _GateBase(unittest.TestCase):

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="airuleset-gate-home-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        (self.home / ".claude").mkdir(parents=True)
        self.repo = Path(tempfile.mkdtemp(prefix="airuleset-gate-repo-"))
        self.addCleanup(shutil.rmtree, self.repo, True)
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "remote", "add", "origin",
             "https://github.com/zbynekdrlik/parovanie-produktov.git")
        # #494 — a GLOBALLY-UNIQUE (uuid) SID so a state file left by a KILLED
        # prior run can never collide with a fresh run's and suppress its first
        # block; PRECISE per-sid cleanup (never a box-wide glob, which on this
        # many-workers-per-box machine could delete a CONCURRENT process's live
        # file); and an age-gated sweep reclaiming an hour-old kill-orphan.
        self.sid = new_hook_sid(self, "gate",
                                ["airuleset-runcard-gate-gate-*"])

    def mark(self, key, status="sent"):
        d = self.home / ".claude" / "autopilot-notify-sent"
        d.mkdir(parents=True, exist_ok=True)
        (d / key).write_text("%s %s" % (NOW, status))

    def run_gate(self, msg, agent_type="autopilot-worker", cwd=None, sid=None):
        payload = {"session_id": sid or self.sid, "agent_id": "aG1",
                   "hook_event_name": "SubagentStop", "agent_type": agent_type,
                   "cwd": str(self.repo if cwd is None else cwd),
                   "last_assistant_message": msg}
        env = {**os.environ, "HOME": str(self.home)}
        return subprocess.run(["bash", str(GATE)], input=json.dumps(payload),
                              capture_output=True, text=True, env=env)

    def blocked(self, r):
        """The repo's block contract, exactly: `{"decision":"block"}` on
        stdout with exit 0 (`stop-check-prose-violations.sh`,
        `subagent-stop-check-bg-work.sh`).

        Deliberately NOT "any non-zero exit": during the RED run the hook file
        does not exist yet, `bash <missing>` exits 127, and a looser helper
        would report three gate tests as PASSING before a line of the gate was
        written — red for the wrong reason is the same failure as green for
        the wrong reason."""
        if r.returncode != 0:
            return False
        try:
            return json.loads(r.stdout or "{}").get("decision") == "block"
        except ValueError:
            return False


MERGED = ("issues: #41 x\nmerge_sha: " + SHA40_014e + "\n"
          "issue_state: #41=closed")


class TestGateBlocksAMissingCard(_GateBase):

    def test_a_merged_ticket_with_no_marker_is_blocked(self):
        r = self.run_gate(MERGED)
        self.assertTrue(self.blocked(r), (r.returncode, r.stdout, r.stderr))
        self.assertIn("41", r.stdout + r.stderr)
        self.assertIn("run-card", r.stdout + r.stderr)

    def test_a_delivered_marker_lets_the_worker_stop(self):
        self.mark("parovanie-produktov#41", "sent")
        r = self.run_gate(MERGED)
        self.assertFalse(self.blocked(r), (r.stdout, r.stderr))

    def test_the_card_of_an_earlier_close_does_not_count(self):
        """A ticket opened again is closed again, and that close has its own card (#1648)."""
        self.mark("parovanie-produktov#41", "suppressed")
        marker = self.home / ".claude" / "autopilot-notify-sent" / "parovanie-produktov#41"
        old = time.time() - 2 * 86400
        os.utime(marker, (old, old))
        self.assertTrue(self.blocked(self.run_gate(MERGED)))
        r = subprocess.run([sys.executable, str(ROOT / "airuleset.py"), "notify", "--run-card", "--repo",
                            "zbynekdrlik/parovanie-produktov", "--issue", "41", "--goal", "x",
                            "--achieved", "Zoznam sa dá zoradiť podľa ceny."],
                           capture_output=True, text=True, env={**os.environ, "HOME": str(self.home)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.blocked(self.run_gate(MERGED, sid=self.sid + "b")))

    def test_a_claimed_but_undelivered_marker_is_still_a_missing_card(self):
        # the exact #135 hole: the marker is written BEFORE the POST, so its
        # presence is not evidence the user ever saw anything.
        self.mark("parovanie-produktov#41", "error")
        r = self.run_gate(MERGED)
        self.assertTrue(self.blocked(r))

    def test_the_repo_name_comes_from_the_REMOTE_not_the_directory(self):
        # the live trap: the checkout is `.../parovanie_produktov` (underscore)
        # while the marker key is `parovanie-produktov` (hyphen), because
        # `_notify_run_card` keys on the --repo argument.
        self.mark(self.repo.name + "#41", "sent")     # directory-named marker
        r = self.run_gate(MERGED)
        self.assertTrue(self.blocked(r),
                        "a marker keyed on the DIRECTORY name must not count")

    def test_only_one_block_per_session_and_issue(self):
        first = self.run_gate(MERGED)
        self.assertTrue(self.blocked(first))
        second = self.run_gate(MERGED)
        self.assertFalse(self.blocked(second),
                         "a second block on the same issue would wedge a "
                         "worker that genuinely cannot deliver")

    def test_a_different_issue_in_the_same_session_still_blocks(self):
        self.run_gate(MERGED)
        other = MERGED.replace("#41", "#42")
        self.assertTrue(self.blocked(self.run_gate(other)))


class TestRepoResolvedFromPrLine(_GateBase):
    """#220 -- a worker dispatched with session cwd = repo A (self.repo,
    origin parovanie-produktov), working repo B (dantesync), must have its
    delivered-card check (and the gate's own printed --repo example) resolve
    against repo B's markers -- the evidence block's own `pr: #<N> <url>`
    line names the real repo, over the payload's static cwd."""

    PR_MSG = ("issues: #61 x\nmerge_sha: " + SHA40_014e + "\n"
              "pr: #63 https://github.com/zbynekdrlik/dantesync/pull/63\n"
              "issue_state: #61=closed")

    def test_a_delivered_card_under_the_pr_line_repo_lets_the_worker_stop(self):
        self.mark("dantesync#61", "sent")
        r = self.run_gate(self.PR_MSG)
        self.assertFalse(self.blocked(r), (r.stdout, r.stderr))

    def test_a_card_only_under_the_stale_session_cwd_repo_still_blocks(self):
        # OLD cwd-only resolution would have accepted this (repo
        # "parovanie-produktov" matches self.repo's remote) -- the fix must
        # not, since the PR line says the real repo is dantesync.
        self.mark("parovanie-produktov#61", "sent")
        r = self.run_gate(self.PR_MSG)
        self.assertTrue(self.blocked(r), (r.stdout, r.stderr))
        self.assertIn("dantesync", r.stdout + r.stderr)

    def test_no_pr_line_still_resolves_from_cwd_unchanged(self):
        self.mark("parovanie-produktov#41", "sent")
        r = self.run_gate(MERGED)
        self.assertFalse(self.blocked(r), (r.stdout, r.stderr))


class TestGateStaysOutOfTheWay(_GateBase):

    def test_a_non_worker_subagent_is_ignored(self):
        r = self.run_gate(MERGED, agent_type="general-purpose")
        self.assertFalse(self.blocked(r))

    def test_an_unmerged_worker_is_ignored(self):
        r = self.run_gate("merge_sha: NOT MERGED — supervisor merges\n"
                          "issue_state: #41=OPEN")
        self.assertFalse(self.blocked(r))

    def test_a_worker_that_closed_nothing_is_ignored(self):
        r = self.run_gate("merge_sha: " + SHA40_014e + "\n"
                          "issue_state: #41=OPEN (auto-closes on merge)")
        self.assertFalse(self.blocked(r))

    def test_a_cwd_that_is_not_a_git_repo_is_ignored(self):
        d = Path(tempfile.mkdtemp(prefix="airuleset-gate-nogit-"))
        self.addCleanup(shutil.rmtree, d, True)
        r = self.run_gate(MERGED, cwd=d)
        self.assertFalse(self.blocked(r),
                         "unmeasurable is never a block (never guess)")

    def test_garbage_stdin_is_ignored(self):
        env = {**os.environ, "HOME": str(self.home)}
        r = subprocess.run(["bash", str(GATE)], input="not json at all",
                           capture_output=True, text=True, env=env)
        self.assertFalse(self.blocked(r))

    def test_empty_stdin_is_ignored(self):
        env = {**os.environ, "HOME": str(self.home)}
        r = subprocess.run(["bash", str(GATE)], input="",
                           capture_output=True, text=True, env=env)
        self.assertFalse(self.blocked(r))

    def test_a_null_last_assistant_message_is_ignored(self):
        payload = {"session_id": self.sid, "agent_type": "autopilot-worker",
                   "cwd": str(self.repo), "last_assistant_message": None}
        env = {**os.environ, "HOME": str(self.home)}
        r = subprocess.run(["bash", str(GATE)], input=json.dumps(payload),
                           capture_output=True, text=True, env=env)
        self.assertFalse(self.blocked(r))

    def test_an_allowed_stop_leaves_stderr_empty(self):
        self.mark("parovanie-produktov#41", "sent")
        r = self.run_gate(MERGED)
        self.assertEqual(r.stderr.strip(), "",
                         "a hook that pollutes stderr while exiting 0 is "
                         "invisible (#124)")


class TestCrossRunStatePollutionIsIsolated(_GateBase):
    """#494 -- the run-card gate keys its `/tmp/airuleset-runcard-gate-<SID>`
    "blocked once per (session, repo#issue)" state only on SID and reads it at
    start (an already-listed issue is `continue`-skipped, never re-blocked). A
    run KILLED after the hook wrote its state leaves that file behind; when the
    OS later recycles its pid, a PID-based SID (`gate-<pid>`) re-derives the
    SAME name and reads the leftover, so the fresh run's FIRST gate call for an
    issue already listed there wrongly does NOT block -- the same cross-run
    flake class #485 fixed for the design gate, shared by every `_GateBase`
    test here (all drive the one per-session state file). The guarantee: a
    fresh run's SID must never collide with a prior run's, so a stale file at
    the OLD predictable pid-keyed name can never suppress a block.
    Deterministic -- no timing, no retry."""

    def test_a_stale_pid_keyed_state_file_does_not_suppress_the_first_block(self):
        # A leftover from a "prior killed run" at the OLD predictable pid-keyed
        # name (`gate-<pid>`, the pre-#494 convention), already listing
        # parovanie-produktov#41 as seen.
        pid_keyed = Path("/tmp") / (
            "airuleset-runcard-gate-gate-%d" % os.getpid())
        self.addCleanup(pid_keyed.unlink, missing_ok=True)
        pid_keyed.write_text("parovanie-produktov#41")
        # This run must still block for #41 -- it only does once this test's
        # SID no longer collides with that predictable pid-keyed name.
        r = self.run_gate(MERGED)
        self.assertTrue(self.blocked(r), (r.returncode, r.stdout, r.stderr))


class TestGateIsWired(unittest.TestCase):

    def test_registered_on_subagentstop(self):
        d = json.loads((ROOT / "settings" / "hooks.json").read_text())
        cmds = [h["command"] for grp in d["hooks"]["SubagentStop"]
                for h in grp["hooks"]]
        self.assertTrue(any("subagent-stop-check-run-card.sh" in c
                            for c in cmds), cmds)


# --------------------------------------------------------------------------- #
# 2. the BACKSTOP — watchdog job 25
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 2b. #182 — a REOPENED ticket's stale marker must not dedup its NEXT card
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 3. the SUPPRESSION becomes conditional on DELIVERY
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 4. the evidence block gains the field the gate reads
# --------------------------------------------------------------------------- #


class TestWorkerEvidenceBlockDeclaresTheCard(unittest.TestCase):

    def test_the_gate_is_documented_for_the_worker(self):
        t = (ROOT / "agents" / "autopilot-worker.md").read_text()
        self.assertIn("subagent-stop-check-run-card", t)


if __name__ == "__main__":
    unittest.main()
