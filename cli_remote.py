"""airuleset remote deploy / push / Soniox-provisioning — cluster L-E (#433).

Extracted VERBATIM from airuleset.py (#404 point 3 module split; #433 cluster L,
binding sub-split decision 1 — same verbatim-move + facade-re-export pattern as
the earlier H/I/J/K/L1..L4 CLI leaves). airuleset.py keeps a single
``from cli_remote import (...)`` re-export at the old definition site, so
SUBCOMMANDS wiring, main()'s argparse, cmd_watchdog's fleet fetch, and every
test's ``airuleset.cmd_push(...)`` / ``airuleset._ssh_*`` /
``inspect.getsource(airuleset.cmd_push)`` reference all keep working unchanged.

This region PUSHES to GitHub and DEPLOYS to every managed remote box: the
fail-closed ruff+test gate, the per-remote ssh install (with retry/backoff +
ControlMaster multiplexing), the /home-audit that flags an unregistered stream
account, and the Soniox meeting-analysis key delivery to subdev stream accounts.

Deliberately SELF-CONTAINED: stdlib only at module level (``os``, ``re``,
``shutil``, ``sys``, ``Path``). ``subprocess`` / ``time`` / ``shlex`` /
``tempfile`` are imported LOCALLY inside the functions that use them, verbatim —
the same never-top-level-import-subprocess idiom airuleset.py itself follows.
``REPO_DIR`` is a 1-line dup (identical value; never test-patched — K/L-B
precedent). NO module-level ``import airuleset``: the resident/promoted
couplings are DEFERRED to call time in exactly 5 functions —
``_soniox_key_line`` (airuleset.read_file_safe), ``provision_subdev_soniox_key``
(airuleset.REMOTE_HOSTS + airuleset.AUTHORITY_BY_USER), ``_shared_remote_host_ips``
+ ``unregistered_home_accounts`` (airuleset.REMOTE_HOSTS), and ``cmd_push``
(airuleset.cmd_install + airuleset.REMOTE_HOSTS). REMOTE_HOSTS/AUTHORITY_BY_USER
are read via the ``airuleset`` facade (NOT ``cli_fleet`` directly) precisely so
the many ``patch.object(airuleset, "REMOTE_HOSTS"/"AUTHORITY_BY_USER", ...)``
tests stay live (the L2 no-op-mock lesson). In CLI ``__main__`` mode a deferred
``import airuleset`` triggers a second, bounded import of airuleset as module
``airuleset`` (the documented J/cli_burn cost); in tests it is a sys.modules
cache hit.
"""

import contextlib
import os
import re
import shutil
import sys
from pathlib import Path

import cli_ssh_password  # #1236: the sshpass password FILE (stdlib-only leaf)

REPO_DIR = Path(__file__).resolve().parent


# #630: the push-GATE section (the #548 TMPDIR-litter guard + the #629 mid-run
# tracked-tree-mutation detector) moved VERBATIM to the self-contained leaf
# cli_push_gate.py; re-exported here at the old definition site so cmd_push's
# bare-name calls AND the tests that go through cli_remote._X keep resolving
# unchanged (same verbatim-move + facade-re-export pattern as the #433
# L-cluster CLI leaves). The section is a pure stdlib-only leaf — no airuleset
# coupling — so nothing else in cmd_push's flow changed.
from cli_push_gate import (  # noqa: E402, F401
    PUSH_TMPDIR_LITTER_CAP as PUSH_TMPDIR_LITTER_CAP,
    _effective_push_tmpdir_cap as _effective_push_tmpdir_cap,
    _check_push_tmpdir_litter as _check_push_tmpdir_litter,
    TREE_MOVED_CHANGED_FILES_SHOWN as TREE_MOVED_CHANGED_FILES_SHOWN,
    _tracked_tree_fingerprint as _tracked_tree_fingerprint,
    _diff_tracked_tree_fingerprints as _diff_tracked_tree_fingerprints,
    _fp_unavailable_reason as _fp_unavailable_reason,
    _render_tree_moved_report as _render_tree_moved_report,
    _classify_push_gate_outcome as _classify_push_gate_outcome,
)


# Per-remote SSH deploy timeout (#263): `cmd_install()` now includes best-
# effort network-heavy provisioning that can legitimately take well over the
# old 60s bound on a first-time run — the sum of the INNER timeouts a single
# install can burn through: check_runtime_deps()'s `apt-get install` (300s
# PER missing package), ensure_claude_cli_installed()'s curl-install (180s),
# and ensure_playwright_browsers()'s npx install (300s) — up to ~780s of
# best-effort network work alone before any of the ordinary install steps.
# An adversarial review of the first version of this fix caught it set at
# 300s, LESS than that inner sum: on the exact scenario #263 exists for (a
# fresh subdev account missing both claude and the Playwright cache), the
# outer ssh call would hit ITS OWN bound first, sshd would SIGHUP the
# remote's still-running `python3 airuleset.py install` mid-run, and every
# step after the point it was killed (managed plugins, file-drop, the
# api-watchdog timer) would simply never execute on that remote — silently,
# since the timeout branch below reports it as a plain timeout, not as
# "install ran partway and was killed". A remote whose ssh call genuinely
# can't complete inside this window still gets caught below
# (subprocess.TimeoutExpired), never crashes the whole push loop.
#
# Re-sized (adversarial review, plugin-marketplace fix, 2026-08-06):
# ensure_marketplace_registered() adds up to TWO more 150s calls on a fresh
# account (caveman's marketplace + the shared, market_ok-cached
# claude-plugins-official one covering both superpowers and playwright's
# own installs). Worst-case inner sum in sequence: apt-get(300) + claude
# CLI curl(180) + caveman marketplace-add(150) + caveman install(120) +
# managed-plugins marketplace-add(150) + superpowers install(180) +
# playwright install(180) + npx playwright browsers(300) = 1560s. 1800s
# gives real headroom over that (see
# tests/test_dev_env_provisioning.py::TestPushRemoteDeployTimeoutAndStderr
# for the exact sum this must stay above).
REMOTE_DEPLOY_TIMEOUT_S = 1800


# --- #275: deliver the meeting-analysis Soniox key to every subdev stream
# account, sourced from dev1's own local voiceagent checkout ------------------
# #870 F3: on the controller box, source from ~/.secrets/soniox.env first;
# fall back to the dev1-era voiceagent checkout path for backward compat.
# Note: this resolves at import time (is_file check). On dev1 the controller
# path does not exist, so the legacy path is used — zero runtime change
# pre-cutover. Creating ~/.secrets/soniox.env on dev1 would switch the source
# before the cutover flag flips; this is accepted (file existence = the
# de-facto second flag for soniox, documented here per Fable review).
_SONIOX_CONTROLLER_PATH = Path.home() / ".secrets" / "soniox.env"
_SONIOX_LEGACY_PATH = Path.home() / "devel" / "voiceagent" / ".env"
SONIOX_KEY_SOURCE = (
    _SONIOX_CONTROLLER_PATH if _SONIOX_CONTROLLER_PATH.is_file()
    else _SONIOX_LEGACY_PATH
)

# #659/#669: the headless CLAUDE_CODE_OAUTH_TOKEN delivery leg that once lived
# here was REMOVED per the owner ruling (#659 ROZHODNUTÉ, 2026-08-24): login/
# auth ON a target is the PROJECT claudy's responsibility, airuleset NEVER
# touches auth (#537 machine-identity boundary). spinbike's claude is already
# logged in via project dev1-claudy. What remains of owner_vps provisioning is
# the native claude install (ensure_claude_native_userspace) + NOPASSWD sudo
# (provision_owner_sudo) -- neither touches auth.


def _soniox_key_line(source: Path = None):
    """Extract ONLY the `SONIOX_API_KEY=...` line out of dev1's voiceagent
    `.env` -- that file carries MANY other unrelated secrets (Discord
    tokens, etc.), so the whole file is never read out, only this one line
    ever leaves this process. Returns None when the source is missing or
    carries no such key -- never raises, so a caller can treat "not found"
    uniformly regardless of the reason."""
    src = source if source is not None else SONIOX_KEY_SOURCE
    if not src.is_file():
        return None
    import airuleset  # #433 L-E: read_file_safe stays resident in airuleset.py
    for line in airuleset.read_file_safe(src).splitlines():
        line = line.rstrip("\r\n")
        if line.startswith("SONIOX_API_KEY="):
            return line
    return None


def _deployable_hosts(hosts=None):
    """`REMOTE_HOSTS` entries that are LIVE ssh/deploy targets — i.e. NOT
    flagged `"pending": True` (#537) and NOT flagged `"paused": "<why>"`
    (#851). A pending entry names a base-stream rename target whose LIVE
    unix rename has not landed yet, so the account does NOT exist on the box
    (all three #537 renames — montalu1/simap1/david1 — are now live, so no
    host is currently pending; the flag stays for any FUTURE rename). A
    paused entry (e.g. simap1@subdev, #851) names an account the owner has
    deliberately frozen — a customer/access dispute — that must NEVER be
    auto-contacted (no deploy, no re-heal, no ssh of any kind) until the
    owner deletes the flag; resume is that one-line deletion, never a
    per-run `--skip` invocation option. EVERY ssh path that iterates
    REMOTE_HOSTS — `_deploy_to_all_remotes()`, `provision_subdev_soniox_key()`,
    the hourly fleet-burn collector (`_watchdog_fleet_fetch`, watchdog job
    16), `cmd_burn --host` — filters here (`webterm_inventory()` via `cli_fleet.
    unreachable_accounts`, #1341), so a pending OR paused target is NEVER contacted:
    a password/pubkey attempt against a non-existent (pending) or
    deliberately-off-limits (paused) account is exactly the fail2ban/
    unwanted-heal risk both flags exist to prevent (an identity-less host
    uses the shared default-key sshpass path). The live-op rename ticket
    removes the `"pending"` flag (and the old entry) once each account is
    created + verified; the owner removes the `"paused"` flag when the
    stream resumes.

    Reads `airuleset.REMOTE_HOSTS` (the facade re-export) so a
    `patch.object(airuleset, "REMOTE_HOSTS", ...)` in a test is honoured (the
    L-E rule); `hosts` defaults to it, a caller with its own list passes it."""
    import airuleset  # #433 L-E: REMOTE_HOSTS in cli_fleet, read via facade
    import cli_fleet  # #851: is_paused -- deferred, module-level import banned (L-E)
    import platform
    src = hosts if hosts is not None else airuleset.REMOTE_HOSTS
    # #870 F3: exclude the box's OWN entry (name == nodename) — post-cutover
    # dev1 sits in the fleet table, and a dev1-run fleet consumer (job 16 burn
    # collector, context-baseline/mdreview/key-rotation --fleet) must never
    # ssh dev1->dev1 with the controller-only push identity.
    me = platform.node()
    return [h for h in src
            if not cli_fleet.is_unreachable(h) and h.get("name") != me]


def provision_subdev_soniox_key(hosts=None, run=None, source: Path = None,
                                 skip_names=None, control_opts=None):
    """Deliver `~/.soniox.env` (the meeting-analysis skill's canonical,
    UN-guarded Soniox key path -- see skills/meeting-analysis/SKILL.md and
    hooks/block-vault-store-read.sh) to every subdev stream account (#275)
    PLUS any host explicitly flagged `"soniox": True` -- a managed NON-subdev
    box that still runs meeting-analysis, e.g. newlevel@dev2 (#451).

    `control_opts` (#358): the SAME `_ssh_multiplex_opts()` list
    `_deploy_to_all_remotes()`'s deploy loop built for this run, so an account
    contacted here for a SECOND time (already dialed once by the deploy
    loop above) reuses that account's already-authenticated ssh master
    connection instead of paying for a fresh TCP+SSH handshake. Defaults
    to `[]` -- a caller with no multiplexing set up (or a direct test
    call) gets plain, unmultiplexed ssh, byte-identical to before this
    parameter existed.

    The value is piped to each remote via `input=` on the ssh subprocess
    call -- never embedded in argv, never printed by this process -- and
    the source read is scoped to the ONE matching line (`_soniox_key_line`),
    never the whole voiceagent `.env`. Targets are filtered FIRST -- a
    subdev stream account (its `user` in `AUTHORITY_BY_USER`) OR a host
    explicitly flagged `"soniox": True` (#451) -- before the source is ever
    read, so a host list with no such target in it (e.g. gatekeeper-only)
    never touches the filesystem at all.

    A missing source on this box is a LOUD stderr failure -- every subdev
    target is reported failed, exactly like a real per-host delivery
    failure -- never a silent skip (the gatekeeper Discord `.env` lesson:
    a silent provisioning gap is a dead feature). Returns the list of
    `(remote_name, reason)` failures, mirroring `cmd_push()`'s own
    `failed` accumulator shape.

    `skip_names` (#341): a set of `remote["name"]` values ALREADY known to
    have failed ssh auth this run (`_deploy_to_all_remotes()` passes its
    own `auth_failed` set here) -- each is skipped with a loud stderr line
    and a `failed` entry, never given a fresh ssh connection. A second
    connection attempt against an account the deploy loop already proved is
    unprovisioned/unreachable is exactly what compounded the fail2ban risk
    this parameter exists to remove; it never touches an account that has
    not already, independently, failed auth THIS run."""
    import subprocess
    run = run or subprocess.run
    control_opts = list(control_opts or [])
    import airuleset  # #433 L-E: REMOTE_HOSTS/AUTHORITY_BY_USER promoted to cli_fleet, read via facade
    # #537: filter pending (not-yet-live rename) targets out FIRST — a pending
    # rename target IS in AUTHORITY_BY_USER, so it would otherwise pass the
    # stream-account filter and get an ssh (fail2ban strike against a
    # non-existent account). (All three #537 renames — montalu1/simap1/david1 —
    # are now live, so no host is pending today; the filter stays for a future
    # rename.)
    # #867: a webterm OBSERVER (in AUTHORITY_BY_USER only for the classify-all gate)
    # runs no meeting-analysis, so it must NOT receive the Soniox key — a needless
    # credential footprint. An explicit `soniox: True` host flag still forces it.
    targets = [h for h in _deployable_hosts(hosts)
               if (h.get("user") in airuleset.AUTHORITY_BY_USER
                   and not airuleset.is_webterm_observer(h.get("user")))
               or h.get("soniox")]
    if not targets:
        return []

    failed = []
    skip = set(skip_names or ())
    if skip:
        deliverable = []
        for h in targets:
            if h["name"] in skip:
                print("  ⚠ soniox key delivery to %s SKIPPED — its deploy "
                      "leg already failed auth this run (see the FAILED "
                      "line above); not opening a second ssh connection "
                      "against a known-unprovisioned/unreachable account."
                      % h["name"], file=sys.stderr)
                failed.append((h["name"], "skipped-known-auth-failure"))
            else:
                deliverable.append(h)
        targets = deliverable
        if not targets:
            return failed

    line = _soniox_key_line(source)
    if line is None:
        src = source if source is not None else SONIOX_KEY_SOURCE
        print("  ⚠ SONIOX KEY SOURCE MISSING (%s) — skipping ~/.soniox.env "
              "delivery to %d subdev stream account(s). Run `airuleset.py "
              "push` from dev1 (the maintainer box) instead."
              % (src, len(targets)), file=sys.stderr)
        return failed + [(h["name"], "soniox-key-source-missing")
                          for h in targets]

    failed.extend(_deliver_secret_to_hosts(
        targets, line,
        "umask 077; cat > ~/.soniox.env && chmod 600 ~/.soniox.env",
        "soniox key", run, control_opts=control_opts))
    return failed


