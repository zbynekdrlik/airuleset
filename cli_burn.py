"""How the controller collects every account's hourly spend row over ssh, for
watchdog job 16 (`watchdog.burn_jobs.fleet_burn_job`), and the ssh prefix every
such read uses (`scripts/hook_blocks.py` too).

A LEAF: stdlib at module level, no top-level `import airuleset` (airuleset.py
runs as `__main__`, a back-import would re-enter this file half loaded). What it
needs from there and from `cli_remote` it imports inside the functions.
"""
import json
import os


def _remote_ssh_prefix(remote):
    """The identity/sshpass selection shared by every remote collection.

    ONE place, so a second collector reuses the sanctioned ssh shape
    byte-for-byte instead of inventing a parallel one
    — `hooks/block-subdev-ssh-misuse.sh` guards exactly this.

    #342: the same per-connection retry-cap hardening a sibling ticket
    already added to `_deploy_to_all_remotes` and
    `provision_subdev_soniox_key()` — BatchMode=yes on the identity branch
    so a failed pubkey attempt against an unprovisioned/misconfigured
    account fails IMMEDIATELY instead of falling through to an interactive
    password/keyboard-interactive retry, and NumberOfPasswordPrompts=1 on
    the sshpass branch so a wrong/unprovisioned password is tried ONCE
    instead of openssh's own default of 3 (sshpass happily re-supplies the
    same password on every re-prompt). Deliberately NOT porting that
    sibling ticket's cross-account "never re-probe a known-bad host this
    run" tracking set here — job 16's fleet fetch (via `_fleet_remote_cmd`
    below) already gates each host to at most one attempt per UTC hour —
    regardless of whether that attempt succeeds or fails, since `fleet_burn_job` claims the hour unconditionally
    once its `fetch()` returns — spreading any retries comfortably inside a
    typical fail2ban findtime window without new state."""
    # #680: route the inline StrictHostKeyChecking=no through the #669 pin helper
    # (the ONE source): a raw-public-IP target with a committed host_keys pin
    # (spinbike-vps) is verified STRICTLY, every tailscale/subdev host keeps =no;
    # spliced BEFORE BatchMode/NumberOfPasswordPrompts (#669 first-value-wins).
    # Deferred imports keep cli_burn's no-top-level-airuleset leaf invariant.
    # #1236: the identity-less branch reads the password FILE (`sshpass -f`,
    # cli_ssh_password), which raises loudly when the file is unusable.
    import cli_ssh_password
    from cli_remote import host_key_check_opts
    hostkey_opts = host_key_check_opts(remote)
    identity = remote.get("identity")
    if identity:
        return (["ssh", "-i", os.path.expanduser(identity)]
                + hostkey_opts
                + ["-o", "BatchMode=yes",
                   f"{remote['user']}@{remote['host']}"])
    return (cli_ssh_password.sshpass_argv() + ["ssh"]
            + hostkey_opts
            + ["-o", "NumberOfPasswordPrompts=1",
               f"{remote['user']}@{remote['host']}"])


# --------------------------------------------------------------------------- #
# #55 follow-up — fleet-wide hourly collection for the watchdog's job 16
# (fleet_burn_job). It TAILS the box's own job-13 output
# (`~/.claude/burn-history/snapshots.jsonl`, already written locally every
# hour by every managed box) — cheap, no remote transcript scanning. The ssh
# shape is `_remote_ssh_prefix` above — never invent a new one
# (hooks/block-subdev-ssh-misuse.sh guards this).
#
# #286 follow-up (2026-08-09) — the SAME ssh round-trip ALSO tails the
# remote's own `~/.claude/airuleset-usage-cache.json` (a marker line, never
# a second connection — #269's own design comment rejected a separate
# second ssh call for exactly the doubled-cost reason), so the merged row
# carries a real weekly %/reset for EVERY reachable account, not just the
# reporting box's own.
# --------------------------------------------------------------------------- #

# Separates the snapshot-tail output from the usage-cache output in ONE
# combined stdout — chosen to be something no real JSON line or shell
# output would ever legitimately contain.
_FLEET_CACHE_MARKER = "===AIRULESET-FLEET-CACHE==="


