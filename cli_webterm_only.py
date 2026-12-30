"""Webterm-only SSH access management (#869) — self-contained leaf.

Owner directive (2026-09-04, present, verbatim): "priamy pristup cez ssh bude
uz len fallback pre mna a mareka, david a dominika nech vedia robit len cez
webterm!!"

Manages ``~/.ssh/authorized_keys`` for WEBTERM_ONLY_USERS (david1-8, dominika)
DECLARATIVELY — the desired-state key set is rendered on every install/push,
foreign keys are quarantined (never destroyed), and a structural lockout guard
refuses to write ANY set that lacks the fleet push pubkey.

DELIBERATELY SEPARATE from ``cli_owner_keys.py`` (#653) — that module's ONE
load-bearing guarantee is structural append-only (lockout impossible BY
CONSTRUCTION); this module manages an EXACT desired set (remove + add), which
is a fundamentally different contract.  Two contracts = two leaves.

SAFETY invariants (test-locked):
  * STRUCTURAL REFUSAL: the desired set is never written if it is empty OR
    if ``FLEET_PUSH_PUBKEY``'s blob is absent — the push connection that
    authenticated this install is structurally safe.
  * QUARANTINE: foreign keys → ``authorized_keys.airuleset-removed-<ts>``
    (0600, created BEFORE the live write); the previous whole file →
    ``authorized_keys.airuleset-prev-<ts>``.  Never destroyed.
  * ATOMIC: ``os.replace()`` of a fully-written temp file — no in-place
    truncate.
  * AUDIT: removed keys logged as COMMENT + ssh-keygen FINGERPRINT only,
    never the raw base64 blob.
  * PUBLIC keys only — no private key material ever touches this module.
"""
import os
import subprocess
import sys
import time
from collections import namedtuple
import cli_webterm_profiles as _profiles   # #1457: a stdlib-only leaf


# ---------------------------------------------------------------------------
# Public-key constants (PUBLIC material, safe to commit)
# ---------------------------------------------------------------------------

# The fleet push pubkeys — a TUPLE so the lockout guard structurally refuses
# to write any authorized_keys that lacks ALL members' blobs.  During a key
# rotation (F1, #870) this tuple holds BOTH the old and new key; after the
# rotation completes (F3 cutover) it collapses to ``(new,)``.
#
# Member 0 = the CURRENT (old) key, read from
# ``~/.secrets/gatekeeper_access_ed25519.pub`` on dev1 (the maintainer box).
# F1: append the new pubkey here as member 1
FLEET_PUSH_PUBKEYS = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGyVa+vk1mN9ZDh9VeBCOGx4r1OVGmcb5n67md"
    "t+R3Q/ gatekeeper-access dev1->odoo-gatekeeper",
    # F1 new push key (generated on airuleset box, #870)
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGOHYeG/kHVSzo+k0d9fDHRbGKIN9lMhs2nX"
    "5loR3/AP airuleset-push@airuleset #870",
)

# Backwards-compatible alias — the first member IS the old single pubkey.
FLEET_PUSH_PUBKEY = FLEET_PUSH_PUBKEYS[0]

# The webterm david lane pubkey — the key the webterm david gateway uses to
# loopback-ssh between david1-8 accounts on subdev.  Read from subdev's
# ``~david1/.ssh/authorized_keys`` (the ``webterm_david@subdev #612`` entry,
# manual go-live 2026-09-04; fingerprint verified 2026-09-05).
WEBTERM_DAVID_LANE_PUBKEY = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOTvH3uji2CCX/+2QAiE3UWS0GzCz"
    "++pRQ2t6cf+CmQd webterm_david@subdev #612"
)


