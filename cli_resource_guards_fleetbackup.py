"""#1387 / #1389 — read-only ``fleetbackup`` access on subdev: ``~/uploads`` and
``~/.claude/work-products`` of every shared-stream account, nothing else.

Owner decision 20.11.2026 (airuleset#1380): fleet-backup (dev1) backs up those
two directories of every subdev account. The dev1 key gets no root there: a
``--system`` account whose key runs only the forced command below.

#1389 (design: issue comment 7570135184) replaced #1387's POSIX ACLs, which
left a race no path check can close (a tenant swapping its tree root between
rrsync's check and rsync's open served another tenant's tree, ~26 % of pulls),
with a read AS the account:

* Phase 1 (the forced command, as fleetbackup): a byte allow-list, the
  ``rsync --server --sender`` shape and an allow-list of long options (rrsync
  -ro passes ``--only-write-batch=<any path>``: a write). fleet-backup's
  account discovery (``--list-only`` of ``./``) is served by ``rrsync -ro`` as
  fleetbackup from a root-owned dir of EMPTY dirs named after the /home
  entries, never from ``/home`` (``--list-only`` does not stop a transfer),
  inside the same Landlock domain as phase 2. A
  pull names ONE ``<acct>/uploads/…`` or ``<acct>/.claude/work-products/…`` path
  and re-runs this same file as that account: ``sudo -n -u <acct> /bin/sh
  <wrapper>``, the ONLY command fleetbackup's sudo rule allows.
* Phase 2 (as the account): the same checks again, the account must be who it
  runs as, a symlinked tree is refused, then rrsync runs as the account,
  rooted at the TREE, with no ``HOME`` (rsync reads ``~/.popt``) and
  ``python3 -I`` (no user site), inside a Landlock domain that can read only
  the tree and the system dirs and write nothing (``cli_fleetbackup_confine``:
  the client's filter rules travel inside the rsync protocol, where no argv
  check sees them, and a per-dir merge rule made the sender read
  ``~/.claude/.credentials.json``). So a pull yields only what lies beneath the
  tree it names and what the account itself may read: no cross-tenant leak,
  no leak of the account's other files. A missing tree is served from an empty
  root-owned dir with the original path, so rsync reports "No such file"
  exactly as a home-rooted pull did (fleet-backup's ``absent``).

The push leg (root, inside ``build_apply_script()``) owns the account, its key,
the sudo rule (users from the box's shared-stream markers, minus the #851
paused accounts; a marker is the account's own file, so an account can enrol
only itself), its read-back, probes, and the one-off removal of what #1387
left on the homes (``cli_fleetbackup_acl_cleanup``). Pure renderers.
"""
import os
import shlex

from cli_account_hardening import render_root_path_check
from cli_controller_fleetbackup import MANAGER_FROM, MANAGER_KEY
from cli_owner_vps import _sudoers_install_script
from cli_resource_guards_quota import _render_is_stream_test

FLEETBACKUP_USER = "fleetbackup"
FLEETBACKUP_HOME = "/var/lib/fleetbackup"     # outside /home: no quota loop, no rrsync view
FLEETBACKUP_SHELL = "/bin/sh"                 # sshd runs the forced command via the login shell
FLEETBACKUP_GECOS = "fleet-backup read-only rrsync (airuleset#1387)"
FLEETBACKUP_EMPTY_DIR = FLEETBACKUP_HOME + "/empty"   # the root a missing tree is served from
# The account discovery's root: one EMPTY root-owned dir per pullable account.
FLEETBACKUP_ACCOUNTS_DIR = FLEETBACKUP_HOME + "/accounts"
# The cleanup's record of the homes it finished (root-only).
FLEETBACKUP_CLEANED_DIR = FLEETBACKUP_HOME + "/acl-cleaned"
RRSYNC_PATH = "/usr/bin/rrsync"
RRSYNC_ROOT = "/home"
PYTHON_PATH = "/usr/bin/python3"
SUDO_PATH = "/usr/bin/sudo"
ID_PATH = "/usr/bin/id"
FLEETBACKUP_RRSYNC_WRAPPER_PATH = "/usr/local/lib/airuleset/fleetbackup-rrsync"
FLEETBACKUP_CLEANUP_PATH = "/usr/local/lib/airuleset/fleetbackup-acl-cleanup.py"
FLEETBACKUP_CONFINE_PATH = "/usr/local/lib/airuleset/fleetbackup-confine.py"
# No '.' in the name: sudo's #includedir skips dotted files.
FLEETBACKUP_SUDOERS_PATH = "/etc/sudoers.d/60-airuleset-fleetbackup-rrsync"
FLEETBACKUP_CLEANUP_BUDGET_S = 45             # inside the push's 180 s ssh call; shared per home
FLEETBACKUP_CLEANUP_TIMEOUT_S = 60            # the hard stop behind the cleanup's own budget
FLEETBACKUP_TREES = ("uploads", ".claude/work-products")
# The only long options a pull may carry (what fleet-backup's client sends, plus
# --numeric-ids). Short option clusters carry no path; rrsync checks them. Every
# other long option is refused: rrsync -ro still takes --files-from (names never
# checked), --copy-unsafe-links and --only-write-batch=<any path> (a write).
FLEETBACKUP_ALLOWED_LONG_OPTIONS = ("--list-only", "--ignore-errors", "--safe-links",
                                    "--numeric-ids")