def provision_model_backend_markers(hosts=None, run=None, skip_names=None,
                                    control_opts=None, registry_path=None,
                                    master_key_source=None):
    """#1062 L2: ship the per-box model-backend marker + the gateway master key
    to every deployable target named in the controller-side registry
    (~/.claude/airuleset-model-backends.json). A TRUE no-op when the registry is
    empty (the common push touches nothing — the source is never read). For each
    registered target: the SAME gateway master key (0600 → ~/.secrets/
    model-gateway.key) then that target's OWN marker (0600 → ~/.claude/
    airuleset-model-backend.json). LOUD on a missing master key (every target
    reported failed) — never a silent skip (the gk Discord `.env` lesson).

    The master key is an OWNER SECRET, so its delivery REQUIRES a pinned ssh
    identity (`require_identity=True`) — a registered box without one is refused,
    never flipped over the fleet-shared password; its marker leg is then skipped
    too (no keyless half-flip). `skip_names` (the deploy loop's `auth_failed`),
    `control_opts` (connection reuse) mirror provision_subdev_soniox_key.
    Returns [(name, reason)] failures.

    Removal for a target dropped from the registry is done by
    `remove_model_backend_markers` (invoked by `model-backend clear`), never by
    this shipper (which only ever ADDS to registered targets)."""
    import subprocess
    run = run or subprocess.run
    control_opts = list(control_opts or [])
    import cli_model_backend as mbk
    reg = mbk.load_registry(path=registry_path)
    if not reg:
        return []  # no box flipped → true no-op (never reads ~/.secrets)
    members = [h for h in _deployable_hosts(hosts) if h["name"] in reg]
    if not members:
        return []

    members, failed = mbk.drop_unreachable_targets(members, reg)  # #1358
    skip = set(skip_names or ())
    deliverable = []
    for h in members:
        if h["name"] in skip:
            print("  ⚠ model-backend delivery to %s SKIPPED — its deploy leg "
                  "already failed auth this run (see the FAILED line above); "
                  "not opening a second ssh connection against a known-"
                  "unprovisioned/unreachable account." % h["name"],
                  file=sys.stderr)
            failed.append((h["name"], "skipped-known-auth-failure"))
        else:
            deliverable.append(h)
    if not deliverable:
        return failed

    key = mbk.read_gateway_master_key(source=master_key_source)
    if not key:
        src = master_key_source or "~/.secrets/model-gateway.master"
        print("  ⚠ MODEL-GATEWAY MASTER KEY MISSING (%s) — cannot flip %d "
              "box(es) onto the gateway. Run the L1 gateway install on the "
              "controller first (`airuleset.py install` after "
              "`model-gateway set …`)." % (src, len(deliverable)),
              file=sys.stderr)
        return failed + [(h["name"], "model-gateway-master-key-missing")
                         for h in deliverable]

    # 1. the master key (owner secret → pinned identity required) to every target.
    failed.extend(_deliver_secret_to_hosts(
        deliverable, key,
        "umask 077; mkdir -p ~/.secrets; cat > ~/.secrets/model-gateway.key "
        "&& chmod 600 ~/.secrets/model-gateway.key",
        "model-gateway key", run, control_opts=control_opts,
        require_identity=True))

    # 2. each target's OWN marker — only onto a box whose key leg SUCCEEDED
    #    (never a keyless half-flip).
    key_failed = {name for name, _reason in failed}
    for h in deliverable:
        if h["name"] in key_failed:
            continue
        try:
            marker_value = mbk.marker_json(reg[h["name"]])
        except mbk.ModelBackendError as e:
            print("  ⚠ model-backend: registry entry for %s is malformed (%s) "
                  "— skipping its marker." % (h["name"], e), file=sys.stderr)
            failed.append((h["name"], "registry-entry-malformed"))
            continue
        marker_fails = _deliver_secret_to_hosts(
            [h], marker_value,
            "umask 077; mkdir -p ~/.claude; cat > "
            "~/.claude/airuleset-model-backend.json && chmod 600 "
            "~/.claude/airuleset-model-backend.json",
            "model-backend marker", run, control_opts=control_opts,
            require_identity=True)
        failed.extend(marker_fails)
        if marker_fails:
            continue
        # #1062 L2 review B-MAJOR1 (one-push flip): the per-host `install` in the
        # deploy loop ran BEFORE this delivery, so without this the box would
        # pick up the new marker + launcher only on the NEXT push. Re-run install
        # on the just-flipped target NOW (#1060 L3a: install re-renders the
        # ~/.bashrc impl-window block + the claude-impl launcher; settings.json
        # is NOT changed by the marker anymore — the main window stays OAuth/Fable)
        # so ONE push readies it; the impl window then appears at the next session
        # (re)start. BEST-EFFORT: an install-flip failure is a WARN, never a
        # delivery `failed` entry — the marker IS delivered, so a slow/failed
        # re-run just defers to the box's next install (the SAFE direction). Long
        # timeout: a full install is far slower than a secret write.
        repo_path = h.get("repo_path", "~/devel/airuleset")
        flip_fails = _deliver_secret_to_hosts(
            [h], "",
            "cd %s && python3 airuleset.py install" % repo_path,
            "model-backend install-flip", run, control_opts=control_opts,
            require_identity=True, timeout=600)
        for name, reason in flip_fails:
            print("  ⚠ model-backend: install-flip on %s did not complete (%s) "
                  "— the marker is delivered; the box flips on its next install."
                  % (name, reason), file=sys.stderr)
    # #1060 L3a addendum: after delivery, report (read-only) any live claude
    # session on each target that predates this flip — it keeps its OLD
    # backend/model until restarted (never killed here).
    report_live_claude_processes(deliverable, run=run, control_opts=control_opts)
    return failed


def remove_model_backend_markers(targets, run=None, control_opts=None):
    """#1062 L2 (kept for #1060 L3a): ship an idempotent removal (`rm -f` the
    marker + the key + any STALE apiKeyHelper script from the old L2) to each
    host entry in `targets` — the on-target half of `model-backend clear`
    ("clear removes both"). #1060 L3a: the marker no longer WRITES settings.json,
    but a box flipped under the old L2 still carries the L2-era ANTHROPIC_* env +
    managed apiKeyHelper there — those are self-healed on the box's NEXT install
    (apply_managed_settings_defaults pops them UNCONDITIONALLY); the impl launcher
    + statusline just stop consuming a now-absent marker at the next session
    start. The stale `airuleset-model-gateway-apikey.sh` `rm` cleans up the L2
    helper SCRIPT file itself (a no-op on a never-flipped box). Returns
    [(name, reason)]
    failures. `rm -f` ignores the piped stdin and is a no-op on a never-markered
    box. After the removal, reports (read-only) any live claude session that
    predates the clear — it keeps its OLD credential until restarted (the
    incident this addendum exists for). `require_identity=True`: never ride an
    owner-secret box over the shared password."""
    import subprocess
    run = run or subprocess.run
    if not targets:
        return []
    control_opts = list(control_opts or [])
    fails = _deliver_secret_to_hosts(
        targets, "",
        "rm -f ~/.claude/airuleset-model-backend.json "
        "~/.secrets/model-gateway.key ~/.claude/airuleset-model-gateway-apikey.sh",
        "model-backend removal", run, control_opts=control_opts,
        require_identity=True)
    # #1060 L3a addendum: LOUD read-only report of live claude sessions that keep
    # the old backend until restarted (incident: a clear removed the key under a
    # running `--model` session, which then 400'd every turn). Never kills.
    report_live_claude_processes(targets, run=run, control_opts=control_opts)
    return fails


# FORWARD-TRIGGER (#659 review): the Pattern-B secret-delivery surface
# (_deliver_secret_to_hosts + the two provision_* callers + their source-read
# helpers) is cohesive with this module's deploy loop and stays here for now
# (the size_ratchet, not the ~1000-line nudge, is the real cap; #545). If a
# THIRD secret-delivery caller ever lands, extract this whole surface into a
# `cli_secret_delivery.py` leaf (facade re-export from airuleset.py) FIRST.
def _ssh_prefix(remote, require_identity):
    """The ssh/sshpass argv PREFIX (up to but NOT including `user@host` + the
    remote command) for `remote`, or `(None, reason)` when an owner-secret
    target lacks a pinned identity. Extracted (#1060 L3a) so the secret-delivery
    loop AND the read-only live-process report (report_live_claude_processes)
    build the ssh invocation identically — the #669 host-key pin, the #341
    BatchMode / one-password-prompt hardening. Behaviour is byte-identical to the
    former inline builder in _deliver_secret_to_hosts. #1236: the identity-less
    branch is `sshpass -f <password file>` and RAISES SshPasswordFileError when
    that file is unusable (cli_ssh_password)."""
    identity = remote.get("identity")
    # #669: pin the host key on a raw-public-IP owner_vps target; every other
    # host keeps its unchanged StrictHostKeyChecking=no posture.
    hostkey_opts = host_key_check_opts(remote)
    if identity:
        # #341: BatchMode=yes -- a failed pubkey attempt (an unprovisioned/
        # misconfigured account) must fail IMMEDIATELY rather than falling
        # through to an interactive password/keyboard-interactive attempt,
        # which is what turned a single "Permission denied" connection into
        # several distinct auth-failure log lines against subdev.
        return (["ssh", "-i", os.path.expanduser(identity), *hostkey_opts,
                 "-o", "BatchMode=yes"], None)
    if require_identity:
        # #659: never ride an owner-secret box over the fleet-shared password.
        return (None, "refused-no-identity")
    # #341: NumberOfPasswordPrompts=1 -- caps a wrong/unprovisioned password
    # attempt to ONE try (openssh's own default is 3, and sshpass happily
    # re-supplies the same password for every re-prompt), so a single sshpass
    # call can burn at most one fail2ban-countable strike instead of up to three.
    return ([*cli_ssh_password.sshpass_argv(), "ssh", *hostkey_opts,
             "-o", "NumberOfPasswordPrompts=1"], None)


# #1224: a scoped session's argv[0] is the resolved path (systemd-run --scope)
LIVE_CLAUDE_PGREP = "pgrep -u $(id -u) -af '(^|/)claude '"


def report_live_claude_processes(targets, run=None, control_opts=None,
                                 require_identity=True):
    """#1060 L3a (supervisor addendum): after a `model-backend set`/`clear`
    delivery, REPORT (READ-ONLY, never kill, never keystroke) the live `claude`
    processes on each target that were started BEFORE this change — they keep
    their old backend/model + credential until restarted. Incident (2026-09-18):
    a `clear miva1@subdev` removed the gateway key underneath a running
    `claude --model pilot-main` session, which then failed EVERY turn with
    `API Error: 400 No connected db` (a non-refreshable credential) until the
    owner restarted it. Best-effort: a target we cannot reach / cannot check is
    silent; a box without a pinned identity is skipped (never ridden over the
    shared password for a read either). Returns [(name, count)] for tests."""
    import subprocess
    run = run or subprocess.run
    control_opts = list(control_opts or [])
    results = []
    for remote in targets or []:
        ssh_prefix, _reason = _ssh_prefix(remote, require_identity)
        if ssh_prefix is None:
            continue
        argv = ssh_prefix + control_opts + [
            f"{remote['user']}@{remote['host']}",
            LIVE_CLAUDE_PGREP]
        try:
            r = run(argv, input="", capture_output=True, text=True, timeout=20)
        except Exception:
            continue  # unreachable / timeout — can't determine, stay quiet
        lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
        if lines:
            print("  model-backend: %s has %d live claude process(es) started "
                  "before this change — they keep their old backend/model until "
                  "restarted:" % (remote["name"], len(lines)))
            for ln in lines:
                print("    %s" % ln)
        results.append((remote["name"], len(lines)))
    return results


def _deliver_secret_to_hosts(targets, value, remote_write_cmd, noun, run,
                             control_opts=None, require_identity=False,
                             timeout=20):
    """Shared per-host secret DELIVERY loop (#659 extraction) -- callers: the
    Soniox key + cli_project_gh_token.deliver (#1190), a generic,
    reviewed facility kept for any future owner-secret delivery. (The #659
    headless-token caller was removed in #669 per the owner auth-boundary
    ruling.) Delivers `value` to each already-filtered host in `targets` by
    running `remote_write_cmd` there, with the VALUE piped via ssh stdin --
    NEVER in argv, NEVER printed by this process. Carries the #341 ssh-prefix
    hardening (BatchMode / one password prompt), the #358 bounded,
    transient-only retry + backoff, and the #669 per-target host-key pin.
    `noun` names the payload in log lines. Returns the list of `(name, reason)`
    delivery failures.

    `require_identity` (a general owner-secret safety option, #659 review): a
    target WITHOUT an `identity` is REFUSED with a `failed` entry -- an owner
    secret must never ride the fleet-shared subdev password. Soniox passes False
    (an identity-less host authenticates via the shared default key)."""
    import time
    control_opts = list(control_opts or [])
    failed = []
    for remote in targets:
        ssh_prefix, prefix_reason = _ssh_prefix(remote, require_identity)
        if ssh_prefix is None:
            # #659: never ship an owner secret over the fleet-shared password.
            print("  ⚠ %s delivery to %s REFUSED: an owner secret requires a "
                  "pinned ssh identity, never the fleet-shared password."
                  % (noun, remote["name"]), file=sys.stderr)
            failed.append((remote["name"], prefix_reason))
            continue
        argv = ssh_prefix + control_opts + [
            f"{remote['user']}@{remote['host']}", remote_write_cmd]
        # #358: only a genuine ssh connection-establishment failure (never an
        # ordinary write failure) is retried, up to SSH_RETRY_MAX_ATTEMPTS with
        # the env-tunable backoff -- the exact hole the deploy loop's own retry
        # closes, one function over.
        r = None
        exc = None
        for attempt in range(1, SSH_RETRY_MAX_ATTEMPTS + 1):
            exc = None
            try:
                r = run(argv, input=value + "\n", capture_output=True,
                        text=True, timeout=timeout)
            except Exception as e:
                exc = e
                break
            if r.returncode == 0:
                break
            if (attempt >= SSH_RETRY_MAX_ATTEMPTS
                    or not _is_ssh_transient_failure(r.returncode, r.stderr)):
                break
            backoff = _ssh_retry_backoff_s()
            print(f"  transient ssh failure delivering {noun} to "
                  f"{remote['name']} (attempt {attempt}/"
                  f"{SSH_RETRY_MAX_ATTEMPTS}) — retrying in {backoff}s: "
                  f"{r.stderr.strip()[:200]}")
            time.sleep(backoff)
        if exc is not None:
            # #826 adversarial-review: NEVER str()/repr() the exception here — a
            # subprocess.TimeoutExpired/CalledProcessError embeds the full argv
            # (pre-#1236 the shared password too) in BOTH, and this `failed`
            # entry now flows up into the deploy-phase `DEPLOY FAILED` summary.
            # Report the exception CLASS only — a redacted, non-leaking signal.
            exc_name = type(exc).__name__
            print("  ⚠ %s delivery to %s failed: %s"
                  % (noun, remote["name"], exc_name), file=sys.stderr)
            failed.append((remote["name"], exc_name))
            continue
        if r.returncode != 0:
            print("  ⚠ %s delivery to %s failed (rc=%d): %s"
                  % (noun, remote["name"], r.returncode,
                     (r.stderr or "").strip()[:200]), file=sys.stderr)
            failed.append((remote["name"], "rc=%d" % r.returncode))
        else:
            print("    %s: delivered to %s" % (noun, remote["name"]))
    return failed