# #870 F4b: controller lane per-human forced-command pubkeys. Minted on the
# controller 2026-09-06 as ``~/.secrets/webterm_<human>_ed25519`` (0600).
# Dict of {human: pubkey_line} where pubkey_line is a bare
# "ssh-ed25519 AAAA... comment" (options are prepended by desired_keys_for_user).
# Split-string-literal pattern: the WEBTERM_DAVID_LANE_PUBKEY precedent.
WEBTERM_CONTROLLER_LANE_PUBKEYS = {
    "zbynek": (
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHKrqw6/6j2laDxFTd8C1oq2eT9R"
        "LqBhVaaU7pz+3vcW webterm-zbynek-controller"
    ),
    "david": (
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDiUI2LEHPhKoNQt+KhO1ZmXg79g"
        "HXUZqXXxufvtWAUp webterm-david-controller"
    ),
    "marek": (
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICML2bKom1DPnvjHSArpISPVXDeP"
        "s9HxQglfm7CaHSoz webterm-marek-controller"
    ),
    # #1432: minted on the controller 4.12.2026 (~/.secrets/webterm_patrik_ed25519);
    # his only tab is sn-patrik@subdev.
    "patrik": (
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ9hnHHvveciRNU8vFtF2rmlniH6"
        "vlLglFMzeX1LYsaG webterm-patrik-controller"
    ),
    # #1553: minted on the controller 24.12.2026 (~/.secrets/webterm_dominika_ed25519);
    # the only target is newlevel@dev2, the presenter window.
    "dominika": (
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOyUYoamoor8GYQ1Uc3SN8WMQvHG"
        "nlaqhgjyizoxe1fq webterm-dominika-controller"
    ),
    # #1583: minted on the controller 26.12.2026 (~/.secrets/webterm_alex_ed25519);
    # the only target is wall-songs@dev1.
    "alex": (
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIC6Xy4nxyBQ80Y4VBNja5IaTGjOk"
        "Ly4OLN+d4A1RVLAa webterm-alex-controller"
    ),
    # #1638: minted on the controller 30.12.2026 (~/.secrets/webterm_stepan_ed25519);
    # the only target is shading@dev1.
    "stepan": (
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKTFX9bSDOJnftqdrPvPQ2GHDDr+NY62"
        "PWuzuayllVnF webterm-stepan-controller"
    ),
}

# #870 incident 2 fix: which webterm-only user accounts each human's
# controller connects to.  Derived from WEBTERM_DASHBOARD_TABS — zbynek's
# dashboard has david1-8 tabs (#934, #1341); david's has david1-8; a DERIVED
# dashboard (#1457: marek) has its base human's.  Test-locked against drift.
_CONTROLLER_LANE_WEBTERM_ONLY_TARGETS = {
    "zbynek": frozenset({"david1", "david2", "david3", "david4",
                         "david5", "david6", "david7", "david8"}),  # #1341
    "david": frozenset({"david1", "david2", "david3", "david4",
                        "david5", "david6", "david7", "david8"}),  # #1341
}
_CONTROLLER_LANE_WEBTERM_ONLY_TARGETS.update((h, _CONTROLLER_LANE_WEBTERM_ONLY_TARGETS[b])
                                             for h, b in _profiles.DASHBOARD_DERIVED_FROM.items())

# ---------------------------------------------------------------------------
# Options-aware authorized_keys parser (#870 F4a D5)
# ---------------------------------------------------------------------------

SSH_KEY_TYPES = frozenset({
    "ssh-ed25519", "ssh-rsa", "ssh-dss",
    "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
    "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com",
})

AuthorizedKey = namedtuple("AuthorizedKey", "options key_type blob comment")


def parse_authorized_key(line):
    """Parse an authorized_keys line into ``AuthorizedKey(options, key_type,
    blob, comment)``. Detection: scan whitespace-split fields left-to-right;
    the FIRST field matching ``SSH_KEY_TYPES`` is the key type. Everything
    before it (if any) is the options prefix — which may contain spaces inside
    quoted ``command="..."`` values. Returns ``AuthorizedKey(None, ...)`` for a
    plain key line without options."""
    parts = (line or "").split()
    if len(parts) < 2:
        return AuthorizedKey(None, None, None, "")
    for i, field in enumerate(parts):
        if field in SSH_KEY_TYPES:
            options = " ".join(parts[:i]) if i > 0 else None
            key_type = field
            blob = parts[i + 1] if i + 1 < len(parts) else None
            comment = " ".join(parts[i + 2:]) if i + 2 < len(parts) else ""
            return AuthorizedKey(options, key_type, blob, comment)
    return AuthorizedKey(None, parts[0], parts[1] if len(parts) > 1 else None,
                         " ".join(parts[2:]) if len(parts) > 2 else "")


def _key_blob(line):
    """The base64 key BLOB — the unique-per-key token the whole idempotency +
    foreign-key detection keys on. Options-aware: delegates to
    ``parse_authorized_key`` so ``restrict,pty,... ssh-ed25519 AAAA...`` lines
    return the blob, not the options prefix. Returns None for malformed/blank."""
    return parse_authorized_key(line).blob


def _key_comment(line):
    """The trailing comment of an authorized_keys line, or ''. Options-aware."""
    return parse_authorized_key(line).comment