# What #1387 left that the migration push retires (#1389).
FLEETBACKUP_OLD_ACL_SCRIPT = "/usr/local/lib/airuleset/fleetbackup-acl.sh"
FLEETBACKUP_OLD_LOCK = "/run/airuleset-fleetbackup.lock"
FLEETBACKUP_OLD_UNIT = "airuleset-quota-ceiling.service"     # ran the hourly ACL refresh
FLEETBACKUP_OLD_MARK = FLEETBACKUP_HOME + "/.airuleset-withdrawn"
FLEETBACKUP_OLD_WITHDRAW_EXPIRY = "2"
# The deferred exit closing build_apply_script(): the fleetbackup leg ran in its
# own subshell earlier, so its failure never skipped any other guard step.
FLEETBACKUP_DEFERRED_EXIT = (
    '# #1387: the fleetbackup leg\'s exit, deferred until every other step ran\n'
    '[ "${fb_rc:-0}" -eq 0 ] || exit "$fb_rc"')
_RUN_PATH = "/usr/bin:/bin"


def authorized_key_line(wrapper=FLEETBACKUP_RRSYNC_WRAPPER_PATH):
    """fleetbackup's ``authorized_keys`` line on subdev: dev1 only, ``restrict``
    (no pty / forwarding / rc), and the forced wrapper."""
    return ('from="%s",restrict,command="/bin/sh %s" %s fleet-backup-manager@dev1'
            % (MANAGER_FROM, wrapper, MANAGER_KEY))


def module_source(name):
    """An installed helper: the repo module itself, byte for byte."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")) as f:
        return f.read()


def _paused_accounts():
    """#851: accounts the owner froze get no sudo rule (one derivation, the
    disk guard's)."""
    from cli_disk_guard_root import _paused_accounts as paused
    return paused()


def _fill(template, values):
    for name, value in values.items():
        template = template.replace("@@%s@@" % name, shlex.quote(value))
    assert "@@" not in template, "unfilled placeholder in a fleetbackup render"
    return template