# #341 adversarial-review F1 (MAJOR, TRIGGERED): a bare `"Permission denied"
# in stderr` substring check misfires on a REMOTE COMMAND's own stderr —
# `subprocess.run(..., capture_output=True)` on an ssh call captures
# whatever the remote process itself prints too (ssh forwards it), and a
# real `git pull` hitting a root-owned file under `.git`, or an
# `airuleset.py install` traceback, can both legitimately contain that
# literal substring with ssh auth completely intact. ssh's OWN client-side
# auth-exhaustion message is structurally distinct on two properties no
# remote process has any reason to reproduce: it always exits 255, and it
# is always literally prefixed "<user>@<host>: " (openssh's
# `permission_denied()`, unchanged for decades). Requiring BOTH closes the
# false-positive without weakening detection of a genuine auth failure.
_SSH_AUTH_DENIED_RX = re.compile(r"(?m)^\S+@\S+: Permission denied")


def _is_ssh_auth_failure(returncode, stderr):
    """True only for ssh's OWN auth-exhaustion failure, never a remote
    COMMAND's stderr that merely happens to contain the same words."""
    return returncode == 255 and bool(_SSH_AUTH_DENIED_RX.search(stderr or ""))


# --- #358: ssh connection reuse + target-level retry with backoff ----------
# Live incident (2026-08-10, this repo's own gatekeeper/subdev push targets):
# a burst of rapid independent ssh handshakes within one push wave (11 of
# REMOTE_HOSTS' 13 entries share the subdev VPS; provision_subdev_soniox_key
# below re-dials several of the SAME accounts a second time in the same run)
# tripped a connection drop against gk with NO retry at all -- one flaky
# target permanently lost the whole wave's deploy to it.
#
# Root cause REVISED after live diagnostics on gk itself (issue comment
# 5245989172, supervisor session via the dev2 jump host): this is NOT a
# per-source ban (fail2ban's own ban list never contained dev1's address)
# and NOT a targeted fail2ban/MaxStartups window against ONE source -- gk's
# sshd has `MaxStartups 10:30:100` with `PerSourceMaxStartups none`, and an
# ongoing internet-wide bruteforce flood (126k+ failed attempts, 60+
# concurrently in flight at diagnosis time) keeps that GLOBAL unauthenticated-
# connection pool saturated, so sshd RANDOMLY drops legitimate connections
# too (the tailscale path shares the identical pool). The observed
# "recovery after 20-40 min" was the bruteforce wave itself ebbing, not a
# ban expiring. This makes a SHORT in-wave retry the directly-correct fix,
# not merely "worth trying anyway": each retry is a genuinely independent
# roll against the SAME saturated pool, with real per-attempt odds of
# landing while the pool has briefly cleared -- never a hopeless repeat
# against a fixed-duration ban.
#
# Same rc==255 + ssh-client-only-message discriminator shape as
# `_is_ssh_auth_failure` above, on purpose: it is the same false-positive
# class (a REMOTE command's own stderr must never be misread as ssh's OWN
# connection-level failure).
#
# #358 adversarial-review F5 (live-reproduced with a network-free
# ProxyCommand trick against the real /usr/bin/ssh binary): two further
# real client-only shapes were originally MISSED --
# `ssh_dispatch_run_fatal: Connection to <host> port <port>: Broken pipe`
# (a proxy that sends a banner then drops -- `ssh_dispatch_run_fatal:` is
# the same class of internal log tag as the two `*_exchange_identification:`
# prefixes, confirmed via `strings` on the real binary) and a bare
# `Connection reset by <host> port <port>` line (confirmed via `strings`
# to be `sshpkt_vfatal`'s own ECONNRESET message, the same shape as the
# already-covered "closed by" line but for the reset case). Both are now
# covered. Honest residual: `ssh_dispatch_run_fatal:` is not exclusively a
# PRE-auth message -- unlike the two `*_exchange_identification:` prefixes
# (which only ever fire before any remote shell exists), it can in
# principle also fire on a MID-session drop. That is still safe here: the
# retried remote command (`git pull --ff-only && ... install`, or the
# soniox `cat > ~/.soniox.env`) is idempotent, so a retry after a
# mid-session drop just repeats a safe operation, never double-applies one.
_SSH_TRANSIENT_RX = re.compile(
    r"(?m)^(?:kex_exchange_identification|ssh_exchange_identification|"
    r"ssh_dispatch_run_fatal):"
    r"|^Connection (?:closed|reset) by \S+ port \d+\s*$"
)

# Bounded: at most this many total attempts (initial + retries) per target.
# 3 (2 retries) -- "a few attempts", matching the revised diagnosis: since a
# drop is a random per-connection event against a saturated pool (not a
# fixed-duration ban), a second retry has real, undiminished odds of success,
# unlike retrying against an actual ban where every attempt is equally
# futile. Kept as a plain constant, not env-tunable -- only the backoff
# between attempts needs to be (see `_ssh_retry_backoff_s`'s own docstring).
SSH_RETRY_MAX_ATTEMPTS = 3

# ControlPersist window for a target's shared ssh master connection.
#
# #358 adversarial-review F1 (MAJOR, measured against the real
# REMOTE_HOSTS list): 60s was sized as "a few seconds to low tens of
# seconds" between an account's deploy call and its LATER soniox-key call
# -- but those two calls are NOT adjacent. A montalu-family account near
# the top of the deploy loop that is also an early soniox-phase target has
# a real gap of TEN complete `git pull --ff-only && python3 airuleset.py install`
# runs for every OTHER account still queued in the deploy loop -- a
# budget this file's own REMOTE_DEPLOY_TIMEOUT_S sizes at up to 1560s
# EACH for a slow first-time install (apt-get + claude-CLI curl +
# caveman/managed-plugin marketplace installs + Playwright browsers).
# 60s expired long before that gap in the realistic slow-account case,
# making the multiplexing structurally unable to help the account it was
# sized around. 1800s matches REMOTE_DEPLOY_TIMEOUT_S itself -- a natural,
# already-justified ceiling -- and costs nothing extra: the sockets live
# under a 0700 per-run temp dir the `finally` block deletes regardless of
# how long the underlying master process itself takes to notice and exit,
# so a longer window only ever leaves an IDLE, UNREACHABLE master
# process a little longer, never anything a caller can observe.
SSH_CONTROL_PERSIST_S = 1800


def _is_ssh_transient_failure(returncode, stderr):
    """True only for ssh's OWN connection-establishment failure -- a
    MaxStartups-pool-exhaustion drop mid-handshake (a random per-connection
    event, never a per-source ban -- see the #358 root-cause comment above
    this function). Matches a line starting `kex_exchange_identification:` /
    `ssh_exchange_identification:` / `ssh_dispatch_run_fatal:` (openssh's
    own internal log tags -- a remote command's own stderr structurally
    cannot reproduce them) or a bare `Connection closed|reset by <host>
    port <port>` line with nothing else on it. Requiring rc==255 (mirrors
    `_is_ssh_auth_failure`'s own discriminator) excludes an ordinary
    failed remote command (a bad `git pull`, a crashing `install`), which
    never exits via ssh's own 255 connection-failure path.

    NOT claimed: that every matched message can only ever appear BEFORE a
    remote shell exists (`ssh_dispatch_run_fatal:` is a documented
    exception -- see the classifier regex's own comment) -- only that
    every matched message is genuinely ssh-client-internal, never text a
    remote command could produce on its own."""
    return returncode == 255 and bool(_SSH_TRANSIENT_RX.search(stderr or ""))


def _ssh_retry_backoff_s():
    """`AIRULESET_SSH_RETRY_BACKOFF_S` override for the target-level retry
    delay, clamped to [1, 300]. Unclamped, a misconfigured 0/negative
    value would defeat the whole backoff (the same class of gap #172's own
    `AIRULESET_SWEEP_BUDGET_S` fix closed elsewhere in this file), and an
    absurdly large one would block the WHOLE wave behind one flaky target
    for minutes it will never actually need.

    Default 60s, "order of seconds to ~2 min" per the REVISED diagnosis
    (issue comment 5245989172): the drop is a RANDOM per-connection event
    against gk's globally-saturated MaxStartups unauthenticated-connection
    pool (internet-wide bruteforce noise, not a per-source ban), so each
    retry is a genuinely independent roll with real odds of landing once
    the pool has briefly cleared -- unlike retrying against a real ban,
    where a longer wait would be needed and every short retry would be
    equally futile. Combined with SSH_RETRY_MAX_ATTEMPTS=3 (2 retries),
    the worst-case added time for one exhausted target is ~2 backoffs of
    the default (about 2 min) -- still short enough that one flaky target
    never meaningfully delays the whole semi-foreground wave, and a
    genuinely exhausted target is reported loudly with the exact manual
    re-run command instead of silently vanishing from it.

    Stated explicitly for the WHOLE wave, not just one target (#358
    adversarial-review F7): retries do NOT meaningfully worsen the pool
    saturation (spread >=60s apart per target, a tiny fraction of the
    126k+ ambient bruteforce attempts already hitting gk), but the wave's
    own worst-case wall clock is real and grows with REMOTE_HOSTS' size --
    at today's 13 entries, EVERY target hitting a transient failure once
    adds up to `13 * 2 * 60s` = ~26 minutes at the default backoff, or up
    to `13 * 2 * 300s` = ~130 minutes at the `[1, 300]` clamp ceiling if an
    operator raises the override. This is the honest worst case, not the
    expected one -- the revised root cause means most retries either land
    on their first extra attempt or fail fast, not spend their whole
    backoff every time."""
    raw = os.environ.get("AIRULESET_SSH_RETRY_BACKOFF_S", "")
    try:
        val = int(raw)
    except (TypeError, ValueError):
        val = 60
    return max(1, min(300, val))


def _ssh_control_dir_for_push():
    """One short-lived directory for this push run's ssh ControlMaster
    sockets -- multiplexes REPEATED connections to the SAME target within
    one push (the deploy call, then the LATER soniox-key call, #275) onto
    a single already-authenticated master, so the wave opens fewer
    distinct TCP+SSH handshakes against a target's sshd rather than more.
    A UNIX socket path is capped at roughly 104-108 bytes on Linux, so the
    prefix here stays short and ssh's own `%C` (a fixed-length per-target
    connection hash) supplies the per-target uniqueness -- one shared
    directory safely serves every REMOTE_HOSTS entry in the same push; a
    DIFFERENT target (different user/host/port) can never collide on, or
    reuse, another target's socket. Returns None (never raises) when the
    temp dir can't be created, so a caller degrades to plain unmultiplexed
    ssh calls rather than failing the whole push over a missing sandbox
    capability."""
    import tempfile
    try:
        return tempfile.mkdtemp(prefix="arsshcm-")
    except OSError:
        return None


def _ssh_multiplex_opts(control_dir):
    """The `-o ControlMaster=... -o ControlPersist=... -o ControlPath=...`
    triple built from a `_ssh_control_dir_for_push()` result. Returns []
    (plain, unmultiplexed ssh -- never a hard failure) when `control_dir`
    is falsy, e.g. because the temp dir itself could not be created."""
    if not control_dir:
        return []
    return [
        "-o", "ControlMaster=auto",
        "-o", "ControlPersist=%ds" % SSH_CONTROL_PERSIST_S,
        "-o", "ControlPath=%s/%%C" % control_dir,
    ]


# --- #669: pin the ssh host key for a raw-public-IP owner_vps target ---------
# The fleet's private tailscale/subdev hosts are reached over a path where an
# on-path MITM is implausible, so their ssh legs stay on
# StrictHostKeyChecking=no (accept unknown+changed -- the fail2ban-conscious
# #341 posture). spinbike-vps (167.233.245.147) is the first managed target
# reached over the PUBLIC internet by raw IP: there a first-contact MITM, or a
# silently rotated host key, on the deploy leg would hand the pushed code to an
# attacker. A target that carries a committed PUBLIC host-key pin (`host_keys`
# on its REMOTE_HOSTS entry -- captured once on the trusted maintainer box and
# safe to commit, exactly like cli_owner_keys.OWNER_PUBKEYS) is verified
# STRICTLY instead: ssh reads ONLY the materialized pin (UserKnownHostsFile
# REPLACES the default ~/.ssh/known_hosts; GlobalKnownHostsFile=/dev/null drops
# the /etc/ssh path) and StrictHostKeyChecking=yes refuses an unknown AND a
# changed key, so a MITM or rotated key hard-fails LOUDLY (ssh exit 255) instead
# of being trusted. The discriminator is the PRESENCE of a committed pin (you
# can only pin a host whose genuine key you hold), so a "flagged-but-keyless"
# inconsistent state is impossible by construction. Fail-closed
# (script-failure-policy): a pinned host whose pin cannot be materialized RAISES
# -- never a silent fall back to =no.
# Cache key is (addr, tuple(host_keys)) -- NEVER addr alone (#669 review 🔵-1):
# keying on addr only would return a stale earlier materialization if a later
# call presented DIFFERENT keys for the same address (reachable from tests, and
# a latent drift hazard), so the content is part of the key.
_PINNED_KNOWN_HOSTS_FILES = {}  # (addr, tuple(normalized keys)) -> file path