def _write_0600(path, content):
    """Write ``content`` to ``path`` with mode 0600 from the start — no umask
    window (os.open with O_CREAT|O_TRUNC at 0600, not open() then chmod)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)


def _fingerprint(line, run=None):
    """ssh-keygen fingerprint of a key line (comment + fingerprint ONLY —
    never the raw blob).  Returns the fingerprint string or '(unavailable)'."""
    run = run or subprocess.run
    try:
        r = run(
            ["ssh-keygen", "-lf", "-"],
            input=line.strip() + "\n",
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except Exception as e:  # noqa: BLE001
        print("  webterm-only keys: fingerprint failed: %s" % e,
              file=sys.stderr)
    return "(unavailable)"


# ---------------------------------------------------------------------------
# Desired-set builder
# ---------------------------------------------------------------------------

def _webterm_only_user_to_human(user):
    """Map a webterm-only account name to its human's lane key.
    david1-8 -> "david", else None (the dominika lane was retired, #1426: her
    account keeps only the fleet push + owner keys)."""
    if user.startswith("david") and user[5:].isdigit():
        return "david"
    return None


def lane_key_line(entry, pubkey):
    """The line for one inventory entry, `window_dir` (#1553) included."""
    return _controller_lane_key_line(entry["preferred"], pubkey, start_dir_chain=entry.get("start_dir_chain"),
                                     account=entry["user"], window_dir=entry.get("window_dir"))


def _controller_lane_key_line(user, pubkey, start_dir_chain=None, account=None, window_dir=None):
    """Build an options-prefixed authorized_keys line for a controller lane
    key. The forced command attaches the user's own tmux session via
    ``_remote_command(preferred=user, start_dir_chain=...)``.
    Shape: ``restrict,pty,command="..."`` — ``pty`` is load-bearing (#661
    go-live lesson: bare ``restrict`` kills the PTY).

    #960+#961: ``start_dir_chain`` threads to ``_remote_command`` so the
    forced command opens in the correct project dir (e.g. ``devel/claudy``
    for the claudy tab). #1202: ``account`` (default ``user``) keys declared windows."""
    from cli_webterm import _remote_command
    cmd = _remote_command(user, start_dir_chain=start_dir_chain, user=account or user, window_dir=window_dir)
    # Escape for authorized_keys command="..." format
    escaped_cmd = cmd.replace("\\", "\\\\").replace('"', '\\"')
    return 'restrict,pty,command="%s" %s' % (escaped_cmd, pubkey)


def desired_keys_for_user(user):
    """Return the SORTED list of authorized_keys lines for a webterm-only
    account.  Raises ValueError for a non-webterm-only user."""
    from cli_fleet import WEBTERM_ONLY_USERS
    if user not in WEBTERM_ONLY_USERS:
        raise ValueError("not a webterm-only user: %r" % user)

    from cli_owner_keys import OWNER_PUBKEYS

    keys = list(FLEET_PUSH_PUBKEYS)
    keys.extend(OWNER_PUBKEYS)

    # david1-8 get the subdev lane key
    if user.startswith("david") and user[5:].isdigit():
        keys.append(WEBTERM_DAVID_LANE_PUBKEY)

    # Controller lane keys with forced-command options (#870 F4b + incident 2
    # fix): a user gets its own human's controller key (baseline — e.g.
    # david1 gets the david controller key) AND keys from any OTHER
    # human whose dashboard connects to this user (e.g. david1 also gets the
    # zbynek controller key, because zbynek's dashboard has a david1 tab).
    humans_for_user = set()
    own_human = _webterm_only_user_to_human(user)
    if own_human:
        humans_for_user.add(own_human)
    for human, targets in _CONTROLLER_LANE_WEBTERM_ONLY_TARGETS.items():
        if user in targets:
            humans_for_user.add(human)
    for human in sorted(humans_for_user):
        if human in WEBTERM_CONTROLLER_LANE_PUBKEYS:
            pubkey = WEBTERM_CONTROLLER_LANE_PUBKEYS[human]
            keys.append(_controller_lane_key_line(user, pubkey))

    # Sort by blob for deterministic output
    keys.sort(key=lambda k: _key_blob(k) or "")
    return keys


def append_controller_lane_pubkey_command(user, key_line, ssh_dir=None):
    """#870 F4a D6 (+ #961 follow-on): render a shell command that
    APPENDS-OR-REFRESHES an options-bearing key on a NON-webterm-only
    target's authorized_keys, keyed on the key BLOB. NEVER a desired-set
    rewrite (that is for webterm-only targets only — a desired-set rewrite
    on a non-webterm-only target is one-bug-from-lockout, F1 ruling).

    Three cases, all keyed on the blob (never the whole line):
      1. blob ABSENT              -> appended (unchanged from #870 F4a D6).
      2. blob present, line MATCHES byte-for-byte -> no-op.
      3. blob present, line DIFFERS (stale options/comment) -> the ONE
         matching line is REPLACED in place: a whole-file
         ``authorized_keys.airuleset-prev-<ts>`` backup is written FIRST,
         then a ``authorized_keys.airuleset-new-<ts>`` is built by copying
         every OTHER line verbatim (foreign lines, other managed blobs,
         comments, ordering — all untouched) and swapping in the desired
         line for the stale one, then ``mv``'d into place atomically.

    Root cause of case 3 (#961 follow-on, live 2026-09-09): the original
    D6 writer was idempotent ONLY on the blob — a key already present with
    STALE options (e.g. the pre-#961 forced command, missing the -c
    cwd-chain fix) printed "already in $AK — no-op" forever and never
    picked up a later options change. montalu1-8 / miva1 / gk zbynek+marek
    keys were all stuck this way.

    The key_line MAY carry options (e.g. ``restrict,pty,command="..."``);
    the whole line is written verbatim. Returns the shell script string.

    The script runs on the REMOTE (over ssh), so ``~`` is expanded by the
    remote shell via ``$HOME`` (double-quoted, never single-quoted — single
    quotes suppress tilde expansion). ``set -euo pipefail`` per
    script-failure-policy.md. Key line and comment are shell-escaped via
    ``printf '%s'`` / a shell variable to avoid injection from
    ``command="..."`` options containing quotes. Never ``| grep -q`` (a
    not-found grep -q as the LAST stage of a pipe would abort the whole
    script under ``set -euo pipefail`` unless carefully guarded) — every
    grep here is either the direct condition of an ``if`` or the guaranteed
    match captured right after that ``if`` already proved it exists."""
    import shlex as _shlex
    if ssh_dir is None:
        ssh_dir = "$HOME/.ssh"
    ak = parse_authorized_key(key_line)
    if not ak.blob:
        raise ValueError("key_line has no parseable blob: %r" % key_line)
    escaped_key = _shlex.quote(key_line.rstrip("\n"))
    escaped_comment = _shlex.quote(ak.comment or "(no comment)")
    return (
        "set -euo pipefail\n"
        "# airuleset:managed append-or-refresh key (#961 follow-on / #870 F4a D6)\n"
        'mkdir -p "%(ssh_dir)s" && chmod 700 "%(ssh_dir)s"\n'
        'AK="%(ssh_dir)s/authorized_keys"\n'
        "BLOB=%(blob)s\n"
        "DESIRED=%(key_line)s\n"
        'EXISTING=""\n'
        'if [ -f "$AK" ] && grep -qF "$BLOB" "$AK"; then\n'
        '  EXISTING=$(grep -F "$BLOB" "$AK" | head -n1)\n'
        "fi\n"
        'if [ -z "$EXISTING" ]; then\n'
        "  printf '%%s\\n' \"$DESIRED\" >> \"$AK\"\n"
        '  chmod 600 "$AK"\n'
        "  echo \"  appended key (%(comment)s) to $AK\"\n"
        'elif [ "$EXISTING" = "$DESIRED" ]; then\n'
        "  echo \"  key (%(comment)s) already in $AK — no-op\"\n"
        "else\n"
        "  TS=$(date +%%s)\n"
        '  cp "$AK" "${AK}.airuleset-prev-${TS}"\n'
        '  chmod 600 "${AK}.airuleset-prev-${TS}"\n'
        "  python3 -c '\n"
        "import sys\n"
        "blob, desired, src, dst = sys.argv[1:5]\n"
        "done = False\n"
        'with open(src, "r") as fh:\n'
        "    lines = fh.readlines()\n"
        'with open(dst, "w") as fh:\n'
        "    for line in lines:\n"
        "        if not done and blob in line:\n"
        '            fh.write(desired.rstrip("\\n") + "\\n")\n'
        "            done = True\n"
        "        else:\n"
        '            fh.write(line if line.endswith("\\n") else line + "\\n")\n'
        "' \"$BLOB\" \"$DESIRED\" \"$AK\" \"${AK}.airuleset-new-${TS}\"\n"
        '  mv "${AK}.airuleset-new-${TS}" "$AK"\n'
        '  chmod 600 "$AK"\n'
        "  echo \"  refreshed key (%(comment)s) in $AK\"\n"
        "fi\n"
    ) % {
        "ssh_dir": ssh_dir,
        "blob": _shlex.quote(ak.blob),
        "key_line": escaped_key,
        "comment": escaped_comment,
    }


def render_authorized_keys(user):
    """Render the full authorized_keys file content for a webterm-only user.
    Returns the string (with trailing newline)."""
    header = (
        "# airuleset:managed — webterm-only (#869); "
        "edits are overwritten by push\n"
    )
    lines = desired_keys_for_user(user)
    return header + "".join(line.rstrip("\n") + "\n" for line in lines)


# ---------------------------------------------------------------------------
# Key manager (runs inside cmd_install on the target, AS the account)
# ---------------------------------------------------------------------------

def manage_webterm_only_keys(
    user=None, ssh_dir=None, run=None, log_dir=None, dry_run=False
):
    """Manage authorized_keys for a webterm-only account.

    Called by ``cmd_install`` when ``getpass.getuser() in WEBTERM_ONLY_USERS``.
    Runs as the account itself — zero extra ssh rounds.

    Returns a dict: ``{"action": "no-op"|"updated"|"error", ...}``.
    """
    run = run or subprocess.run
    # #869 review CRITICAL-1: never getpass.getuser() (reads $USER, spoofable
    # per #839); use pwd.getpwuid for the un-spoofable identity.
    if user is None:
        import pwd
        user = pwd.getpwuid(os.getuid()).pw_name
    if ssh_dir is None:
        ssh_dir = os.path.expanduser("~/.ssh")
    if log_dir is None:
        log_dir = os.path.expanduser("~/.claude")
    ak_path = os.path.join(ssh_dir, "authorized_keys")

    result = {"action": "error", "user": user}

    # 0. GATE: skip non-webterm-only accounts (#869 no-op guarantee, test-locked)
    from cli_fleet import WEBTERM_ONLY_USERS
    if user not in WEBTERM_ONLY_USERS:
        result["action"] = "skipped"
        return result

    # 1. Render desired content
    try:
        desired_content = render_authorized_keys(user)
        desired_lines = desired_keys_for_user(user)
    except ValueError as e:
        msg = "  webterm-only keys: REFUSED for %s — %s" % (user, e)
        print(msg, file=sys.stderr)
        result["reason"] = str(e)
        return result

    # 2. STRUCTURAL REFUSAL: at least ONE fleet push pubkey blob must be in
    # the desired set (during rotation the tuple has 2 members; after cutover 1)
    desired_blobs = {_key_blob(k) for k in desired_lines}
    fleet_blobs = {_key_blob(k) for k in FLEET_PUSH_PUBKEYS} - {None}
    if not fleet_blobs or not (fleet_blobs & desired_blobs):
        msg = ("  webterm-only keys: LOCKOUT GUARD — NO FLEET_PUSH_PUBKEYS "
               "blob in desired set for %s; touching NOTHING" % user)
        print(msg, file=sys.stderr)
        result["reason"] = "lockout-guard: fleet key missing from desired set"
        return result

    if not desired_blobs or not desired_lines:
        msg = ("  webterm-only keys: LOCKOUT GUARD — desired set EMPTY "
               "for %s; touching NOTHING" % user)
        print(msg, file=sys.stderr)
        result["reason"] = "lockout-guard: empty desired set"
        return result

    # 3. Read current file
    current_content = ""
    if os.path.exists(ak_path):
        try:
            with open(ak_path, "r", encoding="utf-8", errors="replace") as fh:
                current_content = fh.read()
        except OSError as e:
            msg = "  webterm-only keys: cannot read %s — %s" % (ak_path, e)
            print(msg, file=sys.stderr)
            result["reason"] = "read-error: %s" % e
            return result

    # Content already matches?
    if current_content == desired_content:
        print("  webterm-only keys: %s — already correct, no-op" % user)
        result["action"] = "no-op"
        return result

    # 4. Partition current lines into managed vs foreign
    foreign_lines = []
    for line in current_content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        blob = _key_blob(stripped)
        if blob and blob not in desired_blobs:
            foreign_lines.append(stripped)

    ts = str(int(time.time()))

    if dry_run:
        print("  webterm-only keys: %s — DRY RUN, %d foreign key(s) "
              "would be quarantined" % (user, len(foreign_lines)))
        result["action"] = "dry-run"
        result["foreign_count"] = len(foreign_lines)
        return result

    # Ensure .ssh dir exists with correct perms
    os.makedirs(ssh_dir, exist_ok=True)
    try:
        os.chmod(ssh_dir, 0o700)
    except OSError as e:
        print("  webterm-only keys: chmod 700 on %s failed (non-fatal): %s"
              % (ssh_dir, e), file=sys.stderr)

    # 5. Quarantine foreign keys BEFORE any live write
    if foreign_lines:
        removed_path = os.path.join(
            ssh_dir, "authorized_keys.airuleset-removed-%s" % ts
        )
        _write_0600(removed_path,
                     "".join(line + "\n" for line in foreign_lines))

    # Save previous whole file
    if current_content:
        prev_path = os.path.join(
            ssh_dir, "authorized_keys.airuleset-prev-%s" % ts
        )
        _write_0600(prev_path, current_content)

    # 6. Write new file atomically via os.replace
    new_path = os.path.join(
        ssh_dir, "authorized_keys.airuleset-new-%s" % ts
    )
    fd = os.open(new_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(desired_content)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        # fd is closed by fdopen; clean up the temp file
        try:
            os.unlink(new_path)
        except OSError as cleanup_err:
            print("  webterm-only keys: temp file cleanup failed: %s"
                  % cleanup_err, file=sys.stderr)
        raise

    os.replace(new_path, ak_path)

    # 7. Audit removed keys — comment + fingerprint ONLY, never blob
    audit_lines = []
    for line in foreign_lines:
        comment = _key_comment(line)
        fp = _fingerprint(line, run=run)
        entry = "REMOVED key: comment=%r fingerprint=%s" % (comment, fp)
        audit_lines.append(entry)
        print("  webterm-only keys: %s — %s" % (user, entry))

    # Write audit log
    if audit_lines:
        log_path = os.path.join(log_dir, "webterm-only-keys.log")
        os.makedirs(log_dir, exist_ok=True)
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                for entry in audit_lines:
                    fh.write("[%s] %s: %s\n" % (ts, user, entry))
        except OSError as e:
            print("  webterm-only keys: audit log write failed (non-fatal): "
                  "%s" % e, file=sys.stderr)

    n_removed = len(foreign_lines)
    n_desired = len(desired_lines)
    print("  webterm-only keys: %s — UPDATED: %d desired key(s), "
          "%d foreign key(s) quarantined" % (user, n_desired, n_removed))
    result["action"] = "updated"
    result["desired_count"] = n_desired
    result["foreign_count"] = n_removed
    return result


# ---------------------------------------------------------------------------
# sshd Match drop-in renderer
# ---------------------------------------------------------------------------

def render_sshd_dropin():
    """Render the sshd Match drop-in content for webterm-only users.
    Returns the file content string."""
    from cli_fleet import WEBTERM_ONLY_USERS

    users_sorted = sorted(WEBTERM_ONLY_USERS)
    return (
        "# airuleset:managed — webterm-only sshd restrictions (#869)\n"
        "# Edits are overwritten by `airuleset.py webterm-only --apply-sshd`\n"
        "Match User %s\n"
        "    PasswordAuthentication no\n"
        "    KbdInteractiveAuthentication no\n"
        "    AuthorizedKeysFile .ssh/authorized_keys\n"
    ) % ",".join(users_sorted)


# The golden content for drift-lock tests
SSHD_DROPIN_PATH = "/etc/ssh/sshd_config.d/60-airuleset-webterm-only.conf"


# ---------------------------------------------------------------------------
# Subdev accounts conf renderer (for hook allowlist derivation)
# ---------------------------------------------------------------------------

def render_subdev_accounts_conf():
    """Render ``~/.claude/airuleset-subdev-accounts.conf`` from REMOTE_HOSTS.

    Format: ``user<TAB>key-basename`` per line (or ``user<TAB>default`` for
    accounts with no pinned identity — the montalu family).

    This conf is the SINGLE source for ``block-subdev-ssh-misuse.sh`` and
    ``block-destructive-remote.sh`` — no Python import per Bash call."""
    from cli_fleet import REMOTE_HOSTS

    # Subdev host IP
    subdev_ip = "100.118.174.27"
    lines = []
    for entry in REMOTE_HOSTS:
        if entry.get("host") != subdev_ip:
            continue
        user = entry["user"]
        identity = entry.get("identity", "")
        if identity:
            basename = os.path.basename(identity)
        else:
            basename = "default"
        lines.append("%s\t%s" % (user, basename))

    # Sort for deterministic output
    lines.sort()
    return "\n".join(lines) + "\n" if lines else ""


# Hardcoded fallback for when the conf is missing (fail-safe: never "allow
# all"). This MUST include dominika (#869) and match the rendered conf.
# Test-locked: hardcoded == rendered.
SUBDEV_ACCOUNTS_FALLBACK = {
    "marek": "gatekeeper_access_ed25519",
    "david1": "gatekeeper_access_ed25519",
    "david2": "gatekeeper_access_ed25519",
    "david3": "gatekeeper_access_ed25519",
    "david4": "gatekeeper_access_ed25519",
    "david5": "gatekeeper_access_ed25519",
    "david6": "gatekeeper_access_ed25519",
    "david7": "gatekeeper_access_ed25519",
    "david8": "gatekeeper_access_ed25519",
    "dominika": "gatekeeper_access_ed25519",
    "simap1": "gatekeeper_access_ed25519",
    "miva1": "gatekeeper_access_ed25519",
    # #1348/#1432: project accounts on subdev use the push key their root bootstrap installs
    "pz-server": "airuleset_push_ed25519",
    "sn-patrik": "airuleset_push_ed25519", "sn-david": "airuleset_push_ed25519",
}


# ---------------------------------------------------------------------------
# Audit (read-only)
# ---------------------------------------------------------------------------

def audit_webterm_only_keys(user, ssh_dir=None, run=None):
    """Audit a webterm-only account's authorized_keys — read-only.

    Returns a dict with findings (unexpected keys, missing keys)."""
    run = run or subprocess.run
    if ssh_dir is None:
        ssh_dir = os.path.expanduser("~/.ssh")
    ak_path = os.path.join(ssh_dir, "authorized_keys")

    result = {"user": user, "findings": []}

    if not os.path.exists(ak_path):
        result["findings"].append("authorized_keys MISSING")
        return result

    try:
        with open(ak_path, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read()
    except OSError as e:
        result["findings"].append("cannot read authorized_keys: %s" % e)
        return result

    try:
        desired_lines = desired_keys_for_user(user)
    except ValueError as e:
        result["findings"].append("cannot build desired set: %s" % e)
        return result

    desired_blobs = {_key_blob(k) for k in desired_lines}
    present_blobs = set()

    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        blob = _key_blob(stripped)
        if not blob:
            continue
        present_blobs.add(blob)
        if blob not in desired_blobs:
            comment = _key_comment(stripped)
            fp = _fingerprint(stripped, run=run)
            result["findings"].append(
                "FOREIGN key: comment=%r fingerprint=%s" % (comment, fp)
            )

    for key_line in desired_lines:
        blob = _key_blob(key_line)
        if blob and blob not in present_blobs:
            comment = _key_comment(key_line)
            result["findings"].append("MISSING key: comment=%r" % comment)

    return result


# ---------------------------------------------------------------------------
# CLI subcommand (#869 lane 2)
# ---------------------------------------------------------------------------

def cmd_webterm_only(args):
    """CLI: ``airuleset.py webterm-only [--audit | --apply-sshd] [--dry-run]``

    --audit:      read-only fleet audit of authorized_keys for each
                  webterm-only user (requires ssh to subdev).
    --apply-sshd: render + apply the sshd Match drop-in on subdev
                  (over ssh -J <gk hop> root@subdev, ``sshd -t``
                  BEFORE reload, fail = restore + NO reload).
    --dry-run:    with --apply-sshd, print the exact script without
                  executing it.
    """
    action = getattr(args, "wt_action", None)
    dry_run = getattr(args, "dry_run", False)

    if action == "audit":
        _cmd_webterm_only_audit()
    elif action == "apply-sshd":
        _cmd_webterm_only_apply_sshd(dry_run=dry_run)
    else:
        # Default: print usage summary
        print("webterm-only: use --audit or --apply-sshd")
        print("  --audit       read-only fleet audit of authorized_keys")
        print("  --apply-sshd  render + apply sshd Match drop-in on subdev")
        print("  --dry-run     (with --apply-sshd) print script, don't run")


def _cmd_webterm_only_audit():
    """Read-only LOCAL audit: check THIS account's authorized_keys against
    the desired set.  Does NOT ssh — run it on the target box itself (via
    ``cmd_install`` or manually).  A fleet-wide audit runs it on each box
    through the deploy loop's existing connection."""
    import pwd
    user = pwd.getpwuid(os.getuid()).pw_name
    from cli_fleet import WEBTERM_ONLY_USERS
    if user not in WEBTERM_ONLY_USERS:
        print("webterm-only audit: %s is not a webterm-only user — nothing to audit" % user)
        return
    print("webterm-only audit: %s" % user)
    result = audit_webterm_only_keys(user)
    findings = result.get("findings", [])
    if findings:
        print("  %d finding(s):" % len(findings))
        for f in findings:
            print("    - %s" % f)
    else:
        print("  OK — authorized_keys matches desired set")


def _cmd_webterm_only_apply_sshd(dry_run=False):
    """Render + apply the sshd Match drop-in on subdev.

    The script:
    1. Renders the drop-in content.
    2. Over ``ssh -J <gk hop> root@subdev``:
       a. Writes a temp file.
       b. ``sshd -t`` validates BEFORE moving into place.
       c. If valid, ``mv`` + reload (Ubuntu ``ssh``, else ``sshd``).
       d. If invalid, REMOVE temp + NO reload.
    3. Read-back: ``sshd -T -C user=<each>`` to verify the Match applies.
    """
    content = render_sshd_dropin()
    dropin_path = SSHD_DROPIN_PATH

    # The gk hop for root@subdev
    gk_host = "100.90.94.41"
    subdev_host = "100.118.174.27"
    subdev_admin_key = "~/.secrets/subdev_admin_ed25519"

    # Build the remote script
    script = (
        "set -euo pipefail\n"
        "DROPIN='%(path)s'\n"
        "TMPF=\"${DROPIN}.airuleset-new\"\n"
        "trap 'rm -f \"$TMPF\"' EXIT\n"
        "cat > \"$TMPF\" <<'DROPIN_EOF'\n"
        "%(content)s"
        "DROPIN_EOF\n"
        "chmod 644 \"$TMPF\"\n"
        "if sshd -t -f /etc/ssh/sshd_config 2>&1; then\n"
        "  # Baseline OK — now apply and re-validate\n"
        "  BACKUP=\"${DROPIN}.airuleset-prev\"\n"
        "  [ -f \"$DROPIN\" ] && cp \"$DROPIN\" \"$BACKUP\"\n"
        "  mv \"$TMPF\" \"$DROPIN\"\n"
        "  if sshd -t -f /etc/ssh/sshd_config 2>&1; then\n"
        "    systemctl reload ssh 2>/dev/null || systemctl reload sshd\n"
        "    echo 'APPLIED: %(path)s reloaded'\n"
        "  else\n"
        "    echo 'RESTORE: sshd -t failed after mv; restoring' >&2\n"
        "    [ -f \"$BACKUP\" ] && mv \"$BACKUP\" \"$DROPIN\" || rm -f \"$DROPIN\"\n"
        "    echo 'RESTORED — NO reload' >&2\n"
        "    exit 1\n"
        "  fi\n"
        "else\n"
        "  echo 'PRE-CHECK FAILED: sshd -t failed before any change' >&2\n"
        "  exit 1\n"
        "fi\n"
    ) % {"path": dropin_path, "content": content}

    # Read-back verification commands
    from cli_fleet import WEBTERM_ONLY_USERS
    readback = ""
    for user in sorted(WEBTERM_ONLY_USERS):
        readback += (
            "echo '--- sshd -T -C user=%s ---'\n"
            "sshd -T -C user=%s 2>&1 | grep -i 'passwordauthentication\\|"
            "kbdinteractiveauthentication\\|authorizedkeysfile' || true\n"
        ) % (user, user)

    full_script = script + readback

    ssh_cmd = (
        "ssh -o StrictHostKeyChecking=no -o BatchMode=yes "
        "-i %(admin_key)s "
        "-J gatekeeper@%(gk)s "
        "root@%(subdev)s"
    ) % {"admin_key": subdev_admin_key, "gk": gk_host, "subdev": subdev_host}

    if dry_run:
        print("DRY RUN: would execute over: %s" % ssh_cmd)
        print("--- script ---")
        print(full_script)
        print("--- end script ---")
        return

    print("Applying sshd drop-in via: %s" % ssh_cmd)
    import shlex
    r = subprocess.run(
        shlex.split(ssh_cmd),
        input=full_script,
        capture_output=True, text=True, timeout=60,
    )
    print(r.stdout)
    if r.stderr:
        print(r.stderr, file=sys.stderr)
    if r.returncode != 0:
        print("FAILED: exit %d" % r.returncode, file=sys.stderr)
        sys.exit(1)
    print("SUCCESS: sshd drop-in applied (read-back above — verify manually)")