_WRAPPER = r'''#!/bin/sh
# Managed by airuleset (#1387, #1389) — fleetbackup's forced command (phase 1, as
# fleetbackup) and, through its ONE sudo rule, the same file run as a
# shared-stream account (phase 2). Only a read of <acct>/uploads/... or
# <acct>/.claude/work-products/... reaches rrsync, and that rrsync runs AS the
# account, rooted at the tree. The client's text is never evaluated.
fb_refuse() { echo "fleetbackup: refused ($1)" >&2; exit 1; }
LC_ALL=C; export LC_ALL
# rrsync splits on every Python \s and honours backslashes, sh only on space,
# tab and newline (#1387 round 3): no other byte, no glob, quote or expansion
case "${SSH_ORIGINAL_COMMAND:-}" in
    *[!A-Za-z0-9\ ._/=,:+-]*) fb_refuse "a character outside the allowed set" ;;
esac
set -- ${SSH_ORIGINAL_COMMAND:-}
[ "${1:-}" = rsync ] && [ "${2:-}" = --server ] && [ "${3:-}" = --sender ] \
    || fb_refuse "not a read-only rsync pull"
shift 3
cmd="rsync --server --sender"
listing=0
while [ "$#" -gt 0 ] && [ "$1" != . ]; do
    case "$1" in
        --list-only) listing=1 ;;
        @@ALLOWED_CASE@@) ;;
        --*) fb_refuse "option $1" ;;
        -*) ;;
        *) fb_refuse "argument before the transfer root" ;;
    esac
    cmd="$cmd $1"
    shift
done
[ "$#" -eq 2 ] || fb_refuse "a pull names exactly one path"
p=$2
me=$(@@ID@@ -un) || fb_refuse "no identity"
if [ "$listing" -eq 1 ] && { [ "$p" = . ] || [ "$p" = ./ ]; }; then
    # fleet-backup's account discovery: empty dirs named after the accounts
    [ "$me" = @@USER@@ ] || fb_refuse "the account listing runs as @@USER_RAW@@ only"
    exec env -i PATH=@@RUN_PATH@@ LC_ALL=C SSH_ORIGINAL_COMMAND="$cmd . $p" \
        @@PYTHON@@ -I -S @@CONFINE@@ @@ACCOUNTS@@ -- @@PYTHON@@ -I @@RRSYNC@@ -ro @@ACCOUNTS@@
fi
case "$p" in */../*|*/..|../*|..) fb_refuse "a .. path" ;; esac
acct=${p%%/*}
case "$acct" in ""|-*|*[!a-z0-9_-]*) fb_refuse "not an account path" ;; esac
rest=${p#"$acct"/}
case "$rest" in
    uploads/*) tree=uploads ;;
    .claude/work-products/*) tree=.claude/work-products ;;
    *) fb_refuse "not inside a backup tree (<acct>/uploads/ or <acct>/.claude/work-products/)" ;;
esac
if [ "$me" = @@USER@@ ]; then
    exec @@SUDO@@ -n -u "$acct" /bin/sh @@SELF@@
fi
# phase 2: as the account itself
[ "$me" = "$acct" ] || fb_refuse "runs as $me, not as $acct"
h=@@ROOT@@/$acct
if [ -L "$h/$tree" ] || { [ "$tree" != uploads ] && [ -L "$h/.claude" ]; }; then
    fb_refuse "a symlinked backup tree"
fi
if [ -d "$h/$tree" ]; then
    r=$h/$tree
    p=./${rest#"$tree"/}
else
    r=@@EMPTY@@      # absent: rsync reports "No such file" as for a home-rooted pull
    p=$rest
fi
# the sender reads beneath "$r" and the system dirs only, writes nothing (Landlock)
exec env -i PATH=@@RUN_PATH@@ LC_ALL=C SSH_ORIGINAL_COMMAND="$cmd . $p" \
    @@PYTHON@@ -I -S @@CONFINE@@ "$r" -- @@PYTHON@@ -I @@RRSYNC@@ -ro "$r"
'''


def render_fleetbackup_rrsync_wrapper(rrsync=RRSYNC_PATH, root=RRSYNC_ROOT,
                                      empty=FLEETBACKUP_EMPTY_DIR,
                                      accounts=FLEETBACKUP_ACCOUNTS_DIR, user=FLEETBACKUP_USER,
                                      self_path=FLEETBACKUP_RRSYNC_WRAPPER_PATH,
                                      python=PYTHON_PATH, sudo=SUDO_PATH, idcmd=ID_PATH,
                                      confine=FLEETBACKUP_CONFINE_PATH):
    """The forced command, both phases (see the module docstring). The keyword
    arguments exist for the tests (stub tools, a temp root); production uses
    the defaults."""
    allowed = "|".join(o for o in FLEETBACKUP_ALLOWED_LONG_OPTIONS if o != "--list-only")
    out = _WRAPPER.replace("@@ALLOWED_CASE@@", allowed).replace("@@USER_RAW@@", user)
    return _fill(out, {"USER": user, "ID": idcmd, "RUN_PATH": _RUN_PATH, "PYTHON": python,
                       "RRSYNC": rrsync, "ROOT": root, "SUDO": sudo, "SELF": self_path,
                       "EMPTY": empty, "ACCOUNTS": accounts, "CONFINE": confine})