def _unlink_quiet(path):
    # airuleset:script-ok best-effort atexit cleanup of a process-temp pin file
    # holding only PUBLIC host keys -- an already-removed file (OSError) is the
    # expected no-op, and stderr may be closed at interpreter exit, so logging
    # here would be noise or itself raise.
    try:
        os.unlink(path)
    except OSError:
        pass


def _pinned_known_hosts_dir():
    """A PER-USER, mode-0700 directory under the system temp dir for
    materialized pin files (#680 review 🟡-2). A deterministic pin filename is
    derivable by ANY local user from the committed PUBLIC pin content, so if the
    materialized files lived directly in the shared, sticky-bit `/tmp` a
    different local user could pre-plant a file THEY own at that exact path,
    making our `os.replace` fail EPERM and hard-fail every pinned deploy/connect
    (availability only -- never a downgrade, since a path is trusted solely
    AFTER this process's own successful write). Namespacing by uid gives each
    user a private 0700 dir, so two legitimate users on one box (e.g. the shared
    subdev VPS) never collide. Created 0700 and VERIFIED owned-by-us + not a
    symlink; anything else RAISES (fail-closed, LOUD) rather than materialize a
    pin into a path another user could control."""
    import stat as _stat
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "arpin-%d" % os.getuid())
    os.makedirs(d, mode=0o700, exist_ok=True)
    st = os.lstat(d)
    if (_stat.S_ISLNK(st.st_mode) or not _stat.S_ISDIR(st.st_mode)
            or st.st_uid != os.getuid()):
        raise RuntimeError(
            "host-key pin dir %s is a symlink, not a directory, or not owned by "
            "this user -- refusing to materialize a pin into a path another "
            "user could control (never falling back to "
            "StrictHostKeyChecking=no)" % d)
    os.chmod(d, 0o700)   # normalize mode even if a prior run/umask left it laxer
    return d


def _pinned_known_hosts_path(content):
    """A DETERMINISTIC, CONTENT-ADDRESSED path for a materialized pin file
    (#680), inside the per-user private dir (`_pinned_known_hosts_dir`): the
    filename is a hash of the exact file CONTENT, so every process that pins the
    same host to the same keys computes the SAME path -- the file count is
    bounded to O(#distinct pins), never one-per-connect. This is what makes the
    atexit-less ssh legs safe: a PINNED webterm connect child ends in
    `os.execvp`, so Python's atexit cleanup never runs there; a RANDOM
    `mkstemp` name leaked one pin file per pinned connect, whereas a
    deterministic name is simply re-used (re-written idempotently) by the next
    connect."""
    import hashlib
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:32]
    return os.path.join(_pinned_known_hosts_dir(),
                        "known-hosts-%s" % digest)


def _materialize_pinned_known_hosts(addr, host_keys):
    """Write `host_keys` (each a `<type> <base64>` known_hosts line WITHOUT the
    address) as a known_hosts file keyed to `addr`, and return its path. The
    source of truth is the committed constant; this only MATERIALIZES it for
    ssh, so the pin is re-enforced fresh every push with no persistent drift.
    The path is DETERMINISTIC + content-addressed (#680, via
    `_pinned_known_hosts_path`) so the file count is bounded to O(#distinct
    pins) even on the atexit-less `os.execvp` webterm leg; the normal-exit legs
    (push/burn/onboard) additionally unlink it atexit. Process-cached per
    `(addr, normalized keys)`. RAISES (never returns None, never a `=no`
    fallback) when the pin is empty or the file cannot be written -- a pinned
    host must fail LOUD, never silently downgrade to TOFU
    (script-failure-policy). (A narrow, LOUD, self-healing cross-process race
    remains: a normal-exit leg's atexit could unlink the shared deterministic
    file while a concurrent webterm connect is mid-handshake -> ssh fails
    visibly with rc 255, never a silent downgrade, and each caller
    re-materializes right before its own ssh, so a retry self-heals. Public
    key material only.)"""
    import atexit
    import tempfile
    norm = tuple(k.strip() for k in host_keys if k and k.strip())
    if not norm:
        raise RuntimeError(
            "host-key pin for %s is empty -- refusing to deploy without a "
            "verifiable host key (never falling back to "
            "StrictHostKeyChecking=no)" % addr)
    cache_key = (addr, norm)
    cached = _PINNED_KNOWN_HOSTS_FILES.get(cache_key)
    if cached and os.path.exists(cached):
        return cached
    lines = "".join("%s %s\n" % (addr, k) for k in norm)
    path = _pinned_known_hosts_path(lines)
    # Write atomically (temp + os.replace) into the deterministic path: a
    # concurrent reader never sees a partial file, and os.replace atomically
    # overwrites any stale file OR pre-planted symlink at that path (it renames
    # OVER the link, never through it). Rewrite unconditionally on first
    # materialize in this process (the in-process cache above already skips a
    # repeat within one process) so a stale/tampered file is always replaced by
    # the committed source of truth.
    fd, tmp = tempfile.mkstemp(prefix=".arpin-tmp-",
                               dir=os.path.dirname(path) or None)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(lines)
        os.replace(tmp, path)
    except BaseException:
        _unlink_quiet(tmp)
        raise
    _PINNED_KNOWN_HOSTS_FILES[cache_key] = path
    atexit.register(_unlink_quiet, path)
    return path


def host_key_check_opts(remote):
    """The ssh `-o` host-key-verification options for `remote` (#669). A target
    carrying a committed PUBLIC `host_keys` pin is verified STRICTLY against that
    pin (`UserKnownHostsFile=<pin> GlobalKnownHostsFile=/dev/null
    UpdateHostKeys=no CheckHostIP=no StrictHostKeyChecking=yes` -- refuses an
    unknown AND a changed key, never lets a post-auth server update append keys
    to the materialized pin, and (`CheckHostIP=no`) verifies by HOST NAME only
    so a DNS-name pin -- forestshop-dev, #679 -- is authoritative even on an old
    client where `CheckHostIP` still defaults yes and would otherwise consult
    known_hosts for the resolved IP, which the name-keyed pin does not carry);
    every other target keeps the unchanged `StrictHostKeyChecking=no` posture.
    Called at every PUSH-PATH ssh leg (the deploy loop AND the shared
    secret-delivery loop), so the pin covers the whole push-path surface and no
    such leg can silently copy the old =no default for a pinned host. (#680's
    separate lane extends the same pin to the OTHER ssh consumers --
    webterm/burn/onboard, which still hardcode =no in THIS tree until that lane
    lands -- so once both land every spinbike leg is pinned, not just the push
    path.) Fail-closed: a host whose `host_keys` is PRESENT but empty/blank
    RAISES (never a =no fallback) -- only an ABSENT `host_keys` is treated as an
    unpinned tailscale/subdev host."""
    if remote.get("host_keys") is None:      # absent (or explicit None) = unpinned
        return ["-o", "StrictHostKeyChecking=no"]
    # present -- even if empty: _materialize RAISES on an empty/blank pin so a
    # host someone MEANT to pin can never silently downgrade to TOFU.
    path = _materialize_pinned_known_hosts(remote["host"], remote["host_keys"])
    return ["-o", "UserKnownHostsFile=%s" % path,
            "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "UpdateHostKeys=no",
            "-o", "CheckHostIP=no",
            "-o", "StrictHostKeyChecking=yes"]


# --- #347: push-time guard against a newly-activated subdev stream account
# silently never gaining its own REMOTE_HOSTS registration -------------------
# Root cause of the incident this guards against: david2/david3/david4 were
# provisioned on the shared subdev VPS (odoo-erp#3282) days before airuleset
# gained their REMOTE_HOSTS/AUTHORITY_BY_USER/etc entries (#326) — nothing in
# `push` ever compared "which Linux accounts actually exist on the shared
# box" against "which accounts we think we manage", so the gap was invisible
# until the owner caught it live. montalu2/3/4 (#251/#263) and simap/miva1
# (#143/#300) hit variants of the identical class before that.
_HOME_AUDIT_MARKER = "===AIRULESET-HOMES==="


def _shared_remote_host_ips():
    """Host IPs backed by MORE than one REMOTE_HOSTS entry — boxes where a
    brand-new account can be hand-provisioned without ever gaining its own
    registration entry. A single-entry host (dev2, gatekeeper) has no such
    gap by construction, so auditing it would be pure overhead for zero
    possible finding."""
    import airuleset  # #433 L-E: REMOTE_HOSTS lives in cli_fleet, read via facade
    seen = {}
    for r in airuleset.REMOTE_HOSTS:
        h = r.get("host")
        seen[h] = seen.get(h, 0) + 1
    return {h for h, n in seen.items() if n > 1}


def _remote_cmd_with_home_audit(remote_cmd):
    """Run an existing remote install command in a SUBSHELL and append a
    same-connection `/home` listing, WITHOUT letting the trailing `ls`
    change the ssh call's own exit code AND without the gated chain's own
    `exit` swallowing the audit.

    The assembled command's tail (since #1048/#1051) is
    `… && { gh-chain } && { playwright }` — two `{ … }` command GROUPS
    whose every path ends in `exit` (0 on success/SKIP, 87/88 on
    failure). `exit` inside a `{ … }` group terminates the WHOLE remote
    `sh -c`, so a plain `<chain>; __ar_rc=$?; …` tail was unreachable on
    every real box: the marker never reached stdout, `_home_audit` saw no
    trustworthy listing and printed `REGISTRATION AUDIT NOT VERIFIED`
    once per push — for two weeks, on the shared hosts (#1095). Wrapping
    the chain in a subshell `( … )` makes the gates' `exit` end the
    SUBSHELL only; `$?` then captures the subshell's real rc (a genuine
    `git pull`/`install` failure, or a gate's 87/88), the audit runs
    unconditionally, and `exit $__ar_rc` re-raises the ORIGINAL code so
    the deploy loop's `rc != 0 -> failed.append` accounting is unchanged.
    (`;`-sequencing after the trailing `ls` would otherwise let the LAST
    command's exit code win, silently turning a genuine failure into a
    false push success the moment this audit rides along on that
    connection.)"""
    return (
        "( " + remote_cmd + " )"
        + "; __ar_rc=$?; echo '%s'; ls -1 /home 2>/dev/null; exit $__ar_rc"
        % _HOME_AUDIT_MARKER
    )


def _parse_home_audit_output(stdout):
    """Extract the `/home` listing appended by `_remote_cmd_with_home_audit`
    from a completed ssh call's stdout. Returns "" when the marker never
    appears — e.g. ssh itself failed before the remote shell ever ran the
    audit at all, which is not this guard's concern (a real auth/timeout
    failure is already tracked by `cmd_push`'s own `failed` list)."""
    text = stdout or ""
    if _HOME_AUDIT_MARKER not in text:
        return ""
    return text.split(_HOME_AUDIT_MARKER, 1)[1]


def _parse_home_names(home_listing):
    """Home directory names from a raw `/home` listing, blank lines
    dropped. Shared by `unregistered_home_accounts` and
    `_home_listing_trustworthy` so both read the same real shape."""
    return {ln.strip() for ln in (home_listing or "").splitlines() if ln.strip()}


def _home_listing_trustworthy(user, home_listing):
    """#347 adversarial-review MAJOR finding (M1): `_HOME_AUDIT_MARKER`
    being present in an ssh call's stdout only proves the remote SHELL
    reached the audit — NOT that `ls -1 /home` itself actually succeeded.
    A hardened or root-owned `/home` makes `ls` fail with its stderr
    redirected to `/dev/null`, returning an EMPTY listing at rc 0 — which
    a marker-only check would read as "checked, no gap found" FOREVER,
    silently and permanently defeating the whole guard. Positive control:
    the very account THIS ssh connection authenticated AS must appear in
    any genuine listing (the same connection just `cd`'d into that
    account's own checkout, so its home directory unquestionably exists
    on this host) — if it's missing, the listing cannot be trusted at
    all, and the caller must fall through to a retry / an honest
    UNVERIFIED report rather than a false "clean"."""
    return user in _parse_home_names(home_listing)


def unregistered_home_accounts(host, home_listing):
    """Home directory names present on `host` (from a real `/home` listing)
    that have NO matching REMOTE_HOSTS entry for that EXACT host — #347's
    push-time guard against a newly-activated stream account silently never
    being registered as a push target. Read-only: the caller decides what
    to do with a non-empty result (a loud, non-blocking warning — refusing
    to push over an unrelated new account would be a worse failure mode
    than the gap this exists to report).

    "lost+found" is excluded unconditionally — a filesystem artifact on a
    `/home` that is its own mount point, never a stream account. Reporting
    it as a "gap" on every single push forever would train the reader to
    ignore the one warning that will someday be real (adversarial-review
    MINOR m2, alarm fatigue)."""
    import airuleset  # #433 L-E: REMOTE_HOSTS lives in cli_fleet, read via facade
    registered = {r.get("user") for r in airuleset.REMOTE_HOSTS if r.get("host") == host}
    names = _parse_home_names(home_listing)
    return sorted(names - registered - {"lost+found"})


def _report_paused_hosts(all_hosts):
    """#851: print one `SKIPPED (paused): <name> — <reason>` line per paused
    REMOTE_HOSTS entry (before any ssh in the run) and return the paused
    list, for `_deploy_to_all_remotes()`'s own "N deployed, M paused, K
    failed" summary. Extracted so that summary/report logic stays a small,
    separately-readable unit rather than growing the deploy loop further."""
    import cli_fleet  # #851: is_paused/paused_reason -- deferred (L-E)
    paused_entries = [h for h in all_hosts if cli_fleet.is_paused(h)]
    for h in paused_entries:
        print(f"\n{'=' * 50}")
        print(f"SKIPPED (paused): {h['name']} — {cli_fleet.paused_reason(h)}")
    return paused_entries


def _print_deploy_summary(deployable_list, paused_entries, distinct_failed):
    """#851: the deploy loop's own `<N> deployed, <M> paused, <K> failed`
    line -- paused is its own bucket (never subtracted from "deployed" as a
    failure; `deployable_list` already excludes pending+paused, so this is
    exactly "how many of the hosts actually attempted succeeded").

    Review W1 fix: `distinct_failed` is `cmd_push`'s shared failure-NAME set,
    which can carry entries that are NOT `deployable_list` members at all --
    `cmd_push` seeds it with `("local(dev1)", "install rc=...")` BEFORE this
    function is ever reached. A plain `len(deployable_list) -
    len(distinct_failed)` therefore double-subtracts a local-install failure
    (or any other non-deployable-host failure name) and can under-count or
    even go negative. Count only deployable-host NAMES that are actually IN
    `distinct_failed`, so a failure that isn't one of these hosts never
    touches this number."""
    n_deployed = sum(1 for h in deployable_list if h["name"] not in distinct_failed)
    print(f"\n{n_deployed} deployed, {len(paused_entries)} paused, "
          f"{len(distinct_failed)} failed")


