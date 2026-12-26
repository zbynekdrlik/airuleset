"""Token-spend attribution (`burn/`) — ported from the scratch analyzer that measured the 2026-07 burn behind the whole cost-fix package:
~$13,600 across all 6 managed boxes over 8 days, 76% Fable 5 (running as the
MAIN session model, not the advisor the rules mandate), 92% of that spend in
input context (cache read + cache write) vs 8% output. stdlib only, no
network — walks local `~/.claude/projects/` transcripts and prices per-Mtok.
The watchdog of the controller tails every box's hourly row over ssh.
"""
import datetime
import inspect
import json
import os
import sys
import unittest
import unittest.mock as m
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import airuleset
import burn


def _line(model, i=0, cw=0, cr=0, o=0, ts=None, sidechain=False):
    return json.dumps({
        "timestamp": ts or datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "isSidechain": sidechain,
        "message": {"model": model, "usage": {
            "input_tokens": i, "cache_creation_input_tokens": cw,
            "cache_read_input_tokens": cr, "output_tokens": o}},
    })


def _write(root, project, session, lines):
    d = Path(root) / project
    d.mkdir(parents=True, exist_ok=True)
    (d / (session + ".jsonl")).write_text("\n".join(lines) + "\n")


class TestTier(unittest.TestCase):
    def test_matches_known_models(self):
        self.assertEqual(burn.tier("claude-fable-5-1"), "fable")
        self.assertEqual(burn.tier("claude-opus-5[1m]"), "opus")
        self.assertEqual(burn.tier("claude-sonnet-5"), "sonnet")
        self.assertEqual(burn.tier("claude-haiku-4-5"), "haiku")
        self.assertEqual(burn.tier("gpt-4"), "other")
        self.assertEqual(burn.tier(None), "other")

    def test_price_table_matches_model_awareness_doc(self):
        # (input, cache_write, cache_read, output) per Mtok — Opus-5-era.
        self.assertEqual(burn.PRICE["opus"], (5.0, 6.25, 0.5, 25.0))
        self.assertEqual(burn.PRICE["fable"], (10.0, 12.5, 1.0, 50.0))
        self.assertEqual(burn.PRICE["sonnet"], (2.0, 2.5, 0.2, 10.0))
        self.assertEqual(burn.PRICE["haiku"], (1.0, 1.25, 0.1, 5.0))