_PUSH = r'''# --- #1387/#1389: fleetbackup reads the two backup trees AS each account (own subshell; exit deferred) ---
set +e
(
    set -euo pipefail
    fb_die() { printf '  ⚠ FLEETBACKUP: %s\n' "$*" >&2; exit 1; }
    fb_warn() { printf '  ⚠ FLEETBACKUP: %s\n' "$*" >&2; }
    [ -x @@RRSYNC@@ ] || fb_die "@@RRSYNC_RAW@@ missing (rsync >= 3.2.4 ships it) — nothing changed"
    [ -f @@WRAPPER@@ ] && [ -f @@CLEANUP@@ ] && [ -f @@CONFINE@@ ] \
        || fb_die "an installed fleetbackup helper is missing — nothing changed"
    # sudo makes every account run the wrapper: root-owned, nothing writable on its path (#1308)
@@PATH_CHECK@@
    # #1389 migration: the hourly ACL refresh is gone. One still running would write
    # an expiring key after us: stop it, then drop its script.
    if [ -e @@OLD_SCRIPT@@ ]; then
        if [ "$(systemctl show -p ActiveState --value @@OLD_UNIT@@ 2>/dev/null || true)" = activating ]; then
            timeout 30 systemctl stop @@OLD_UNIT@@ \
                || fb_die "could not stop a running @@OLD_UNIT_RAW@@ (its refresh would undo this push) — the next push retries"
        fi
        rm -f -- @@OLD_SCRIPT@@ @@OLD_LOCK@@
        echo "  fleetbackup: retired the hourly ACL refresh"
    fi
    sig=$(getent passwd @@USER@@ | cut -d: -f6,7) || sig=""
    if [ -z "$sig" ]; then
        useradd --system --home-dir @@HOME@@ --no-create-home --shell @@SHELL@@ \
            --comment @@GECOS@@ @@USER@@ || fb_die "useradd @@USER_RAW@@ failed"
        echo "  fleetbackup: created the system account @@USER_RAW@@"
        sig=$(getent passwd @@USER@@ | cut -d: -f6,7) || sig=""
    fi
    [ "$sig" = @@SIG@@ ] || fb_die "an existing @@USER_RAW@@ account is not airuleset's ($sig) — left untouched"
    pw=$(passwd -S @@USER@@ | awk '{print $2}') || pw=""
    if [ "$pw" != L ]; then usermod -L @@USER@@ || fb_die "usermod -L @@USER_RAW@@ failed"; fi
    # #1387's login withdrawal (our own expiry value + marker), never an admin's lock
    if [ -f @@OLD_MARK@@ ] && [ ! -L @@OLD_MARK@@ ]; then
        if [ "$(getent shadow @@USER@@ | cut -d: -f8)" = @@OLD_EXPIRY@@ ]; then
            chage -E -1 @@USER@@ || fb_die "chage -E -1 @@USER_RAW@@ failed"
        fi
        rm -f -- @@OLD_MARK@@
    fi
    for d in @@HOME@@ @@SSH@@ @@EMPTY@@ @@ACCOUNTS@@ @@CLEANED@@; do
        if [ -L "$d" ] || { [ -e "$d" ] && [ ! -d "$d" ]; }; then fb_die "$d is not a plain directory — refusing"; fi
        m=0755; [ "$d" != @@CLEANED@@ ] || m=0700
        install -d -o root -g root -m "$m" "$d" || fb_die "install -d $d failed"
    done
    [ -z "$(ls -A -- @@EMPTY@@)" ] || fb_die "@@EMPTY_RAW@@ must stay empty (a missing tree is served from it)"
    if [ -e @@SSH@@/authorized_keys2 ] || [ -L @@SSH@@/authorized_keys2 ]; then
        fb_die "@@SSH_RAW@@/authorized_keys2 exists — an unmanaged second key file"
    fi
    k=@@SSH@@/authorized_keys
    if [ -L "$k" ] || [ "$(cat -- "$k" 2>/dev/null || true)" != @@KEY@@ ]; then
        t=$(mktemp @@SSH@@/.authorized_keys.XXXXXX)
        printf '%s\n' @@KEY@@ > "$t" && chmod 0644 "$t" && mv -fT -- "$t" "$k" \
            || { rm -f -- "$t"; fb_die "could not write $k"; }
        echo "  fleetbackup: key written (no expiry: nothing needs renewing any more)"
    fi
    # the sudo rule: fleetbackup may re-run the wrapper as a shared-stream account
    users=""
    for h in @@ROOT@@/*; do
        [ -d "$h" ] && [ ! -L "$h" ] || continue
        u=${h##*/}
        bcf="$h/.claude/airuleset-box-class"
        @@IS_STREAM@@ || continue
        case "$u" in ""|[!a-z_]*|*[!a-z0-9_-]*) continue ;; esac
        case " "@@SKIP@@" " in *" $u "*) continue ;; esac
        [ "$(getent passwd "$u" | cut -d: -f6)" = "$h" ] || continue
        [ "$(id -u "$u")" -ge 1000 ] || continue
        users="${users:+$users,}$u"
    done
    if [ -n "$users" ]; then
        printf '%s\n' "# Managed by airuleset (#1389): fleetbackup re-runs its forced command AS a shared-stream account" \
            "Defaults:@@USER_RAW@@ env_keep += \"SSH_ORIGINAL_COMMAND\"" \
            "@@USER_RAW@@ ALL=($users) NOPASSWD: /bin/sh @@WRAPPER_RAW@@" \
            | sh -c @@SUDOERS_INSTALL@@ >/dev/null || fb_die "the sudo rule failed visudo — nothing installed"
    else
        rm -f -- @@SUDOERS@@
    fi
    # the account discovery's root: one empty dir per /home entry, the names the
    # old /home listing gave (an account missing here reads as gone to the consumer)
    names=""
    for h in @@ROOT@@/*; do
        [ -d "$h" ] && [ ! -L "$h" ] || continue
        case "${h##*/}" in ""|[!a-z_]*|*[!a-z0-9_-]*) continue ;; esac
        names="${names:+$names,}${h##*/}"
    done
    for d in @@ACCOUNTS@@/*; do
        [ -e "$d" ] || [ -L "$d" ] || continue
        case ",$names," in *",${d##*/},"*) ;; *) rmdir -- "$d" || fb_die "could not drop $d" ;; esac
    done
    for u in ${names//,/ }; do
        install -d -o root -g root -m 0755 @@ACCOUNTS@@/"$u" || fb_die "install -d @@ACCOUNTS_RAW@@/$u failed"
    done
    want=") NOPASSWD: /bin/sh @@WRAPPER_RAW@@"
    out=$(LC_ALL=C sudo -n -l -U @@USER@@ 2>&1) || true
    v=$(printf '%s\n' "$out" | awk -v want="$want" -v users="$users" '
        /may run the following commands/ { on = 1; next }
        on && NF {
            n++
            r = $0; sub(/^[ \t]*\(/, "", r); sub(/\).*/, "", r); gsub(/[ \t]/, "", r)
            if ($1 !~ /^\(/ || r != users || substr($0, length($0) - length(want) + 1) != want) bad++
        }
        END { printf "%d %d\n", n, bad }')
    if [ -n "$users" ] && [ "$v" != "1 0" ]; then
        fb_die "sudo -l -U @@USER_RAW@@ must show exactly the wrapper rule (rules, wrong: $v)"
    fi
    if [ -z "$users" ] && [ "${v%% *}" != 0 ]; then fb_die "@@USER_RAW@@ has sudo rules but no account is pullable"; fi
    echo "  fleetbackup: sudo rule for ${users:-no} account(s)"
    # #1389: remove what #1387's ACLs left on the homes (only entries naming fleetbackup)
    crc=0
    timeout -k 10 @@CLEANUP_TIMEOUT@@ @@PYTHON@@ -I -S @@CLEANUP@@ @@ROOT@@ "$(id -u @@USER@@)" \
        @@CLEANED@@ @@CLEANUP_BUDGET@@ || crc=$?
    case "$crc" in
        0) ;;
        124|137) fb_warn "the ACL cleanup was stopped at its hard limit — the next push walks the unfinished homes" ;;
        *) fb_die "the ACL cleanup failed (rc=$crc, above)" ;;
    esac
    # probes. Box-level (fail): the listing as fleetbackup (rrsync + rsync inside the
    # Landlock domain), the confinement itself, the sudo hop. A pull through an account is only a warning: its outcome is
    # the account's own (a symlinked or unreadable tree), never the box's.
    pd=$(mktemp -d)
    trap 'rm -rf -- "$pd"' EXIT
    printf '#!/bin/sh\nshift\nSSH_ORIGINAL_COMMAND="$*" exec runuser -u %s -- /bin/sh %s\n' \
        @@USER@@ @@WRAPPER@@ > "$pd/rsh"
    chmod 0700 "$pd/rsh"
    rc=0; rsync --list-only -e "$pd/rsh" x:./ >/dev/null 2>"$pd/err" || rc=$?
    [ "$rc" -eq 0 ] || fb_die "probe: the account listing failed (rc=$rc): $(tail -n 3 "$pd/err")"
    runuser -u @@USER@@ -- @@PYTHON@@ -I -S @@CONFINE@@ @@EMPTY@@ -- /bin/true \
        || fb_die "probe: the sender cannot be confined (Landlock) — every pull is refused"
    if [ -n "$users" ]; then
        u1=${users%%,*}
        runuser -u @@USER@@ -- sudo -n -l -u "$u1" /bin/sh @@WRAPPER@@ >/dev/null 2>&1 \
            || fb_die "probe: sudo does not let @@USER_RAW@@ run the wrapper as $u1"
        rc=0; rsync --list-only -e "$pd/rsh" "x:$u1/uploads/" >/dev/null 2>"$pd/err" || rc=$?
        case "$rc" in
            0|23) echo "  fleetbackup: probes ok (listing, confinement, sudo; $u1/uploads/ rc=$rc)" ;;
            *) fb_warn "probe: a pull as $u1 ended rc=$rc (the account's tree?): $(tail -n 3 "$pd/err")" ;;
        esac
    fi
)
fb_rc=$?
set -e
if [ "$fb_rc" -ne 0 ]; then
    echo "  ⚠ FLEETBACKUP FAILED rc=$fb_rc — every other guard step still runs; exit deferred to the end" >&2
fi'''