def _print_deploy_leg_diagnostics(remote, identity, hostkey_opts,
                                  control_opts):
    """#946: after a deploy-leg failure, issue a follow-up ssh to the target
    to show ``git status --porcelain`` (first 5 lines). This makes a dirty-tree
    ``git pull --ff-only`` failure diagnosable from the push log alone, instead
    of an anonymous ``rc=1``. Best-effort: if the diagnostic ssh itself fails,
    print what we already have and move on."""
    import subprocess
    diag_cmd = (f"cd {remote['repo_path']} && "
                f"git status --porcelain 2>/dev/null | head -5")
    try:  # #1236: the prefix build too (an unusable password file is a WARN)
        if identity:
            ssh_cmd = [
                "ssh", "-i", os.path.expanduser(identity),
                *hostkey_opts, "-o", "BatchMode=yes",
            ] + control_opts + [f"{remote['user']}@{remote['host']}", diag_cmd]
        else:
            ssh_cmd = [
                *cli_ssh_password.sshpass_argv(), "ssh", *hostkey_opts,
                "-o", "NumberOfPasswordPrompts=1",
            ] + control_opts + [f"{remote['user']}@{remote['host']}", diag_cmd]
        diag = subprocess.run(ssh_cmd, capture_output=True, text=True,
                              timeout=30)
        dirty = diag.stdout.strip()
        if dirty:
            print(f"  WARN {remote['name']}: git pull failed — "
                  f"dirty: {dirty}", file=sys.stderr)
        else:
            print(f"  WARN {remote['name']}: git pull failed — "
                  f"tree appears clean (failure may be non-dirty-tree)",
                  file=sys.stderr)
    except Exception as exc:
        # Diagnostic ssh failed — don't mask the original failure.
        print(f"  WARN {remote['name']}: diagnostic ssh failed: {exc}",
              file=sys.stderr)


def _gh_chain_postcheck():
    """#1051: a remote shell fragment run AFTER `airuleset.py install` on every
    target — bound `gh --version` through the freshly-installed chain to 5 s and
    FAIL the target (distinct rc 87) if it does not return cleanly. `timeout`
    guarantees it NEVER hangs, so the deploy loop's existing `rc != 0 ->
    failed.append` accounting catches a hanging (exec-looping) gh and the push
    exits non-zero — a future push can never SHIP a hanging gh (the #1040/#1051
    incident, where every `gh` on 12 stream boxes hung until timeout).

    #1051 review-1 CRITICAL: this runs in a NON-LOGIN ssh shell (`ssh host
    "<cmd>"`) whose PATH does NOT carry ~/.local/bin (the interactive PATH
    export is gated on an interactive+TTY shell — cli_bashrc_appliers.py /
    cli_binary_installers._claude_cli_env). The whole fleet's gh (and the shim
    that can loop) lives at ~/.local/bin/gh, so a BARE `gh` here would resolve
    the WRONG binary: a false PASS on a box still looping at ~/.local/bin/gh (a
    system gh on PATH answers instead), and a false FAILURE on a healthy box
    whose gh is only at ~/.local/bin. So force ~/.local/bin to the FRONT of PATH
    — exactly what a real interactive gh consumer resolves — before the probe.
    `-k 2` hardens the bound against a SIGTERM-ignoring child.

    #1051 review-2 (finding #2): a target that legitimately has NO gh (install
    returned "skip: no gh on this box") must NOT be failed — there is nothing to
    verify. So resolve gh through the forced PATH first; if it does not resolve
    at all, SKIP the probe (exit 0). Only a gh that DOES resolve is probed, so a
    hanging / exec-looping gh (which resolves as a file) is still caught."""
    return (
        '{ export PATH="$HOME/.local/bin:$PATH"; '
        'command -v gh >/dev/null 2>&1 || exit 0; '
        'timeout -k 2 5 gh --version >/dev/null 2>&1 || '
        '{ echo "GH-CHAIN POSTCHECK FAILED: gh --version did not return through '
        'the installed ~/.local/bin/gh chain in 5s (exec-loop — #1051)" >&2; '
        'exit 87; }; }'
    )


def _playwright_chromium_postcheck():
    """#1048: a remote shell fragment run AFTER `airuleset.py install` on every
    target — prove the managed Playwright MCP's chromium actually LAUNCHES
    headless, bounded to 30 s, and FAIL the target (distinct rc 88) when it does
    not render. This is the push-time health check the owner escalated for
    (montalu1, 16.9.): a chrome-channel / browsers-path drift regression can
    never SHIP again silently — a non-rendering (or hanging) chromium is caught
    by the deploy loop's existing `rc != 0 -> failed.append` accounting, so the
    push exits non-zero, never a "workaround".

    Mirrors `_gh_chain_postcheck` (#1051): it runs in a NON-LOGIN ssh shell whose
    PATH does NOT carry ~/.local/bin, so force ~/.local/bin to the FRONT before
    resolving npx; a target with NO npx (nothing to verify) SKIPS (exit 0). The
    resolved browsers path is read from the marker the install just wrote
    (cli_playwright_mcp.PLAYWRIGHT_BROWSERS_PATH_MARKER = ~/.claude/airuleset-
    playwright-browsers-path) so the probe exercises the EXACT chromium the
    managed MCP server will; a box with NO marker (managed Playwright opted out
    via PLAYWRIGHT_MANAGED=False) also SKIPS — nothing to verify, never a false
    failure. `about:blank` proves the browser LAUNCHES with no
    network/display dependency — the failure mode is a missing/mismatched
    browser binary, not a page. `-k 5` hardens the bound against a
    SIGTERM-ignoring child, and the probe cleans its own /tmp screenshot AND its
    stderr temp (shared-box disk doctrine).

    #1058 rework-2: this probe is now RACE-FREE against the shared /opt install.
    The v0.1.332 incident was the root #950-B apply block SWEEPING the per-user
    build the marker pointed at while this per-account probe ran concurrently and
    PASSED on it; that sweep is GONE (root installs /opt only, the account reaps
    its OWN per-user copy when provably safe — cli_playwright_mcp), so no other
    actor deletes the build this probe reads between the read and the launch.

    #1048 fix-forward: (c) the probe's stderr is captured to a temp file and its
    LAST 3 lines are surfaced in the FAILED message (the real error — montalu3-6
    "Executable doesn't exist", spinbike exit 127 — was previously discarded to
    /dev/null); exit 127 is named explicitly as missing system shared libraries
    with the `install-deps` remedy. (d) a per-box opt-out marker
    `~/.claude/airuleset-playwright-optout` (cli_playwright_mcp.PLAYWRIGHT_OPTOUT_
    MARKER, content = the reason) SKIPs LOUDLY — a box that structurally cannot
    run chromium never fails the push; the fleet-wide PLAYWRIGHT_MANAGED=False
    opt-out still SKIPs via the absent browsers-path marker."""
    import airuleset
    return (
        '{ export PATH="$HOME/.local/bin:$PATH"; '
        # #1048 fix-forward (d): a per-box opt-out marker (supervisor-set,
        # content = the reason) SKIPs LOUDLY with that reason — a box that
        # structurally cannot run chromium (no root, missing system libs) never
        # fails the push. Checked FIRST: an opted-out box needs no npx/marker.
        'OPTOUT="$HOME/.claude/airuleset-playwright-optout"; '
        'if [ -f "$OPTOUT" ]; then '
        'echo "PLAYWRIGHT-POSTCHECK SKIPPED: managed Playwright opted out on this '
        'box: $(head -c 200 "$OPTOUT" 2>/dev/null)" >&2; exit 0; fi; '
        # A visible SKIP line (to stderr) so a skip is never indistinguishable
        # from a PASS in the deploy output (#1048 review finding 3).
        'command -v npx >/dev/null 2>&1 || '
        '{ echo "PLAYWRIGHT-POSTCHECK SKIPPED: no npx on this box" >&2; exit 0; }; '
        'BP="$(cat "$HOME/.claude/airuleset-playwright-browsers-path" 2>/dev/null)"; '
        # No marker => managed Playwright is not provisioned on this box
        # (PLAYWRIGHT_MANAGED opt-out) => nothing to verify, SKIP (like the
        # gh-chain skips when gh is absent). A managed box always has the marker.
        '[ -n "$BP" ] || '
        '{ echo "PLAYWRIGHT-POSTCHECK SKIPPED: managed Playwright not provisioned here" >&2; exit 0; }; '
        'export PLAYWRIGHT_BROWSERS_PATH="$BP"; '
        # #1048 fix-forward (c): a probe FUNCTION so the retry (#1058, below) runs
        # it twice without duplicating the npx line. Captures the probe stderr to a
        # temp file so the FAILED message carries the REAL error (montalu3-6:
        # "Executable doesn't exist"; spinbike: exit 127 missing libs) instead of
        # one opaque "did not render" covering three failures. On failure it sets
        # RC (the probe's exit code), TAIL (last 3 stderr lines) and NPM (1 iff the
        # stderr carries an `npm error`) for the caller, then returns RC.
        '_pw_probe() { '
        'PROBE="$(mktemp /tmp/airuleset-pw-probe.XXXXXX.png)"; '
        'ERR="$(mktemp /tmp/airuleset-pw-probe.XXXXXX.err)"; '
        'if timeout -k 5 30 npx -y playwright@%s screenshot --browser chromium '
        'about:blank "$PROBE" >/dev/null 2>"$ERR"; then rm -f "$PROBE" "$ERR"; return 0; '
        'else RC=$?; TAIL="$(tail -n 3 "$ERR" 2>/dev/null)"; NPM=0; '
        'grep -qi "npm error" "$ERR" 2>/dev/null && NPM=1; rm -f "$PROBE" "$ERR"; '
        'return "$RC"; fi; }; '
        # exit 127 = the ELF loader could not find shared libraries; name it and
        # the exact remedy (install-deps as root), distinct from a render/drift
        # failure. Both keep rc 88 so the deploy loop fails the target.
        '_pw_fail() { '
        'if [ "$RC" = 127 ]; then '
        'echo "PLAYWRIGHT-POSTCHECK FAILED: headless chromium exited 127 — missing '
        'system shared libraries — run npx playwright install-deps chromium as root '
        '(#1048); stderr tail: $TAIL" >&2; '
        # #1085: a persisting npm cache race (npm error stderr, not exit 127) —
        # name the class it actually saw so the log never blames drift for a
        # cache collision. Reached only via the retry (the predicate below always
        # retries an npm error with RC != 127), so "persisted after one retry".
        'elif [ "$NPM" = 1 ]; then '
        'echo "PLAYWRIGHT-POSTCHECK FAILED: npm cache race persisted after one '
        'retry (npm exit $RC) (#1085); stderr tail: $TAIL" >&2; '
        'else echo "PLAYWRIGHT-POSTCHECK FAILED: headless chromium (--browser '
        'chromium) did not render in 30s (rc=$RC) — chrome-channel / version drift '
        '(#1048); stderr tail: $TAIL" >&2; fi; exit 88; }; '
        'if _pw_probe; then exit 0; fi; '
        # #1058 (item 4) / #1085: an npm cache race (`npm error` on stderr —
        # david4: a live `@playwright/mcp` npx run racing the probe's own npx
        # cache with "Remove the existing file and try again") is transient, not a
        # browser fault — retry ONCE after a short pause
        # (AIRULESET_PW_POSTCHECK_RETRY_SLEEP for tests, 5 s in prod). Keyed on the
        # `npm error` SIGNATURE (the NPM flag), NOT a guessed exit code: npm reports
        # the EEXIST race with exit -2 = shell rc 254 (#1085 — the original `RC=1`
        # guard never fired for the very failure it was written for), and npm's
        # numeric codes are not a stable contract. exit 127 (missing shared libs)
        # is a hard fault and FAILs immediately even with an `npm error`; every
        # non-npm failure and a SECOND npm failure FAIL.
        'if [ "$NPM" = 1 ] && [ "$RC" != 127 ]; then '
        'sleep "${AIRULESET_PW_POSTCHECK_RETRY_SLEEP:-5}"; '
        'if _pw_probe; then exit 0; fi; _pw_fail; fi; '
        '_pw_fail; }'
    ) % airuleset.PLAYWRIGHT_PW_VERSION


def _compact_hardoff_postcheck():
    """#1084: an INFORMATIONAL per-box post-check line run AFTER
    `airuleset.py install` on every target — it prints `compact: hard-off (code)`
    so a push shows, per box, that machine-triggered compacts are removed in code
    (owner ROZHODNUTÉ 2026-09-19: "samotné deploye na targety by to mali
    zabezpečiť aby sa to neopakovalo"). Unlike the gh / playwright post-checks
    this NEVER fails the target — it is a plain `echo`, always exit 0 — so it is a
    report line, not a gate; there is nothing to verify beyond "the deployed code
    has no compact machinery", which is true by construction after this push."""
    return 'echo "compact: hard-off (code)"'


def _password_argv_or_fail(remote, failed, auth_failed):
    """#1236: `sshpass -f <password file>` for an identity-less deploy target,
    or None after failing THIS target loudly when the file is unusable: the
    key-based targets still deploy, the push still exits non-zero, and the
    soniox phase skips the target exactly like an auth failure."""
    try:
        return cli_ssh_password.sshpass_argv()
    except cli_ssh_password.SshPasswordFileError as exc:
        print(f"  FAILED: {exc}", file=sys.stderr)
        failed.append((remote["name"], "no-password-file"))
        auth_failed.add(remote["name"])
        return None