class TestScan(unittest.TestCase):
    def test_aggregates_by_model_day_project_and_prices_correctly(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            _write(tmp, "proj-a", "s1", [
                _line("claude-opus-5", i=0, cw=0, cr=2000000, o=0,
                      ts=now.isoformat()),
                _line("claude-fable-5-1", i=0, cw=0, cr=500000, o=0,
                      ts=now.isoformat(), sidechain=True),
            ])
            report = burn.scan(tmp, days=7, now=now)
            self.assertEqual(report["files_scanned"], 1)
            self.assertEqual(report["usage_lines"], 2)
            self.assertIn("claude-opus-5", report["by_model"])
            self.assertIn("claude-fable-5-1", report["by_model"])
            # opus cache_read $0.5/Mtok * 2,000,000 = $1.00 exactly
            self.assertEqual(report["by_model"]["claude-opus-5"]["usd"], 1.0)
            # fable cache_read $1.0/Mtok * 500,000 = $0.50 exactly
            self.assertEqual(report["by_model"]["claude-fable-5-1"]["usd"], 0.5)
            self.assertIn("proj-a", report["by_project"])
            self.assertIn("main|opus", report["main_vs_sidechain"])
            self.assertIn("sidechain|fable", report["main_vs_sidechain"])

    def test_ignores_files_older_than_the_day_cutoff(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            _write(tmp, "proj-b", "s1", [
                json.dumps({"type": "system"}),
                _line("claude-sonnet-5", i=5, cr=10, o=5, ts=now.isoformat()),
            ])
            old = os.path.join(tmp, "proj-b", "s1.jsonl")
            old_ts = (now - datetime.timedelta(days=30)).timestamp()
            os.utime(old, (old_ts, old_ts))
            report = burn.scan(tmp, days=7, now=now)
            self.assertEqual(report["files_scanned"], 0)  # mtime past cutoff

    def test_ignores_lines_without_usage(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            _write(tmp, "proj-c", "s1", [
                json.dumps({"type": "system"}),
                json.dumps({"type": "user", "message": {"role": "user"}}),
                _line("claude-sonnet-5", i=5, cr=10, o=5, ts=now.isoformat()),
            ])
            report = burn.scan(tmp, days=7, now=now)
            self.assertEqual(report["usage_lines"], 1)

    def test_a_future_dated_line_is_dropped(self):
        # F10: a clock-skew / malformed-timestamp artifact.
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            future_ts = (now + datetime.timedelta(days=1)).isoformat()
            _write(tmp, "proj-future", "s1", [
                _line("claude-sonnet-5", i=5, cr=10, o=5, ts=future_ts),
            ])
            report = burn.scan(tmp, days=7, now=now)
            self.assertEqual(report["usage_lines"], 0)
            self.assertEqual(report["by_model"], {})


UTC = datetime.timezone.utc


def _usage_line(ts, model="claude-opus-5", i=0, cw=0, cr=0, o=0, sidechain=False,
                cwd="/home/newlevel/devel/demo", rid=None):
    line = {
        "timestamp": ts.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "isSidechain": sidechain,
        "cwd": cwd,
        "message": {"model": model, "usage": {
            "input_tokens": i, "cache_creation_input_tokens": cw,
            "cache_read_input_tokens": cr, "output_tokens": o}},
    }
    if rid is not None:
        line["requestId"] = rid
    return json.dumps(line)


def _write_main(root, project, session, lines):
    d = Path(root) / project
    d.mkdir(parents=True, exist_ok=True)
    p = d / (session + ".jsonl")
    p.write_text("\n".join(lines) + "\n")
    return p


def _write_sub(root, project, session, agent, lines):
    d = Path(root) / project / session / "subagents"
    d.mkdir(parents=True, exist_ok=True)
    p = d / (agent + ".jsonl")
    p.write_text("\n".join(lines) + "\n")
    return p


def _tool_usage_line(ts, tools, rid, cr=0, o=0, sidechain=False,
                     model="claude-opus-5"):
    """A `scan()`-shaped assistant line carrying BOTH a `usage` snapshot AND
    `tool_use` content blocks — mirrors `TestDispatchRatioMeasurement80.
    _tool_line` below, plus a `requestId` so several such lines
    can share one folded request."""
    content = [{"type": "tool_use", "id": "t%d" % i, "name": n, "input": {}}
              for i, n in enumerate(tools)]
    return json.dumps({
        "timestamp": ts.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "isSidechain": sidechain,
        "requestId": rid,
        "type": "assistant",
        "message": {"model": model, "content": content, "usage": {
            "input_tokens": 0, "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": cr, "output_tokens": o}},
    })


class TestScanRequestDedup(unittest.TestCase):
    """#149: `scan()` now folds usage lines per REQUEST via the shared
    `_fold_usage_line()` helper (#150) instead of per LINE — one request spread over several
    transcript lines counts as ONE message with the LAST usage snapshot,
    both on the main tree and (newly reachable, #149) the subagents tree.
    Without this, adding subagent files to `scan()`'s discovery alone would
    have inflated the new totals ~2x and multiply-counted tokens, exactly
    the second half of the root cause the ticket names."""

    def test_two_lines_sharing_a_request_id_count_as_one_msg_with_the_last_snapshot(self):
        now = datetime.datetime.now(UTC)
        with TemporaryDirectory() as root:
            _write_sub(root, "proj", "s1", "agent-a1", [
                _usage_line(now, cr=1000, o=5, rid="req-1", sidechain=True),   # partial
                _usage_line(now, cr=1000, o=42, rid="req-1", sidechain=True),  # final
            ])
            report = burn.scan(root, days=1, now=now)
        side = report["main_vs_sidechain"]
        self.assertEqual(sum(v["msgs"] for v in side.values()), 1, side)
        self.assertEqual(sum(v["out"] for v in side.values()), 42, side)
        self.assertEqual(report["usage_lines"], 1)

    def test_tool_use_counting_still_sees_every_line_of_a_multi_line_request(self):
        # One MAIN request spread over two lines (thinking-block usage
        # snapshot restated on the tool_use line too, as Claude Code really
        # writes it) — the Bash block on line 1 and the Agent block on line
        # 2 must BOTH be counted, even though token/usd/msgs aggregation
        # folds the whole request down to a single message.
        now = datetime.datetime(2026, 7, 26, 15, 5, 0, tzinfo=UTC)
        prev_hour = (now - datetime.timedelta(hours=1)).astimezone().replace(
            minute=0, second=0, microsecond=0)
        with TemporaryDirectory() as root:
            _write_main(root, "proj", "s1", [
                _tool_usage_line(prev_hour, ["Bash"], "req-1", cr=1000, o=0),
                _tool_usage_line(prev_hour, ["Agent"], "req-1", cr=1000, o=7),
            ])
            report = burn.scan(root, days=1, now=now)
        hour_key = prev_hour.strftime("%Y-%m-%dT%H:00")
        tools = report["by_hour_main_tools"][hour_key]
        self.assertEqual(tools["bash"], 1, tools)
        self.assertEqual(tools["agent"], 1, tools)
        # and the request itself still folds to ONE message with the LAST
        # (final) usage snapshot.
        self.assertEqual(report["usage_lines"], 1)
        self.assertEqual(report["by_model"]["claude-opus-5"]["out"], 7)

    def _lines(self, *lines):
        with TemporaryDirectory() as root:
            p = _write_main(root, "proj", "s1", lines)
            os.utime(p, None)          # the file is fresh, whatever its lines say
            return burn.scan(root, days=1)

    def test_two_requests_are_two_messages(self):
        now = datetime.datetime.now(UTC)
        report = self._lines(_usage_line(now, cr=100, rid="req-1"), _usage_line(now, cr=100, rid="req-1"),
                             _usage_line(now, cr=50, rid="req-2"))
        self.assertEqual(report["by_model"]["claude-opus-5"]["msgs"], 2)
        self.assertEqual(report["by_model"]["claude-opus-5"]["cache_r"], 150)

    def test_the_message_id_stands_in_for_a_missing_request_id(self):
        now = datetime.datetime.now(UTC)
        lines = [json.loads(_usage_line(now, cr=200, o=o)) for o in (0, 5)]
        for line in lines:
            line["message"]["id"] = "msg-1"
        report = self._lines(*map(json.dumps, lines))
        self.assertEqual(report["by_model"]["claude-opus-5"]["msgs"], 1)
        self.assertEqual(report["by_model"]["claude-opus-5"]["out"], 5)

    def test_an_entry_without_any_token_is_no_request(self):
        """Claude Code writes such a placeholder after an interrupt or an error."""
        now = datetime.datetime.now(UTC)
        report = self._lines(_usage_line(now, cw=100000, rid="req-1"),
                             _usage_line(now, model="<synthetic>", rid="a2beb015"))
        self.assertEqual(report["usage_lines"], 1)
        self.assertNotIn("<synthetic>", report["by_model"])

    def test_the_time_of_the_line_decides_not_the_time_of_the_file(self):
        now = datetime.datetime.now(UTC)
        report = self._lines(_usage_line(now - datetime.timedelta(hours=40), cr=7),
                             _usage_line(now - datetime.timedelta(hours=1), cr=11))
        self.assertEqual(report["usage_lines"], 1)
        self.assertEqual(report["by_model"]["claude-opus-5"]["cache_r"], 11)

    def test_subagent_transcripts_are_reached_too(self):
        """A two-level glob never opened them and reported 100 % main (#149)."""
        now = datetime.datetime.now(UTC)
        with TemporaryDirectory() as root:
            _write_main(root, "proj", "s1", [_usage_line(now, cr=1000)])
            _write_sub(root, "proj", "s1", "agent-a1",
                       [_usage_line(now, cr=999000, sidechain=True)])
            report = burn.scan(root, days=1, now=now)
        self.assertEqual(report["files_scanned"], 2)
        self.assertTrue(any(k.startswith("sidechain|") for k in report["main_vs_sidechain"]),
                        report["main_vs_sidechain"])


class TestScanGzippedTranscripts(unittest.TestCase):
    """#1117 slice 2 — the disk-guard pressure drain gzips transcripts (2-day
    floor on shared-stream boxes, #925) that are still inside the 7-day burn
    window. `_compress_transcript_file` (#410) stamps the `.jsonl.gz` with the
    ORIGINAL mtime, so the window stays exact — but `scan()` only ever walked
    and `open()`-ed `*.jsonl`, so those compressed files vanished from the cost
    report. `scan()` must read a `.jsonl.gz` transcript exactly like its plain
    twin."""

    @staticmethod
    def _write_gz(root, project, session, lines, subdir=None):
        import gzip as _gzip
        d = Path(root) / project
        if subdir:
            d = d / subdir
        d.mkdir(parents=True, exist_ok=True)
        p = d / (session + ".jsonl.gz")
        with _gzip.open(p, "wt") as f:
            f.write("\n".join(lines) + "\n")
        return p

    def test_gz_main_transcript_counted_same_as_plain_twin(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        lines = [
            _line("claude-opus-5", i=100, cw=20, cr=300, o=50, ts=now.isoformat()),
            _line("claude-opus-5", i=40, cr=100, o=10, ts=now.isoformat()),
        ]
        with TemporaryDirectory() as tmp_plain, TemporaryDirectory() as tmp_gz:
            _write(tmp_plain, "proj", "s1", lines)
            self._write_gz(tmp_gz, "proj", "s1", lines)
            rp = burn.scan(tmp_plain, days=7, now=now)
            rg = burn.scan(tmp_gz, days=7, now=now)
            self.assertEqual(rg["files_scanned"], 1)
            self.assertEqual(rg["usage_lines"], rp["usage_lines"])
            self.assertEqual(rg["by_model"], rp["by_model"])
            self.assertEqual(rg["main_vs_sidechain"], rp["main_vs_sidechain"])

    def test_gz_subagent_transcript_counted_same_as_plain_twin(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        lines = [
            _line("claude-fable-5-1", i=200, cr=400, o=80,
                  ts=now.isoformat(), sidechain=True),
        ]
        sub = os.path.join("s1", "subagents")
        with TemporaryDirectory() as tmp_plain, TemporaryDirectory() as tmp_gz:
            # plain twin
            dp = Path(tmp_plain) / "proj" / "s1" / "subagents"
            dp.mkdir(parents=True, exist_ok=True)
            (dp / "agent-abc.jsonl").write_text("\n".join(lines) + "\n")
            # gz version
            self._write_gz(tmp_gz, "proj", "agent-abc", lines, subdir=sub)
            rp = burn.scan(tmp_plain, days=7, now=now)
            rg = burn.scan(tmp_gz, days=7, now=now)
            self.assertEqual(rg["files_scanned"], 1)
            self.assertEqual(rg["usage_lines"], rp["usage_lines"])
            self.assertEqual(rg["by_model"], rp["by_model"])
            # isSidechain must survive the gz read -> sidechain bucket
            self.assertEqual(rg["main_vs_sidechain"], rp["main_vs_sidechain"])
            self.assertTrue(any(k.startswith("sidechain|")
                                for k in rg["main_vs_sidechain"]))

    def test_jsonl_and_gz_twin_counted_once_prefers_plain(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        lines = [_line("claude-opus-5", i=100, cr=300, o=50, ts=now.isoformat())]
        with TemporaryDirectory() as tmp:
            _write(tmp, "proj", "s1", lines)
            self._write_gz(tmp, "proj", "s1", lines)
            report = burn.scan(tmp, days=7, now=now)
            # the pair is one transcript: count it once, not twice
            self.assertEqual(report["files_scanned"], 1)
            self.assertEqual(report["usage_lines"], 1)
            self.assertEqual(report["by_model"]["claude-opus-5"]["msgs"], 1)

    def test_split_transcripts_prefers_plain_over_gz_twin(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        lines = [_line("claude-opus-5", i=1, o=1, ts=now.isoformat())]
        with TemporaryDirectory() as tmp:
            _write(tmp, "proj", "s1", lines)
            self._write_gz(tmp, "proj", "s1", lines)
            paths = [p for p, _proj, _kind in burn._split_transcripts(tmp)]
            self.assertEqual(len(paths), 1)
            self.assertTrue(paths[0].endswith("s1.jsonl"))
            self.assertFalse(paths[0].endswith(".gz"))

    def test_out_of_window_gz_is_not_opened(self):
        import gzip as _gzip
        real_gzip_open = _gzip.open
        now = datetime.datetime.now(datetime.timezone.utc)
        with TemporaryDirectory() as tmp:
            p = self._write_gz(
                tmp, "proj", "s1",
                [_line("claude-opus-5", i=1, o=1, ts=now.isoformat())])
            old_ts = (now - datetime.timedelta(days=30)).timestamp()
            os.utime(p, (old_ts, old_ts))

            def _boom(*a, **k):
                raise AssertionError(
                    "gzip.open must not be called for an out-of-window .gz")

            with m.patch.object(burn.gzip, "open", _boom):
                report = burn.scan(tmp, days=7, now=now)
            self.assertEqual(report["files_scanned"], 0)
        # sanity: the module-level gzip.open is restored
        self.assertIs(_gzip.open, real_gzip_open)

    def test_corrupt_gz_does_not_crash_the_report(self):
        # gzip is lazy: a truncated/garbage .jsonl.gz raises EOFError/
        # BadGzipFile DURING iteration, not at open — which `except OSError`
        # around the open never catches. One bad transcript must not abort the
        # whole burn report (matching the plain-file errors="replace"
        # resilience). #1117 review finding.
        now = datetime.datetime.now(datetime.timezone.utc)
        with TemporaryDirectory() as tmp:
            # a valid plain transcript (unique model) we still expect counted
            _write(tmp, "proj", "good",
                   [_line("claude-sonnet-5", i=100, o=50, ts=now.isoformat())])
            # a corrupt .jsonl.gz inside the window (raw bytes, not a gz stream)
            bad = Path(tmp) / "proj" / "bad.jsonl.gz"
            bad.write_bytes(b"this is not a valid gzip stream at all\n" * 50)
            # a genuinely TRUNCATED gz (valid header, cut mid-stream)
            trunc_src = Path(tmp) / "proj" / "trunc.jsonl.gz"
            self._write_gz(tmp, "proj", "trunc",
                           [_line("claude-opus-5", i=9, o=9, ts=now.isoformat())]
                           * 200)
            raw = trunc_src.read_bytes()
            trunc_src.write_bytes(raw[:len(raw) // 2])
            # must NOT raise, and must still fully count the good file. (The
            # truncated gz may contribute the lines it managed to decompress
            # before the cut — that partial-then-EOF behavior is exactly the
            # graceful degradation we want; we assert only that it did not
            # crash the scan and the good file is intact.)
            report = burn.scan(tmp, days=7, now=now)
            self.assertEqual(report["by_model"]["claude-sonnet-5"]["in"], 100)
            self.assertEqual(report["by_model"]["claude-sonnet-5"]["msgs"], 1)

# --------------------------------------------------------------------------- #
# #342: `_remote_ssh_prefix()` is the ONE shared ssh-command builder
# every collection calls — it never got the
# same two per-connection retry-cap flags a sibling ticket (#341) already
# added to `_deploy_to_all_remotes` and `provision_subdev_soniox_key()`:
# `-o BatchMode=yes` on the identity (pubkey) branch (a failed pubkey
# attempt must fail immediately, never fall through to an interactive
# password retry) and `-o NumberOfPasswordPrompts=1` on the sshpass branch
# (caps a wrong/unprovisioned password to ONE try instead of openssh's own
# default of 3). Asserted directly on the returned argv list — this
# function builds a command, it never calls subprocess itself, so no fake
# `run`/`subprocess.run` is needed at all.
# --------------------------------------------------------------------------- #

class TestRemoteSshPrefixHardeningFlags(unittest.TestCase):
    def test_sshpass_branch_caps_password_prompts_to_one(self):
        remote = {"name": "dev2", "host": "5.6.7.8", "user": "newlevel",
                  "repo_path": "~/devel/airuleset"}
        argv = airuleset._remote_ssh_prefix(remote)
        self.assertIn("-o", argv)
        self.assertIn("NumberOfPasswordPrompts=1", argv)

    def test_identity_branch_uses_batch_mode(self):
        remote = {"name": "gatekeeper", "host": "1.2.3.4", "user": "gatekeeper",
                  "repo_path": "~/devel/airuleset",
                  "identity": "~/.secrets/gatekeeper_access_ed25519"}
        argv = airuleset._remote_ssh_prefix(remote)
        self.assertIn("-o", argv)
        self.assertIn("BatchMode=yes", argv)


# --------------------------------------------------------------------------- #
# #37 follow-up: hourly burn snapshots. scan() has an HOUR-granularity bucket
# (reusing its existing per-line parser — no second parser) and
# hourly_snapshot() picks one hour's row out of it.
# --------------------------------------------------------------------------- #


class TestScanHourlyBuckets(unittest.TestCase):
    def test_by_hour_and_by_hour_model_buckets(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            hour_start = now.astimezone().replace(minute=0, second=0, microsecond=0)
            _write(tmp, "proj-h", "s1", [
                _line("claude-opus-5", cr=1000000, ts=hour_start.isoformat()),
            ])
            report = burn.scan(tmp, days=1, now=now)
            hour_key = hour_start.strftime("%Y-%m-%dT%H:00")
            self.assertIn(hour_key, report["by_hour"])
            self.assertEqual(report["by_hour"][hour_key]["usd"], 0.5)
            self.assertIn(hour_key + "|claude-opus-5", report["by_hour_model"])
            self.assertEqual(
                report["by_hour_model"][hour_key + "|claude-opus-5"]["usd"], 0.5)

    def test_separate_hours_do_not_bleed_into_each_other(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            h1 = now.astimezone().replace(minute=0, second=0, microsecond=0)
            h0 = h1 - datetime.timedelta(hours=1)
            _write(tmp, "proj-h2", "s1", [
                _line("claude-opus-5", cr=1000000, ts=h0.isoformat()),
                _line("claude-opus-5", cr=2000000, ts=h1.isoformat()),
            ])
            report = burn.scan(tmp, days=1, now=now)
            k0 = h0.strftime("%Y-%m-%dT%H:00")
            k1 = h1.strftime("%Y-%m-%dT%H:00")
            self.assertEqual(report["by_hour"][k0]["usd"], 0.5)
            self.assertEqual(report["by_hour"][k1]["usd"], 1.0)


class TestHourlySnapshot(unittest.TestCase):
    # #269 review finding m3: hourly_snapshot() now reads the local usage
    # cache for account_email -- isolate every test in this class from this
    # box's own REAL ~/.claude/airuleset-usage-cache.json by default (a test
    # that needs a SPECIFIC cache passes its own usage_cache_path= directly,
    # which wins over this class-wide default).
    def setUp(self):
        tmp_dir = TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        patcher = m.patch.object(
            burn, "usage_cache_path",
            return_value=Path(tmp_dir.name) / "no-usage-cache.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_covers_previous_full_hour_only(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime(2026, 7, 25, 14, 5, 0, tzinfo=datetime.timezone.utc)
            prev_hour_start = (now - datetime.timedelta(hours=1)).astimezone().replace(
                minute=0, second=0, microsecond=0)
            cur_hour_start = now.astimezone().replace(minute=0, second=0, microsecond=0)
            _write(tmp, "proj-s", "s1", [
                _line("claude-opus-5", cr=1000000, ts=prev_hour_start.isoformat()),
                _line("claude-sonnet-5", cr=1000000, ts=cur_hour_start.isoformat()),
            ])
            row = burn.hourly_snapshot(now, root=tmp, host="dev1", user="zbynek")
            self.assertEqual(row["host"], "dev1")
            self.assertEqual(row["user"], "zbynek")
            self.assertEqual(row["window_h"], 1)
            self.assertEqual(row["usd"], 0.5)
            self.assertEqual(row["msgs"], 1)
            self.assertIn("claude-opus-5", row["by_model"])
            self.assertNotIn("claude-sonnet-5", row["by_model"])

    def test_avg_ctx_is_cache_tokens_per_message(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime(2026, 7, 25, 10, 0, 0, tzinfo=datetime.timezone.utc)
            prev_hour_start = (now - datetime.timedelta(hours=1)).astimezone().replace(
                minute=0, second=0, microsecond=0)
            _write(tmp, "proj-s2", "s1", [
                _line("claude-opus-5", cw=200000, cr=300000,
                      ts=prev_hour_start.isoformat()),
                _line("claude-opus-5", cw=0, cr=500000,
                      ts=(prev_hour_start + datetime.timedelta(minutes=5)).isoformat()),
            ])
            row = burn.hourly_snapshot(now, root=tmp, host="dev1", user="z")
            self.assertEqual(row["msgs"], 2)
            self.assertEqual(row["avg_ctx"], 500000)

    def test_empty_hour_yields_zeroed_row(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            row = burn.hourly_snapshot(now, root=tmp, host="dev1", user="z")
            self.assertEqual(row["usd"], 0.0)
            self.assertEqual(row["msgs"], 0)
            self.assertEqual(row["avg_ctx"], 0)
            self.assertEqual(row["by_model"], {})

    def test_row_carries_the_agents_scope_tag(self):
        # #149: every row is stamped "scope": "agents" — the post-subagent-
        # reconciliation marker _window_stats()/compare_changes() and
        # hourly_burn_alert() use to keep pre- and post-#149 history from
        # ever being compared as one continuous series.
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            row = burn.hourly_snapshot(now, root=tmp, host="dev1", user="z")
            self.assertEqual(row["scope"], "agents")

    def test_row_carries_account_email_from_the_usage_cache(self):
        # #269: the row must carry the SAME account_email field #212 already
        # writes into ~/.claude/airuleset-usage-cache.json — this is what
        # lets fleet reporting map a box to a subscription account.
        with TemporaryDirectory() as tmp:
            cache_path = os.path.join(tmp, "usage-cache.json")
            with open(cache_path, "w") as f:
                json.dump({"account_email": "z@example.com"}, f)
            now = datetime.datetime.now(datetime.timezone.utc)
            row = burn.hourly_snapshot(now, root=tmp, host="dev1", user="z",
                                       usage_cache_path=cache_path)
            self.assertEqual(row["account_email"], "z@example.com")

    def test_missing_usage_cache_yields_blank_account_email_not_a_crash(self):
        # A box whose local usage cache is missing/unreadable must never
        # block or crash the hourly snapshot -- write_usage_cache()'s own
        # account_email write already degrades to "" the same way.
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            row = burn.hourly_snapshot(now, root=tmp, host="dev1", user="z",
                                       usage_cache_path="/nonexistent/usage-cache.json")
            self.assertEqual(row["account_email"], "")

    def test_hourly_snapshot_never_crashes_on_a_malformed_usage_cache(self):
        # #269 review finding m2: a cache file that parses as VALID JSON but
        # is not an object (e.g. a bare string) must not crash the snapshot
        # -- load_usage_cache() only returns None on unparseable JSON, so a
        # JSON-valid-but-wrong-shape cache reaches hourly_snapshot() itself
        # and must be caught THERE.
        with TemporaryDirectory() as tmp:
            cache_path = os.path.join(tmp, "malformed-cache.json")
            with open(cache_path, "w") as f:
                json.dump("just-a-string-not-an-object", f)
            now = datetime.datetime.now(datetime.timezone.utc)
            row = burn.hourly_snapshot(now, root=tmp, host="dev1", user="z",
                                       usage_cache_path=cache_path)
            self.assertEqual(row["account_email"], "")

    def test_class_default_isolation_never_leaks_the_real_local_cache(self):
        # Proves setUp's isolation genuinely takes effect for a call that
        # passes NO usage_cache_path at all (the class-wide default path).
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            row = burn.hourly_snapshot(now, root=tmp, host="dev1", user="z")
            self.assertEqual(row["account_email"], "")


class TestDispatchRatioMeasurement80(unittest.TestCase):
    """#80: the acceptance metric ("main Bash : Agent under 5:1, measured
    from the transcript, not from an impression") was hand-derived with a
    throwaway script. The hourly snapshot already walks every assistant
    entry and already knows `isSidechain` — counting the MAIN agent's
    `Bash` vs `Agent`/`Task` tool_use blocks in the same pass makes the
    ratio readable straight out of snapshots.jsonl / fleet.jsonl, with no
    second transcript parser."""

    def _tool_line(self, model, tools, ts=None, sidechain=False):
        content = [{"type": "tool_use", "id": "t%d" % i, "name": n, "input": {}}
                   for i, n in enumerate(tools)]
        return json.dumps({
            "timestamp": ts or datetime.datetime.now(
                datetime.timezone.utc).isoformat(),
            "isSidechain": sidechain,
            "type": "assistant",
            "message": {"model": model, "content": content, "usage": {
                "input_tokens": 0, "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 1000, "output_tokens": 0}},
        })

    def _prev_hour(self, now):
        return (now - datetime.timedelta(hours=1)).astimezone().replace(
            minute=0, second=0, microsecond=0)

    def test_snapshot_counts_main_bash_and_dispatches(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime(2026, 7, 26, 15, 5, 0,
                                    tzinfo=datetime.timezone.utc)
            h = self._prev_hour(now)
            _write(tmp, "proj-r", "s1", [
                self._tool_line("claude-opus-5", ["Bash"], ts=h.isoformat()),
                self._tool_line("claude-opus-5", ["Bash"], ts=h.isoformat()),
                self._tool_line("claude-opus-5", ["Bash"], ts=h.isoformat()),
                self._tool_line("claude-opus-5", ["Agent"], ts=h.isoformat()),
            ])
            row = burn.hourly_snapshot(now, root=tmp, host="gk", user="g")
            self.assertEqual(row["main_bash"], 3)
            self.assertEqual(row["main_agent"], 1)

    def test_sidechain_tool_calls_are_not_main_agent_calls(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime(2026, 7, 26, 15, 5, 0,
                                    tzinfo=datetime.timezone.utc)
            h = self._prev_hour(now)
            _write(tmp, "proj-r2", "s1", [
                self._tool_line("claude-sonnet-5", ["Bash", "Bash"],
                                ts=h.isoformat(), sidechain=True),
                self._tool_line("claude-opus-5", ["Bash"], ts=h.isoformat()),
            ])
            row = burn.hourly_snapshot(now, root=tmp, host="gk", user="g")
            self.assertEqual(row["main_bash"], 1,
                             "a worker's own Bash is the wanted shape")

    def test_task_counts_as_a_dispatch_too(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime(2026, 7, 26, 15, 5, 0,
                                    tzinfo=datetime.timezone.utc)
            h = self._prev_hour(now)
            _write(tmp, "proj-r3", "s1", [
                self._tool_line("claude-opus-5", ["Task"], ts=h.isoformat()),
            ])
            row = burn.hourly_snapshot(now, root=tmp, host="gk", user="g")
            self.assertEqual(row["main_agent"], 1)

    def test_other_hours_do_not_bleed_in(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime(2026, 7, 26, 15, 5, 0,
                                    tzinfo=datetime.timezone.utc)
            h = self._prev_hour(now)
            cur = now.astimezone().replace(minute=0, second=0, microsecond=0)
            _write(tmp, "proj-r4", "s1", [
                self._tool_line("claude-opus-5", ["Bash"], ts=h.isoformat()),
                self._tool_line("claude-opus-5", ["Bash", "Bash"],
                                ts=cur.isoformat()),
            ])
            row = burn.hourly_snapshot(now, root=tmp, host="gk", user="g")
            self.assertEqual(row["main_bash"], 1)

    def test_empty_hour_reports_zeroes(self):
        with TemporaryDirectory() as tmp:
            now = datetime.datetime.now(datetime.timezone.utc)
            row = burn.hourly_snapshot(now, root=tmp, host="gk", user="g")
            self.assertEqual(row["main_bash"], 0)
            self.assertEqual(row["main_agent"], 0)

    def test_fleet_row_sums_the_ratio_inputs(self):
        row = burn.merge_fleet_row("2026-07-26T15:00:00+00:00", {
            "gk": {"usd": 30.0, "msgs": 176, "avg_ctx": 256000,
                   "main_bash": 91, "main_agent": 2},
            "dev1": {"usd": 3.0, "msgs": 20, "avg_ctx": 100000,
                     "main_bash": 9, "main_agent": 3},
        })
        self.assertEqual(row["total_main_bash"], 100)
        self.assertEqual(row["total_main_agent"], 5)
        self.assertEqual(row["per_host"]["gk"]["main_bash"], 91)
        self.assertEqual(row["per_host"]["gk"]["main_agent"], 2)

    def test_fleet_row_tolerates_hosts_without_the_new_fields(self):
        # an older box that has not been pushed yet sends a row with no
        # main_bash/main_agent — it must count as zero, never crash.
        row = burn.merge_fleet_row("t", {
            "old": {"usd": 1.0, "msgs": 5, "avg_ctx": 1000},
            "err": {"error": "ssh timeout"},
        })
        self.assertEqual(row["total_main_bash"], 0)
        self.assertEqual(row["total_main_agent"], 0)


class TestSnapshotsIO(unittest.TestCase):
    def test_load_snapshots_skips_malformed_lines(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshots.jsonl"
            path.write_text('{"ts": "x"}\nNOT JSON\n{"ts": "y"}\n')
            rows = burn.load_snapshots(path=path)
            self.assertEqual(len(rows), 2)

    def test_load_missing_file_returns_empty(self):
        self.assertEqual(burn.load_snapshots(path="/nonexistent/path.jsonl"), [])


# --------------------------------------------------------------------------- #
# #55 — FLEET monitoring: fleet.jsonl merge, weekly-budget sustainability and
# the budget-exceeded alert trigger.
# --------------------------------------------------------------------------- #

def _host_row(usd, msgs, avg_ctx, by_model=None):
    return {"usd": usd, "msgs": msgs, "avg_ctx": avg_ctx, "by_model": by_model or {}}


class TestFleetMerge(unittest.TestCase):
    def test_totals_and_weighted_avg_ctx(self):
        row = burn.merge_fleet_row("2026-07-25T17:00:00+00:00", {
            "dev1": _host_row(1.0, 10, 100000),
            "dev2": _host_row(3.0, 30, 300000),
        })
        self.assertEqual(row["total_usd"], 4.0)
        self.assertEqual(row["total_msgs"], 40)
        # weighted: (100000*10 + 300000*30) / 40 = 250000
        self.assertEqual(row["weighted_avg_ctx"], 250000)
        self.assertEqual(row["per_host"]["dev1"]["usd"], 1.0)

    def test_missing_host_becomes_error_and_is_excluded_from_totals(self):
        row = burn.merge_fleet_row("2026-07-25T17:00:00+00:00", {
            "dev1": _host_row(1.0, 10, 100000),
            "gatekeeper": {"error": "ssh timeout"},
            "david@subdev": None,
        })
        self.assertEqual(row["per_host"]["gatekeeper"], {"error": "ssh timeout"})
        self.assertEqual(row["per_host"]["david@subdev"], {"error": "no data"})
        self.assertEqual(row["total_usd"], 1.0)
        self.assertEqual(row["total_msgs"], 10)

    def test_all_hosts_failing_yields_zeroed_totals_not_a_crash(self):
        row = burn.merge_fleet_row("t", {"a": {"error": "x"}, "b": {"error": "y"}})
        self.assertEqual(row["total_usd"], 0.0)
        self.assertEqual(row["total_msgs"], 0)
        self.assertEqual(row["weighted_avg_ctx"], 0)

    def test_non_dict_row_is_treated_as_a_malformed_error_not_a_crash(self):
        row = burn.merge_fleet_row("t", {"weird": 42, "also-weird": ["x"]})
        self.assertEqual(row["per_host"]["weird"], {"error": "malformed row"})
        self.assertEqual(row["per_host"]["also-weird"], {"error": "malformed row"})
        self.assertEqual(row["total_usd"], 0.0)

    def test_carries_weekly_pct_and_resets_at_when_given(self):
        row = burn.merge_fleet_row("t", {}, weekly_pct=42, resets_at="2026-08-01T00:00:00+00:00")
        self.assertEqual(row["weekly_pct"], 42)
        self.assertEqual(row["resets_at"], "2026-08-01T00:00:00+00:00")

    def test_no_weekly_pct_key_when_not_given(self):
        row = burn.merge_fleet_row("t", {})
        self.assertNotIn("weekly_pct", row)
        self.assertNotIn("resets_at", row)

    def test_stale_flag_survives_the_merge_into_per_host(self):
        # #60 — a host whose _fleet_remote_row detected a wrong-hour tail
        # line comes in as {"error": ..., "stale": True}; merge must NOT
        # drop the "stale" marker (it's how render_fleet tells "no sample
        # yet" apart from a hard ssh/JSON failure).
        row = burn.merge_fleet_row("t", {
            "dev1": _host_row(1.0, 10, 100000),
            "gk": {"error": "no sample for hour 123 (latest 2026-07-25T16:00:00+00:00)",
                  "stale": True},
        })
        self.assertEqual(row["per_host"]["gk"],
                         {"error": "no sample for hour 123 (latest 2026-07-25T16:00:00+00:00)",
                          "stale": True})
        self.assertEqual(row["total_usd"], 1.0)

    def test_non_stale_error_does_not_gain_a_stale_key(self):
        row = burn.merge_fleet_row("t", {"gk": {"error": "ssh timeout"}})
        self.assertEqual(row["per_host"]["gk"], {"error": "ssh timeout"})
        self.assertNotIn("stale", row["per_host"]["gk"])

    def test_scope_agents_is_carried_through_when_a_host_row_has_it(self):
        # #149/F6: a SINGLE contributing host row tagged "scope": "agents"
        # makes the MERGED fleet row carry it too -- unanimous is trivially
        # satisfied when there is only one contributor.
        row = dict(_host_row(1.0, 10, 100000))
        row["scope"] = "agents"
        merged = burn.merge_fleet_row("t", {"dev1": row})
        self.assertEqual(merged.get("scope"), "agents")

    def test_scope_agents_requires_every_contributing_host_to_carry_it(self):
        # F6: merge_fleet_row() used to tag scope:"agents" if ANY host row
        # carried it -- a mixed old+new fleet hour (one host already
        # reconciled, one not) got tagged anyway, poisoning the REL/weekly-
        # step baseline with a hour that still includes old-scope spend.
        # Requiring UNANIMITY across every contributing (non-error) host is
        # the fix: two hosts, both tagged, DOES tag the merged row.
        row1 = dict(_host_row(1.0, 10, 100000))
        row1["scope"] = "agents"
        row2 = dict(_host_row(2.0, 20, 100000))
        row2["scope"] = "agents"
        merged = burn.merge_fleet_row("t", {"dev1": row1, "dev2": row2})
        self.assertEqual(merged.get("scope"), "agents")

    def test_mixed_scope_fleet_is_not_tagged(self):
        # F6 negative case: dev1 already reconciled (scope="agents"), dev2
        # not yet pushed (no scope key at all) -- the merged row must NOT
        # be tagged, because it is not genuinely a post-#149 hour for every
        # contributor.
        row1 = dict(_host_row(1.0, 10, 100000))
        row1["scope"] = "agents"
        row2 = _host_row(2.0, 20, 100000)   # no scope key -- old host
        merged = burn.merge_fleet_row("t", {"dev1": row1, "dev2": row2})
        self.assertNotIn("scope", merged)

    def test_no_scope_key_when_no_host_row_has_it(self):
        # every existing host row shape (pre-#149, or an old box not yet
        # pushed) — the merged row must not gain a scope it never earned.
        merged = burn.merge_fleet_row("t", {"dev1": _host_row(1.0, 10, 100000)})
        self.assertNotIn("scope", merged)

    def test_error_only_hosts_never_gain_a_scope_tag(self):
        # F6: a fleet cycle where every host errored has ZERO contributors --
        # "unanimous" over an empty set must not be misread as "tagged".
        merged = burn.merge_fleet_row("t", {"gk": {"error": "ssh timeout"}})
        self.assertNotIn("scope", merged)

    def test_account_email_is_carried_through_to_per_host(self):
        # #269: hourly_snapshot() now stamps account_email onto its own row
        # (piggybacking on the SAME ssh tail merge_fleet_row already
        # receives) -- the whitelist must carry it through, not drop it.
        row = dict(_host_row(1.0, 10, 100000))
        row["account_email"] = "z@example.com"
        merged = burn.merge_fleet_row("t", {"dev1": row})
        self.assertEqual(merged["per_host"]["dev1"]["account_email"], "z@example.com")

    def test_missing_account_email_becomes_blank_not_a_crash(self):
        # A pre-#269 host row (no account_email key at all) must not crash
        # the merge -- blank string, same as a read failure, never a guess.
        merged = burn.merge_fleet_row("t", {"dev1": _host_row(1.0, 10, 100000)})
        self.assertEqual(merged["per_host"]["dev1"]["account_email"], "")

    def test_weekly_pct_and_resets_at_carried_through_to_per_host(self):
        # #286: piggybacks on the SAME collection round-trip _fleet_remote_row
        # now provides -- the whitelist must carry it through, not drop it.
        row = dict(_host_row(1.0, 10, 100000))
        row["weekly_pct"] = 42
        row["resets_at"] = "2026-08-10T00:00:00+00:00"
        merged = burn.merge_fleet_row("t", {"dev1": row})
        self.assertEqual(merged["per_host"]["dev1"]["weekly_pct"], 42)
        self.assertEqual(merged["per_host"]["dev1"]["resets_at"],
                         "2026-08-10T00:00:00+00:00")

    def test_missing_weekly_pct_becomes_none_not_a_crash(self):
        merged = burn.merge_fleet_row("t", {"dev1": _host_row(1.0, 10, 100000)})
        self.assertIsNone(merged["per_host"]["dev1"]["weekly_pct"])
        self.assertIsNone(merged["per_host"]["dev1"]["resets_at"])

    def test_weekly_ts_is_carried_through_to_per_host(self):
        # #286-review: the candidate's own cache WRITE TIME must survive
        # the same whitelist, or group_fleet_by_account's freshness gate
        # has nothing to check.
        row = dict(_host_row(1.0, 10, 100000))
        row["weekly_ts"] = 1700000000.0
        merged = burn.merge_fleet_row("t", {"dev1": row})
        self.assertEqual(merged["per_host"]["dev1"]["weekly_ts"], 1700000000.0)

    def test_missing_weekly_ts_becomes_none_not_a_crash(self):
        merged = burn.merge_fleet_row("t", {"dev1": _host_row(1.0, 10, 100000)})
        self.assertIsNone(merged["per_host"]["dev1"]["weekly_ts"])


class TestFleetPathAndIO(unittest.TestCase):
    def test_load_fleet_missing_file_is_empty(self):
        self.assertEqual(burn.load_fleet(path="/nonexistent/fleet.jsonl"), [])

    def test_fleet_path_under_burn_history_dir(self):
        self.assertEqual(burn.fleet_path(), burn.burn_history_dir() / "fleet.jsonl")

    def test_usage_cache_path_under_dot_claude(self):
        self.assertEqual(burn.usage_cache_path(),
                         Path.home() / ".claude" / "airuleset-usage-cache.json")

    def test_load_usage_cache_missing_file_is_none(self):
        self.assertIsNone(burn.load_usage_cache(path="/nonexistent/cache.json"))


class TestSharedWeeklyWindow(unittest.TestCase):
    def test_picks_the_model_less_weekly_window(self):
        cache = {"windows": [
            {"group": "weekly", "percent": 15, "model": None, "resets_at": "2026-08-01T00:00:00+00:00"},
            {"group": "weekly", "percent": 25, "model": "Fable", "resets_at": "2026-08-01T00:00:00+00:00"},
            {"group": "session", "percent": 90, "model": None, "resets_at": "x"},
        ]}
        self.assertEqual(burn.shared_weekly_window(cache), (15, "2026-08-01T00:00:00+00:00"))

    def test_no_weekly_window_is_none(self):
        self.assertIsNone(burn.shared_weekly_window({"windows": []}))
        self.assertIsNone(burn.shared_weekly_window(None))


class TestWeeklyBudget(unittest.TestCase):
    def test_budget_pct_per_day_spread_over_remaining_days(self):
        now = datetime.datetime(2026, 7, 25, 0, 0, tzinfo=datetime.timezone.utc)
        cache = {"windows": [{"group": "weekly", "percent": 30, "model": None,
                              "resets_at": "2026-07-29T00:00:00+00:00"}]}
        b = burn.weekly_budget(cache, now=now)
        self.assertEqual(b["weekly_pct"], 30)
        self.assertEqual(b["remaining_days"], 4.0)
        self.assertEqual(b["budget_pct_per_day"], 17.5)   # (100-30)/4

    def test_no_cache_is_none(self):
        self.assertIsNone(burn.weekly_budget(None))

    def test_unparsable_resets_at_still_returns_percent(self):
        cache = {"windows": [{"group": "weekly", "percent": 10, "model": None,
                              "resets_at": "not-a-date"}]}
        b = burn.weekly_budget(cache)
        self.assertEqual(b["weekly_pct"], 10)
        self.assertIsNone(b["remaining_days"])
        self.assertIsNone(b["budget_pct_per_day"])


class TestObservedPctPerDay(unittest.TestCase):
    def test_needs_two_samples(self):
        self.assertIsNone(burn.observed_pct_per_day([]))
        self.assertIsNone(burn.observed_pct_per_day([{"ts": "2026-07-25T10:00:00+00:00", "weekly_pct": 10}]))

    def test_rate_from_oldest_and_newest_sample(self):
        rows = [
            {"ts": "2026-07-25T10:00:00+00:00", "weekly_pct": 10},
            {"ts": "2026-07-25T22:00:00+00:00", "weekly_pct": 22},  # 12h later, +12pct
        ]
        # 12 pct over 12h -> 24 pct/day
        self.assertEqual(burn.observed_pct_per_day(rows), 24.0)

    def test_a_sample_with_unparsable_ts_is_skipped_not_a_crash(self):
        rows = [
            {"ts": "not-a-date", "weekly_pct": 5},
            {"ts": "2026-07-25T10:00:00+00:00", "weekly_pct": 10},
            {"ts": "2026-07-25T22:00:00+00:00", "weekly_pct": 22},
        ]
        self.assertEqual(burn.observed_pct_per_day(rows), 24.0)

    def test_rows_without_weekly_pct_are_ignored(self):
        rows = [{"ts": "2026-07-25T10:00:00+00:00"}, {"ts": "2026-07-25T11:00:00+00:00"}]
        self.assertIsNone(burn.observed_pct_per_day(rows))


class TestFleetSustainability(unittest.TestCase):
    def test_no_cache_reports_missing_cache(self):
        s = burn.fleet_sustainability([], None)
        self.assertIsNone(s["budget"])
        self.assertIn("cache", s["verdict"])

    def test_not_enough_samples_reports_that(self):
        cache = {"windows": [{"group": "weekly", "percent": 10, "model": None,
                              "resets_at": "2026-08-01T00:00:00+00:00"}]}
        s = burn.fleet_sustainability([], cache,
                                      now=datetime.datetime(2026, 7, 25, tzinfo=datetime.timezone.utc))
        self.assertIsNone(s["observed_pct_per_day"])
        self.assertIn("vzoriek", s["verdict"])

    def test_pace_within_budget_is_sedi(self):
        now = datetime.datetime(2026, 7, 25, 0, 0, tzinfo=datetime.timezone.utc)
        cache = {"windows": [{"group": "weekly", "percent": 10, "model": None,
                              "resets_at": "2026-07-31T00:00:00+00:00"}]}  # 6 days left, budget 90/6=15%/day (#1154: the window must hold the samples)
        rows = [
            {"ts": "2026-07-24T00:00:00+00:00", "weekly_pct": 8},
            {"ts": "2026-07-25T00:00:00+00:00", "weekly_pct": 10},  # +2%/day
        ]
        s = burn.fleet_sustainability(rows, cache, now=now)
        self.assertEqual(s["verdict"], "sedi")

    def test_pace_over_budget_is_prekracuje(self):
        now = datetime.datetime(2026, 7, 25, 0, 0, tzinfo=datetime.timezone.utc)
        cache = {"windows": [{"group": "weekly", "percent": 90, "model": None,
                              "resets_at": "2026-07-31T00:00:00+00:00"}]}  # budget 10/6=1.67%/day (#1154)
        rows = [
            {"ts": "2026-07-24T00:00:00+00:00", "weekly_pct": 80},
            {"ts": "2026-07-25T00:00:00+00:00", "weekly_pct": 90},  # +10%/day
        ]
        s = burn.fleet_sustainability(rows, cache, now=now)
        self.assertEqual(s["verdict"], "prekracuje rozpocet")


class TestFleetBudgetAlert(unittest.TestCase):
    def test_no_alert_when_within_budget(self):
        now = datetime.datetime(2026, 7, 25, 0, 0, tzinfo=datetime.timezone.utc)
        cache = {"windows": [{"group": "weekly", "percent": 10, "model": None,
                              "resets_at": "2026-08-01T00:00:00+00:00"}]}
        rows = [
            {"ts": "2026-07-24T00:00:00+00:00", "weekly_pct": 8, "per_host": {}},
            {"ts": "2026-07-25T00:00:00+00:00", "weekly_pct": 10, "per_host": {}},
        ]
        self.assertIsNone(burn.fleet_budget_alert(rows, cache, now=now))

    def test_alert_names_top_host_and_model_when_over_budget(self):
        now = datetime.datetime(2026, 7, 25, 0, 0, tzinfo=datetime.timezone.utc)
        cache = {"windows": [{"group": "weekly", "percent": 90, "model": None,
                              "resets_at": "2026-07-31T00:00:00+00:00"}]}
        rows = [
            {"ts": "2026-07-24T00:00:00+00:00", "weekly_pct": 80, "per_host": {}},
            {"ts": "2026-07-25T00:00:00+00:00", "weekly_pct": 90, "per_host": {
                "dev1": _host_row(1.0, 5, 1000, {"claude-sonnet-5": 1.0}),
                "dev2": _host_row(9.0, 5, 1000, {"claude-fable-5-1": 9.0}),
            }},
        ]
        alert = burn.fleet_budget_alert(rows, cache, now=now)
        self.assertIsNotNone(alert)
        self.assertEqual(alert["top_host"], "dev2")
        self.assertEqual(alert["top_model"], "claude-fable-5-1")
        self.assertIn("dev2", alert["message"])
        self.assertIn("claude-fable-5-1", alert["message"])


class TestHourlyBurnAlert(unittest.TestCase):
    """#81 -- `burn.hourly_burn_alert` / `burn.render_burn_alert`: the pure
    comparison + Slovak message-render behind job 19's hourly Discord ping."""

    # #149: every fixture row defaults to "scope": "agents" (the shape a
    # real post-#149 merge_fleet_row() now carries, best-effort) -- the
    # REL-median and weekly-step checks only consider same-scope PRIOR rows,
    # so leaving every row in a test at the same default scope keeps this
    # whole class behaving exactly as it did pre-#149. Pass scope=None to
    # build a pre-#149-shaped row for the test that specifically exercises
    # that exclusion.
    def _row(self, ts, total_usd, total_msgs=0, weekly_pct=None, per_host=None,
            scope="agents"):
        row = {"ts": ts, "total_usd": total_usd, "total_msgs": total_msgs}
        if weekly_pct is not None:
            row["weekly_pct"] = weekly_pct
        if per_host is not None:
            row["per_host"] = per_host
        if scope is not None:
            row["scope"] = scope
        return row

    def test_empty_rows_is_none(self):
        self.assertIsNone(burn.hourly_burn_alert([]))

    def test_quiet_hour_below_every_threshold_is_none(self):
        rows = [self._row("2026-07-26T10:00:00+00:00", 2.0, weekly_pct=50),
               self._row("2026-07-26T11:00:00+00:00", 2.5, weekly_pct=51)]
        self.assertIsNone(burn.hourly_burn_alert(rows))

    def test_absolute_threshold_triggers(self):
        rows = [self._row("2026-07-26T14:00:00+00:00", 64.88, total_msgs=337)]
        alert = burn.hourly_burn_alert(rows, abs_usd=20.0)
        self.assertIsNotNone(alert)
        self.assertTrue(any("absolutn" in r for r in alert["reasons"]), alert)
        self.assertIn("64.88", alert["message"])

    def test_below_absolute_threshold_does_not_trigger_alone(self):
        rows = [self._row("2026-07-26T14:00:00+00:00", 19.99)]
        self.assertIsNone(burn.hourly_burn_alert(rows, abs_usd=20.0))

    def test_relative_multiple_of_median_triggers(self):
        # median of the last 6 hours is $2.0 -- 10x that easily crosses a
        # 3x multiplier, even though $6 is well under the absolute default.
        prev = [self._row("2026-07-26T%02d:00:00+00:00" % h, 2.0)
               for h in range(4, 10)]
        rows = prev + [self._row("2026-07-26T10:00:00+00:00", 6.5)]
        alert = burn.hourly_burn_alert(rows, abs_usd=1000.0, rel_mult=3.0,
                                       rel_window=6)
        self.assertIsNotNone(alert)
        self.assertTrue(any("median" in r for r in alert["reasons"]), alert)

    def test_below_relative_multiple_does_not_trigger_alone(self):
        prev = [self._row("2026-07-26T%02d:00:00+00:00" % h, 2.0)
               for h in range(4, 10)]
        rows = prev + [self._row("2026-07-26T10:00:00+00:00", 5.0)]
        self.assertIsNone(burn.hourly_burn_alert(rows, abs_usd=1000.0,
                                                 rel_mult=3.0, rel_window=6))

    def test_no_prior_hours_never_crashes_the_relative_check(self):
        rows = [self._row("2026-07-26T14:00:00+00:00", 5.0)]
        # nothing to compute a median from -- must not raise, and must not
        # spuriously trigger the relative check.
        self.assertIsNone(burn.hourly_burn_alert(rows, abs_usd=1000.0,
                                                 rel_mult=3.0))

    def test_relative_check_ignores_prior_rows_without_the_scope_tag(self):
        # #149: 6 tiny pre-#149-shaped rows (no scope tag) would give a
        # median of $0.10 -- comparing the current (always post-#149) hour
        # against that would fire the relative check on the scope
        # DISCONTINUITY itself, not on a real spike. They must be ignored
        # outright, exactly as if no prior hours existed at all.
        old_prev = [self._row("2026-07-26T%02d:00:00+00:00" % h, 0.10, scope=None)
                   for h in range(4, 10)]
        rows = old_prev + [self._row("2026-07-26T10:00:00+00:00", 6.5)]
        alert = burn.hourly_burn_alert(rows, abs_usd=1000.0, rel_mult=3.0,
                                       rel_window=6)
        self.assertIsNone(alert, alert)

        # The SAME shape, but every prior row also carries the scope tag,
        # DOES fire the relative check -- proving the exclusion above is
        # about the tag, not about the values.
        scoped_prev = [self._row("2026-07-26T%02d:00:00+00:00" % h, 0.10)
                      for h in range(4, 10)]
        rows2 = scoped_prev + [self._row("2026-07-26T10:00:00+00:00", 6.5)]
        alert2 = burn.hourly_burn_alert(rows2, abs_usd=1000.0, rel_mult=3.0,
                                        rel_window=6)
        self.assertIsNotNone(alert2)
        self.assertTrue(any("median" in r for r in alert2["reasons"]), alert2)

    def test_relative_check_only_compares_priors_matching_the_latest_rows_own_scope(self):
        # F3: hourly_burn_alert() filtered PRIOR rows to scope=="agents" but
        # never checked the LATEST row's own scope. Fixture: tagged priors
        # at $1 + an UNTAGGED latest at $50 -- crossing the scope boundary
        # must not fire the median check (comparing a new-scope $50 hour
        # against an old-scope $1 median is meaningless, not a real spike).
        prev = [self._row("2026-07-26T%02d:00:00+00:00" % h, 1.0)
               for h in range(4, 10)]              # default scope="agents"
        latest = self._row("2026-07-26T10:00:00+00:00", 50.0, scope=None)
        alert = burn.hourly_burn_alert(prev + [latest], abs_usd=1000.0,
                                       rel_mult=3.0, rel_window=6)
        self.assertIsNone(alert, alert)

        # Same shape, but the priors are ALSO untagged (old-vs-old) -- must
        # still compare and fire, since both sides share the SAME (missing)
        # scope -- old-vs-old stays consistent mid-rollout too.
        prev2 = [self._row("2026-07-26T%02d:00:00+00:00" % h, 1.0, scope=None)
                for h in range(4, 10)]
        latest2 = self._row("2026-07-26T10:00:00+00:00", 50.0, scope=None)
        alert2 = burn.hourly_burn_alert(prev2 + [latest2], abs_usd=1000.0,
                                        rel_mult=3.0, rel_window=6)
        self.assertIsNotNone(alert2)
        self.assertTrue(any("median" in r for r in alert2["reasons"]), alert2)

    def test_relative_check_requires_a_warmup_of_same_scope_priors(self):
        # F4: with only 1 or 2 same-scope prior hours the median is not a
        # reliable baseline -- REL must not fire regardless of how far
        # above it the latest hour sits (fixture: a single $2 prior would
        # let a $7 hour read as "3x the median"). Needs
        # max(3, rel_window // 2) same-scope priors before it may fire.
        latest = self._row("2026-07-26T10:00:00+00:00", 7.0)
        one_prior = [self._row("2026-07-26T09:00:00+00:00", 2.0)]
        alert = burn.hourly_burn_alert(one_prior + [latest], abs_usd=1000.0,
                                       rel_mult=3.0, rel_window=6)
        self.assertIsNone(alert, alert)

        two_priors = [self._row("2026-07-26T%02d:00:00+00:00" % h, 2.0)
                     for h in (8, 9)]
        alert2 = burn.hourly_burn_alert(two_priors + [latest], abs_usd=1000.0,
                                        rel_mult=3.0, rel_window=6)
        self.assertIsNone(alert2, alert2)

        three_priors = [self._row("2026-07-26T%02d:00:00+00:00" % h, 2.0)
                       for h in (7, 8, 9)]
        alert3 = burn.hourly_burn_alert(three_priors + [latest], abs_usd=1000.0,
                                        rel_mult=3.0, rel_window=6)
        self.assertIsNotNone(alert3)
        self.assertTrue(any("median" in r for r in alert3["reasons"]), alert3)

    def test_weekly_step_crossing_triggers(self):
        rows = [self._row("2026-07-26T13:00:00+00:00", 1.0, weekly_pct=77),
               self._row("2026-07-26T14:00:00+00:00", 1.0, weekly_pct=80)]
        alert = burn.hourly_burn_alert(rows, abs_usd=1000.0, rel_mult=1000.0,
                                       weekly_step_pct=5)
        self.assertIsNotNone(alert)
        self.assertTrue(any("tyzdenny" in r for r in alert["reasons"]), alert)
        self.assertIn("77", alert["message"])
        self.assertIn("80", alert["message"])

    def test_weekly_percent_within_the_same_step_does_not_trigger(self):
        rows = [self._row("2026-07-26T13:00:00+00:00", 1.0, weekly_pct=77),
               self._row("2026-07-26T14:00:00+00:00", 1.0, weekly_pct=78)]
        self.assertIsNone(burn.hourly_burn_alert(rows, abs_usd=1000.0,
                                                 rel_mult=1000.0, weekly_step_pct=5))

    def test_weekly_window_reset_drop_is_never_a_crossing(self):
        # a weekly reset drops the % back down -- must never misread the
        # DROP itself as "crossed a step".
        rows = [self._row("2026-07-26T13:00:00+00:00", 1.0, weekly_pct=97),
               self._row("2026-07-26T14:00:00+00:00", 1.0, weekly_pct=2)]
        self.assertIsNone(burn.hourly_burn_alert(rows, abs_usd=1000.0,
                                                 rel_mult=1000.0, weekly_step_pct=5))

    def test_multiple_thresholds_firing_produce_one_combined_message(self):
        rows = [self._row("2026-07-26T13:00:00+00:00", 1.0, weekly_pct=77),
               self._row("2026-07-26T14:00:00+00:00", 100.0, weekly_pct=80)]
        alert = burn.hourly_burn_alert(rows, abs_usd=20.0, rel_mult=3.0,
                                       weekly_step_pct=5)
        self.assertIsNotNone(alert)
        # every threshold genuinely fires here (abs, relative-to-median, AND
        # the weekly step) -- the point is ONE combined message regardless.
        self.assertGreaterEqual(len(alert["reasons"]), 2)
        self.assertEqual(alert["message"].count("Spotreba"), 1)

    def test_message_names_top_two_hosts_and_previous_hours(self):
        per_host = {
            "gatekeeper": _host_row(31.57, 176, 257000),
            "dev1": _host_row(29.68, 149, 211000),
            "montalu": _host_row(3.63, 12, 90000),
        }
        rows = [self._row("2026-07-26T11:00:00+00:00", 17.60),
               self._row("2026-07-26T12:00:00+00:00", 15.04),
               self._row("2026-07-26T13:00:00+00:00", 8.86),
               self._row("2026-07-26T14:00:00+00:00", 64.88, total_msgs=337,
                        per_host=per_host)]
        alert = burn.hourly_burn_alert(rows, abs_usd=20.0)
        self.assertIsNotNone(alert)
        msg = alert["message"]
        self.assertIn("14:00", msg)
        self.assertIn("64.88", msg)
        self.assertIn("337", msg)
        self.assertIn("gatekeeper", msg)
        self.assertIn("dev1", msg)
        self.assertNotIn("montalu", msg)   # only the top 2 hosts
        self.assertIn("17.60", msg)
        self.assertIn("15.04", msg)
        self.assertIn("8.86", msg)

    def test_a_host_with_an_error_entry_is_excluded_from_top_hosts(self):
        per_host = {"gatekeeper": _host_row(31.57, 176, 257000),
                   "dev2": {"error": "ssh timeout"}}
        rows = [self._row("2026-07-26T14:00:00+00:00", 31.57, per_host=per_host)]
        alert = burn.hourly_burn_alert(rows, abs_usd=20.0)
        self.assertIsNotNone(alert)
        self.assertIn("gatekeeper", alert["message"])
        self.assertNotIn("dev2", alert["message"])

    def test_hour_bucket_is_the_evaluated_rows_own(self):
        ts = "2026-07-26T14:00:00+00:00"
        rows = [self._row(ts, 64.88)]
        alert = burn.hourly_burn_alert(rows, abs_usd=20.0)
        self.assertEqual(alert["hour_bucket"], burn.hour_bucket_of_ts(ts))


class TestBurnAlertAbsRecalibration(unittest.TestCase):
    def test_abs_threshold_recalibrated_against_measured_fleet_p95(self):
        # F5: BURN_ALERT_ABS_USD=30.0 was calibrated against dev1's own
        # hourly buckets, but job 19 feeds hourly_burn_alert() job 16's
        # FLEET-WIDE merged total_usd -- against that population $30 fired
        # on 264/317 (83%) of real ~/.claude/burn-history/fleet.jsonl
        # old-scope hourly rows (2026-07-25..2026-07-31). Recalibrated:
        # p95 total_usd of those 317 rows is $151.27; scaled by the
        # measured 1.39x old->new ratio (#149) that's ~=$210.27, rounded to
        # a clean $210.
        self.assertEqual(burn.BURN_ALERT_ABS_USD, 210.0)


class TestWeeklyStepCrossed(unittest.TestCase):
    def test_crossing_upward_is_true(self):
        self.assertTrue(burn._weekly_step_crossed(77, 80, 5))

    def test_within_the_same_step_is_false(self):
        self.assertFalse(burn._weekly_step_crossed(77, 78, 5))

    def test_a_drop_is_never_a_crossing(self):
        self.assertFalse(burn._weekly_step_crossed(97, 2, 5))

    def test_equal_values_are_never_a_crossing(self):
        self.assertFalse(burn._weekly_step_crossed(80, 80, 5))

    def test_none_on_either_side_is_false(self):
        self.assertFalse(burn._weekly_step_crossed(None, 80, 5))
        self.assertFalse(burn._weekly_step_crossed(77, None, 5))
        self.assertFalse(burn._weekly_step_crossed(None, None, 5))


class TestMedianHelper(unittest.TestCase):
    def test_odd_count(self):
        self.assertEqual(burn._median([3.0, 1.0, 2.0]), 2.0)

    def test_even_count_averages_the_middle_two(self):
        self.assertEqual(burn._median([1.0, 2.0, 3.0, 4.0]), 2.5)

    def test_empty_is_none(self):
        self.assertIsNone(burn._median([]))

    def test_single_value(self):
        self.assertEqual(burn._median([5.0]), 5.0)


# --------------------------------------------------------------------------- #
# #55 — the fleet job's REMOTE collector (watchdog job 16's `fleet_fetch`):
# tails each REMOTE_HOSTS box's OWN already-written snapshots.jsonl over ssh
# (never re-scans transcripts remotely — cheap, hourly-safe). Mirrors
# _burn_remote_cmd/_burn_remote's own identity/sshpass split + fail-safe
# contract exactly (never invent a new ssh shape).
# --------------------------------------------------------------------------- #

class TestFleetRemoteCmd(unittest.TestCase):
    def test_uses_identity_when_present(self):
        remote = {"name": "gatekeeper", "host": "1.2.3.4", "user": "gatekeeper",
                  "repo_path": "~/devel/airuleset",
                  "identity": "~/.secrets/gatekeeper_access_ed25519"}
        cmd = airuleset._fleet_remote_cmd(remote)
        self.assertIn("-i", cmd)
        self.assertNotIn("sshpass", cmd)
        self.assertIn("gatekeeper@1.2.3.4", cmd)
        self.assertIn("tail -n 1 ~/.claude/burn-history/snapshots.jsonl", " ".join(cmd))

    def test_uses_sshpass_without_identity(self):
        remote = {"name": "dev2", "host": "5.6.7.8", "user": "newlevel",
                  "repo_path": "~/devel/airuleset"}
        cmd = airuleset._fleet_remote_cmd(remote)
        self.assertIn("sshpass", cmd)
        self.assertIn("newlevel@5.6.7.8", cmd)

    # -- #342: job 16's fleet fetch must inherit the per-connection
    # retry-cap hardening of `_remote_ssh_prefix()` -- never a parallel,
    # independently-maintained ssh shape that can silently drift unhardened. --

    def test_sshpass_branch_caps_password_prompts_to_one(self):
        remote = {"name": "dev2", "host": "5.6.7.8", "user": "newlevel",
                  "repo_path": "~/devel/airuleset"}
        cmd = airuleset._fleet_remote_cmd(remote)
        self.assertIn("-o", cmd)
        self.assertIn("NumberOfPasswordPrompts=1", cmd)

    def test_identity_branch_uses_batch_mode(self):
        remote = {"name": "gatekeeper", "host": "1.2.3.4", "user": "gatekeeper",
                  "repo_path": "~/devel/airuleset",
                  "identity": "~/.secrets/gatekeeper_access_ed25519"}
        cmd = airuleset._fleet_remote_cmd(remote)
        self.assertIn("-o", cmd)
        self.assertIn("BatchMode=yes", cmd)

    def test_matches_the_shared_remote_ssh_prefix_exactly(self):
        """Reuse the sanctioned mechanism -- never invent a new ssh shape.

        Compares against `_remote_ssh_prefix()` directly (the shared
        builder) -- proving `_fleet_remote_cmd` genuinely calls the shared function rather than merely happening to
        produce the same flags via its own independent, driftable copy."""
        remote = {"name": "gatekeeper", "host": "1.2.3.4", "user": "gatekeeper",
                  "repo_path": "~/devel/airuleset",
                  "identity": "~/.secrets/gatekeeper_access_ed25519"}
        cmd = airuleset._fleet_remote_cmd(remote)
        prefix = airuleset._remote_ssh_prefix(remote)
        self.assertEqual(cmd[:-1], prefix)

    def test_fleet_remote_cmd_genuinely_calls_the_shared_builder(self):
        """#342 adversarial-review MINOR: the value-comparison test above
        (`test_matches_the_shared_remote_ssh_prefix_exactly`) passes for a
        WRONG "fix" too -- a `_fleet_remote_cmd` that reverts to its own
        duplicated identity/sshpass branching but manually appends the
        same two `-o` flags would produce byte-identical output and still
        pass, silently re-forking the two implementations again the next
        time `_remote_ssh_prefix()` is hardened. Read the SOURCE and
        require the real call, not just a matching result."""
        src = inspect.getsource(airuleset._fleet_remote_cmd)
        self.assertIn("_remote_ssh_prefix(remote)", src)

    def test_remote_cmd_also_reads_the_remotes_own_usage_cache(self):
        # #286: one combined round trip -- never a second ssh connection.
        remote = {"name": "gk", "host": "1.2.3.4", "user": "gk",
                  "repo_path": "~"}
        cmd = airuleset._fleet_remote_cmd(remote)
        joined = " ".join(cmd)
        self.assertIn("airuleset-usage-cache.json", joined)
        # the pre-existing snapshot-tail invocation stays byte-identical.
        self.assertIn("tail -n 1 ~/.claude/burn-history/snapshots.jsonl", joined)


class TestHourBucketOfTs(unittest.TestCase):
    def test_same_utc_instant_different_offsets_bucket_equal(self):
        # #60 — gk writes +00:00, dev1 +02:00; 18:00+02:00 IS 16:00 UTC.
        a = airuleset._hour_bucket_of_ts("2026-07-25T16:00:00+00:00")
        b = airuleset._hour_bucket_of_ts("2026-07-25T18:00:00+02:00")
        self.assertEqual(a, b)

    def test_same_hour_digits_different_offset_is_a_different_bucket(self):
        # same raw "17:00" digits, but +00:00 vs +02:00 are different UTC
        # instants -- a naive string compare would wrongly treat these equal.
        a = airuleset._hour_bucket_of_ts("2026-07-25T17:00:00+00:00")
        b = airuleset._hour_bucket_of_ts("2026-07-25T17:00:00+02:00")
        self.assertNotEqual(a, b)

    def test_unparsable_or_missing_is_none(self):
        self.assertIsNone(airuleset._hour_bucket_of_ts("not-a-date"))
        self.assertIsNone(airuleset._hour_bucket_of_ts(None))


class TestFleetRemoteRow(unittest.TestCase):
    REMOTE = {"name": "dev2", "host": "5.6.7.8", "user": "newlevel",
              "repo_path": "~/devel/airuleset"}

    def test_parses_the_tailed_line_when_hour_matches(self):
        ts = "2026-07-25T17:00:00+00:00"
        row = {"ts": ts, "host": "dev2", "usd": 1.5,
              "msgs": 3, "avg_ctx": 2000, "by_model": {}}
        want = airuleset._hour_bucket_of_ts(ts)
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=json.dumps(row) + "\n",
                                        stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertEqual(got["usd"], 1.5)
        self.assertNotIn("error", got)

    def test_mismatched_hour_becomes_stale_error_not_silent_fallback(self):
        # #60 core regression: the remote's LAST line is real JSON, but from
        # an EARLIER hour (its own job 13 hasn't written this hour's row
        # yet) -- must error, NEVER silently return the stale row's data.
        row = {"ts": "2026-07-25T16:00:00+00:00", "host": "dev2", "usd": 999.0,
              "msgs": 1, "avg_ctx": 1, "by_model": {}}
        want = airuleset._hour_bucket_of_ts("2026-07-25T17:00:00+00:00")
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=json.dumps(row) + "\n",
                                        stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertIn("error", got)
        self.assertTrue(got.get("stale"))
        self.assertNotIn("usd", got)

    def test_timezone_offset_is_converted_to_utc_before_comparing(self):
        # gk writes +00:00, dev1 +02:00 (live #60 evidence) -- 18:00+02:00 IS
        # 16:00 UTC, so it must MATCH an hour bucket requested for 16:00 UTC
        # even though the raw hour-of-day digits ("18" vs "16") differ.
        row = {"ts": "2026-07-25T18:00:00+02:00", "host": "dev1", "usd": 2.0,
              "msgs": 1, "avg_ctx": 1, "by_model": {}}
        want = airuleset._hour_bucket_of_ts("2026-07-25T16:00:00+00:00")
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=json.dumps(row) + "\n",
                                        stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertEqual(got["usd"], 2.0)
        self.assertNotIn("error", got)

    def test_timezone_offset_that_lands_in_different_utc_hour_still_errors(self):
        # same raw hour-of-day digits ("17") but a DIFFERENT offset -> a
        # DIFFERENT UTC instant -- must NOT match.
        row = {"ts": "2026-07-25T17:00:00+02:00", "host": "dev1", "usd": 3.0,
              "msgs": 1, "avg_ctx": 1, "by_model": {}}
        want = airuleset._hour_bucket_of_ts("2026-07-25T17:00:00+00:00")
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=json.dumps(row) + "\n",
                                        stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertIn("error", got)
        self.assertTrue(got.get("stale"))

    def test_missing_ts_becomes_stale_error(self):
        row = {"host": "dev2", "usd": 1.0, "msgs": 1, "avg_ctx": 1}
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=json.dumps(row) + "\n",
                                        stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, 123456)
        self.assertIn("error", got)
        self.assertTrue(got.get("stale"))

    def test_nonzero_exit_becomes_error(self):
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=255, stdout="", stderr="Connection refused")):
            got = airuleset._fleet_remote_row(self.REMOTE, 0)
        self.assertIn("error", got)
        self.assertIn("Connection refused", got["error"])
        self.assertNotIn("stale", got)

    def test_timeout_becomes_error_not_raise(self):
        import subprocess as sp

        def raise_timeout(*a, **k):
            raise sp.TimeoutExpired(cmd="ssh", timeout=15)
        with m.patch("subprocess.run", side_effect=raise_timeout):
            got = airuleset._fleet_remote_row(self.REMOTE, 0)
        self.assertIn("error", got)

    def test_empty_output_becomes_error(self):
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout="", stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, 0)
        self.assertIn("error", got)

    def test_invalid_json_becomes_error(self):
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout="NOT JSON\n", stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, 0)
        self.assertIn("error", got)

    def test_non_dict_json_becomes_error(self):
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout="42\n", stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, 0)
        self.assertIn("error", got)

    # ----------------------------------------------------------------- #
    # #286 — the remote's own usage-cache section, appended to the SAME
    # stdout via a marker line (one ssh round trip, never a second
    # connection). Every test builds the combined stdout by hand to prove
    # the parsing, never assumes _fleet_remote_cmd's own output.
    # ----------------------------------------------------------------- #

    def test_cache_section_populates_weekly_pct_and_resets_at(self):
        ts = "2026-07-25T17:00:00+00:00"
        snap_row = {"ts": ts, "host": "dev2", "usd": 1.0, "msgs": 1,
                   "avg_ctx": 1, "by_model": {}, "account_email": "z@example.com"}
        cache = {"account_email": "z@example.com", "windows": [
            {"group": "weekly", "percent": 42, "model": None,
             "resets_at": "2026-08-10T00:00:00+00:00"}]}
        stdout = (json.dumps(snap_row) + "\n" + airuleset._FLEET_CACHE_MARKER
                  + "\n" + json.dumps(cache))
        want = airuleset._hour_bucket_of_ts(ts)
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=stdout, stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertEqual(got["weekly_pct"], 42)
        self.assertEqual(got["resets_at"], "2026-08-10T00:00:00+00:00")

    def test_cache_section_populates_weekly_ts_from_the_caches_own_ts(self):
        # #286-review: group_fleet_by_account's freshness gate needs the
        # REMOTE cache's own write time -- confirm it survives the ssh
        # round-trip alongside weekly_pct/resets_at.
        ts = "2026-07-25T17:00:00+00:00"
        snap_row = {"ts": ts, "host": "dev2", "usd": 1.0, "msgs": 1,
                   "avg_ctx": 1, "by_model": {}, "account_email": "z@example.com"}
        cache = {"ts": 1753462800, "account_email": "z@example.com", "windows": [
            {"group": "weekly", "percent": 42, "model": None,
             "resets_at": "2026-08-10T00:00:00+00:00"}]}
        stdout = (json.dumps(snap_row) + "\n" + airuleset._FLEET_CACHE_MARKER
                  + "\n" + json.dumps(cache))
        want = airuleset._hour_bucket_of_ts(ts)
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=stdout, stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertEqual(got["weekly_ts"], 1753462800)

    def test_missing_cache_section_leaves_weekly_pct_unset(self):
        # no marker anywhere in stdout at all (mirrors every pre-existing
        # fixture in this class) -- no cache data available, never guess.
        ts = "2026-07-25T17:00:00+00:00"
        row = {"ts": ts, "host": "dev2", "usd": 1.5, "msgs": 3, "avg_ctx": 2000,
              "by_model": {}}
        want = airuleset._hour_bucket_of_ts(ts)
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=json.dumps(row) + "\n",
                                        stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertIsNone(got.get("weekly_pct"))
        self.assertEqual(got["usd"], 1.5)

    def test_malformed_cache_section_never_crashes(self):
        ts = "2026-07-25T17:00:00+00:00"
        snap_row = {"ts": ts, "host": "dev2", "usd": 1.0, "msgs": 1,
                   "avg_ctx": 1, "by_model": {}}
        stdout = (json.dumps(snap_row) + "\n" + airuleset._FLEET_CACHE_MARKER
                  + "\nNOT JSON AT ALL")
        want = airuleset._hour_bucket_of_ts(ts)
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=stdout, stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertEqual(got["usd"], 1.0)
        self.assertIsNone(got.get("weekly_pct"))

    def test_non_dict_cache_section_never_crashes(self):
        ts = "2026-07-25T17:00:00+00:00"
        snap_row = {"ts": ts, "host": "dev2", "usd": 1.0, "msgs": 1,
                   "avg_ctx": 1, "by_model": {}}
        stdout = (json.dumps(snap_row) + "\n" + airuleset._FLEET_CACHE_MARKER
                  + "\n42")
        want = airuleset._hour_bucket_of_ts(ts)
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=stdout, stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertEqual(got["usd"], 1.0)
        self.assertIsNone(got.get("weekly_pct"))

    def test_cache_backfills_account_email_when_snapshot_row_lacks_it(self):
        # legacy pre-#269 remote row -- no account_email key at all.
        ts = "2026-07-25T17:00:00+00:00"
        snap_row = {"ts": ts, "host": "dev2", "usd": 1.0, "msgs": 1,
                   "avg_ctx": 1, "by_model": {}}
        cache = {"account_email": "legacy@example.com", "windows": []}
        stdout = (json.dumps(snap_row) + "\n" + airuleset._FLEET_CACHE_MARKER
                  + "\n" + json.dumps(cache))
        want = airuleset._hour_bucket_of_ts(ts)
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=stdout, stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertEqual(got["account_email"], "legacy@example.com")

    def test_snapshot_rows_own_account_email_is_never_overwritten_by_the_cache(self):
        ts = "2026-07-25T17:00:00+00:00"
        snap_row = {"ts": ts, "host": "dev2", "usd": 1.0, "msgs": 1,
                   "avg_ctx": 1, "by_model": {}, "account_email": "real@example.com"}
        cache = {"account_email": "wrong@example.com", "windows": []}
        stdout = (json.dumps(snap_row) + "\n" + airuleset._FLEET_CACHE_MARKER
                  + "\n" + json.dumps(cache))
        want = airuleset._hour_bucket_of_ts(ts)
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=stdout, stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertEqual(got["account_email"], "real@example.com")

    def test_stale_hour_row_still_errors_even_with_a_cache_section_present(self):
        # #60 must stay intact: hour-mismatch is a hard error regardless of
        # whether cache data happens to be attached in the same stdout.
        snap_row = {"ts": "2026-07-25T16:00:00+00:00", "host": "dev2",
                   "usd": 999.0, "msgs": 1, "avg_ctx": 1, "by_model": {}}
        cache = {"account_email": "z@example.com", "windows": [
            {"group": "weekly", "percent": 5, "model": None, "resets_at": "x"}]}
        stdout = (json.dumps(snap_row) + "\n" + airuleset._FLEET_CACHE_MARKER
                  + "\n" + json.dumps(cache))
        want = airuleset._hour_bucket_of_ts("2026-07-25T17:00:00+00:00")
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=stdout, stderr="")):
            got = airuleset._fleet_remote_row(self.REMOTE, want)
        self.assertIn("error", got)
        self.assertTrue(got.get("stale"))
        self.assertNotIn("weekly_pct", got)


class TestWatchdogFleetFetch(unittest.TestCase):
    def test_one_row_per_host_a_bad_host_never_drops_the_rest(self):
        hosts = [
            {"name": "dev2", "host": "5.6.7.8", "user": "newlevel", "repo_path": "~"},
            {"name": "gatekeeper", "host": "1.2.3.4", "user": "gatekeeper", "repo_path": "~"},
        ]
        want = airuleset._hour_bucket_of_ts("2026-07-25T17:00:00+00:00")

        def fake_run(cmd, **kwargs):
            if "5.6.7.8" in " ".join(cmd):
                return m.Mock(returncode=0,
                             stdout=json.dumps({"ts": "2026-07-25T17:00:00+00:00",
                                               "usd": 1.0, "msgs": 1, "avg_ctx": 100}) + "\n",
                             stderr="")
            return m.Mock(returncode=255, stdout="", stderr="Connection refused")
        with m.patch("subprocess.run", side_effect=fake_run):
            got = airuleset._watchdog_fleet_fetch(hosts, want)
        self.assertEqual(got["dev2"]["usd"], 1.0)
        self.assertIn("error", got["gatekeeper"])

    def test_defaults_to_remote_hosts(self):
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=255, stdout="", stderr="down")):
            got = airuleset._watchdog_fleet_fetch()
        # #537: the default resolves to the LIVE deploy targets — pending
        # (not-yet-live rename) accounts are filtered out of the fleet-burn
        # ssh path (fail2ban safety), so it is _deployable_hosts(), not the raw
        # REMOTE_HOSTS.
        self.assertEqual(set(got.keys()),
                         {h["name"] for h in airuleset._deployable_hosts()})
        # and no pending account leaked into the fetch
        pending = {h["name"] for h in airuleset.REMOTE_HOSTS if h.get("pending")}
        self.assertEqual(got.keys() & pending, set())

    def test_want_hour_bucket_defaults_to_current_utc_hour_when_not_given(self):
        # exercise the "no want_hour_bucket given" default path directly:
        # a row stamped at exactly "now" must round-trip as fresh, proving
        # the default is a real, current UTC hour bucket (not e.g. always 0).
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        row = {"ts": now_iso, "usd": 1.0, "msgs": 1, "avg_ctx": 1}
        with m.patch("subprocess.run",
                    return_value=m.Mock(returncode=0, stdout=json.dumps(row) + "\n", stderr="")):
            got = airuleset._watchdog_fleet_fetch(
                [{"name": "dev2", "host": "x", "user": "y"}])
        self.assertNotIn("error", got["dev2"])


if __name__ == "__main__":
    unittest.main()