def _fleet_remote_cmd(remote):
    """Pure ssh-command builder — split out for unit-testability. One ssh call: the snapshot tail (asserted
    verbatim by TestFleetRemoteCmd), the marker, a best-effort cat of the
    remote's usage cache (`2>/dev/null || true` — a missing cache must never
    fail the WHOLE call), then the #1451 disk-guard exhausted record.

    #342: this used to duplicate `_remote_ssh_prefix()`'s identity/sshpass
    branching inline, so a hardening of that function would silently NOT
    reach job 16's fleet fetch. The combined remote_cmd is the one argument
    after the shared prefix."""
    from watchdog import disk_guard_exhausted as _dge
    remote_cmd = (
        "tail -n 1 ~/.claude/burn-history/snapshots.jsonl; "
        "echo '" + _FLEET_CACHE_MARKER + "'; "
        "cat ~/.claude/airuleset-usage-cache.json 2>/dev/null || true; " + _dge.REMOTE_CMD
    )
    return _remote_ssh_prefix(remote) + [remote_cmd]


def _hour_bucket_of_ts(ts_str):
    """Epoch-hour bucket (`int(epoch_seconds // 3600)`) of an ISO-8601
    timestamp STRING, converted to UTC first — comparing raw hour-of-day
    digits (or the raw string) across differing UTC offsets is exactly the
    #60 bug (gk writes `+00:00`, dev1 `+02:00` — the SAME instant renders
    with different hour digits in each). None when `ts_str` is missing,
    None, or unparsable — the caller (`_fleet_remote_row`) treats that as
    "can't verify freshness" and errors rather than trusting it.

    Thin wrapper — the canonical implementation is `burn.hour_bucket_of_ts`
    (#63: shared with `watchdog.fleet_burn_job`'s own local-row freshness
    check, so the convention can never drift between the two call sites)."""
    import burn as burn_mod
    return burn_mod.hour_bucket_of_ts(ts_str)