def _deploy_to_all_remotes(failed, auth_failed):
    """Deploy this push to every managed remote (step 3 + 3b of cmd_push).

    Extracted VERBATIM from cmd_push (#633, follow-up to #630) to bring the
    function under the ~300-line guideline; the deploy loop is the push-
    critical path, so it was moved as its own reviewed unit rather than
    riding on #630's leaf-move. It runs the per-remote ssh install (retry/
    backoff + ControlMaster multiplex + the #347 /home-audit ride-along),
    delivers the Soniox key (3b), owns the `control_dir` try/finally, and
    exits non-zero if any remote failed. It MUTATES the passed `failed`
    list + `auth_failed` set in place — cmd_push declares them (its own
    local-install step already appends to `failed`) and passes them in, so
    every failure across local install + this loop is counted together.
    """
    import shlex
    import subprocess
    import time
    import airuleset  # #433 L-E: REMOTE_HOSTS read via the airuleset facade
    import cli_controller_tunnel  # #1238: re-renders the ingress after the harvest
    import cli_drop_gateway  # #1115: harvests each target's filedrop port (drop-lanes.json)
    import cli_drop_golive  # #1115 slice B: writes each LIVE lane's go-live
    # marker on the target over this same deploy ssh session.

    # 3. Deploy to each remote
    # #358: one per-run ssh ControlMaster socket directory, shared by the
    # deploy loop below AND the soniox-key phase (3b) -- multiplexes a
    # REPEATED connection to the SAME target within this one push onto a
    # single already-authenticated master. Degrades to `control_opts = []`
    # (plain, unmultiplexed ssh) if the temp dir can't be created; the
    # `finally` at the end of this block removes it regardless of how the
    # deploy phase finishes (success, a failed target, or a raised
    # SystemExit from the failure-summary branch below).
    control_dir = _ssh_control_dir_for_push()
    control_opts = _ssh_multiplex_opts(control_dir)
    try:
        # #347: audit ANY shared VPS host's /home listing for an account with
        # no REMOTE_HOSTS entry, exactly ONCE per host, riding the FIRST
        # already-happening connection to that host — never a dedicated extra
        # ssh call (#341: never re-probe the same host for a second, unrelated
        # purpose — that is exactly what compounded the fail2ban risk there).
        shared_hosts = _shared_remote_host_ips()
        audited_hosts = set()
        # #851: report every PAUSED entry up front, BEFORE any ssh in this
        # run (deploy loop, soniox leg — both route through
        # `_deployable_hosts()` below, which already excludes them) — a
        # paused account is skipped, never re-healed, never counted as a
        # FAILED deploy target.
        paused_entries = _report_paused_hosts(airuleset.REMOTE_HOSTS)

        # #537: iterate only LIVE targets — a `"pending": True` entry (a
        # not-yet-created base-stream rename account) is never ssh'd until the
        # live-op rename ticket clears the flag (fail2ban safety, _deployable_hosts).
        # #851: a `"paused": "<why>"` entry is excluded the SAME way -- see
        # the SKIPPED report above.
        deployable_list = _deployable_hosts()
        # #1115: accumulate each target's push-measured persistent filedrop port
        # (harvested from the probe appended to remote_cmd below) → the controller
        # cache written after the loop. `drop_ingress_rules_for_controller()`
        # prefers it over the in-code `DropLane.filedrop_port` literal.
        measured_filedrop_ports = {}
        # #1115 slice B: the LIVE-lane set the controller install just reconciled
        # ({host: port}); a target whose lane is live gets its go-live marker
        # written over its deploy ssh session (fail-closed — empty cache = no
        # markers). Read once; a missing/malformed cache degrades to {}.
        golive_live_hosts = cli_drop_golive.read_golive_live_hosts()
        for remote in deployable_list:
            print(f"\n{'=' * 50}")
            print(f"Deploying to {remote['name']} ({remote['host']})...")
            # #659: signal an owner VPS-class target so its remote install
            # provisions NOPASSWD sudo for the owner user (provision_owner_sudo).
            # Set ONLY for an `owner_vps` entry -- the local dev1 install runs
            # directly (not through this loop) so it never carries the env, and
            # a sub-dev/other host never carries it either.
            owner_vps_env = "AIRULESET_OWNER_VPS=1 " if remote.get("owner_vps") else ""
            # #1115 slice B: for a target whose drop lane went LIVE this run,
            # write its go-live marker over this same ssh session, chained RIGHT
            # AFTER the filedrop probe (exit-0/exit-free, so the &&-chain to the
            # gating post-checks continues). "" for every non-live account.
            _golive_marker = cli_drop_golive.marker_snippet_for_entry(
                remote, golive_live_hosts)
            _golive_marker = ("&& %s " % _golive_marker) if _golive_marker else ""
            # Self-heal the https credential helper BEFORE the pull: an account whose
            # global credential.helper drifted to `store` fails `git pull` with
            # "could not read Username for 'https://github.com'" while gh is still
            # logged in (live: simap1@subdev, push v0.1.134). setup-git is idempotent.
            remote_cmd = (
                f"cd {remote['repo_path']} && (gh auth setup-git >/dev/null 2>&1 || true) "
                f"&& git pull --ff-only && {owner_vps_env}python3 airuleset.py install "
                # #1115: harvest the target's persisted filedrop port RIGHT AFTER
                # install and BEFORE the gating groups below — those `{ … }` groups
                # `exit` the remote shell, so anything chained after them never
                # runs. This probe is exit-0 + `exit`-free, so the `&& …` chain
                # continues to the post-checks unchanged.
                f"&& {cli_drop_gateway.filedrop_port_probe_snippet()} "
                # #1115 slice B: go-live marker for a LIVE-lane target ("" else).
                f"{_golive_marker}"
                # #1084 L1b: the compact hard-off report line (informational,
                # never fails the target) runs BEFORE the gating groups below.
                # Those `{ … }` groups (not subshells) `exit` on their SKIP paths
                # (Playwright on its success path too) — and `exit` in a group ends
                # the whole remote `sh -c`, so a trailing `&& echo` was unreachable.
                f"&& {_compact_hardoff_postcheck()}"
                # #1051: prove the freshly-installed gh chain does not hang.
                f" && {_gh_chain_postcheck()}"
                # #1048: prove the managed Playwright MCP chromium actually
                # launches headless — a chrome-channel/drift regression fails the
                # target, never ships silently.
                f" && {_playwright_chromium_postcheck()}"
            )
            # #347 adversarial-review CRITICAL finding: `audited_hosts` must
            # NOT be marked here (before the ssh call even runs) — a first
            # entry that fails (timeout/auth) before the remote shell ever
            # reaches the appended `ls` would then PERMANENTLY skip the audit
            # for the rest of this push, with the failure looking IDENTICAL to
            # "checked, no gap found" (unregistered_home_accounts() on an
            # empty/no-marker listing silently returns []). `audited_hosts` is
            # only marked below, once the marker is CONFIRMED present in the
            # real stdout — so a failed first connection lets the NEXT entry
            # sharing this host retry the audit instead of silently giving up.
            audit_this_call = (remote["host"] in shared_hosts
                                and remote["host"] not in audited_hosts)
            if audit_this_call:
                remote_cmd = _remote_cmd_with_home_audit(remote_cmd)
            identity = remote.get("identity")
            # #669: pin the host key on a raw-public-IP owner_vps target; every
            # other host keeps its unchanged StrictHostKeyChecking=no posture.
            hostkey_opts = host_key_check_opts(remote)
            if identity:
                # key-based SSH (e.g. the gatekeeper — prod-critical, no shared
                # password). #341: BatchMode=yes -- a failed pubkey attempt
                # against an unprovisioned/misconfigured account must fail
                # IMMEDIATELY instead of falling through to an interactive
                # password/keyboard-interactive attempt (the "Permission denied
                # (publickey,password)" shape), which is what let a single
                # connection generate several distinct auth-failure log lines.
                ssh_cmd = [
                    "ssh", "-i", os.path.expanduser(identity),
                    *hostkey_opts,
                    "-o", "BatchMode=yes",
                ] + control_opts + [
                    f"{remote['user']}@{remote['host']}",
                    remote_cmd,
                ]
            else:
                # #341: NumberOfPasswordPrompts=1 -- caps a wrong/unprovisioned
                # password attempt to ONE try (openssh's own default is 3, and
                # sshpass happily re-supplies the same password on every
                # re-prompt), so one sshpass call burns at most one
                # fail2ban-countable strike instead of up to three.
                pw_argv = _password_argv_or_fail(remote, failed, auth_failed)
                if pw_argv is None:
                    continue
                ssh_cmd = [*pw_argv, "ssh", *hostkey_opts,
                           "-o", "NumberOfPasswordPrompts=1", *control_opts,
                           f"{remote['user']}@{remote['host']}", remote_cmd]
            # #263: never let ONE slow/hanging remote (a first-time claude-CLI
            # curl install, ensure_playwright_browsers()'s npx install) abort
            # deployment to every REMAINING host — the loop used to have no
            # try/except around this call at all, so a TimeoutExpired here
            # propagated straight out of cmd_push() and silently skipped every
            # host still queued after this one.
            #
            # #358: retry ONLY a genuine ssh connection-establishment failure
            # (a MaxStartups-pool-exhaustion drop mid-handshake -- a random
            # per-connection event, never a per-source ban) -- bounded to
            # SSH_RETRY_MAX_ATTEMPTS total attempts, with a short backoff
            # between them. This is a TARGET-LEVEL retry only: it never
            # re-runs step 0a/0b/1 (ruff/tests/git push), which already ran
            # exactly once above, before this loop even started -- a retry
            # here can only ever repeat the SAME ssh_cmd for THIS ONE target.
            timed_out = False
            ssh_result = None
            for attempt in range(1, SSH_RETRY_MAX_ATTEMPTS + 1):
                try:
                    ssh_result = subprocess.run(
                        ssh_cmd,
                        capture_output=True,
                        text=True,
                        timeout=REMOTE_DEPLOY_TIMEOUT_S,
                    )
                except subprocess.TimeoutExpired:
                    timed_out = True
                    break
                if ssh_result.returncode == 0:
                    break
                if (attempt >= SSH_RETRY_MAX_ATTEMPTS
                        or not _is_ssh_transient_failure(
                            ssh_result.returncode, ssh_result.stderr)):
                    break
                backoff = _ssh_retry_backoff_s()
                print(f"  transient ssh failure on {remote['name']} "
                      f"(attempt {attempt}/{SSH_RETRY_MAX_ATTEMPTS}) — "
                      f"retrying in {backoff}s: "
                      f"{ssh_result.stderr.strip()[:200]}")
                time.sleep(backoff)
            if timed_out:
                print(f"  FAILED: timed out after {REMOTE_DEPLOY_TIMEOUT_S}s "
                      f"— continuing to the next host")
                failed.append((remote["name"], "timeout"))
                continue
            # #1115: harvest the filedrop-port marker from this target's stdout.
            # The probe runs right after install and BEFORE the gating post-checks,
            # so its line is present even when a later post-check fails the leg —
            # harvest regardless of rc. The cache KEY is derived from the fleet
            # ENTRY (the same `_nodename_for_entry` derivation the ingress consumer
            # uses), NOT from the target's `uname -n`, so it can never disagree
            # with the DROP_LANES key (review finding — the controller box's uname
            # is `airuleset`, not its `@controller` label). Never raises.
            _measured_port = cli_drop_gateway.parse_filedrop_port(ssh_result.stdout)
            if _measured_port is not None:
                _key = cli_drop_gateway.drop_lanes_cache_key(
                    cli_drop_gateway._nodename_for_entry(remote),
                    remote.get("user", ""))
                measured_filedrop_ports[_key] = _measured_port
            if ssh_result.returncode != 0:
                print(f"  FAILED: {ssh_result.stderr.strip()}")
                failed.append((remote["name"], "rc=%d" % ssh_result.returncode))
                # #946: when the remote command failed (not an ssh-level auth
                # failure), issue a follow-up diagnostic to show dirty files —
                # a `git pull --ff-only` failure on a dirty tree is otherwise
                # anonymous (rc=1, no file names in the push log).
                if (ssh_result.returncode != 255
                        and not _is_ssh_auth_failure(ssh_result.returncode,
                                                     ssh_result.stderr)):
                    _print_deploy_leg_diagnostics(
                        remote, identity, hostkey_opts, control_opts)
                # #341: a genuine ssh AUTH failure (never a remote-command
                # failure with auth intact, e.g. a bad `git pull`) marks this
                # host so the soniox phase below skips it instead of opening a
                # second connection against an already-known-bad account.
                if _is_ssh_auth_failure(ssh_result.returncode, ssh_result.stderr):
                    auth_failed.add(remote["name"])
                # #358: an exhausted transient (connection-closed/reset)
                # failure names the exact single-target command to retry
                # manually once the target is reachable again -- never the
                # whole push (which would re-run the full-suite gate for
                # nothing). #1236: argv names only the password FILE.
                if _is_ssh_transient_failure(ssh_result.returncode,
                                              ssh_result.stderr):
                    hint = " ".join(shlex.quote(c) for c in ssh_cmd)
                    print(f"  Manual retry once reachable: {hint}")
            else:
                print(f"  {ssh_result.stdout.strip()}")
                # #263: a successful remote install's STDERR was being silently
                # discarded here — this repo's own ensure_playwright_browsers()
                # warning writes to stderr (RUNTIME_DEPS' and this diff's own
                # report_stream_dev_env() gap warnings write to STDOUT and were
                # already reaching the console via the branch above), so on the
                # common success path that warning never reached the push
                # console. Surface it too, so a gap really is reported loudly
                # rather than swallowed by push's own success branch.
                stderr_out = ssh_result.stderr.strip()
                if stderr_out:
                    print(f"  [stderr] {stderr_out}")

            # #347: report (never block) any home directory on this shared
            # host with no matching REMOTE_HOSTS entry — the systemic guard
            # against a newly-activated stream account silently never being
            # registered as a push target. Advisory only: one unrelated stray
            # /home entry (a not-yet-onboarded or test account) must never
            # abort deployment to every OTHER, already-registered account.
            # `audited_hosts` is marked HERE, only once the marker is
            # positively confirmed present AND the listing itself passes the
            # `_home_listing_trustworthy` positive control (adversarial-review
            # MAJOR M1: the marker alone only proves the remote shell reached
            # the audit, never that `ls -1 /home` actually succeeded — a
            # hardened/root-owned /home fails silently at rc 0 with an EMPTY
            # listing, which would otherwise read as "checked, clean" forever)
            # — so a never-executed OR untrustworthy audit is never mistaken
            # for "ran and found nothing".
            if audit_this_call and _HOME_AUDIT_MARKER in (ssh_result.stdout or ""):
                home_listing = _parse_home_audit_output(ssh_result.stdout)
                if _home_listing_trustworthy(remote["user"], home_listing):
                    audited_hosts.add(remote["host"])
                    gap = unregistered_home_accounts(remote["host"], home_listing)
                    if gap:
                        print(f"\n⚠ REGISTRATION GAP on {remote['host']}: /home has "
                              f"account(s) with NO REMOTE_HOSTS entry: "
                              f"{', '.join(gap)} — a stream account was activated "
                              f"but never registered as a push target. Register "
                              f"it: REMOTE_HOSTS + AUTHORITY_BY_USER + the "
                              f"block-subdev-ssh-misuse.sh allow-list + watchdog's "
                              f"_REDUCED_STREAM_USERS + notify's STREAM_NOTIFY_OWNER "
                              f"(see #251/#263/#300/#326/#347's own onboarding "
                              f"checklist).", file=sys.stderr)

        # #1115 persists the harvested ports; #1238: a CHANGED one re-renders the ingress NOW.
        cli_controller_tunnel.reapply_after_harvest(cli_drop_gateway.persist_measured_filedrop_ports(
            measured_filedrop_ports, cli_drop_gateway.DROP_LANES))

        # #347: any shared host that never got a TRUSTWORTHY audit this run
        # (every connection failed before the appended `ls` ever ran, or every
        # listing that did run failed the positive control) must be reported
        # as UNVERIFIED, not silently read as "no gap found" — the exact
        # false-negative the adversarial review flagged (both the original
        # CRITICAL and the follow-up MAJOR M1). Every shared host gets
        # `audit_this_call = True` on its FIRST-seen entry (audited_hosts
        # starts empty), so any host still missing from `audited_hosts` here
        # was genuinely never confirmed this run.
        unverified_shared = shared_hosts - audited_hosts
        if unverified_shared:
            print(f"\n⚠ REGISTRATION AUDIT NOT VERIFIED this run for: "
                  f"{', '.join(sorted(unverified_shared))} — no connection ever "
                  f"returned a trustworthy /home listing for the shared host "
                  f"(either every attempt failed before reaching it, or the "
                  f"listing itself could not be trusted), so a registration gap "
                  f"there could exist and go unreported until a later push "
                  f"confirms it.", file=sys.stderr)

        # 3b. Deliver the meeting-analysis Soniox key to every subdev stream
        # account (#275) -- a true no-op when REMOTE_HOSTS has no such account
        # (dev2/gatekeeper-only pushes never reach the source read at all).
        # #358: shares this run's OWN `control_opts` with the deploy loop
        # above, so an account contacted here a second time reuses that
        # account's already-authenticated master connection.
        print(f"\n{'=' * 50}")
        print("Delivering Soniox key to subdev stream accounts...")
        failed.extend(provision_subdev_soniox_key(skip_names=auth_failed,
                                                    control_opts=control_opts))
        failed.extend(__import__("cli_fetch").provision_fleet_fetch_credential(skip_names=auth_failed, control_opts=control_opts))  # #1299: fleet fetch token to every account

        # 3b-bis. #1062 L2: ship the per-box model-backend marker + gateway
        # master key to every target in the controller-side registry. A TRUE
        # no-op when no box is flipped (empty registry → nothing read, nothing
        # shipped). Shares this run's control_opts (connection reuse) and the
        # deploy loop's auth_failed set, exactly like the Soniox phase.
        print(f"\n{'=' * 50}")
        print("Delivering model-backend markers to flipped boxes (if any)...")
        failed.extend(provision_model_backend_markers(skip_names=auth_failed,
                                                       control_opts=control_opts))

        # #659/#669: the "3c. deliver headless OAuth token to owner_vps targets"
        # phase that once stood here was REMOVED -- login/auth ON a target is
        # the PROJECT claudy's responsibility, airuleset never touches auth
        # (owner ROZHODNUTÉ #659). owner_vps provisioning now happens entirely
        # inside the deploy loop's own `install` connection (native claude
        # install + NOPASSWD sudo), so there is no owner-secret ssh phase here.

        # #341 adversarial-review F3 (MINOR, TRIGGERED): an auth-failed
        # subdev host yields TWO `failed` entries by design (its own deploy
        # `rc=...` PLUS the soniox-phase `skipped-known-auth-failure`), so
        # len(failed) double-counts -- report the DISTINCT host count; the
        # full list still shows each reason.
        distinct_failed = {name for name, _reason in failed}
        _print_deploy_summary(deployable_list, paused_entries, distinct_failed)

        if failed:
            # #826: emit an UNMISTAKABLE deploy-failure summary at the END of the
            # deploy phase. The real per-target FAILED line was hidden among the
            # ~33 mock-"FAILED" lines the pre-push test suite prints into the SAME
            # log stream, so a bare "FAILED" token is not diagnostic and `push`
            # reported OK while a target silently ran stale config. The
            # `DEPLOY FAILED` / `DEPLOY FAILURES:` token is UNIQUE within the
            # DEPLOY SECTION (everything after "Pushing to GitHub" — this phase is
            # the only real emitter there), so a SECTION-SCOPED digest finds the
            # real failure reliably. (A whole-log grep still hits the token from
            # the pre-push suite's own deploy-failure tests, which is why the
            # digest must be section-scoped, per the internals-cli lesson; the
            # non-zero exit below is never swallowed either way.)
            for name, reason in failed:
                print(f"DEPLOY FAILED {name}: {reason}", file=sys.stderr)
            print(f"\n⚠ DEPLOY FAILURES: {len(distinct_failed)} of "
                  f"{len(airuleset.REMOTE_HOSTS)} remote(s) FAILED: {failed}",
                  file=sys.stderr)
            sys.exit(1)
        print("\nAll deployments complete.")
    finally:
        # #358: the ControlMaster socket directory is bounded on its own
        # (ControlPersist expires any leftover master promptly), but remove
        # it here too so a repeated push run never accumulates stale
        # per-run directories -- runs regardless of how the try block above
        # exits (success, a failed target, or `sys.exit(1)` above).
        if control_dir:
            shutil.rmtree(control_dir, ignore_errors=True)