def render_fleetbackup_push_block(wrapper=FLEETBACKUP_RRSYNC_WRAPPER_PATH,
                                  cleanup=FLEETBACKUP_CLEANUP_PATH,
                                  confine=FLEETBACKUP_CONFINE_PATH, user=FLEETBACKUP_USER,
                                  home=FLEETBACKUP_HOME, shell=FLEETBACKUP_SHELL,
                                  rrsync=RRSYNC_PATH, root=RRSYNC_ROOT, python=PYTHON_PATH,
                                  sudoers=FLEETBACKUP_SUDOERS_PATH,
                                  old_script=FLEETBACKUP_OLD_ACL_SCRIPT,
                                  old_lock=FLEETBACKUP_OLD_LOCK, paused=None):
    """The push leg (root, inside ``build_apply_script()``): its OWN subshell
    with ``set -e`` effective, so a failure never skips a later guard step; the
    status lands in ``fb_rc`` and ``FLEETBACKUP_DEFERRED_EXIT`` exits with it at
    the very end. Keyword arguments exist for the tests; production uses the
    defaults."""
    if paused is None:
        paused = _paused_accounts()
    ssh = home.rstrip("/") + "/.ssh"
    empty = home.rstrip("/") + "/empty"
    raw = {"RRSYNC_RAW": rrsync, "USER_RAW": user, "WRAPPER_RAW": wrapper, "SSH_RAW": ssh,
           "EMPTY_RAW": empty, "OLD_UNIT_RAW": FLEETBACKUP_OLD_UNIT,
           "ACCOUNTS_RAW": home.rstrip("/") + "/accounts"}
    out = _PUSH.replace("@@PATH_CHECK@@", "    " + render_root_path_check(
        [wrapper, rrsync, cleanup, confine], "run as each account by sudo, or by root").rstrip("\n")
        .replace("\n", "\n    "))
    out = out.replace("@@IS_STREAM@@", _render_is_stream_test('"$bcf"'))
    for name, value in raw.items():
        out = out.replace("@@%s@@" % name, value)
    return _fill(out, {
        "RRSYNC": rrsync, "WRAPPER": wrapper, "CLEANUP": cleanup, "CONFINE": confine, "USER": user,
        "HOME": home, "SHELL": shell, "GECOS": FLEETBACKUP_GECOS, "SIG": "%s:%s" % (home, shell),
        "SSH": ssh, "EMPTY": empty, "KEY": authorized_key_line(wrapper), "ROOT": root,
        "SKIP": " ".join(paused), "SUDOERS": sudoers,
        "SUDOERS_INSTALL": _sudoers_install_script(sudoers), "PYTHON": python,
        "CLEANUP_TIMEOUT": str(FLEETBACKUP_CLEANUP_TIMEOUT_S), "OLD_SCRIPT": old_script,
        "CLEANUP_BUDGET": str(FLEETBACKUP_CLEANUP_BUDGET_S), "ACCOUNTS": home.rstrip("/") + "/accounts",
        "CLEANED": home.rstrip("/") + "/acl-cleaned",
        "OLD_LOCK": old_lock, "OLD_UNIT": FLEETBACKUP_OLD_UNIT, "OLD_MARK": home.rstrip("/") + "/.airuleset-withdrawn",
        "OLD_EXPIRY": FLEETBACKUP_OLD_WITHDRAW_EXPIRY,
    })