def _parse_fleet_cache_section(text):
    """Best-effort parse of the `_FLEET_CACHE_MARKER`-delimited usage-cache
    half of a `_fleet_remote_row` ssh reply — mirrors `hourly_snapshot()`'s
    own degrade-to-None convention for a missing/malformed local cache read
    (never blocks, never crashes, never guesses). `None` on an empty
    section (no marker in stdout at all — every pre-#286 fixture/caller),
    unparsable JSON, or a JSON value that parses but isn't an object (the
    SAME "valid JSON, wrong shape" guard `hourly_snapshot()` already
    applies to its own local cache read)."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        cache = json.loads(text)
    except ValueError:
        return None
    if not isinstance(cache, dict):
        return None
    return cache


def _fleet_remote_row(remote, want_hour_bucket, timeout=15):
    """One remote host's latest hourly burn-snapshot row FOR THE SPECIFIC
    `want_hour_bucket` (an epoch-hour index — see `_hour_bucket_of_ts`), or
    `{"error": ...}` on ANY failure: ssh, timeout, empty file, bad JSON, OR
    a STALE/mismatched-hour row (#60). The remote's tail line existing does
    NOT mean it is fresh for the hour being collected — the remote may not
    have written this hour's row yet (job 16 now waits until HH:05 to give
    the remote's own job 13 time to write it), or the remote's clock/offset
    may differ from ours (`_hour_bucket_of_ts` always converts to UTC
    before comparing — never the raw string/local hour-of-day). A
    stale/mismatched row is returned as `{"error": ..., "stale": True}` so
    `merge_fleet_row` can keep it apart from a hard collection failure —
    this IS the #60 fix:
    silently reusing an old row produced a false fleet trend/total (5/6
    hosts double-counting the same stale sample read as "-39.8%
    (lepšie)"). A single unreachable/stale box must never crash the fleet
    job or the rest of the watchdog sweep. Never raises.

    #286: the ssh reply carries a SECOND section after `_FLEET_CACHE_MARKER`
    — the remote's usage cache, parsed ONLY when the snapshot half is fresh
    (the #60 stale/error contract stays exactly as strict). On a fresh row it
    backfills a missing `account_email` (a pre-#269 row; the snapshot's own
    value wins) and adds `weekly_pct`/`resets_at` via the SAME
    `burn.shared_weekly_window()` selector. Also carries the cache's OWN `ts` (its write time,
    unix epoch) through as `weekly_ts`: a remote box whose watchdog stopped
    refreshing its cache reports an old percent, and only the time shows it."""
    import subprocess
    try:  # #1236: the build too (an unusable password file is this host's error)
        result = subprocess.run(_fleet_remote_cmd(remote), capture_output=True,
                                text=True, timeout=timeout)
    except Exception as e:
        return {"error": "%s: %s" % (type(e).__name__, e)}
    if result.returncode != 0:
        return {"error": (result.stderr or "").strip()[:200] or "ssh failed"}
    from watchdog import disk_guard_exhausted as _dge
    reply, disk = _dge.split_section(result.stdout or "")
    row = _fleet_row_from_reply(reply, want_hour_bucket)
    return dict(row, disk=disk) if disk else row    # #1451: error/stale rows carry it too


def _fleet_row_from_reply(reply, want_hour_bucket):
    """The snapshot + usage-cache half of `_fleet_remote_row` (the #60/#286 rules)."""
    snap_part, _, cache_part = reply.partition(_FLEET_CACHE_MARKER)
    lines = snap_part.strip().splitlines()
    if not lines:
        return {"error": "no snapshot data yet"}
    try:
        row = json.loads(lines[-1])
    except ValueError:
        return {"error": "invalid JSON from remote"}
    if not isinstance(row, dict):
        return {"error": "unexpected JSON shape from remote"}
    row_hour = _hour_bucket_of_ts(row.get("ts"))
    if row_hour != want_hour_bucket:
        return {"error": "no sample for hour %s (latest %s)" % (want_hour_bucket, row.get("ts")),
               "stale": True}
    cache = _parse_fleet_cache_section(cache_part)
    if cache:
        import burn as burn_mod
        row = dict(row)
        if not row.get("account_email"):
            row["account_email"] = cache.get("account_email") or ""
        wk = burn_mod.shared_weekly_window(cache)
        if wk:
            row["weekly_pct"], row["resets_at"] = wk
            row["weekly_ts"] = cache.get("ts")
    return row


def _watchdog_fleet_fetch(hosts=None, want_hour_bucket=None):
    """Real remote collector used by cmd_watchdog's job 16 wiring — one row
    per REMOTE_HOSTS entry, hour-matched against `want_hour_bucket` (#60).
    Defaults to the CURRENT UTC epoch-hour when not given — the plain
    top-level/manual-invocation case; `fleet_burn_job` always passes its own
    `now`-derived bucket explicitly (this repo's convention of threading
    `now` through every job for determinism/testability — see
    `_fleet_remote_row`). Never raises; a single bad or stale host degrades
    to `{"error": ...}` in its own slot rather than dropping the whole
    fleet."""
    # #433 cluster J: REMOTE_HOSTS is a shared deploy registry that stays in
    # airuleset.py; reach it via a deferred import (never a module-top
    # back-import — CLI-mode partial-init crash). #537: `_deployable_hosts()`
    # both resolves the `hosts is None` default (to REMOTE_HOSTS) AND filters
    # out `"pending": True` rename targets — a pending account does NOT exist
    # on the box, so ssh'ing it in this HOURLY fleet-burn (watchdog job 16) is
    # a fail2ban strike (#341/#300/#326), the exact hazard the pending flag
    # exists to prevent. airuleset is already resident here in the one real
    # call context (the watchdog), so no second-execution cost is added.
    import airuleset
    hosts = airuleset._deployable_hosts(hosts)
    if want_hour_bucket is None:
        import datetime
        want_hour_bucket = int(datetime.datetime.now(datetime.timezone.utc).timestamp() // 3600)
    return {h["name"]: _fleet_remote_row(h, want_hour_bucket) for h in hosts}