def _runner_shape_env(base_env, repo_dir, tmp_home):
    """Build a CI-mirroring env dict with a fresh HOME (#875).

    ``tmp_home`` is a CALLER-OWNED directory (a TemporaryDirectory context
    manager in ``_run_pass_a``'s own ``with`` block, so it is cleaned up
    when the pass finishes — never leaked).

    The fresh HOME is seeded with a minimal ``.gitconfig`` carrying the same
    two ``safe.directory`` entries the CI workflow sets (ci.yml L58/L64) —
    without them, every ``git -C <workspace>`` inside a relocated-HOME
    subprocess dies ``fatal: detected dubious ownership`` (the #683 run-3
    debug, internals-ci.md).
    """
    env = dict(base_env)
    env["HOME"] = tmp_home
    env["XDG_CONFIG_HOME"] = str(Path(tmp_home) / ".config")
    env["XDG_CACHE_HOME"] = str(Path(tmp_home) / ".cache")
    env["XDG_DATA_HOME"] = str(Path(tmp_home) / ".local" / "share")
    # Strip PYTEST_ADDOPTS so a dev-shell override never de-mirrors Pass A
    # from CI (F3, #875 review).
    env.pop("PYTEST_ADDOPTS", None)
    # Seed .gitconfig with the safe.directory entries CI sets.
    gitconfig = Path(tmp_home) / ".gitconfig"
    gitconfig.write_text(
        "[safe]\n"
        "\tdirectory = %s\n"
        "\tdirectory = %s\n"
        % (str(repo_dir), str(repo_dir / ".git"))
    )
    return env


def _run_pass_a(repo_dir):
    """Run the CI-mirroring hermetic pytest subset under a clean HOME (#875).

    Returns the subprocess returncode. Prints wall time and pytest version.
    All temp dirs are owned by this function's own context managers — nothing
    is leaked (F1, #875 review).
    """
    import subprocess
    import tempfile
    import time as _time_mod
    with tempfile.TemporaryDirectory() as _rescue_a, \
            tempfile.TemporaryDirectory() as _lock_a, \
            tempfile.TemporaryDirectory() as _suite_a, \
            tempfile.TemporaryDirectory(prefix="airuleset-runner-home-") as _home_a:
        base = dict(os.environ)
        base["AIRULESET_DRAFT_RESCUE_DIR"] = str(
            Path(_rescue_a) / "draft-rescue")
        base["AIRULESET_TEST_IGNORE_DISABLE"] = "1"
        base["AIRULESET_AUTOPILOT_LOCK_DIR"] = str(
            Path(_lock_a) / "autopilot-lock")
        base["AIRULESET_SESSION_STATUS_DIR"] = str(
            Path(_lock_a) / "session-status")
        base["AIRULESET_CONTENT_DEDUP_DIR"] = str(
            Path(_lock_a) / "content-dedup")
        base["AIRULESET_GOAL_ROSTER_PATH"] = str(
            Path(_lock_a) / "goal-roster.json")
        base["AIRULESET_MDREVIEW_STATE_PATH"] = str(
            Path(_lock_a) / "mdreview-cadence.json")
        base["TMPDIR"] = str(_suite_a)
        env = _runner_shape_env(base, repo_dir, _home_a)
        # Build the CI argv from the deny-list.
        ci_result = subprocess.run(
            [sys.executable, str(repo_dir / "scripts" / "ci_pytest_args.py"),
             str(repo_dir / ".github" / "box-bound-tests.txt")],
            capture_output=True, text=True, cwd=str(repo_dir),
        )
        if ci_result.returncode != 0:
            print("  PASS A FAILED: ci_pytest_args.py error: %s"
                  % ci_result.stderr.strip(), file=sys.stderr)
            return 1
        deny_args = [a for a in ci_result.stdout.strip().split("\n") if a]
        argv = [
            sys.executable, "-m", "pytest", "tests/",
            *deny_args,
            "-n", "auto",
            "-p", "no:cacheprovider",
            "-o", "addopts=",
            "-q",
        ]
        t0 = _time_mod.monotonic()
        result = subprocess.run(argv, cwd=str(repo_dir), env=env)
        wall = _time_mod.monotonic() - t0
        # Pytest version diagnostic (dev1 vs CI's pinned 8.3.2).
        try:
            import importlib.metadata
            _pv = importlib.metadata.version("pytest")
        except Exception:  # noqa: BLE001 — diagnostic only
            _pv = "unknown"
        print("  Pass A: wall %.1fs, pytest %s" % (wall, _pv))
    return result.returncode


def _push_origin_guard():
    """#870 F3: push-origin guard. When CONTROLLER_CUTOVER_DONE is True, push
    is allowed ONLY from the controller box (box-class marker == "controller"
    AND unix user == "airuleset"). When False, this is a no-op."""
    import cli_fleet
    if not cli_fleet.CONTROLLER_CUTOVER_DONE:
        return
    import airuleset
    from watchdog.reaper import default_box_class
    box_class = default_box_class()
    # pwd-based, never the env-spoofable getpass/USER source (#839 rule).
    unix_user = airuleset._current_user()
    if os.environ.get("AIRULESET_CONTROLLER_OVERRIDE") == "1":
        print("  ⚠ CONTROLLER_OVERRIDE=1: push-origin guard bypassed "
              f"(box_class={box_class!r}, user={unix_user!r})", file=sys.stderr)
    elif box_class != "controller" or unix_user != "airuleset":
        print(f"  ✘ Push REFUSED: this box (class={box_class!r}, "
              f"user={unix_user!r}) is not the controller. "
              "Push is allowed only from airuleset@controller (#870). "
              "Override: AIRULESET_CONTROLLER_OVERRIDE=1",
              file=sys.stderr)
        sys.exit(1)


def _apply_root_legs():
    """Push steps 4-5 (#1469: also after a failed remote deploy)."""
    import airuleset  # #433 L-E: via the facade
    # 4. Shared-stream guards (#775, subdev). Every leg is NON-FATAL + LOUD (#659).
    print(f"\n{'=' * 50}")
    print("Applying shared-stream resource guardrails (#775)...")
    try:
        airuleset.provision_shared_stream_guards()
    except Exception as e:  # noqa: BLE001 — best-effort, never break the push
        print("  ⚠ RESOURCE-GUARDS step error (non-fatal): %r" % e, file=sys.stderr)
    # 5. The root legs: root ssh on subdev/gk, `sudo -n` on dev1/dev2 (#1223).
    print(f"\n{'=' * 50}")
    print("Applying disk-guard root/system legs (#841)...")
    try:
        airuleset.provision_disk_guard_root()
    except Exception as e:  # noqa: BLE001 — best-effort, never break the push
        print("  ⚠ DISK-GUARD-ROOT step error (non-fatal): %r" % e, file=sys.stderr)
    print("Applying peer channel root legs (#1266)...")
    try:
        __import__("cli_peer_channel").provision_peer_channel_root()
    except Exception as e:  # noqa: BLE001 — best-effort, never break the push
        print("  ⚠ PEER-CHANNEL-ROOT step error (non-fatal): %r" % e, file=sys.stderr)
    print("Applying newlevel remote-writer root legs (#1431)...")
    try:
        __import__("cli_newlevel_writer").provision_root()
    except Exception as e:  # noqa: BLE001 — best-effort, never break the push
        print("  ⚠ NEWLEVEL-WRITER-ROOT step error (non-fatal): %r" % e, file=sys.stderr)
    print("Applying remoteos-call root legs (#1500)...")
    try:
        __import__("cli_remoteos_call").provision_root()
    except Exception as e:  # noqa: BLE001 — best-effort, never break the push
        print("  ⚠ REMOTEOS-CALL-ROOT step error (non-fatal): %r" % e, file=sys.stderr)
    print("Applying the shared build tools (#1551)...")
    try:
        __import__("cli_toolchain_root").provision_root()
    except Exception as e:  # noqa: BLE001 — best-effort, never break the push
        print("  ⚠ TOOLCHAIN-ROOT step error (non-fatal): %r" % e, file=sys.stderr)


def cmd_push(args):
    """Push to GitHub and deploy to all remote machines.

    Fail-closed: `ruff check .` runs FIRST, then the full test suite — a lint
    error or a single failing test aborts the push (and therefore the dev2
    deploy) so unlinted/untested code never ships. `git push` here is an
    internal subprocess call, so the PreToolUse pre-push-lint.sh hook (which
    only fires for a real Bash `git push` tool invocation) never sees this
    flow — this in-process gate is what actually protects it (issue #7)."""
    import subprocess
    import airuleset  # #433 L-E: cmd_install resident + REMOTE_HOSTS in cli_fleet, via facade

    # #972: refuse when REPO_DIR is a worktree path — symlinks would dangle.
    airuleset._check_worktree_repo_dir("push")

    # #870 F3: the push-origin guard runs at main()'s dispatch site (it is a
    # CLI-invocation policy), NOT here — unit tests under both runners drive
    # cmd_push directly to exercise deploy wiring (Fable review RED-2).

    # 0a. Lint the whole repo — fail-closed before any push/deploy. Unlike the
    # PreToolUse hook (which lints only the files a real `git push` command
    # changed), this runs from inside the process itself, so a whole-repo
    # check is the only way to guarantee it; keep it fast by keeping the repo
    # clean (see the ruff cleanup commit for #7 — this is cheap post-cleanup).
    print("Running ruff check (fail-closed before push)...")
    try:
        ruff_result = subprocess.run(
            ["ruff", "check", "."],
            cwd=str(REPO_DIR),
        )
    except FileNotFoundError:
        print("  RUFF NOT INSTALLED — refusing to push unlinted code.", file=sys.stderr)
        print("  Install ruff (e.g. `pip install ruff` / `pipx install ruff`) and retry.",
              file=sys.stderr)
        sys.exit(1)
    if ruff_result.returncode != 0:
        print("  RUFF FAILED — refusing to push unlinted code.", file=sys.stderr)
        sys.exit(1)
    print("  Ruff clean.")

    # 0b. Pass A — runner-shape: the CI-mirroring hermetic subset under a
    # clean HOME, serial pytest, exact CI argv (#875). Catches env-coupled
    # test failures BEFORE they burn a 15-min CI cycle. Pass B (the existing
    # unittest run) follows only when Pass A is green.
    import tempfile
    print("Running Pass A (runner-shape, clean HOME, CI hermetic subset)...")
    if _run_pass_a(REPO_DIR) != 0:
        print("  PASS A FAILED (runner-shape, clean HOME) — refusing to push. "
              "The CI hermetic subset is red under a runner-like env.",
              file=sys.stderr)
        sys.exit(1)
    print("  Pass A clean.")

    # 0c. Pass B — Run the full test suite (existing) — fail-closed before
    # any push/deploy.
    print("Running Pass B (full test suite, real env)...")
    # #271: `deliver_with_stash`/`_send_goal_verified` persist non-empty
    # input-box content to `watchdog.draft_rescue_dir()` (default
    # `~/.claude/draft-rescue/`) BEFORE any keystroke — and the live
    # systemd api-watchdog timer executes THIS repo's working tree every
    # 60s on this box, so a test process writing into the REAL directory
    # would be indistinguishable from production activity. Rather than
    # isolate every one of the ~19 test files whose fixtures transitively
    # reach these two functions via `run_once`, point the WHOLE test-suite
    # subprocess at one throwaway directory here — `AIRULESET_DRAFT_RESCUE_DIR`
    # is `draft_rescue_dir()`'s own env-override, so this is the single
    # place that has to know it exists.
    with tempfile.TemporaryDirectory() as _rescue_tmp, \
            tempfile.TemporaryDirectory() as _lock_tmp, \
            tempfile.TemporaryDirectory() as _suite_tmp:
        test_env = dict(os.environ)
        test_env["AIRULESET_DRAFT_RESCUE_DIR"] = str(
            Path(_rescue_tmp) / "draft-rescue")
        # #400 owner kill-switch: the pre-push suite must stay green on a
        # box whose owner has genuinely disabled the compact/goal jobs --
        # the flag files are production state, not test state.
        test_env["AIRULESET_TEST_IGNORE_DISABLE"] = "1"
        # #385: `tests/test_autopilot_lock.py` spawns a REAL `autopilot-lock`
        # CLI subprocess on every test, against a fresh never-reused repo
        # path — without this, every push leaves a permanent orphaned lock
        # (plus `.mutex`/symlink/directory artifacts) in the REAL system
        # `/tmp`. `tests/conftest.py`'s `_isolate_autopilot_lock_dir` covers
        # a `pytest`-direct run; `conftest.py` is NOT read by `unittest
        # discover` at all, so this is the single place that has to know
        # `AIRULESET_AUTOPILOT_LOCK_DIR` exists for THIS subprocess.
        test_env["AIRULESET_AUTOPILOT_LOCK_DIR"] = str(
            Path(_lock_tmp) / "autopilot-lock")
        # #486 G1: the session-heartbeat producer (watchdog/session_status.py),
        # now invoked by the notify-discord-pending / notify-compact-subagent-
        # boundary / session-start-fetch hooks, writes
        # ~/.claude/session-status/<sid>.json via AIRULESET_SESSION_STATUS_DIR.
        # Existing TestCase tests that spawn those hooks would otherwise litter
        # the REAL home under `unittest discover` (which does not read
        # conftest.py's own isolation fixture) — same single-place-that-knows
        # rule as the two env-overrides above.
        test_env["AIRULESET_SESSION_STATUS_DIR"] = str(
            Path(_lock_tmp) / "session-status")
        # #687 (dual-coverage): notify.content_dedup_claim's shared ✅ dedup
        # store defaults to the system tempdir; point the discover-gate run at a
        # per-run dir so it never touches the real /tmp store. NOTE this is a
        # per-RUN floor only — the store's key is deliberately shared for an
        # identical payload, so colliding TestCase files ALSO isolate it
        # per-test in their own setUp (conftest.py covers the pytest path).
        test_env["AIRULESET_CONTENT_DEDUP_DIR"] = str(
            Path(_lock_tmp) / "content-dedup")
        # #804 (dual-coverage): watchdog.roster writes ~/.claude/goal-roster.json
        # by default; a goal_lane_sweep integration test that upserts an armed
        # pane / logs a DEAD-SESSION would litter the REAL home under `unittest
        # discover` (which never reads conftest.py's own isolation fixture) —
        # same single-place-that-knows rule as the overrides above.
        test_env["AIRULESET_GOAL_ROSTER_PATH"] = str(
            Path(_lock_tmp) / "goal-roster.json")
        # #858 re-review (dual-coverage): mdreview_cadence writes
        # ~/.claude/mdreview-cadence.json by default; same pattern as the
        # goal-roster isolation above.
        test_env["AIRULESET_MDREVIEW_STATE_PATH"] = str(
            Path(_lock_tmp) / "mdreview-cadence.json")
        # #1012 (dual-coverage): the exec-marker STATE dir seam. conftest.py's
        # per-run redirect is pytest-only and NEVER read by `unittest discover`,
        # so this is the single place the discover-gate run is isolated off the
        # LIVE /tmp marker family — a synthetic-clock `run_once` test sweeps
        # Job 22 markers, and without this it would delete real /tmp markers
        # (fresh test markers AND live sessions' granted one-shots) mid-gate.
        # The dir MUST EXIST: both hooks + the sweeper validate `-d`/`-w` and
        # fall back to /tmp otherwise, which would re-open the bug during the
        # gate.
        _exec_state = Path(_lock_tmp) / "main-exec-state"
        _exec_state.mkdir(parents=True, exist_ok=True)
        test_env["AIRULESET_MAIN_EXEC_STATE_DIR"] = str(_exec_state)
        # #1087 (b) (dual-coverage): `_union_open_issues` now tries an ETag-cached
        # REST snapshot before the per-qual GraphQL search. That new live-gh
        # boundary is unmocked by the ~40 hermetic quals tests (they mock only
        # `_gh_out`), so force the GraphQL-fallback path for the whole suite via
        # the code's own operability kill-switch. conftest.py's autouse fixture
        # covers a pytest-direct run; `unittest discover` never reads it.
        test_env["AIRULESET_QUALS_NO_SNAPSHOT"] = "1"
        # #1190: `unittest discover` never sets PYTEST_CURRENT_TEST, so every
        # "refuse the real default under test" guard keyed on it (the disk-guard
        # filer, the #1195 reclaim guard, the #1190 timer guard) was OFF for the
        # whole push gate. Carry the same marker pytest sets for every test.
        test_env["PYTEST_CURRENT_TEST"] = "airuleset push Pass B (unittest discover)"
        # #972 REOPEN (dual-coverage): a test that performs a REAL install writes
        # `Path.home()/.claude`. `unittest discover` never reads conftest.py, so
        # point the WHOLE gate subprocess at a per-run isolated HOME — the
        # invariant backstop that NO gate run can ever write the real ~/.claude
        # (the 2026-09-11 incident). Seeded with a `.gitconfig` (safe.directory)
        # exactly like Pass A's `_runner_shape_env`, so `git -C <repo>` inside the
        # suite never dies `fatal: detected dubious ownership` under the relocated
        # HOME (#683). Box-bound tests self-isolate their own HOME (tmux/uid-bound,
        # not process-HOME-bound), and Pass A already proves the hermetic subset
        # is HOME-relocation-safe, so this narrows nothing the gate needs.
        _suite_home = Path(_lock_tmp) / "suite-home"
        (_suite_home / ".config").mkdir(parents=True, exist_ok=True)
        (_suite_home / ".gitconfig").write_text(
            "[safe]\n\tdirectory = %s\n\tdirectory = %s\n"
            % (str(REPO_DIR), str(REPO_DIR / ".git")))
        test_env["HOME"] = str(_suite_home)
        test_env["XDG_CONFIG_HOME"] = str(_suite_home / ".config")
        # XDG parity with Pass A's _runner_shape_env (review BLUE): keep a test's
        # cache/data writes under the relocated HOME too, never the real ~/.cache.
        test_env["XDG_CACHE_HOME"] = str(_suite_home / ".cache")
        test_env["XDG_DATA_HOME"] = str(_suite_home / ".local" / "share")
        # #548 CORE (dual-coverage): conftest.py's session-scoped tempfile
        # redirect is pytest-only and is NEVER read by `unittest discover`, so
        # this is the single place the push gate's own ~459 raw
        # `tempfile.mkdtemp`/`mkstemp` call sites are contained — point the
        # WHOLE subprocess at a per-run TMPDIR removed on context exit.
        test_env["TMPDIR"] = str(_suite_tmp)
        test_env["AIRULESET_TMUX_SOCK"] = str(Path(_suite_tmp) / "tmux-none" / "default")  # #1256
        test_env[cli_ssh_password.ENV_OVERRIDE] = cli_ssh_password.fake_file_for_suite(_lock_tmp)  # #1236
        # #629: bracket the suite subprocess (as tightly as possible) with a tracked-
        # tree content fingerprint so a concurrent integration mutating the shared
        # checkout MID-RUN is reported as its own cause, not as a test failure.
        _fp_before = _tracked_tree_fingerprint(REPO_DIR)
        test_result = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
            cwd=str(REPO_DIR), env=test_env, stdin=subprocess.DEVNULL,  # not push's stdin (#1137)
        )
        _fp_after = _tracked_tree_fingerprint(REPO_DIR)
        # #548 point 3 — measure the leak INSIDE the with (before _suite_tmp is
        # removed); the per-run dir is unique + private to this subprocess, so
        # its leftover count is the suite's litter with zero shared-box noise.
        _litter_ok, _litter_count = _check_push_tmpdir_litter(_suite_tmp)
    # #629: classify tree-moved / tests-failed / clean (precedence + rationale
    # in _classify_push_gate_outcome). A tree-moved verdict is reported FIRST so
    # the race never masquerades as a regression; the litter guard (#548) stays
    # its own branch below, reached only after a clean verdict, so tree-moved
    # beats it too.
    _gate_ok, _gate_reason, _gate_msg = _classify_push_gate_outcome(
        test_result.returncode, _fp_before, _fp_after)
    if not _gate_ok:
        print(_gate_msg, file=sys.stderr)
        sys.exit(1)
    if not _litter_ok:
        print("  TMPDIR LITTER GUARD: the test suite leaked %d entries into its "
              "per-run TMPDIR (cap %d) — a `tempfile.mkdtemp` without cleanup "
              "regression (#548). Fix the leaking test(s) (addCleanup / "
              "TemporaryDirectory) or raise AIRULESET_PUSH_TMPDIR_LITTER_CAP "
              "deliberately." % (_litter_count, _effective_push_tmpdir_cap()),
              file=sys.stderr)
        sys.exit(1)
    print(_gate_msg)

    # 1. Push to GitHub
    print("\nPushing to GitHub...")
    result = subprocess.run(
        ["git", "push", "origin", "main"],
        cwd=str(REPO_DIR),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"  FAILED: {result.stderr.strip()}")
        sys.exit(1)
    print(f"  {result.stdout.strip() or result.stderr.strip()}")

    # #263: `failed` accumulates every remote (and now the local install
    # itself) that did NOT deploy cleanly. An adversarial review of the
    # first version of this timeout fix caught a real regression it
    # introduced: BEFORE, an uncaught TimeoutExpired propagated out of
    # cmd_push() with a loud traceback and a non-zero exit — impossible to
    # miss. The `continue` in the deploy helper below (needed so one slow remote can't abort
    # deployment to every REMAINING host) turned that into a single line
    # among hundreds, with the run still ending "All deployments complete."
    # at exit 0 — a SILENT partial deploy. Tracking every failure and
    # exiting non-zero if any occurred restores the "impossible to miss"
    # property without reintroducing the abort-the-whole-loop defect.
    failed = []
    # #341: host NAMES whose deploy leg failed with a genuine ssh AUTH
    # failure this run ("Permission denied" — never a timeout, never a
    # plain remote-command failure, both of which mean auth actually
    # succeeded). Passed to provision_subdev_soniox_key() in the deploy helper below so it never
    # opens a SECOND connection against an account already proven
    # unprovisioned/unreachable this run — contacting the same known-bad
    # account twice (once here, once again independently in the soniox
    # phase) is what compounded the fail2ban risk this set exists to close.
    auth_failed = set()

    # 2. Install locally
    # Adversarial-review CRITICAL finding (plugin-marketplace fix,
    # 2026-08-06): cmd_install() can now sys.exit(1) on a still-failing
    # managed-plugin install (script-failure-policy). Left uncaught here,
    # that SystemExit propagated straight out of cmd_push() BEFORE the
    # remote-deploy loop below ever ran — git had ALREADY pushed to
    # GitHub by this point, so main would advance and ZERO of the 9 remote
    # hosts (including montalu2/montalu3/montalu4, the very accounts this
    # fix exists for) would ever deploy it. Give the local step the exact
    # same "track it, keep going" treatment the remote loop already gets.
    print("\nInstalling locally...")
    try:
        airuleset.cmd_install(args)
    except SystemExit as e:
        if e.code:
            print(f"  FAILED: local install exited {e.code} — continuing to remotes")
            failed.append(("local(dev1)", "install rc=%s" % e.code))

    try:
        _deploy_to_all_remotes(failed, auth_failed)
    except SystemExit as e:   # #1469: a failed remote (exit 1) never skips the root legs
        if e.code == 1:
            with contextlib.suppress(SystemExit):   # a leg never rewrites the exit code
                _apply_root_legs()
        raise
    _apply_root_legs()

    # 6. Context-baseline push summary (#857) — a read-only call, never blocks
    try:
        summary = airuleset.push_summary_line()
        print(f"\n{summary}")
    except Exception as e:  # noqa: BLE001 — never break the push
        print(f"  context-baseline: error ({type(e).__name__})",
              file=sys.stderr)
